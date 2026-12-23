"""HS-040 persistent local Voice Listener & Dispatcher loop.

Runs under local Python (using faster-whisper tiny.en loaded once into memory
when run under Python 3.13, or falling back safely to System.Speech) whenever
Voice Control is locally armed in config/voice.session.json.

Design rules:
- Zero audio playback / Beep cues right before or during waveIn capture
  (prevents Bluetooth HFP/A2DP disconnect glitches on wireless headsets).
- Keeps a single persistent WinMM waveIn stream open during active sessions so
  wake detection has zero gap, includes a 0.4s pre-roll buffer, and immediately
  closes the microphone on stop, expiry, or Reserve Chute.
- Enforces fail-closed SessionAuth + Skydive confirmation rails through
  VoiceDispatcher and writes sanitized live UI status to config/voice.live.json.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import tempfile
import time
import wave
from collections import deque
from ctypes import wintypes as W
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE_DIR = Path(__file__).resolve().parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from control_core import Controls  # noqa: E402
from session_auth import SessionAuth, _atomic_write, _read_json  # noqa: E402
from voice_control import (  # noqa: E402
    BITS_PER_SAMPLE,
    CHANNELS,
    DEFAULT_WHISPER_DIR,
    SAMPLE_RATE,
    USER32,
    WAKE_WINDOW_SECONDS,
    WAVEFORMATEX,
    WAVEHDR,
    WHDR_DONE,
    WINMM,
    VoiceAuth,
    compute_pcm_stats,
    list_capture_devices,
    normalize_pcm_gain,
    transcribe_wav_local,
    write_wav_pcm16,
)
from voice_brain import VoiceSessionBrain  # noqa: E402
from voice_dispatcher import VoiceDispatcher, summarize_outcome  # noqa: E402

KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
KERNEL32.CreateMutexW.argtypes = [ctypes.c_void_p, W.BOOL, W.LPCWSTR]
KERNEL32.CreateMutexW.restype = W.HANDLE
KERNEL32.CloseHandle.argtypes = [W.HANDLE]
KERNEL32.CloseHandle.restype = W.BOOL

DEFAULT_KOKORO_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "DEEP-Labs" / "models" / "kokoro"
LIVE_STATE_FILENAME = "voice.live.json"
PTT_TRIGGER_FILENAME = "voice.ptt.trigger"
LISTENER_MUTEX = r"Local\DEEP.Labs.HANDSHAKE.HS038.VoiceListener"
FOLLOWUP_WINDOW_SECONDS = 14.0
SND_FILENAME, SND_NODEFAULT = 0x00020000, 0x0002
VK_CONTROL, VK_MENU, VK_SPACE = 0x11, 0x12, 0x20


def read_startup_key_from_stdin() -> str:
    """Read optional OpenAI key once from anonymous parent stdin pipe (never stored on disk)."""
    try:
        if sys.stdin is not None and not sys.stdin.isatty():
            raw = sys.stdin.read(8192)
            if raw and raw.strip():
                data = json.loads(raw)
                if isinstance(data, dict):
                    return str(data.get("openai_api_key", "")).strip()
    except Exception:
        pass
    return os.environ.get("OPENAI_API_KEY", "").strip()


def ptt_hotkey_down() -> bool:
    """Return True while Ctrl+Alt+Space are physically held."""
    return bool(
        (USER32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
        and (USER32.GetAsyncKeyState(VK_MENU) & 0x8000)
        and (USER32.GetAsyncKeyState(VK_SPACE) & 0x8000)
    )


_LAST_LIVE_SIG = None
_LAST_LIVE_AT = 0.0


def write_live_status(
    config: Path,
    *,
    state: str,
    mode: str = "off",
    last_heard: str = "",
    last_action: str = "",
    wake_remaining_s: float = 0.0,
    clock=time.time,
):
    global _LAST_LIVE_SIG, _LAST_LIVE_AT
    now = float(clock())
    sig = (str(config), state, mode, last_heard, last_action, round(max(0.0, float(wake_remaining_s)), 0))
    if sig == _LAST_LIVE_SIG and (now - _LAST_LIVE_AT) < 1.2:
        return

    payload = {
        "state": str(state)[:32],
        "mode": str(mode)[:16],
        "last_heard": " ".join(str(last_heard or "").split())[:90],
        "last_action": " ".join(str(last_action or "").split())[:90],
        "wake_remaining_s": round(max(0.0, float(wake_remaining_s)), 1),
        "pid": os.getpid(),
        "updated_at": now,
    }
    raw = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    target = Path(config) / LIVE_STATE_FILENAME
    for attempt in range(3):
        try:
            _atomic_write(target, raw)
            _LAST_LIVE_SIG = sig
            _LAST_LIVE_AT = now
            return
        except OSError:
            if attempt < 2:
                time.sleep(0.015)


def clear_live_status(config: Path):
    for name in (LIVE_STATE_FILENAME, PTT_TRIGGER_FILENAME):
        (Path(config) / name).unlink(missing_ok=True)


def append_listener_log(log_path: Path, event: str, detail: dict | None = None):
    log_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": event,
        "detail": detail or {},
    }
    with log_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry, ensure_ascii=True) + "\n")


def _write_mono_wav_float32(wav_path: Path, samples, sample_rate: int):
    import numpy as np  # type: ignore

    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm.tobytes())


class LocalKokoroSpeaker:
    """Optional offline Kokoro voice reply; safely releases waveIn before playing audio."""

    def __init__(self, config: Path, model_dir: Path = DEFAULT_KOKORO_DIR, voice: str = "af_heart", speed: float = 1.1):
        self.config = Path(config)
        self.model_dir = Path(model_dir)
        self.voice = voice
        self.speed = speed
        self._kokoro = None
        self._unavailable = False

    def is_enabled(self) -> bool:
        return not (self.config / "voice.tts.disabled").exists() and not self._unavailable

    def ensure_loaded(self) -> bool:
        if not self.is_enabled():
            return False
        if self._kokoro is not None:
            return True
        onnx_p = self.model_dir / "kokoro-v1.0.fp16.onnx"
        voices_p = self.model_dir / "voices-v1.0.bin"
        if not onnx_p.is_file() or not voices_p.is_file():
            self._unavailable = True
            return False
        os.environ["ORT_LOGGING_LEVEL"] = "3"
        try:
            from kokoro_onnx import Kokoro  # type: ignore

            self._kokoro = Kokoro(str(onnx_p), str(voices_p))
            return True
        except Exception:
            self._unavailable = True
            return False

    def speak(self, text: str, *, wave_in: PersistentWaveIn | None = None) -> bool:
        spoken = " ".join((text or "").split())[:280]
        if not spoken or not self.ensure_loaded():
            return False
        try:
            samples, sr = self._kokoro.create(spoken, voice=self.voice, speed=self.speed, lang="en-us")
        except Exception:
            return False
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            wav_p = Path(tf.name)
        try:
            _write_mono_wav_float32(wav_p, samples, sr)
            if wave_in is not None:
                wave_in.close()
            WINMM.PlaySoundW(str(wav_p), None, SND_FILENAME | SND_NODEFAULT)
            time.sleep(0.25)
            return True
        finally:
            wav_p.unlink(missing_ok=True)


class LocalWhisperSession:
    """Keeps faster-whisper tiny.en warm in memory for <0.5s local utterance inference."""

    def __init__(self, model_dir: Path = DEFAULT_WHISPER_DIR):
        self.model_dir = Path(model_dir)
        self._model = None
        self._np = None
        self._fallback_only = False
        self._load_error = ""

    def backend_name(self) -> str:
        return "system_speech" if self._fallback_only else "faster_whisper_tiny_en"

    def ensure_loaded(self) -> bool:
        if self._model is not None:
            return True
        if self._fallback_only:
            return False
        os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
        try:
            import numpy as np  # type: ignore
            from faster_whisper import WhisperModel  # type: ignore

            self._model = WhisperModel(
                "tiny.en",
                device="cpu",
                compute_type="int8",
                download_root=str(self.model_dir),
                local_files_only=True,
            )
            self._np = np
            return True
        except Exception as exc:
            self._load_error = f"{type(exc).__name__}: {exc}"
            self._fallback_only = True
            return False

    def transcribe_pcm(self, pcm_bytes: bytes, sample_rate: int = SAMPLE_RATE) -> dict:
        t0 = time.perf_counter()
        if self.ensure_loaded():
            arr = self._np.frombuffer(pcm_bytes, dtype=self._np.int16).astype(self._np.float32) / 32768.0
            segs = list(self._model.transcribe(arr, beam_size=1, language="en")[0])
            text = " ".join(s.text.strip() for s in segs).strip()
            return {
                "backend": "faster_whisper_tiny_en",
                "text": text,
                "confidence": None,
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tmp_wav = Path(tf.name)
        try:
            write_wav_pcm16(tmp_wav, pcm_bytes, sample_rate=sample_rate)
            return transcribe_wav_local(tmp_wav, backend="system_speech")
        finally:
            tmp_wav.unlink(missing_ok=True)


class PersistentWaveIn:
    """Continuous non-blocking WinMM microphone stream with rolling pre-roll & speech endpointing."""

    def __init__(self, *, device_id: int = 0, sample_rate: int = SAMPLE_RATE, chunk_ms: int = 80):
        self.device_id = device_id
        self.sample_rate = sample_rate
        self.chunk_ms = chunk_ms
        self.chunk_bytes = int(sample_rate * (chunk_ms / 1000.0)) * 2
        self._hwave = None
        self._buffers: list = []
        self._headers: list[WAVEHDR] = []
        self._preroll: deque[bytes] = deque(maxlen=5)

    @property
    def is_open(self) -> bool:
        return self._hwave is not None

    def open(self):
        if self._hwave is not None:
            return
        info = list_capture_devices()
        if not info["capture_available"]:
            raise RuntimeError("No active microphone recording endpoint connected.")
        wfx = WAVEFORMATEX(1, CHANNELS, self.sample_rate, self.sample_rate * 2, 2, BITS_PER_SAMPLE, 0)
        hwave = W.HANDLE()
        dev = 0xFFFFFFFF if self.device_id == 0 else int(self.device_id)
        rc = WINMM.waveInOpen(ctypes.byref(hwave), dev, ctypes.byref(wfx), 0, 0, 0)
        if rc != 0:
            raise RuntimeError(f"waveInOpen failed with WinMM code {rc}.")

        buffers = [ctypes.create_string_buffer(self.chunk_bytes) for _ in range(6)]
        headers: list[WAVEHDR] = []
        for buf in buffers:
            hdr = WAVEHDR()
            hdr.lpData = ctypes.cast(buf, ctypes.c_char_p)
            hdr.dwBufferLength = self.chunk_bytes
            if WINMM.waveInPrepareHeader(hwave, ctypes.byref(hdr), ctypes.sizeof(hdr)) != 0:
                WINMM.waveInClose(hwave)
                raise RuntimeError("waveInPrepareHeader failed.")
            if WINMM.waveInAddBuffer(hwave, ctypes.byref(hdr), ctypes.sizeof(hdr)) != 0:
                WINMM.waveInClose(hwave)
                raise RuntimeError("waveInAddBuffer failed.")
            headers.append(hdr)

        if WINMM.waveInStart(hwave) != 0:
            for hdr in headers:
                WINMM.waveInUnprepareHeader(hwave, ctypes.byref(hdr), ctypes.sizeof(hdr))
            WINMM.waveInClose(hwave)
            raise RuntimeError("waveInStart failed.")

        self._hwave = hwave
        self._buffers = buffers
        self._headers = headers
        self._preroll.clear()

    def close(self):
        if self._hwave is None:
            return
        try:
            WINMM.waveInStop(self._hwave)
            WINMM.waveInReset(self._hwave)
            for hdr in self._headers:
                WINMM.waveInUnprepareHeader(self._hwave, ctypes.byref(hdr), ctypes.sizeof(hdr))
            WINMM.waveInClose(self._hwave)
        finally:
            self._hwave = None
            self._buffers = []
            self._headers = []
            self._preroll.clear()

    def _drain_ready(self) -> list[bytes]:
        if self._hwave is None:
            return []
        packets: list[bytes] = []
        for buf, hdr in zip(self._buffers, self._headers):
            if hdr.dwFlags & WHDR_DONE:
                rec = bytes(buf.raw[: hdr.dwBytesRecorded])
                if rec:
                    packets.append(rec)
                hdr.dwBytesRecorded = 0
                WINMM.waveInAddBuffer(self._hwave, ctypes.byref(hdr), ctypes.sizeof(hdr))
        return packets

    def next_utterance(
        self,
        *,
        should_continue,
        rms_threshold: float = 110.0,
        silence_stop_s: float = 0.85,
        max_utterance_s: float = 6.5,
        idle_timeout_s: float = 0.35,
        require_hold_fn=None,
    ) -> dict | None:
        """Listen until speech starts and ends, returning normalized PCM stats."""
        if self._hwave is None:
            self.open()

        triggered = False
        first_packet = False
        captured = bytearray()
        started_t = None
        last_voice_t = None
        ptt_start_t = time.perf_counter()

        while should_continue():
            now = time.perf_counter()
            for rec in self._drain_ready():
                if not first_packet:
                    first_packet = True
                    ptt_start_t = now
                st = compute_pcm_stats(rec, sample_rate=self.sample_rate, rms_threshold=rms_threshold)
                if not triggered:
                    self._preroll.append(rec)
                    if st["rms"] >= rms_threshold:
                        triggered = True
                        started_t = now
                        last_voice_t = now
                        for pre in self._preroll:
                            captured.extend(pre)
                        captured.extend(rec)
                else:
                    captured.extend(rec)
                    if st["rms"] >= rms_threshold:
                        last_voice_t = now

            if triggered and started_t is not None and last_voice_t is not None:
                if (now - last_voice_t) >= silence_stop_s or (now - started_t) >= max_utterance_s:
                    break
                if require_hold_fn is not None and not require_hold_fn() and (now - started_t) >= 0.45:
                    break
            else:
                cap_wait = (idle_timeout_s + 2.5) if not first_packet else idle_timeout_s
                if (now - ptt_start_t) >= cap_wait:
                    return None
            time.sleep(0.025)

        if not captured:
            return None

        raw_bytes = bytes(captured)
        raw_stats = compute_pcm_stats(raw_bytes, sample_rate=self.sample_rate, rms_threshold=rms_threshold)
        boosted = normalize_pcm_gain(raw_bytes, target_peak=16000, min_peak=100, max_gain=24.0)
        stats = compute_pcm_stats(boosted, sample_rate=self.sample_rate, rms_threshold=rms_threshold)
        return {
            "pcm_bytes": boosted,
            "raw_rms": raw_stats["rms"],
            "raw_peak": raw_stats["peak"],
            **stats,
        }


_summarize_dispatch_outcome = summarize_outcome


def _consume_ptt_trigger(config: Path) -> bool:
    trig = Path(config) / PTT_TRIGGER_FILENAME
    if trig.exists():
        trig.unlink(missing_ok=True)
        return True
    return False


def process_utterance(
    *,
    capture: dict,
    mode: str,
    wake_armed: bool,
    transcriber: LocalWhisperSession,
    dispatcher: VoiceDispatcher,
    log_path: Path,
    brain: VoiceSessionBrain | None = None,
    clock=time.time,
) -> dict:
    """Transcribe one captured utterance and route it safely through VoiceSessionBrain."""
    min_peak = 220 if mode == "ptt" else 300
    min_rms = 65.0 if mode == "ptt" else 75.0
    if capture.get("duration_s", 0.0) < 0.25 or capture.get("raw_peak", 0) < min_peak:
        return {"outcome": "ignored_noise", "text": "", "wake_armed": wake_armed, "needs_followup": False, "action_label": "", "spoken_reply": ""}
    if "raw_rms" in capture and float(capture["raw_rms"]) < min_rms:
        return {"outcome": "ignored_noise", "text": "", "wake_armed": wake_armed, "needs_followup": False, "action_label": "", "spoken_reply": ""}

    stt = transcriber.transcribe_pcm(capture["pcm_bytes"], sample_rate=SAMPLE_RATE)
    text = (stt.get("text") or "").strip()
    if not text:
        return {"outcome": "ignored_empty", "text": "", "wake_armed": wake_armed, "needs_followup": False, "action_label": "", "spoken_reply": ""}

    active_brain = brain or VoiceSessionBrain(root=dispatcher.root, dispatcher=dispatcher)
    require_wake = (mode == "wake") and not wake_armed
    out = active_brain.handle_turn(text, require_wake=require_wake)
    out["latency_ms"] = stt.get("latency_ms", 0.0)

    ev_map = {
        "emergency": "voice_listener:reserve_chute",
        "wake_armed": "voice_listener:wake_triggered",
        "ignored_no_wake": "voice_listener:ignored_no_wake",
        "blocked": "voice_listener:session_blocked",
        "ask_user": "voice_listener:clarification_prompt",
    }
    ev_name = ev_map.get(out["outcome"], "voice_listener:dispatched")
    detail = {
        "text": text[:160],
        "outcome": out["outcome"],
        "label": out.get("action_label", "")[:120],
        "planner": out.get("planner", "local"),
        "latency_ms": out["latency_ms"],
    }
    if out.get("api_error"):
        detail["api_error"] = out["api_error"]
    append_listener_log(log_path, ev_name, detail)
    return out


def run_listener(
    root: Path = ROOT,
    *,
    max_seconds: float | None = None,
    openai_api_key: str = "",
    clock=time.time,
    sleep_fn=time.sleep,
):
    """Run persistent local voice listener until voice.disabled appears or grant expires."""
    root = Path(root)
    config = root / "config"
    log_path = root / "logs" / "voice-listener.jsonl"
    cc_log = root / "logs" / "command-centre.jsonl"
    workshop_mutex = r"Global\DEEP.Labs.HANDSHAKE.HS038.Workshop"

    voice_auth = VoiceAuth(config, clock=clock)
    session_auth = SessionAuth(config, clock=clock)
    controls = Controls(config, cc_log, workshop_mutex, clock=clock)
    transcriber = LocalWhisperSession(DEFAULT_WHISPER_DIR)
    speaker = LocalKokoroSpeaker(config=config)
    dispatcher = VoiceDispatcher(
        root=root,
        auth=session_auth,
        audit_fn=lambda ev, detail: append_listener_log(log_path, ev, detail),
        emergency_fn=controls.emergency,
    )
    brain = VoiceSessionBrain(root=root, dispatcher=dispatcher, openai_api_key=openai_api_key)

    started_at = clock()
    wake_window_until = 0.0
    clarify_until = 0.0
    last_heard = ""
    last_action = f"Loading {transcriber.backend_name()}..."
    wave_in = PersistentWaveIn()

    grant0 = voice_auth.active_grant()
    if not grant0:
        clear_live_status(config)
        return 0

    write_live_status(config, state="STARTING", mode=grant0["mode"], last_action=last_action, clock=clock)
    transcriber.ensure_loaded()
    speaker.ensure_loaded()
    ai_tag = "AI ON" if openai_api_key.strip() else "Local AI"
    last_action = f"Ready ({ai_tag}) — say 'Handshake'" if grant0["mode"] == "wake" else f"Ready ({ai_tag}) — Ctrl+Alt+Space"
    append_listener_log(
        log_path,
        "voice_listener:started",
        {"mode": grant0["mode"], "backend": transcriber.backend_name(), "ai_brain": bool(openai_api_key.strip()), "kokoro": speaker.is_enabled()},
    )

    try:
        while True:
            if max_seconds is not None and (clock() - started_at) >= max_seconds:
                break
            grant = voice_auth.active_grant()
            if not grant:
                break

            mode = grant["mode"]
            now = clock()
            clarifying = now < clarify_until and bool(brain.pending)
            wake_rem = max(0.0, (clarify_until if clarifying else wake_window_until) - now)
            wake_armed = (mode == "wake" and now < wake_window_until) or clarifying

            def should_continue() -> bool:
                if max_seconds is not None and (clock() - started_at) >= max_seconds:
                    return False
                cur = voice_auth.active_grant()
                return cur is not None and cur["mode"] == mode

            if mode == "ptt" and not clarifying:
                triggered = _consume_ptt_trigger(config) or ptt_hotkey_down()
                if not triggered:
                    if not wave_in.is_open:
                        try:
                            wave_in.open()
                        except Exception:
                            pass
                    else:
                        wave_in._drain_ready()
                    write_live_status(
                        config,
                        state="PTT_READY",
                        mode="ptt",
                        last_heard=last_heard,
                        last_action=last_action,
                        clock=clock,
                    )
                    sleep_fn(0.10)
                    continue

                write_live_status(
                    config,
                    state="PTT_LISTENING",
                    mode="ptt",
                    last_heard=last_heard,
                    last_action="Speak now (PTT)...",
                    clock=clock,
                )
                try:
                    cap = wave_in.next_utterance(
                        should_continue=should_continue,
                        rms_threshold=70.0,
                        silence_stop_s=0.90,
                        max_utterance_s=6.5,
                        idle_timeout_s=4.5,
                    )
                except Exception as exc:
                    wave_in.close()
                    last_action = f"Mic wait: {str(exc)[:60]}"
                    write_live_status(config, state="NO_MIC", mode="ptt", last_heard=last_heard, last_action=last_action, clock=clock)
                    sleep_fn(1.0)
                    continue

                if cap is None:
                    last_action = "No speech captured"
                    continue
            else:
                state_name = "CLARIFYING" if clarifying else ("WAKE_ARMED" if wake_armed else "LISTENING_WAKE")
                write_live_status(
                    config,
                    state=state_name,
                    mode=mode,
                    last_heard=last_heard,
                    last_action=last_action,
                    wake_remaining_s=wake_rem,
                    clock=clock,
                )
                try:
                    cap = wave_in.next_utterance(
                        should_continue=should_continue,
                        silence_stop_s=0.80,
                        max_utterance_s=6.5,
                    )
                except Exception as exc:
                    wave_in.close()
                    last_action = f"Mic wait: {str(exc)[:60]}"
                    write_live_status(config, state="NO_MIC", mode=mode, last_heard=last_heard, last_action=last_action, clock=clock)
                    sleep_fn(1.0)
                    continue

                if cap is None:
                    if clarifying and clock() >= clarify_until:
                        clarify_until = 0.0
                        brain.pending = None
                        last_action = "Follow-up timed out"
                    elif mode == "wake" and wake_window_until > 0 and clock() >= wake_window_until:
                        wake_window_until = 0.0
                        last_action = "Wake window timed out"
                    continue

            write_live_status(
                config,
                state="TRANSCRIBING",
                mode=mode,
                last_heard=last_heard,
                last_action="Thinking...",
                clock=clock,
            )
            outcome = process_utterance(
                capture=cap,
                mode=mode,
                wake_armed=wake_armed,
                transcriber=transcriber,
                dispatcher=dispatcher,
                log_path=log_path,
                brain=brain,
                clock=clock,
            )
            if outcome["text"]:
                last_heard = outcome["text"]
            if outcome["action_label"]:
                last_action = outcome["action_label"]
            if outcome["outcome"] == "emergency":
                break
            if outcome.get("spoken_reply") and outcome["outcome"] in ("ask_user", "dispatched", "reply_only", "blocked"):
                write_live_status(
                    config,
                    state="CLARIFYING" if outcome.get("needs_followup") else "SPEAKING",
                    mode=mode,
                    last_heard=last_heard,
                    last_action=last_action,
                    wake_remaining_s=FOLLOWUP_WINDOW_SECONDS if outcome.get("needs_followup") else 0.0,
                    clock=clock,
                )
                speaker.speak(outcome["spoken_reply"], wave_in=wave_in)
            if outcome["outcome"] == "ask_user":
                clarify_until = clock() + FOLLOWUP_WINDOW_SECONDS
                wake_window_until = 0.0
            elif outcome.get("wake_armed"):
                wake_window_until = clock() + WAKE_WINDOW_SECONDS
                clarify_until = 0.0
            else:
                wake_window_until = 0.0
                clarify_until = 0.0
    except Exception as exc:
        append_listener_log(log_path, "voice_listener:error", {"error": f"{type(exc).__name__}: {str(exc)[:200]}"})
    finally:
        openai_api_key = ""
        wave_in.close()
        clear_live_status(config)
        append_listener_log(log_path, "voice_listener:stopped")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HS-040 persistent local voice listener")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--max-seconds", type=float, default=None)
    args = parser.parse_args(argv)

    hmutex = KERNEL32.CreateMutexW(None, True, LISTENER_MUTEX)
    already_running = bool(hmutex) and ctypes.get_last_error() == 183
    if already_running:
        KERNEL32.CloseHandle(hmutex)
        return 0

    try:
        key = read_startup_key_from_stdin()
        return run_listener(root=args.root, max_seconds=args.max_seconds, openai_api_key=key)
    finally:
        if hmutex:
            KERNEL32.CloseHandle(hmutex)


if __name__ == "__main__":
    raise SystemExit(main())

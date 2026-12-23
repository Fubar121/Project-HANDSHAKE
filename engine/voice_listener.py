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
import time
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
from voice_dispatcher import VoiceDispatcher  # noqa: E402

KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
KERNEL32.CreateMutexW.argtypes = [ctypes.c_void_p, W.BOOL, W.LPCWSTR]
KERNEL32.CreateMutexW.restype = W.HANDLE
KERNEL32.CloseHandle.argtypes = [W.HANDLE]
KERNEL32.CloseHandle.restype = W.BOOL

LIVE_STATE_FILENAME = "voice.live.json"
PTT_TRIGGER_FILENAME = "voice.ptt.trigger"
LISTENER_MUTEX = r"Local\DEEP.Labs.HANDSHAKE.HS038.VoiceListener"
VK_CONTROL, VK_MENU, VK_SPACE = 0x11, 0x12, 0x20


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


def _summarize_dispatch_outcome(res: dict) -> str:
    status = res.get("status", "")
    plan = res.get("plan") or {}
    action = plan.get("action", "")
    if status == "COMPLETED":
        if action == "launch_app":
            return f"Opened {plan.get('app', 'app')}"
        if action == "open_url":
            return "Opened search in browser"
        if action == "file_search_workflow":
            sr = res.get("search_result") or {}
            cnt = int(sr.get("count", 0))
            if cnt > 0:
                first = Path(sr["matches"][0]["path"]).name
                return f"Found {cnt} match(es): {first}"
            if plan.get("open_explorer"):
                return "Opened File Explorer"
            return f"0 files matching '{plan.get('query', '')}'"
    if status in ("DRAFT_OPENED", "DRAFT_OPENED_CONFIRM_REQUIRED"):
        return "Gmail compose draft opened (Send locked)"
    if status == "OK":
        s = res.get("sessions") or {}
        h = "ON" if s.get("hands_enabled") else "OFF"
        v = "ON" if s.get("vision_enabled") else "OFF"
        return f"Status: HANDS {h}, VISION {v}"
    if status == "HANDS_DISABLED":
        return "HANDS stopped by voice"
    if status == "EMERGENCY_STOPPED":
        return "RESERVE CHUTE TRIGGERED"
    if status == "BLOCKED_UNMAPPED":
        return "Not an allowlisted voice workflow"
    return status or "Done"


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
    clock=time.time,
) -> dict:
    """Transcribe one captured utterance and route it safely through VoiceDispatcher."""
    min_peak = 220 if mode == "ptt" else 300
    min_rms = 65.0 if mode == "ptt" else 75.0
    if capture.get("duration_s", 0.0) < 0.25 or capture.get("raw_peak", 0) < min_peak:
        return {"outcome": "ignored_noise", "text": "", "wake_armed": wake_armed, "action_label": ""}
    if "raw_rms" in capture and float(capture["raw_rms"]) < min_rms:
        return {"outcome": "ignored_noise", "text": "", "wake_armed": wake_armed, "action_label": ""}

    stt = transcriber.transcribe_pcm(capture["pcm_bytes"], sample_rate=SAMPLE_RATE)
    text = (stt.get("text") or "").strip()
    if not text:
        return {"outcome": "ignored_empty", "text": "", "wake_armed": wake_armed, "action_label": ""}

    require_wake = (mode == "wake") and not wake_armed
    try:
        res = dispatcher.dispatch_transcript(text, require_wake=require_wake)
    except Exception as exc:
        msg = str(exc) or type(exc).__name__
        append_listener_log(
            log_path,
            "voice_listener:session_blocked",
            {"text": text[:160], "error": msg[:200], "backend": stt.get("backend")},
        )
        short_err = "Start VISION or HANDS first" if ("vision" in msg.lower() or "hands" in msg.lower()) else msg[:70]
        return {
            "outcome": "blocked",
            "text": text,
            "wake_armed": False,
            "action_label": short_err,
            "latency_ms": stt.get("latency_ms", 0.0),
        }

    status = res.get("status", "")
    if status == "EMERGENCY_STOPPED":
        append_listener_log(log_path, "voice_listener:reserve_chute", {"text": text[:160]})
        return {
            "outcome": "emergency",
            "text": text,
            "wake_armed": False,
            "action_label": "RESERVE CHUTE TRIGGERED",
            "latency_ms": stt.get("latency_ms", 0.0),
        }

    if status == "WAKE_ONLY":
        append_listener_log(log_path, "voice_listener:wake_triggered", {"text": text[:160]})
        return {
            "outcome": "wake_armed",
            "text": text,
            "wake_armed": True,
            "action_label": "Listening for command (8s)...",
            "latency_ms": stt.get("latency_ms", 0.0),
        }

    if status == "IGNORED_NO_WAKE":
        append_listener_log(log_path, "voice_listener:ignored_no_wake", {"text": text[:160], "latency_ms": stt.get("latency_ms", 0.0)})
        return {
            "outcome": "ignored_no_wake",
            "text": text,
            "wake_armed": wake_armed,
            "action_label": f'No wake ("{text[:22]}")',
            "latency_ms": stt.get("latency_ms", 0.0),
        }

    label = f'Unmapped: "{text[:28]}"' if status == "BLOCKED_UNMAPPED" else _summarize_dispatch_outcome(res)
    append_listener_log(
        log_path,
        "voice_listener:dispatched",
        {
            "text": text[:160],
            "status": status,
            "action": (res.get("plan") or {}).get("action"),
            "label": label,
            "latency_ms": stt.get("latency_ms", 0.0),
        },
    )
    return {
        "outcome": "dispatched",
        "text": text,
        "wake_armed": False,
        "action_label": label,
        "result": res,
        "latency_ms": stt.get("latency_ms", 0.0),
    }


def run_listener(
    root: Path = ROOT,
    *,
    max_seconds: float | None = None,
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
    dispatcher = VoiceDispatcher(
        root=root,
        auth=session_auth,
        audit_fn=lambda ev, detail: append_listener_log(log_path, ev, detail),
        emergency_fn=controls.emergency,
    )

    started_at = clock()
    wake_window_until = 0.0
    last_heard = ""
    last_action = f"Loading {transcriber.backend_name()}..."
    wave_in = PersistentWaveIn()

    grant0 = voice_auth.active_grant()
    if not grant0:
        clear_live_status(config)
        return 0

    write_live_status(config, state="STARTING", mode=grant0["mode"], last_action=last_action, clock=clock)
    transcriber.ensure_loaded()
    last_action = "Ready — say 'Handshake'" if grant0["mode"] == "wake" else "Ready — hold/tap Ctrl+Alt+Space"
    append_listener_log(log_path, "voice_listener:started", {"mode": grant0["mode"], "backend": transcriber.backend_name()})

    try:
        while True:
            if max_seconds is not None and (clock() - started_at) >= max_seconds:
                break
            grant = voice_auth.active_grant()
            if not grant:
                break

            mode = grant["mode"]
            now = clock()
            wake_rem = max(0.0, wake_window_until - now) if mode == "wake" else 0.0
            wake_armed = wake_rem > 0.0

            def should_continue() -> bool:
                if max_seconds is not None and (clock() - started_at) >= max_seconds:
                    return False
                cur = voice_auth.active_grant()
                return cur is not None and cur["mode"] == mode

            if mode == "ptt":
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
                state_name = "WAKE_ARMED" if wake_armed else "LISTENING_WAKE"
                write_live_status(
                    config,
                    state=state_name,
                    mode="wake",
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
                    write_live_status(config, state="NO_MIC", mode="wake", last_heard=last_heard, last_action=last_action, clock=clock)
                    sleep_fn(1.0)
                    continue

                if cap is None:
                    if wake_armed and clock() >= wake_window_until:
                        wake_window_until = 0.0
                        last_action = "Wake window timed out"
                    continue

            write_live_status(
                config,
                state="TRANSCRIBING",
                mode=mode,
                last_heard=last_heard,
                last_action="Transcribing locally...",
                clock=clock,
            )
            outcome = process_utterance(
                capture=cap,
                mode=mode,
                wake_armed=wake_armed,
                transcriber=transcriber,
                dispatcher=dispatcher,
                log_path=log_path,
                clock=clock,
            )
            if outcome["text"]:
                last_heard = outcome["text"]
            if outcome["action_label"]:
                last_action = outcome["action_label"]
            if outcome["outcome"] == "emergency":
                break
            wake_window_until = (clock() + WAKE_WINDOW_SECONDS) if outcome["wake_armed"] else 0.0
    except Exception as exc:
        append_listener_log(log_path, "voice_listener:error", {"error": f"{type(exc).__name__}: {str(exc)[:200]}"})
    finally:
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
        return run_listener(root=args.root, max_seconds=args.max_seconds)
    finally:
        if hmutex:
            KERNEL32.CloseHandle(hmutex)


if __name__ == "__main__":
    raise SystemExit(main())

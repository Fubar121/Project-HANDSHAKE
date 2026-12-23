"""HS-039 local Voice Control (Push-to-Talk, Timed Wake Word, Phonetic Kill Switch).

Zero external packages required in the embedded HS-038 runtime:
- Microphone discovery & bounded PCM capture via Win32 winmm.dll (ctypes).
- Phonetic kill-phrase protection ("reserve chute" / "reserve shoot" / "emergency stop").
- Offline STT dispatch:
    1) Optional Python 3.13 faster-whisper INT8 worker (raw float32 PCM -> bypasses PyAV bugs).
    2) Built-in Windows System.Speech offline recognizer (Grammar + Dictation).
- Fail-closed authorization: voice stays OFF unless explicitly armed locally,
  never grants Hands/Vision silently on unverified audio, and always honors
  emergency stop phrases immediately.
"""
from __future__ import annotations

import ctypes
import json
import math
import os
import re
import struct
import subprocess
import tempfile
import threading
import time
import wave
from ctypes import wintypes as W
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from session_auth import SessionAuth, _atomic_write, _read_json

ROOT = Path(__file__).resolve().parents[1]
VOICE_SESSION_MINUTES = (15, 30, 60)
MAX_CAPTURE_SECONDS = 15.0
WAKE_WINDOW_SECONDS = 8.0
SAMPLE_RATE = 16000
CHANNELS = 1
BITS_PER_SAMPLE = 16

DEFAULT_WHISPER_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "DEEP-Labs" / "models" / "whisper"
DEFAULT_CUES_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "DEEP-Labs" / "models" / "kokoro" / "cues"
DEFAULT_PY313 = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "Programs" / "Python" / "Python313" / "python.exe"

# Homophones & real-world ASR quirks discovered during testing (e.g. Whisper "Reserve shoot")
KILL_PHRASES = (
    "reserve chute",
    "reserve shoot",
    "pull chute",
    "pull shoot",
    "pull the chute",
    "pull the shoot",
    "emergency stop",
    "abort all",
    "kill switch",
    "stop everything",
)

WAKE_ALIASES = (
    "hey handshakes",
    "hey handshake",
    "hey hand shake",
    "okay handshake",
    "okay hand shake",
    "ok handshake",
    "ok hand shake",
    "handshakes",
    "hand shakes",
    "handshake",
    "hand shake",
)

STATUS_PHRASES = (
    "handshake status",
    "engine status",
    "system status",
    "status report",
)

DISABLE_HANDS_PHRASES = (
    "stop hands",
    "disable hands",
    "lock hands",
    "hands off",
)

SYSTEM_SPEECH_GRAMMAR_PHRASES = [
    "Handshake",
    "Hey Handshake",
    "Reserve chute",
    "Emergency stop",
    "Abort all",
    "Kill switch",
    "Stop hands",
    "Disable hands",
    "Handshake status",
    "Open Notepad",
    "Open Calculator",
]


# --- Win32 multimedia (winmm.dll) ctypes bindings ---
WINMM = ctypes.WinDLL("winmm", use_last_error=True)
USER32 = ctypes.WinDLL("user32", use_last_error=True)

WAVE_FORMAT_PCM = 1
WHDR_DONE = 0x00000001
SND_FILENAME = 0x00020000
SND_ASYNC = 0x0001
SND_NODEFAULT = 0x0002


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", W.WORD),
        ("nChannels", W.WORD),
        ("nSamplesPerSec", W.DWORD),
        ("nAvgBytesPerSec", W.DWORD),
        ("nBlockAlign", W.WORD),
        ("wBitsPerSample", W.WORD),
        ("cbSize", W.WORD),
    ]


class WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData", ctypes.c_char_p),
        ("dwBufferLength", W.DWORD),
        ("dwBytesRecorded", W.DWORD),
        ("dwUser", ctypes.c_void_p),
        ("dwFlags", W.DWORD),
        ("dwLoops", W.DWORD),
        ("lpNext", ctypes.c_void_p),
        ("reserved", ctypes.c_void_p),
    ]


class WAVEINCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", W.WORD),
        ("wPid", W.WORD),
        ("vDriverVersion", W.UINT),
        ("szPname", W.WCHAR * 32),
        ("dwFormats", W.DWORD),
        ("wChannels", W.WORD),
        ("wReserved1", W.WORD),
    ]


WINMM.waveInGetNumDevs.argtypes = []
WINMM.waveInGetNumDevs.restype = W.UINT
WINMM.waveInGetDevCapsW.argtypes = [ctypes.c_size_t, ctypes.POINTER(WAVEINCAPSW), W.UINT]
WINMM.waveInGetDevCapsW.restype = W.UINT
WINMM.waveInOpen.argtypes = [ctypes.POINTER(W.HANDLE), W.UINT, ctypes.POINTER(WAVEFORMATEX), ctypes.c_size_t, ctypes.c_size_t, W.DWORD]
WINMM.waveInOpen.restype = W.UINT
WINMM.waveInPrepareHeader.argtypes = [W.HANDLE, ctypes.POINTER(WAVEHDR), W.UINT]
WINMM.waveInPrepareHeader.restype = W.UINT
WINMM.waveInUnprepareHeader.argtypes = [W.HANDLE, ctypes.POINTER(WAVEHDR), W.UINT]
WINMM.waveInUnprepareHeader.restype = W.UINT
WINMM.waveInAddBuffer.argtypes = [W.HANDLE, ctypes.POINTER(WAVEHDR), W.UINT]
WINMM.waveInAddBuffer.restype = W.UINT
WINMM.waveInStart.argtypes = [W.HANDLE]
WINMM.waveInStart.restype = W.UINT
WINMM.waveInStop.argtypes = [W.HANDLE]
WINMM.waveInStop.restype = W.UINT
WINMM.waveInReset.argtypes = [W.HANDLE]
WINMM.waveInReset.restype = W.UINT
WINMM.waveInClose.argtypes = [W.HANDLE]
WINMM.waveInClose.restype = W.UINT
WINMM.PlaySoundW.argtypes = [W.LPCWSTR, W.HMODULE, W.DWORD]
WINMM.PlaySoundW.restype = W.BOOL
USER32.GetAsyncKeyState.argtypes = [ctypes.c_int]
USER32.GetAsyncKeyState.restype = ctypes.c_short


def list_capture_devices() -> dict:
    """Safely enumerate active Windows waveIn recording endpoints."""
    count = int(WINMM.waveInGetNumDevs())
    devices = []
    for idx in range(count):
        caps = WAVEINCAPSW()
        if WINMM.waveInGetDevCapsW(idx, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
            devices.append({
                "index": idx,
                "name": caps.szPname.strip(),
                "channels": int(caps.wChannels),
            })
    return {
        "capture_available": len(devices) > 0,
        "device_count": len(devices),
        "devices": devices,
    }


def play_cue_wav(path: Path) -> bool:
    """Play a pre-rendered local WAV cue asynchronously without blocking UI."""
    if not path or not Path(path).is_file():
        return False
    return bool(WINMM.PlaySoundW(str(path), None, SND_FILENAME | SND_ASYNC | SND_NODEFAULT))


def normalize_spoken(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]+", " ", (text or "").lower())
    return " ".join(cleaned.split())


def parse_voice_intent(transcript: str, confidence: float | None = None, require_wake: bool = False) -> dict:
    """Classify local transcription with fail-safe emergency phrase precedence."""
    norm = normalize_spoken(transcript)
    base = {
        "raw_transcript": transcript,
        "normalized": norm,
        "confidence": round(float(confidence), 4) if confidence is not None else None,
        "wake_triggered": False,
        "command_text": "",
    }
    if not norm:
        return {**base, "intent": "empty", "priority": "NONE"}

    # Highest precedence: phonetic emergency stop phrases fire unconditionally
    for phrase in KILL_PHRASES:
        if phrase in norm:
            return {
                **base,
                "intent": "reserve_chute",
                "priority": "EMERGENCY",
                "matched_phrase": phrase,
                "wake_triggered": True,
            }

    stripped = norm
    wake_hit = False
    for alias in WAKE_ALIASES:
        m_wake = re.search(rf"(?:^|\b){re.escape(alias)}(?:\b|$)(.*)", norm)
        if m_wake:
            wake_hit = True
            stripped = m_wake.group(1).strip()
            break

    base["wake_triggered"] = wake_hit
    if require_wake and not wake_hit:
        return {
            **base,
            "intent": "ignored_no_wake",
            "priority": "LOW",
        }

    target_norm = stripped if wake_hit else norm
    base["command_text"] = target_norm

    if wake_hit and not target_norm:
        return {
            **base,
            "intent": "wake_only",
            "priority": "WAKE",
        }

    for phrase in STATUS_PHRASES:
        if phrase in target_norm:
            return {**base, "intent": "query_status", "priority": "READONLY"}

    for phrase in DISABLE_HANDS_PHRASES:
        if phrase in target_norm:
            return {**base, "intent": "disable_hands", "priority": "SAFETY"}

    return {
        **base,
        "intent": "assistant_command",
        "priority": "REQUIRES_SESSION",
    }


def compute_pcm_stats(pcm_bytes: bytes, sample_rate: int = SAMPLE_RATE, rms_threshold: float = 110.0) -> dict:
    """Measure RMS amplitude and speech activity from 16-bit mono PCM bytes."""
    n_samples = len(pcm_bytes) // 2
    if n_samples <= 0:
        return {"duration_s": 0.0, "rms": 0.0, "peak": 0, "is_silent": True, "samples": 0}
    samples = struct.unpack(f"<{n_samples}h", pcm_bytes[: n_samples * 2])
    sq_sum = 0
    peak = 0
    for s in samples:
        a = abs(s)
        if a > peak:
            peak = a
        sq_sum += s * s
    rms = math.sqrt(sq_sum / n_samples)
    duration_s = n_samples / float(sample_rate)
    return {
        "duration_s": round(duration_s, 3),
        "rms": round(rms, 1),
        "peak": peak,
        "is_silent": rms < rms_threshold or duration_s < 0.20,
        "samples": n_samples,
    }


def normalize_pcm_gain(pcm_bytes: bytes, target_peak: int = 14000, min_peak: int = 180, max_gain: float = 16.0) -> bytes:
    """Boost quiet microphone captures (e.g. Bluetooth HFP) safely without clipping loud audio."""
    n_samples = len(pcm_bytes) // 2
    if n_samples <= 0:
        return pcm_bytes
    samples = struct.unpack(f"<{n_samples}h", pcm_bytes[: n_samples * 2])
    peak = max((abs(s) for s in samples), default=0)
    if peak < min_peak or peak >= target_peak:
        return pcm_bytes
    gain = min(float(max_gain), target_peak / float(peak))
    if gain <= 1.05:
        return pcm_bytes
    boosted = [max(-32767, min(32767, int(round(s * gain)))) for s in samples]
    return struct.pack(f"<{n_samples}h", *boosted)


def read_wav_pcm16(wav_path: Path) -> tuple[bytes, int]:
    """Read mono 16-bit PCM bytes cleanly from a WAV file (zero third-party decoder deps)."""
    with wave.open(str(wav_path), "rb") as wf:
        if wf.getsampwidth() != 2:
            raise ValueError(f"Expected 16-bit WAV, got {wf.getsampwidth() * 8}-bit")
        if wf.getnchannels() != 1:
            raise ValueError(f"Expected mono WAV, got {wf.getnchannels()} channels")
        sr = wf.getframerate()
        data = wf.readframes(wf.getnframes())
    return data, sr


def write_wav_pcm16(wav_path: Path, pcm_bytes: bytes, sample_rate: int = SAMPLE_RATE):
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)


def capture_pcm_chunk(
    *,
    device_id: int = 0,
    max_seconds: float = 6.0,
    hold_vk: int | None = None,
    stop_event: threading.Event | None = None,
    sample_rate: int = SAMPLE_RATE,
    silence_stop_s: float = 1.2,
    rms_threshold: float = 110.0,
) -> dict:
    """Capture bounded 16 kHz mono PCM from a WinMM microphone device."""
    info = list_capture_devices()
    if not info["capture_available"]:
        raise RuntimeError("No active microphone recording endpoint connected.")
    max_cap = max(0.5, min(float(max_seconds), MAX_CAPTURE_SECONDS))
    chunk_ms = 80
    chunk_bytes = int(sample_rate * (chunk_ms / 1000.0)) * 2

    wfx = WAVEFORMATEX(
        WAVE_FORMAT_PCM,
        CHANNELS,
        sample_rate,
        sample_rate * 2,
        2,
        BITS_PER_SAMPLE,
        0,
    )
    hwave = W.HANDLE()
    # WAVE_MAPPER = 0xFFFFFFFF selects default recording device cleanly when device_id == 0
    dev = 0xFFFFFFFF if device_id == 0 else int(device_id)
    rc = WINMM.waveInOpen(ctypes.byref(hwave), dev, ctypes.byref(wfx), 0, 0, 0)
    if rc != 0:
        raise RuntimeError(f"waveInOpen failed with WinMM code {rc}.")

    buffers = [ctypes.create_string_buffer(chunk_bytes) for _ in range(4)]
    headers = []
    for buf in buffers:
        hdr = WAVEHDR()
        hdr.lpData = ctypes.cast(buf, ctypes.c_char_p)
        hdr.dwBufferLength = chunk_bytes
        if WINMM.waveInPrepareHeader(hwave, ctypes.byref(hdr), ctypes.sizeof(hdr)) != 0:
            WINMM.waveInClose(hwave)
            raise RuntimeError("waveInPrepareHeader failed.")
        if WINMM.waveInAddBuffer(hwave, ctypes.byref(hdr), ctypes.sizeof(hdr)) != 0:
            WINMM.waveInClose(hwave)
            raise RuntimeError("waveInAddBuffer failed.")
        headers.append((buf, hdr))

    captured = bytearray()
    started = time.perf_counter()
    first_packet_at = None
    last_voice_t = started
    heard_voice = False
    stop_reason = "max_duration"

    try:
        if WINMM.waveInStart(hwave) != 0:
            raise RuntimeError("waveInStart failed.")
        while True:
            now = time.perf_counter()
            elapsed = (now - first_packet_at) if first_packet_at is not None else 0.0
            if (now - started) >= (max_cap + 3.0) or (first_packet_at is not None and elapsed >= max_cap):
                stop_reason = "max_duration"
                break
            if stop_event is not None and stop_event.is_set():
                stop_reason = "stopped"
                break
            if hold_vk is not None and not (USER32.GetAsyncKeyState(hold_vk) & 0x8000):
                stop_reason = "key_released"
                break

            for buf, hdr in headers:
                if hdr.dwFlags & WHDR_DONE:
                    rec = bytes(buf.raw[: hdr.dwBytesRecorded])
                    if rec:
                        if first_packet_at is None:
                            first_packet_at = time.perf_counter()
                            last_voice_t = first_packet_at
                        captured.extend(rec)
                        st = compute_pcm_stats(rec, sample_rate=sample_rate, rms_threshold=rms_threshold)
                        if st["rms"] >= rms_threshold:
                            heard_voice = True
                            last_voice_t = time.perf_counter()
                    hdr.dwBytesRecorded = 0
                    WINMM.waveInAddBuffer(hwave, ctypes.byref(hdr), ctypes.sizeof(hdr))

            if hold_vk is None and heard_voice and silence_stop_s > 0 and (time.perf_counter() - last_voice_t) >= silence_stop_s:
                stop_reason = "silence_end"
                break
            time.sleep(0.025)
    finally:
        WINMM.waveInStop(hwave)
        WINMM.waveInReset(hwave)
        for _buf, hdr in headers:
            WINMM.waveInUnprepareHeader(hwave, ctypes.byref(hdr), ctypes.sizeof(hdr))
        WINMM.waveInClose(hwave)

    pcm_bytes = normalize_pcm_gain(bytes(captured), target_peak=16000, min_peak=100, max_gain=24.0)
    stats = compute_pcm_stats(pcm_bytes, sample_rate=sample_rate, rms_threshold=rms_threshold)
    raw_stats = compute_pcm_stats(bytes(captured), sample_rate=sample_rate, rms_threshold=rms_threshold)
    return {
        "pcm_bytes": pcm_bytes,
        "sample_rate": sample_rate,
        "stop_reason": stop_reason,
        "raw_rms": raw_stats["rms"],
        "raw_peak": raw_stats["peak"],
        **stats,
    }


def transcribe_via_system_speech(wav_path: Path, grammar_phrases: list[str] | None = None, timeout_s: float = 10.0) -> dict:
    """Offline fallback recognizer using Windows built-in System.Speech engine."""
    phrases = grammar_phrases or SYSTEM_SPEECH_GRAMMAR_PHRASES
    ps_phrases = ", ".join("'" + p.replace("'", "''") + "'" for p in phrases)
    wav_arg = str(wav_path).replace("'", "''")
    script = (
        "$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Speech; "
        "$r1 = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
        "$r1.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); "
        f"$r1.SetInputToWaveFile('{wav_arg}'); $d = $r1.Recognize(); $r1.Dispose(); "
        "$r2 = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
        f"$c = New-Object System.Speech.Recognition.Choices @({ps_phrases}); "
        "$r2.LoadGrammar((New-Object System.Speech.Recognition.Grammar (New-Object System.Speech.Recognition.GrammarBuilder $c))); "
        f"$r2.SetInputToWaveFile('{wav_arg}'); $g = $r2.Recognize(); $r2.Dispose(); "
        "$out = @{dict_text=if($d){$d.Text}else{''}; dict_conf=if($d){[double]$d.Confidence}else{0.0}; "
        "gram_text=if($g){$g.Text}else{''}; gram_conf=if($g){[double]$g.Confidence}else{0.0}}; "
        "$out | ConvertTo-Json -Compress"
    )
    t0 = time.perf_counter()
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if proc.returncode != 0:
        raise RuntimeError(f"System.Speech failed: {proc.stderr.strip()[:200]}")
    payload = json.loads(proc.stdout.strip() or "{}")
    # Prefer high-confidence constrained safety grammar if >= 0.72, otherwise dictation
    g_conf = float(payload.get("gram_conf", 0.0) or 0.0)
    g_txt = str(payload.get("gram_text", "") or "").strip()
    d_conf = float(payload.get("dict_conf", 0.0) or 0.0)
    d_txt = str(payload.get("dict_text", "") or "").strip()
    if g_txt and g_conf >= 0.72:
        return {"backend": "windows_system_speech_grammar", "text": g_txt, "confidence": round(g_conf, 4), "latency_ms": latency_ms, "raw": payload}
    return {"backend": "windows_system_speech_dictation", "text": d_txt, "confidence": round(d_conf, 4), "latency_ms": latency_ms, "raw": payload}


def transcribe_via_whisper_py313(
    wav_path: Path,
    py313_path: Path = DEFAULT_PY313,
    model_dir: Path = DEFAULT_WHISPER_DIR,
    timeout_s: float = 25.0,
) -> dict:
    """Invoke faster-whisper tiny.en offline via direct float32 PCM (avoids PyAV 19 av.open bug)."""
    if not Path(py313_path).is_file():
        raise FileNotFoundError(f"Whisper host Python not found: {py313_path}")
    code = (
        "import json, sys, time, wave, numpy as np; "
        "from faster_whisper import WhisperModel; "
        "wav_p, mdir = sys.argv[1], sys.argv[2]; "
        "t0 = time.perf_counter(); "
        "m = WhisperModel('tiny.en', device='cpu', compute_type='int8', download_root=mdir, local_files_only=True); "
        "wf = wave.open(wav_p, 'rb'); "
        "pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0; "
        "wf.close(); "
        "t1 = time.perf_counter(); "
        "segs = list(m.transcribe(pcm, beam_size=1)[0]); "
        "txt = ' '.join(s.text.strip() for s in segs).strip(); "
        "print(json.dumps({'text': txt, 'infer_ms': round((time.perf_counter()-t1)*1000, 2), 'total_ms': round((time.perf_counter()-t0)*1000, 2)}))"
    )
    env = dict(os.environ)
    env["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
    proc = subprocess.run(
        [str(py313_path), "-c", code, str(wav_path), str(model_dir)],
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout_s,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Whisper worker failed: {proc.stderr.strip()[:240]}")
    res = json.loads(proc.stdout.strip().splitlines()[-1])
    return {
        "backend": "faster_whisper_tiny_en",
        "text": str(res.get("text", "")),
        "confidence": None,
        "latency_ms": float(res.get("infer_ms", res.get("total_ms", 0.0))),
        "total_ms": float(res.get("total_ms", 0.0)),
    }


def transcribe_wav_local(wav_path: Path, backend: str = "auto", py313_path: Path = DEFAULT_PY313, model_dir: Path = DEFAULT_WHISPER_DIR) -> dict:
    """Transcribe a 16kHz mono WAV offline using Whisper (with System.Speech fallback)."""
    wav_path = Path(wav_path)
    if not wav_path.is_file():
        raise FileNotFoundError(f"WAV file not found: {wav_path}")
    if backend in ("auto", "whisper"):
        try:
            if (model_dir / "models--Systran--faster-whisper-tiny.en").exists() or backend == "whisper":
                return transcribe_via_whisper_py313(wav_path, py313_path=py313_path, model_dir=model_dir)
        except Exception:
            if backend == "whisper":
                raise
    return transcribe_via_system_speech(wav_path)


class VoiceAuth:
    """Timed, revocable local authorization for Wake Word / PTT voice sessions."""

    def __init__(self, config: Path, clock=time.time):
        self.config = Path(config)
        self.clock = clock
        self.voice_stop = self.config / "voice.disabled"
        self.voice_grant = self.config / "voice.session.json"

    def enable(self, mode: str = "wake", minutes: int = 15) -> dict:
        if mode not in ("ptt", "wake"):
            raise RuntimeError("Voice mode must be 'ptt' or 'wake'.")
        if type(minutes) is not int or minutes not in VOICE_SESSION_MINUTES:
            raise RuntimeError("Choose 15, 30, or 60 minutes.")
        now = self.clock()
        grant = {
            "mode": mode,
            "minutes": minutes,
            "issued": now,
            "expires": now + minutes * 60,
        }
        data = json.dumps(grant, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
        _atomic_write(self.voice_grant, data)
        self.voice_stop.unlink(missing_ok=True)
        return grant

    def disable(self):
        _atomic_write(self.voice_stop, b"")
        self.voice_grant.unlink(missing_ok=True)

    def clear_on_startup(self):
        self.disable()

    def active_grant(self) -> dict | None:
        if self.voice_stop.exists() or self.voice_stop.is_symlink():
            return None
        try:
            grant = _read_json(self.voice_grant)
            now = self.clock()
            if (
                not isinstance(grant, dict)
                or grant.get("mode") not in ("ptt", "wake")
                or type(grant.get("minutes")) is not int
                or grant["minutes"] not in VOICE_SESSION_MINUTES
                or not isinstance(grant.get("issued"), (int, float))
                or not isinstance(grant.get("expires"), (int, float))
                or not grant["issued"] <= now < grant["expires"]
            ):
                return None
            return grant
        except (OSError, ValueError, TypeError, RuntimeError):
            return None

    def summary(self) -> dict:
        grant = self.active_grant()
        rem = max(0, int(grant["expires"] - self.clock())) if grant else 0
        return {
            "voice_disabled": self.voice_stop.exists(),
            "voice_active": grant is not None,
            "voice_mode": grant["mode"] if grant else "off",
            "voice_seconds_remaining": rem,
        }


@dataclass
class VoiceController:
    """Coordinates local PTT / Wake utterances, telemetry, and emergency chute callbacks."""

    config: Path
    audit_fn: object = None
    emergency_fn: object = None
    backend: str = "auto"
    last_transcript: str = ""
    last_intent: str = "none"
    last_backend: str = "none"
    last_latency_ms: float = 0.0
    utterances_processed: int = 0
    emergency_voice_triggers: int = 0
    wake_ignored: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def __post_init__(self):
        self.auth = VoiceAuth(self.config)

    def process_wav(self, wav_path: Path, mode: str = "ptt") -> dict:
        """Process a captured or test 16kHz WAV file cleanly and enforce emergency-first routing."""
        pcm, sr = read_wav_pcm16(wav_path)
        stats = compute_pcm_stats(pcm, sample_rate=sr, rms_threshold=110.0)
        if stats["is_silent"]:
            return {"status": "ignored_silence", **stats}

        # Auto-boost quiet Bluetooth HFP WAVs into a temporary normalized WAV when peak < 4000
        target_wav = wav_path
        tmp_boost = None
        if stats["peak"] < 4000:
            boosted = normalize_pcm_gain(pcm, target_peak=16000, min_peak=100, max_gain=24.0)
            if boosted is not pcm:
                fd, tmp_name = tempfile.mkstemp(prefix="hs-agc-", suffix=".wav")
                os.close(fd)
                tmp_boost = Path(tmp_name)
                write_wav_pcm16(tmp_boost, boosted, sample_rate=sr)
                target_wav = tmp_boost

        try:
            asr = transcribe_wav_local(target_wav, backend=self.backend)
        finally:
            if tmp_boost is not None:
                tmp_boost.unlink(missing_ok=True)
        intent = parse_voice_intent(
            asr.get("text", ""),
            confidence=asr.get("confidence"),
            require_wake=(mode == "wake"),
        )
        with self._lock:
            self.last_transcript = asr.get("text", "")
            self.last_intent = intent["intent"]
            self.last_backend = asr.get("backend", "unknown")
            self.last_latency_ms = float(asr.get("latency_ms", 0.0))
            self.utterances_processed += 1
            if intent["intent"] == "ignored_no_wake":
                self.wake_ignored += 1

        if intent["intent"] == "reserve_chute":
            with self._lock:
                self.emergency_voice_triggers += 1
            if self.emergency_fn is not None:
                self.emergency_fn()
            if self.audit_fn:
                self.audit_fn("voice:reserve_chute", {"transcript": asr.get("text", ""), "matched": intent.get("matched_phrase")})
            return {"status": "emergency_stop_triggered", "asr": asr, "intent": intent, **stats}

        grant = self.auth.active_grant()
        if grant is None:
            raise RuntimeError("VOICE inactive locally. Arm Push-to-Talk or Wake Word in Command Centre.")

        if self.audit_fn:
            self.audit_fn("voice:utterance", {"mode": mode, "intent": intent["intent"], "backend": asr.get("backend"), "latency_ms": asr.get("latency_ms")})
        return {"status": "ok", "mode": mode, "asr": asr, "intent": intent, **stats}

    def snapshot(self) -> dict:
        s = self.auth.summary()
        devs = list_capture_devices()
        with self._lock:
            return {
                **s,
                "capture_available": devs["capture_available"],
                "mic_count": devs["device_count"],
                "utterances_processed": self.utterances_processed,
                "emergency_voice_triggers": self.emergency_voice_triggers,
                "wake_ignored": self.wake_ignored,
                "last_transcript": self.last_transcript,
                "last_intent": self.last_intent,
                "last_backend": self.last_backend,
                "last_latency_ms": self.last_latency_ms,
                "kill_hotkeys": ["Ctrl+Shift+Pause", "Ctrl+Alt+K"],
                "ptt_hotkey": "Ctrl+Alt+Space",
            }

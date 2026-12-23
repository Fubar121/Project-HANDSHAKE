"""Offline unit tests for HS-039 voice control, wake gating, and Reserve Chute kill integration."""
from __future__ import annotations

import math
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ENGINE_DIR = Path(__file__).resolve().parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

import voice_control as vc  # noqa: E402
from control_core import Controls  # noqa: E402


def _make_wav(path: Path, freq_hz: float | None, duration_s: float = 0.6, sr: int = 16000):
    n = int(sr * duration_s)
    buf = bytearray(n * 2)
    if freq_hz:
        for i in range(n):
            v = int(6000 * math.sin(2 * math.pi * freq_hz * (i / sr)))
            struct.pack_into("<h", buf, i * 2, v)
    vc.write_wav_pcm16(path, bytes(buf), sample_rate=sr)


class VoiceControlTests(unittest.TestCase):
    def test_phonetic_kill_phrases(self):
        for sample in (
            "Reserve chute emergency stop",
            "Reserve shoot emergency stop.",
            "Please pull the shoot right now",
            "abort all",
            "kill switch!",
        ):
            res = vc.parse_voice_intent(sample, require_wake=True)
            self.assertEqual(res["intent"], "reserve_chute", msg=f"Failed on {sample!r}")
            self.assertEqual(res["priority"], "EMERGENCY")

    def test_wake_word_gating(self):
        ignored = vc.parse_voice_intent("just talking on a phone call about weather", require_wake=True)
        self.assertEqual(ignored["intent"], "ignored_no_wake")
        self.assertFalse(ignored["wake_triggered"])

        wake_only = vc.parse_voice_intent("Hey Handshake!", require_wake=True)
        self.assertEqual(wake_only["intent"], "wake_only")
        self.assertTrue(wake_only["wake_triggered"])

        cmd = vc.parse_voice_intent("Handshakes open Notepad and type hello world", require_wake=True)
        self.assertEqual(cmd["intent"], "assistant_command")
        self.assertTrue(cmd["wake_triggered"])
        self.assertEqual(cmd["command_text"], "open notepad and type hello world")

    def test_voice_auth_fail_closed_and_expiry(self):
        now = [1000.0]
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d)
            auth = vc.VoiceAuth(cfg, clock=lambda: now[0])
            self.assertFalse(auth.summary()["voice_active"])
            auth.enable(mode="wake", minutes=15)
            self.assertTrue(auth.summary()["voice_active"])
            self.assertEqual(auth.summary()["voice_mode"], "wake")

            # Stop file overrides grant fail-closed
            vc._atomic_write(auth.voice_stop, b"")
            self.assertFalse(auth.summary()["voice_active"])
            auth.voice_stop.unlink()
            self.assertTrue(auth.summary()["voice_active"])

            # Expires after 15m
            now[0] += 901.0
            self.assertFalse(auth.summary()["voice_active"])

    def test_controls_emergency_stops_voice_and_all_modes(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root / "config"
            cfg.mkdir()
            log = root / "command-centre.jsonl"
            ctl = Controls(cfg, log, r"Global\Test.Voice.Mutex")
            ctl.start_freefall(15)
            ctl.start_voice("wake", 15)
            st = ctl.status()
            self.assertTrue(st["hands_active"])
            self.assertTrue(st["vision_active"])
            self.assertTrue(st["voice_active"])

            ctl.emergency()
            st2 = ctl.status()
            self.assertFalse(st2["hands_active"])
            self.assertFalse(st2["vision_active"])
            self.assertFalse(st2["voice_active"])
            self.assertTrue(st2["hands_disabled"])
            self.assertTrue(st2["vision_disabled"])
            self.assertTrue(st2["voice_disabled"])
            self.assertTrue(st2["workshop_stopped"])

    def test_silence_gate_and_unconditional_voice_kill(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root / "config"
            cfg.mkdir()
            silent_wav = root / "silent.wav"
            voiced_wav = root / "voiced.wav"
            _make_wav(silent_wav, freq_hz=None)
            _make_wav(voiced_wav, freq_hz=440.0)

            killed = []
            controller = vc.VoiceController(config=cfg, emergency_fn=lambda: killed.append(True))

            # Silence drops cleanly without calling STT
            with mock.patch.object(vc, "transcribe_wav_local") as stt_mock:
                sil = controller.process_wav(silent_wav, mode="ptt")
                self.assertEqual(sil["status"], "ignored_silence")
                stt_mock.assert_not_called()

            # Even while voice is DISARMED, "Reserve shoot" fires emergency stop!
            controller.auth.disable()
            with mock.patch.object(vc, "transcribe_wav_local", return_value={"backend": "mock", "text": "Reserve shoot.", "confidence": None, "latency_ms": 12.0}):
                em = controller.process_wav(voiced_wav, mode="ptt")
                self.assertEqual(em["status"], "emergency_stop_triggered")
                self.assertEqual(len(killed), 1)
                self.assertEqual(controller.emergency_voice_triggers, 1)

            # Regular command while voice disabled fails closed
            with mock.patch.object(vc, "transcribe_wav_local", return_value={"backend": "mock", "text": "Open calculator", "confidence": None, "latency_ms": 10.0}):
                with self.assertRaises(RuntimeError):
                    controller.process_wav(voiced_wav, mode="ptt")

    def test_winmm_device_enumeration_safe(self):
        info = vc.list_capture_devices()
        self.assertIn("capture_available", info)
        self.assertIn("device_count", info)
        self.assertIsInstance(info["devices"], list)

    def test_wake_aliases_and_live_listener_dispatch(self):
        import time
        import voice_listener as vl
        from session_auth import SessionAuth
        from voice_dispatcher import VoiceDispatcher

        split_wake = vc.parse_voice_intent("um hand shake open calculator", require_wake=True)
        self.assertEqual(split_wake["intent"], "assistant_command")
        self.assertTrue(split_wake["wake_triggered"])
        self.assertEqual(split_wake["command_text"], "open calculator")

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root / "config"
            cfg.mkdir()
            log = root / "logs" / "voice-listener.jsonl"
            ctl = Controls(cfg, root / "command-centre.jsonl", r"Global\Test.LiveVoice.Mutex")
            ctl.start_voice("wake", 15)
            vl.write_live_status(cfg, state="WAKE_ARMED", mode="wake", last_heard="Handshake", wake_remaining_s=7.0)
            st = ctl.status()
            self.assertIn("WAKE HEARD!", st["voice"])

            ctl.disable_voice()
            self.assertFalse((cfg / vl.LIVE_STATE_FILENAME).exists())

            launched = []
            auth = SessionAuth(cfg)
            auth.enable_hands(15)
            disp = VoiceDispatcher(root=root, auth=auth, launch_app_fn=lambda app: launched.append(app) or {"launched": app})

            class FakeTranscriber:
                def __init__(self, txt):
                    self.txt = txt

                def transcribe_pcm(self, pcm_bytes, sample_rate=16000):
                    return {"backend": "mock", "text": self.txt, "latency_ms": 5.0}

            cap = {"pcm_bytes": b"\x10\x27" * 3200, "duration_s": 0.4, "raw_peak": 500}
            w = vl.process_utterance(
                capture=cap,
                mode="wake",
                wake_armed=False,
                transcriber=FakeTranscriber("Hand shake."),
                dispatcher=disp,
                log_path=log,
            )
            self.assertEqual(w["outcome"], "wake_armed")
            self.assertTrue(w["wake_armed"])

            cmd = vl.process_utterance(
                capture=cap,
                mode="wake",
                wake_armed=True,
                transcriber=FakeTranscriber("open notepad"),
                dispatcher=disp,
                log_path=log,
            )
            self.assertEqual(cmd["outcome"], "dispatched")
            self.assertEqual(launched, ["notepad"])


if __name__ == "__main__":
    print("HS-039 | voice control, wake word, and reserve chute regression")
    unittest.main(verbosity=2)

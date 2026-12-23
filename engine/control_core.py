"""HS-038 local-only Command Centre authorization logic (Freefall sessions)."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from authorization import authorization_mutex, rotate_epoch
from session_auth import DEFAULT_MINUTES, SESSION_MINUTES, SessionAuth
from voice_control import VOICE_SESSION_MINUTES, VoiceAuth, list_capture_devices


class Controls:
    def __init__(self, config: Path, log: Path, workshop_mutex: str, mutex=authorization_mutex, clock=time.time):
        self.config = Path(config)
        self.log = Path(log)
        self.workshop_mutex = workshop_mutex
        self.mutex = mutex
        self.clock = clock
        self.sessions = SessionAuth(self.config, mutex_factory=mutex, clock=clock)
        self.hs = self.sessions.hands_stop
        self.vs = self.sessions.vision_stop
        self.ds = self.sessions.dev_stop
        self.hg = self.sessions.hands_grant
        self.vg = self.sessions.vision_grant
        self.dg = self.sessions.dev_grant
        self.arm = self.sessions.legacy_arm
        self.he = self.sessions.hands_epoch
        self.ve = self.sessions.vision_epoch
        self.voice = VoiceAuth(self.config, clock=clock)

    def _record(self, event: str, **extra):
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tool": "operator:" + event,
            "version": "HS-038-FREEFALL",
            "mode": "local",
            **extra,
        }
        with self.log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry) + "\n")

    def _flag(self, path: Path):
        with path.open("ab"):
            pass
        if not path.is_file():
            raise RuntimeError("Interlock could not be verified.")

    def _remove(self, path: Path):
        path.unlink(missing_ok=True)
        if path.exists():
            raise RuntimeError("Interlock could not be removed.")

    def start_hands(self, minutes: int = DEFAULT_MINUTES, scope: str = ""):
        if minutes not in SESSION_MINUTES:
            raise RuntimeError("Choose 15, 30, 60, or 120 minutes.")
        grant = self.sessions.enable_hands(minutes=minutes, scope=scope)
        self._record("hands_session_started", minutes=minutes, scope=grant["scope"])
        return grant

    def start_vision(self, minutes: int = DEFAULT_MINUTES, scope: str = ""):
        if minutes not in SESSION_MINUTES:
            raise RuntimeError("Choose 15, 30, 60, or 120 minutes.")
        grant = self.sessions.enable_vision(minutes=minutes, scope=scope)
        self._record("vision_session_started", minutes=minutes)
        return grant

    def start_freefall(self, minutes: int = DEFAULT_MINUTES, scope: str = ""):
        if minutes not in SESSION_MINUTES:
            raise RuntimeError("Choose 15, 30, 60, or 120 minutes.")
        grants = self.sessions.start_freefall(minutes=minutes, scope=scope)
        self._record("freefall_started", minutes=minutes, scope=grants["hands"]["scope"])
        return grants

    def disable_hands(self):
        self.sessions.disable_hands()
        self._record("hands_disabled")

    def disable_vision(self):
        self.sessions.disable_vision()
        self._record("vision_disabled")

    def start_voice(self, mode: str = "wake", minutes: int = 15):
        if mode not in ("ptt", "wake"):
            raise RuntimeError("Choose 'ptt' or 'wake'.")
        if type(minutes) is not int or minutes not in VOICE_SESSION_MINUTES:
            raise RuntimeError("Choose 15, 30, or 60 minutes.")
        grant = self.voice.enable(mode=mode, minutes=minutes)
        self._record("voice_session_started", voice_mode=mode, minutes=minutes)
        return grant

    def _clear_voice_live(self):
        for name in ("voice.live.json", "voice.ptt.trigger"):
            (self.config / name).unlink(missing_ok=True)

    def _read_voice_live(self) -> dict | None:
        live_path = self.config / "voice.live.json"
        if not live_path.is_file() or live_path.is_symlink():
            return None
        try:
            data = json.loads(live_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and 0.0 <= (self.clock() - float(data.get("updated_at", 0.0))) <= 12.0:
                return data
        except (OSError, ValueError, TypeError):
            pass
        return None

    def disable_voice(self):
        self.voice.disable()
        self._clear_voice_live()
        self._record("voice_disabled")

    def disable_workshop(self):
        failures = []
        try:
            self._flag(self.ds)
        except Exception:
            failures.append("stop flag")
        try:
            with self.mutex(self.config, name=self.workshop_mutex):
                self._flag(self.ds)
                self._remove(self.dg)
        except Exception:
            failures.append("Workshop mutex")
        self._record("workshop_disabled")
        if failures:
            raise RuntimeError("Workshop stop incomplete: " + ", ".join(failures))

    def emergency(self):
        """Reserve Chute: immediately stop all modes, revoke all sessions, rotate epochs."""
        failures = []

        def attempt(label, fn):
            try:
                fn()
            except Exception:
                failures.append(label)

        for stop in (self.hs, self.vs, self.ds):
            attempt(stop.name, lambda p=stop: self._flag(p))
        attempt("voice", self.voice.disable)
        attempt("voice_live", self._clear_voice_live)
        try:
            with self.mutex(self.config, name=self.workshop_mutex):
                attempt("developer.disabled", lambda: self._flag(self.ds))
                attempt("developer.grant.json", lambda: self._remove(self.dg))
        except Exception:
            failures.append("Workshop mutex")
        try:
            with self.mutex(self.config):
                for stop in (self.hs, self.vs):
                    attempt(stop.name, lambda p=stop: self._flag(p))
                for grant in (self.hg, self.vg, self.arm):
                    attempt(grant.name, lambda p=grant: self._remove(p))
                for epoch in (self.he, self.ve):
                    attempt(epoch.name, lambda p=epoch: rotate_epoch(p))
        except Exception:
            failures.append("Desktop mutex")
        attempt("audit", lambda: self._record("emergency_stop"))
        if failures:
            raise RuntimeError("Emergency stop incomplete: " + ", ".join(failures))

    def _fmt(self, seconds: int) -> str:
        m, s = divmod(max(0, int(seconds)), 60)
        return f"{m:02d}:{s:02d}"

    def status(self) -> dict:
        summary = self.sessions.summary()
        if summary["hands_disabled"]:
            hands = "DISABLED"
        elif summary["hands_enabled"]:
            scope = summary["hands_scope"] or "all apps"
            hands = f"FREEFALL ACTIVE | {self._fmt(summary['hands_seconds_remaining'])} left | {scope}"
        else:
            hands = "INACTIVE (no active session)"

        if summary["vision_disabled"]:
            vision = "DISABLED"
        elif summary["vision_enabled"]:
            vision = f"ACTIVE | {self._fmt(summary['vision_seconds_remaining'])} left"
        else:
            vision = "INACTIVE (no active session)"

        workshop = "STOPPED" if self.ds.exists() else "ACTIVE (check Workshop console)"
        v = self.voice.summary()
        mic = list_capture_devices()
        mic_note = f"{mic['device_count']} mic(s)" if mic["capture_available"] else "no mic"
        if v["voice_disabled"]:
            voice = f"DISABLED ({mic_note}) | Kill Hotkey: Ctrl+Alt+K"
        elif v["voice_active"]:
            live = self._read_voice_live()
            if live:
                state = live.get("state")
                if state == "CLARIFYING":
                    rem_w = int(round(float(live.get("wake_remaining_s", 0.0))))
                    q = str(live.get("last_action") or "Speak answer")
                    voice = f"ASK ({rem_w}s) | {q[:52]}"
                elif state == "WAKE_ARMED":
                    rem_w = int(round(float(live.get("wake_remaining_s", 0.0))))
                    hint = f"WAKE HEARD! Speak command ({rem_w}s)"
                    voice = f"{v['voice_mode'].upper()} LIVE | {self._fmt(v['voice_seconds_remaining'])} | {hint[:42]}"
                else:
                    hint = str(live.get("last_action") or state or "Listening")
                    voice = f"{v['voice_mode'].upper()} LIVE | {self._fmt(v['voice_seconds_remaining'])} | {hint[:42]}"
            else:
                voice = f"{v['voice_mode'].upper()} ACTIVE | {self._fmt(v['voice_seconds_remaining'])} left | {mic_note}"
        else:
            voice = f"INACTIVE ({mic_note}) | Kill Hotkey: Ctrl+Alt+K"
        return {
            "hands": hands,
            "vision": vision,
            "workshop": workshop,
            "voice": voice,
            "hands_active": summary["hands_enabled"],
            "vision_active": summary["vision_enabled"],
            "voice_active": v["voice_active"],
            "hands_disabled": summary["hands_disabled"],
            "vision_disabled": summary["vision_disabled"],
            "voice_disabled": v["voice_disabled"],
            "workshop_stopped": self.ds.exists(),
        }

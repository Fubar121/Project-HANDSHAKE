"""HS-038 Freefall session-based authorization for HANDS and VISION.

Replaces single-use click gates with timed, revocable session grants while
preserving the fail-closed Win32 mutex, revocation epochs, and instant
Emergency Stop ("reserve chute").

This is a cooperative boundary, NOT an OS sandbox.
"""
from __future__ import annotations

import json
import os
import re
import stat
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from authorization import authorization_mutex, read_epoch, rotate_epoch

SESSION_MINUTES = (15, 30, 60, 120)
DEFAULT_MINUTES = 30
MAX_GRANT_BYTES = 2048
EXE_NAME = re.compile(r"[A-Za-z0-9_. -]{1,80}")


def _dump(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def _check_regular(path: Path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise RuntimeError("Links and reparse points are not permitted.")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise RuntimeError("Expected a regular single-link file.")
    return info


def _atomic_write(path: Path, data: bytes):
    if path.exists() or path.is_symlink():
        _check_regular(path)
    tmp = path.with_name(".hs-" + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _read_json(path: Path):
    info = _check_regular(path)
    if info.st_size > MAX_GRANT_BYTES:
        raise RuntimeError("Session grant exceeds size limit.")
    with path.open("rb") as stream:
        raw = stream.read(MAX_GRANT_BYTES + 1)
    if len(raw) > MAX_GRANT_BYTES:
        raise RuntimeError("Session grant exceeds size limit.")
    return json.loads(raw)


def normalize_scope(scope: str) -> str:
    """Empty string means unrestricted foreground apps; otherwise comma-separated exe names."""
    if not isinstance(scope, str):
        raise RuntimeError("Invalid scope.")
    cleaned = scope.strip()
    if not cleaned or cleaned == "*":
        return ""
    items = []
    for part in cleaned.split(","):
        name = part.strip().lower()
        if not name or not EXE_NAME.fullmatch(name):
            raise RuntimeError("Scope entries must be executable names (e.g. notepad.exe,chrome.exe).")
        if name not in items:
            items.append(name)
    return ",".join(items)


def scope_allows(scope: str, exe_name: str | None) -> bool:
    if not scope:
        return True
    if not exe_name:
        return False
    allowed = {x.strip().lower() for x in scope.split(",") if x.strip()}
    return exe_name.strip().lower() in allowed


class SessionAuth:
    """Manages timed, scoped Freefall sessions for HANDS and VISION."""

    def __init__(self, config: Path, mutex_factory=authorization_mutex, clock=time.time):
        self.config = Path(config)
        self.mutex_factory = mutex_factory
        self.clock = clock
        self.hands_stop = self.config / "hands.disabled"
        self.vision_stop = self.config / "vision.disabled"
        self.dev_stop = self.config / "developer.disabled"
        self.hands_grant = self.config / "hands.session.json"
        self.vision_grant = self.config / "vision.session.json"
        self.dev_grant = self.config / "developer.grant.json"
        self.legacy_arm = self.config / "hands.armed"
        self.hands_epoch = self.config / "hands.revocation"
        self.vision_epoch = self.config / "vision.revocation"

    @contextmanager
    def lock(self):
        with self.mutex_factory(self.config):
            yield

    def _validate_grant(self, stop_file: Path, grant_file: Path, epoch_file: Path, expected_mode: str):
        if stop_file.exists() or stop_file.is_symlink():
            return None
        try:
            grant = _read_json(grant_file)
            now = self.clock()
            if (
                not isinstance(grant, dict)
                or grant.get("mode") != expected_mode
                or not re.fullmatch(r"[0-9a-f]{32}", str(grant.get("epoch", "")))
                or grant["epoch"] != read_epoch(epoch_file)
                or type(grant.get("minutes")) is not int
                or grant["minutes"] not in SESSION_MINUTES
                or not isinstance(grant.get("issued"), (int, float))
                or not isinstance(grant.get("expires"), (int, float))
                or abs((grant["expires"] - grant["issued"]) - grant["minutes"] * 60) > 1e-3
                or not grant["issued"] <= now < grant["expires"]
                or not isinstance(grant.get("scope", ""), str)
            ):
                return None
            return grant
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            return None

    def _write_grant(self, stop_file: Path, grant_file: Path, epoch_file: Path, mode: str, minutes: int, scope: str = ""):
        if type(minutes) is not int or minutes not in SESSION_MINUTES:
            raise RuntimeError("Choose 15, 30, 60, or 120 minutes.")
        normalized = normalize_scope(scope)
        rotate_epoch(epoch_file)
        epoch = read_epoch(epoch_file)
        now = self.clock()
        grant = {
            "mode": mode,
            "epoch": epoch,
            "scope": normalized,
            "minutes": minutes,
            "issued": now,
            "expires": now + minutes * 60,
        }
        _atomic_write(grant_file, _dump(grant))
        stop_file.unlink(missing_ok=True)
        return grant

    def hands_state(self):
        return self._validate_grant(self.hands_stop, self.hands_grant, self.hands_epoch, "freefall")

    def vision_state(self):
        return self._validate_grant(self.vision_stop, self.vision_grant, self.vision_epoch, "observe")

    def enable_hands(self, minutes: int = DEFAULT_MINUTES, scope: str = ""):
        with self.lock():
            self.legacy_arm.unlink(missing_ok=True)
            return self._write_grant(self.hands_stop, self.hands_grant, self.hands_epoch, "freefall", minutes, scope)

    def enable_vision(self, minutes: int = DEFAULT_MINUTES, scope: str = ""):
        with self.lock():
            return self._write_grant(self.vision_stop, self.vision_grant, self.vision_epoch, "observe", minutes, scope)

    def start_freefall(self, minutes: int = DEFAULT_MINUTES, scope: str = ""):
        with self.lock():
            self.legacy_arm.unlink(missing_ok=True)
            hands = self._write_grant(self.hands_stop, self.hands_grant, self.hands_epoch, "freefall", minutes, scope)
            vision = self._write_grant(self.vision_stop, self.vision_grant, self.vision_epoch, "observe", minutes, scope)
            return {"hands": hands, "vision": vision}

    def disable_hands(self):
        with self.lock():
            _atomic_write(self.hands_stop, b"")
            self.hands_grant.unlink(missing_ok=True)
            self.legacy_arm.unlink(missing_ok=True)
            rotate_epoch(self.hands_epoch)

    def disable_vision(self):
        with self.lock():
            _atomic_write(self.vision_stop, b"")
            self.vision_grant.unlink(missing_ok=True)
            rotate_epoch(self.vision_epoch)

    def require_hands(self, exe_name: str | None = None, epoch: str | None = None):
        with self.lock():
            if self.hands_stop.exists():
                raise RuntimeError("HANDS disabled locally. Enable a Freefall session in Command Centre.")
            grant = self.hands_state()
            if not grant:
                raise RuntimeError("HANDS session inactive or expired. Start a Freefall session in Command Centre.")
            if epoch is not None and grant["epoch"] != epoch:
                raise RuntimeError("HANDS session changed or was revoked.")
            if exe_name is not None and not scope_allows(grant["scope"], exe_name):
                raise RuntimeError(f"Application '{exe_name}' is outside the authorized HANDS scope ({grant['scope']}).")
            return grant

    def require_vision(self, epoch: str | None = None):
        with self.lock():
            if self.vision_stop.exists():
                raise RuntimeError("VISION disabled locally. Enable a Vision session in Command Centre.")
            grant = self.vision_state()
            if not grant:
                raise RuntimeError("VISION session inactive or expired. Start a Vision session in Command Centre.")
            if epoch is not None and grant["epoch"] != epoch:
                raise RuntimeError("VISION session changed or was revoked.")
            return grant

    def hands_revoked(self, epoch: str | None = None, exe_name: str | None = None) -> bool:
        try:
            self.require_hands(exe_name=exe_name, epoch=epoch)
            return False
        except RuntimeError:
            return True

    def vision_revoked(self, epoch: str | None = None) -> bool:
        try:
            self.require_vision(epoch=epoch)
            return False
        except RuntimeError:
            return True

    def clear_on_startup(self):
        with self.lock():
            self.hands_grant.unlink(missing_ok=True)
            self.vision_grant.unlink(missing_ok=True)
            self.legacy_arm.unlink(missing_ok=True)
            rotate_epoch(self.hands_epoch)
            rotate_epoch(self.vision_epoch)

    def remaining_seconds(self, grant) -> int:
        if not grant:
            return 0
        return max(0, int(grant["expires"] - self.clock()))

    def summary(self) -> dict:
        hands = self.hands_state()
        vision = self.vision_state()
        return {
            "hands_enabled": bool(hands),
            "hands_disabled": self.hands_stop.exists(),
            "hands_seconds_remaining": self.remaining_seconds(hands),
            "hands_scope": hands["scope"] if hands else None,
            "vision_enabled": bool(vision),
            "vision_disabled": self.vision_stop.exists(),
            "vision_seconds_remaining": self.remaining_seconds(vision),
        }

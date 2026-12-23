"""HS-038 Episode 2 Focus-Lock, Thief Telemetry & Bounded Recovery guard."""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable

from win32_native import ForegroundChangedError

MAX_RECOVERIES_LIMIT = 3
DEFAULT_RAPID_RESTEAL_MS = 250.0


class FocusLostError(RuntimeError):
    """Fail-closed focus-loss error carrying thief identity and partial progress."""

    def __init__(self, message: str, detail: dict):
        super().__init__(message)
        self.detail = dict(detail)


def capture_foreground_info(
    get_fg: Callable[[], int],
    is_window: Callable[[int], bool],
    get_pid: Callable[[int], int],
    get_path: Callable[[int], object],
    get_title: Callable[[int], str],
) -> dict:
    """Safely inspect whatever window currently holds Windows foreground focus."""
    try:
        hwnd = int(get_fg() or 0)
    except Exception:
        hwnd = 0
    if not hwnd or not is_window(hwnd):
        return {"hwnd": 0, "pid": 0, "exe": "none", "title": ""}
    pid = 0
    exe = "unknown"
    title = ""
    try:
        pid = int(get_pid(hwnd))
    except Exception:
        pass
    try:
        path = get_path(pid) if pid else None
        if path is not None:
            exe = getattr(path, "name", str(path))
    except Exception:
        pass
    try:
        title = str(get_title(hwnd) or "")[:160]
    except Exception:
        pass
    return {"hwnd": hwnd, "pid": pid, "exe": exe, "title": title}


class FocusTelemetry:
    """Thread-safe bounded telemetry and audit forwarder for focus-steal events."""

    def __init__(self, audit_fn: Callable[[str, dict | None], None] | None = None, max_events: int = 50):
        self._lock = threading.Lock()
        self._audit = audit_fn
        self._events: deque[dict] = deque(maxlen=max_events)
        self._thief_counts: dict[str, int] = {}
        self.interruptions_detected = 0
        self.recoveries_succeeded = 0
        self.recoveries_aborted = 0
        self._total_recovery_ms = 0.0

    def _emit_audit(self, event_name: str, detail: dict) -> None:
        if self._audit is None:
            return
        try:
            self._audit(event_name, detail)
        except TypeError:
            # Backward compatibility if an older test supplies a 1-arg Mock/lambda.
            self._audit(event_name)

    def record(self, kind: str, detail: dict) -> None:
        entry = {"kind": kind, **detail}
        with self._lock:
            self._events.append(entry)
            if kind == "focus_stolen":
                self.interruptions_detected += 1
                thief_exe = str(detail.get("thief", {}).get("exe", "unknown"))
                self._thief_counts[thief_exe] = self._thief_counts.get(thief_exe, 0) + 1
            elif kind == "focus_recovered":
                self.recoveries_succeeded += 1
                self._total_recovery_ms += float(detail.get("recovery_ms", 0.0))
            elif kind == "focus_recovery_aborted":
                self.recoveries_aborted += 1
        self._emit_audit(kind, entry)

    def summary(self) -> dict:
        with self._lock:
            avg_ms = round(self._total_recovery_ms / self.recoveries_succeeded, 2) if self.recoveries_succeeded else 0.0
            return {
                "interruptions_detected": self.interruptions_detected,
                "recoveries_succeeded": self.recoveries_succeeded,
                "recoveries_aborted": self.recoveries_aborted,
                "avg_recovery_ms": avg_ms,
                "thief_counts": dict(self._thief_counts),
                "recent_events": list(self._events)[-10:],
            }


def run_with_focus_recovery(
    *,
    action_name: str,
    target_hwnd: int,
    target_exe: str,
    acquire_focus: Callable[[int], dict],
    check_auth: Callable[[], None],
    execute_fn: Callable[[int], dict],
    inspect_thief: Callable[[], dict],
    telemetry: FocusTelemetry,
    auto_recover: bool = False,
    max_recoveries: int = 2,
    rapid_resteal_ms: float = DEFAULT_RAPID_RESTEAL_MS,
    clock: Callable[[], float] = time.perf_counter,
) -> dict:
    """Execute a foreground-bound desktop action with thief logging and bounded recovery.

    - When ``auto_recover`` is False: any foreground loss aborts fail-closed immediately,
      recording who stole focus and partial progress (e.g., ``chars_sent``).
    - When ``auto_recover`` is True: re-acquires ``target_hwnd`` up to ``max_recoveries`` times,
      respecting authorization checkpoints and backing off immediately if a thief steals
      focus again faster than ``rapid_resteal_ms`` (preventing human-vs-AI tug-of-war).
    """
    bound_max = max(0, min(int(max_recoveries), MAX_RECOVERIES_LIMIT))
    offset = 0
    recoveries_used = 0
    recovery_events: list[dict] = []
    last_recovered_at: float | None = None

    while True:
        check_auth()
        try:
            result = execute_fn(offset)
            out = dict(result)
            out["target_hwnd"] = int(target_hwnd)
            out["auto_recover"] = bool(auto_recover)
            out["focus_interruptions"] = len(recovery_events)
            out["recoveries_succeeded"] = recoveries_used
            out["recovery_events"] = recovery_events
            return out
        except (ForegroundChangedError, RuntimeError) as exc:
            msg = str(exc)
            is_focus_loss = isinstance(exc, ForegroundChangedError) or "foreground" in msg.lower()
            if not is_focus_loss:
                raise

            if isinstance(exc, ForegroundChangedError):
                offset = max(offset, exc.chars_sent)
            thief = inspect_thief()
            stolen_at = clock()

            stolen_detail = {
                "action": action_name,
                "target_hwnd": int(target_hwnd),
                "target_exe": target_exe,
                "offset": offset,
                "thief": thief,
                "auto_recover": bool(auto_recover),
            }
            telemetry.record("focus_stolen", stolen_detail)

            if not auto_recover:
                raise FocusLostError(
                    f"{action_name} aborted at offset {offset}: focus stolen by {thief['exe']} ({thief['title']!r}).",
                    {**stolen_detail, "reason": "auto_recover_disabled"},
                ) from exc

            if last_recovered_at is not None:
                gap_ms = (stolen_at - last_recovered_at) * 1000.0
                if gap_ms < rapid_resteal_ms:
                    abort_detail = {
                        **stolen_detail,
                        "reason": "rapid_re_steal_human_override",
                        "since_last_recovery_ms": round(gap_ms, 2),
                        "recoveries_used": recoveries_used,
                    }
                    telemetry.record("focus_recovery_aborted", abort_detail)
                    raise FocusLostError(
                        f"{action_name} aborted after {round(gap_ms, 1)}ms re-steal by {thief['exe']} (refusing tug-of-war).",
                        abort_detail,
                    ) from exc

            if recoveries_used >= bound_max:
                abort_detail = {
                    **stolen_detail,
                    "reason": "max_recoveries_exceeded",
                    "recoveries_used": recoveries_used,
                    "max_recoveries": bound_max,
                }
                telemetry.record("focus_recovery_aborted", abort_detail)
                raise FocusLostError(
                    f"{action_name} aborted after {recoveries_used}/{bound_max} focus recoveries; last thief {thief['exe']}.",
                    abort_detail,
                ) from exc

            check_auth()
            rec_started = clock()
            focus_meta = acquire_focus(target_hwnd)
            check_auth()
            rec_ms = round((clock() - rec_started) * 1000.0, 2)
            recoveries_used += 1
            last_recovered_at = clock()
            ev = {
                "attempt": recoveries_used,
                "offset": offset,
                "thief_exe": thief["exe"],
                "thief_title": thief["title"],
                "thief_hwnd": thief["hwnd"],
                "recovery_ms": rec_ms,
                "used_attach_thread": bool(focus_meta.get("used_attach_thread", False)),
            }
            recovery_events.append(ev)
            telemetry.record("focus_recovered", {"action": action_name, "target_hwnd": int(target_hwnd), **ev})

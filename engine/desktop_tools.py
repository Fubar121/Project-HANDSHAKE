"""HS-038 Freefall desktop awareness & generalized semantic action tools.

All observation tools require an active VISION session grant.
All interaction tools require an active HANDS Freefall session grant.
During an active session, actions execute smoothly without per-action modal
popups; hitting Emergency Stop ("reserve chute") revokes everything instantly.
"""
from __future__ import annotations

import ctypes
import io
import json
import sys
import threading
import time
from ctypes import wintypes

from mcp.server.fastmcp import Image
from PIL import ImageGrab

import win32_native as w32
from calculator_semantic import execute as calc_execute
from calculator_semantic import plan as calc_plan
from calculator_semantic import read_keypad
from desktop_awareness import observe as observe_controls
from desktop_awareness import run_worker as run_controls_worker
from focus_guard import FocusTelemetry, capture_foreground_info, run_with_focus_recovery
from semantic_control_plan import make_plan, preview as preview_control, revalidate
from voice_control import VoiceAuth, list_capture_devices

VISION_LOCK = threading.Lock()


def _acquire_lock():
    if not VISION_LOCK.acquire(blocking=False):
        raise RuntimeError("Another desktop request is in progress.")


def _find_window(hwnd=None, title_contains: str = "", exe: str = "") -> int:
    if hwnd is not None and type(hwnd) is int and hwnd > 0:
        if not w32.USER32.IsWindow(hwnd):
            raise RuntimeError("Specified window handle is no longer valid.")
        return hwnd
    if not title_contains and not exe:
        return int(w32.USER32.GetForegroundWindow())
    t_needle = title_contains.casefold()
    e_needle = exe.casefold()
    matches = []
    for win in w32.list_visible_windows(limit=100):
        if t_needle and t_needle not in win["title"].casefold():
            continue
        if e_needle and e_needle != win["exe"].casefold():
            continue
        matches.append(win)
    if not matches:
        raise RuntimeError("No matching visible window found.")
    if len(matches) > 1:
        names = ", ".join(f"{m['exe']}: {m['title'][:40]}" for m in matches[:4])
        raise RuntimeError(f"Multiple windows matched ({names}); narrow title_contains or exe.")
    return int(matches[0]["hwnd"])


def register(mcp, auth, audit, version: str):
    telemetry = FocusTelemetry(audit_fn=audit)

    def vision_check(epoch: str):
        if auth.vision_revoked(epoch=epoch):
            raise RuntimeError("VISION session revoked or expired.")

    def hands_check(epoch: str, exe_name: str | None = None):
        if auth.hands_revoked(epoch=epoch, exe_name=exe_name):
            raise RuntimeError("HANDS session revoked or expired.")

    def _inspect_thief() -> dict:
        return capture_foreground_info(
            lambda: int(w32.USER32.GetForegroundWindow() or 0),
            lambda h: bool(w32.USER32.IsWindow(h)),
            w32.window_pid,
            w32.process_path,
            w32.window_title,
        )

    def _resolve_target(target_hwnd: int = 0, target_exe: str = "", target_title_contains: str = "", auto_recover: bool = False):
        if target_hwnd or target_exe or target_title_contains:
            hwnd = _find_window(hwnd=target_hwnd or None, title_contains=target_title_contains, exe=target_exe)
            pid = w32.window_pid(hwnd)
            exe = w32.process_path(pid)
            if target_exe and exe.name.casefold() != target_exe.casefold():
                raise RuntimeError(f"Resolved window exe {exe.name!r} does not match target_exe {target_exe!r}.")
            if int(w32.USER32.GetForegroundWindow() or 0) != hwnd:
                w32.focus_window(hwnd, verify=True)
            bounds = w32.window_bounds(hwnd)
            return int(hwnd), int(pid), str(exe), exe.name, bounds
        return w32.foreground_target()

    def _acquire_bound_focus(hwnd: int, expected_exe: str) -> dict:
        if not w32.USER32.IsWindow(hwnd):
            raise RuntimeError("Target window closed before recovery.")
        pid = w32.window_pid(hwnd)
        actual_exe = w32.process_path(pid).name
        if actual_exe.casefold() != expected_exe.casefold():
            raise RuntimeError(f"Target window process changed ({actual_exe!r} != {expected_exe!r}).")
        return w32.focus_window(hwnd, verify=True)

    def _observe_foreground(epoch: str):
        return observe_controls(
            w32.foreground_target,
            approve=None,
            revoked=lambda: auth.vision_revoked(epoch=epoch),
            collect=run_controls_worker,
            audit=audit,
            delay=0,
        )

    # ---- Status & Info (read-only metadata, never grants access) ----

    @mcp.tool()
    def desktop_info() -> dict:
        """Return display dimensions, monitor count, and per-monitor bounds."""
        audit("desktop_info")
        monitors = w32.list_monitors()
        return {
            "primary_width": w32.USER32.GetSystemMetrics(0),
            "primary_height": w32.USER32.GetSystemMetrics(1),
            "virtual_left": w32.USER32.GetSystemMetrics(76),
            "virtual_top": w32.USER32.GetSystemMetrics(77),
            "virtual_width": w32.USER32.GetSystemMetrics(78),
            "virtual_height": w32.USER32.GetSystemMetrics(79),
            "monitor_count": len(monitors) or w32.USER32.GetSystemMetrics(80),
            "monitors": monitors,
            "capture_scope": "ALL_MONITORS_AND_REGIONS",
        }

    @mcp.tool()
    def list_monitors() -> dict:
        """List all connected monitors with bounds, work area, and primary flag."""
        audit("list_monitors")
        monitors = w32.list_monitors()
        return {"count": len(monitors), "monitors": monitors}

    @mcp.tool()
    def vision_status() -> dict:
        """Report VISION session state and settings."""
        audit("vision_status")
        summary = auth.summary()
        return {
            "version": version,
            "vision_enabled": summary["vision_enabled"],
            "vision_disabled": summary["vision_disabled"],
            "seconds_remaining": summary["vision_seconds_remaining"],
            "session_based": True,
            "approval_per_request": False,
            "continuous_capture": False,
            "screenshot_storage": False,
            "multi_monitor_capture": True,
            "maximum_width": 2560,
            "maximum_height": 1440,
        }

    @mcp.tool()
    def hands_status() -> dict:
        """Report HANDS Freefall session state and capabilities."""
        audit("hands_status")
        summary = auth.summary()
        return {
            "version": version,
            "mode": "FREEFALL_SESSION",
            "active": summary["hands_enabled"],
            "disabled": summary["hands_disabled"],
            "seconds_remaining": summary["hands_seconds_remaining"],
            "scope": summary["hands_scope"] or "all apps",
            "session_based": True,
            "approval_per_request": False,
            "shell_execution": False,
            "capabilities": {
                "semantic_click": True,
                "coordinate_click": True,
                "unicode_typing": True,
                "hotkeys": True,
                "scroll": True,
                "window_management": True,
                "allowlisted_app_launch": True,
                "notepad_write": True,
                "calculator_semantic": True,
                "focus_theft_detection": True,
                "bounded_focus_recovery": True,
                "voice_push_to_talk": True,
                "hardware_kill_hotkey": True,
            },
            "focus_telemetry": telemetry.summary(),
            "voice": {**VoiceAuth(auth.config).summary(), **list_capture_devices()},
        }

    # ---- Vision tools (require active VISION session grant) ----

    @mcp.tool()
    def active_window() -> dict:
        """Return foreground window title, executable, PID, bounds, and state."""
        _acquire_lock()
        try:
            grant = auth.require_vision()
            hwnd = w32.USER32.GetForegroundWindow()
            if not hwnd:
                return {"status": "NO_WINDOW", "title": ""}
            pid = w32.window_pid(hwnd)
            exe = w32.process_path(pid).name
            title = w32.window_title(hwnd)
            bounds = w32.window_bounds(hwnd)
            vision_check(grant["epoch"])
            audit("active_window:completed")
            return {
                "status": "OK",
                "hwnd": int(hwnd),
                "pid": int(pid),
                "exe": exe,
                "title": title,
                "bounds": list(bounds),
                "maximized": bool(w32.USER32.IsZoomed(hwnd)),
                "minimized": bool(w32.USER32.IsIconic(hwnd)),
            }
        finally:
            VISION_LOCK.release()

    @mcp.tool()
    def list_windows() -> dict:
        """List visible top-level desktop windows (title, exe, pid, hwnd, bounds)."""
        _acquire_lock()
        try:
            grant = auth.require_vision()
            windows = w32.list_visible_windows()
            vision_check(grant["epoch"])
            audit("list_windows:completed")
            return {"count": len(windows), "windows": windows}
        finally:
            VISION_LOCK.release()

    @mcp.tool()
    def capture_screen(monitor: int = 0, all_screens: bool = True,
                       region: list[int] | None = None,
                       max_width: int = 2560, max_height: int = 1440,
                       quality: int = 82) -> Image:
        """Capture all monitors (default), a specific monitor (1, 2, ...), or a screen region [x, y, width, height]."""
        _acquire_lock()
        try:
            grant = auth.require_vision()
            mw = max(320, min(int(max_width), 3840))
            mh = max(200, min(int(max_height), 2160))
            q = max(40, min(int(quality), 95))
            if region is not None:
                if not isinstance(region, list) or len(region) != 4 or any(type(v) is not int for v in region):
                    raise RuntimeError("region must be [x, y, width, height] integers.")
                rx, ry, rw, rh = region
                if rw <= 0 or rh <= 0:
                    raise RuntimeError("region width and height must be positive.")
                screenshot = ImageGrab.grab(bbox=(rx, ry, rx + rw, ry + rh), all_screens=True).convert("RGB")
            elif monitor and monitor > 0:
                monitors = w32.list_monitors()
                match = next((m for m in monitors if m["index"] == monitor), None)
                if match is None:
                    raise RuntimeError(f"Monitor {monitor} not found ({len(monitors)} connected).")
                mx, my, mw_mon, mh_mon = match["bounds"]
                screenshot = ImageGrab.grab(bbox=(mx, my, mx + mw_mon, my + mh_mon), all_screens=True).convert("RGB")
            else:
                screenshot = ImageGrab.grab(all_screens=bool(all_screens)).convert("RGB")
            screenshot.thumbnail((mw, mh))
            buf = io.BytesIO()
            screenshot.save(buf, format="JPEG", quality=q)
            vision_check(grant["epoch"])
            audit("capture_screen:completed")
            return Image(data=buf.getvalue(), format="jpeg")
        finally:
            VISION_LOCK.release()

    @mcp.tool()
    def desktop_controls() -> dict:
        """Observe visible UIA control labels in the foreground window (no password or field values)."""
        _acquire_lock()
        try:
            grant = auth.require_vision()
            return _observe_foreground(grant["epoch"])
        finally:
            VISION_LOCK.release()

    @mcp.tool()
    def desktop_control_plan(label: str, role: str) -> dict:
        """Preview a unique visible foreground control match without clicking."""
        _acquire_lock()
        try:
            grant = auth.require_vision()
            obs = _observe_foreground(grant["epoch"])
            return preview_control(obs, label, role)
        finally:
            VISION_LOCK.release()

    # ---- Generalized Freefall HANDS tools (require active HANDS session grant) ----

    @mcp.tool()
    def desktop_click(
        label: str,
        role: str,
        button: str = "left",
        double: bool = False,
        smooth: bool = False,
        target_hwnd: int = 0,
        target_exe: str = "",
        target_title_contains: str = "",
        auto_recover: bool = False,
        max_recoveries: int = 2,
    ) -> dict:
        """Semantically locate and click a visible control in the target/foreground window by exact label and role."""
        audit("desktop_click:requested")
        _acquire_lock()
        try:
            target0 = _resolve_target(target_hwnd, target_exe, target_title_contains, auto_recover)
            hwnd, pid, _, exe_name, _ = target0
            grant = auth.require_hands(exe_name=exe_name)

            def check_auth():
                hands_check(grant["epoch"], exe_name)

            def exec_click(_offset: int) -> dict:
                target = (hwnd, pid, target0[2], exe_name, w32.window_bounds(hwnd))

                def checkpoint():
                    check_auth()
                    if w32.foreground_target() != target:
                        raise RuntimeError("Foreground window identity or geometry changed.")

                snapshot = run_controls_worker(target, checkpoint)
                plan = make_plan(target, snapshot, label, role)
                x0, y0, x1, y1 = plan.control.bounds
                cx, cy = (x0 + x1 - 1) // 2, (y0 + y1 - 1) // 2
                checkpoint()
                revalidate(plan, target, run_controls_worker(target, checkpoint))
                w32.send_click_at(hwnd, cx, cy, checkpoint, button=button, double=double, smooth=smooth)
                return {
                    "status": "CLICK_DISPATCHED",
                    "application": exe_name,
                    "label": plan.control.label,
                    "role": plan.control.role,
                    "button": button,
                    "double": double,
                    "point": [cx, cy],
                }

            result = run_with_focus_recovery(
                action_name="desktop_click",
                target_hwnd=hwnd,
                target_exe=exe_name,
                acquire_focus=lambda h: _acquire_bound_focus(h, exe_name),
                check_auth=check_auth,
                execute_fn=exec_click,
                inspect_thief=_inspect_thief,
                telemetry=telemetry,
                auto_recover=auto_recover,
                max_recoveries=max_recoveries,
            )
            audit("desktop_click:dispatched")
            return result
        finally:
            VISION_LOCK.release()

    @mcp.tool()
    def desktop_click_point(
        x: int,
        y: int,
        button: str = "left",
        double: bool = False,
        smooth: bool = False,
        target_hwnd: int = 0,
        target_exe: str = "",
        target_title_contains: str = "",
        auto_recover: bool = False,
        max_recoveries: int = 2,
    ) -> dict:
        """Click screen coordinates inside the active/bound target window (verified unobscured)."""
        audit("desktop_click_point:requested")
        _acquire_lock()
        try:
            target0 = _resolve_target(target_hwnd, target_exe, target_title_contains, auto_recover)
            hwnd, _, _, exe_name, bounds0 = target0
            grant = auth.require_hands(exe_name=exe_name)
            left, top, w, h = bounds0
            if not (left <= x < left + w and top <= y < top + h):
                raise RuntimeError("Coordinates are outside the foreground window.")

            def check_auth():
                hands_check(grant["epoch"], exe_name)

            def exec_point(_offset: int) -> dict:
                target = (hwnd, target0[1], target0[2], exe_name, bounds0)

                def checkpoint():
                    check_auth()
                    if w32.foreground_target() != target:
                        raise RuntimeError("Foreground window changed.")

                w32.send_click_at(hwnd, x, y, checkpoint, button=button, double=double, smooth=smooth)
                return {"status": "CLICK_DISPATCHED", "application": exe_name, "point": [x, y], "button": button, "double": double}

            result = run_with_focus_recovery(
                action_name="desktop_click_point",
                target_hwnd=hwnd,
                target_exe=exe_name,
                acquire_focus=lambda h: _acquire_bound_focus(h, exe_name),
                check_auth=check_auth,
                execute_fn=exec_point,
                inspect_thief=_inspect_thief,
                telemetry=telemetry,
                auto_recover=auto_recover,
                max_recoveries=max_recoveries,
            )
            audit("desktop_click_point:dispatched")
            return result
        finally:
            VISION_LOCK.release()

    @mcp.tool()
    def desktop_type(
        text: str,
        enter: bool = False,
        target_hwnd: int = 0,
        target_exe: str = "",
        target_title_contains: str = "",
        auto_recover: bool = False,
        max_recoveries: int = 2,
        char_delay_ms: int = 0,
    ) -> dict:
        """Type Unicode text into the focused/bound target window with optional focus recovery."""
        audit("desktop_type:requested")
        _acquire_lock()
        try:
            target = _resolve_target(target_hwnd, target_exe, target_title_contains, auto_recover)
            hwnd, _, _, exe_name, _ = target
            grant = auth.require_hands(exe_name=exe_name)

            def check_auth():
                hands_check(grant["epoch"], exe_name)

            def exec_type(offset: int) -> dict:
                w32.send_unicode_text(hwnd, text, check_auth, enter=enter, start_index=offset, char_delay_ms=char_delay_ms)
                return {"status": "TYPED", "application": exe_name, "characters": len(text), "enter": enter}

            result = run_with_focus_recovery(
                action_name="desktop_type",
                target_hwnd=hwnd,
                target_exe=exe_name,
                acquire_focus=lambda h: _acquire_bound_focus(h, exe_name),
                check_auth=check_auth,
                execute_fn=exec_type,
                inspect_thief=_inspect_thief,
                telemetry=telemetry,
                auto_recover=auto_recover,
                max_recoveries=max_recoveries,
            )
            audit("desktop_type:dispatched")
            return result
        finally:
            VISION_LOCK.release()

    @mcp.tool()
    def desktop_hotkey(
        keys: list[str],
        target_hwnd: int = 0,
        target_exe: str = "",
        target_title_contains: str = "",
        auto_recover: bool = False,
        max_recoveries: int = 2,
    ) -> dict:
        """Send a key chord (1-4 keys, e.g. ['ctrl', 's'] or ['enter']) with guaranteed key release."""
        audit("desktop_hotkey:requested")
        _acquire_lock()
        try:
            target = _resolve_target(target_hwnd, target_exe, target_title_contains, auto_recover)
            hwnd, _, _, exe_name, _ = target
            grant = auth.require_hands(exe_name=exe_name)

            def check_auth():
                hands_check(grant["epoch"], exe_name)

            def exec_hotkey(_offset: int) -> dict:
                w32.send_hotkey(keys, check_auth, hwnd=hwnd)
                return {"status": "HOTKEY_DISPATCHED", "application": exe_name, "keys": [k.lower() for k in keys]}

            result = run_with_focus_recovery(
                action_name="desktop_hotkey",
                target_hwnd=hwnd,
                target_exe=exe_name,
                acquire_focus=lambda h: _acquire_bound_focus(h, exe_name),
                check_auth=check_auth,
                execute_fn=exec_hotkey,
                inspect_thief=_inspect_thief,
                telemetry=telemetry,
                auto_recover=auto_recover,
                max_recoveries=max_recoveries,
            )
            audit("desktop_hotkey:dispatched")
            return result
        finally:
            VISION_LOCK.release()

    @mcp.tool()
    def desktop_scroll(
        delta_y: int = 0,
        delta_x: int = 0,
        target_hwnd: int = 0,
        target_exe: str = "",
        target_title_contains: str = "",
        auto_recover: bool = False,
        max_recoveries: int = 2,
    ) -> dict:
        """Scroll vertically and/or horizontally in the foreground/bound window (wheel notches)."""
        audit("desktop_scroll:requested")
        _acquire_lock()
        try:
            target = _resolve_target(target_hwnd, target_exe, target_title_contains, auto_recover)
            hwnd, _, _, exe_name, _ = target
            grant = auth.require_hands(exe_name=exe_name)
            if not (-20 <= delta_y <= 20 and -20 <= delta_x <= 20):
                raise RuntimeError("Scroll deltas must be between -20 and 20.")

            def check_auth():
                hands_check(grant["epoch"], exe_name)

            def exec_scroll(_offset: int) -> dict:
                w32.send_scroll(hwnd, delta_y, delta_x, check_auth)
                return {"status": "SCROLLED", "application": exe_name, "delta_y": delta_y, "delta_x": delta_x}

            result = run_with_focus_recovery(
                action_name="desktop_scroll",
                target_hwnd=hwnd,
                target_exe=exe_name,
                acquire_focus=lambda h: _acquire_bound_focus(h, exe_name),
                check_auth=check_auth,
                execute_fn=exec_scroll,
                inspect_thief=_inspect_thief,
                telemetry=telemetry,
                auto_recover=auto_recover,
                max_recoveries=max_recoveries,
            )
            audit("desktop_scroll:dispatched")
            return result
        finally:
            VISION_LOCK.release()

    @mcp.tool()
    def desktop_window(action: str, title_contains: str = "", exe: str = "", hwnd: int = 0,
                       x: int = 0, y: int = 0, width: int = 0, height: int = 0) -> dict:
        """Manage a window: focus, maximize, minimize, restore, or move_resize."""
        audit("desktop_window:requested")
        _acquire_lock()
        try:
            target_hwnd = _find_window(hwnd=hwnd or None, title_contains=title_contains, exe=exe)
            pid = w32.window_pid(target_hwnd)
            exe_name = w32.process_path(pid).name
            grant = auth.require_hands(exe_name=exe_name)
            hands_check(grant["epoch"], exe_name)
            focus_meta = w32.window_action(target_hwnd, action, x=x, y=y, width=width, height=height)
            audit("desktop_window:" + action)
            return {
                "status": "OK",
                "action": action,
                "hwnd": target_hwnd,
                "exe": exe_name,
                "title": w32.window_title(target_hwnd),
                "focus_verified": bool(focus_meta.get("verified", True)),
                "focus_elapsed_ms": focus_meta.get("elapsed_ms", 0.0),
                "used_attach_thread": bool(focus_meta.get("used_attach_thread", False)),
            }
        finally:
            VISION_LOCK.release()

    @mcp.tool()
    def launch_app(app: str) -> dict:
        """Launch an allowlisted system application (notepad, calculator, explorer, mspaint, cmd, powershell, snippingtool)."""
        audit("launch_app:requested")
        _acquire_lock()
        try:
            grant = auth.require_hands()
            hands_check(grant["epoch"])
            result = w32.launch_allowlisted_app(app)
            audit("launch_app:dispatched")
            return result
        finally:
            VISION_LOCK.release()

    # ---- Focused Notepad & Calculator helpers (now using Freefall sessions) ----

    @mcp.tool()
    def notepad_write(message: str) -> dict:
        """Insert text into an empty Windows Notepad editor and verify via readback."""
        audit("notepad_write:requested")
        _acquire_lock()
        try:
            grant = auth.require_hands(exe_name="notepad.exe")
            if not isinstance(message, str) or not 1 <= len(message) <= 2000 or any(ord(c) < 32 and c not in "\r\n" for c in message):
                raise RuntimeError("Invalid message (1-2000 printable chars).")
            hwnd = w32.USER32.GetForegroundWindow()
            pid = w32.verify_notepad(hwnd)
            editor = w32.editor_controls(hwnd, pid)
            if w32.send_editor_message(editor, 0x000E) != 0:
                raise RuntimeError("Notepad editor is not empty.")
            hands_check(grant["epoch"], "notepad.exe")
            buf = ctypes.create_unicode_buffer(message)
            if not w32.send_editor_message(editor, 0x000C, 0, ctypes.addressof(buf)):
                raise RuntimeError("Editor rejected text.")
            length = w32.send_editor_message(editor, 0x000E)
            if length > 8192:
                raise RuntimeError("Unexpected editor response.")
            out = ctypes.create_unicode_buffer(length + 1)
            w32.send_editor_message(editor, 0x000D, length + 1, ctypes.addressof(out))
            verified = out.value.replace("\r\n", "\n") == message.replace("\r\n", "\n")
            audit("notepad_write:verified" if verified else "notepad_write:verification_failed")
            return {"status": "SUCCESS" if verified else "VERIFICATION_FAILED", "characters": len(message), "readback_verified": verified}
        finally:
            VISION_LOCK.release()

    @mcp.tool()
    def calculator_info() -> dict:
        """Return geometry of the verified foreground Windows Calculator."""
        audit("calculator_info")
        hwnd = w32.USER32.GetForegroundWindow()
        w32.verify_calculator(hwnd)
        left, top, width, height = w32.window_bounds(hwnd)
        return {"application": "Windows Calculator", "verified": True, "left": left, "top": top, "width": width, "height": height}

    @mcp.tool()
    def calculator_elements() -> dict:
        """Observe visible static Calculator keypad buttons under an active VISION session."""
        _acquire_lock()
        try:
            grant = auth.require_vision()
            hwnd = w32.USER32.GetForegroundWindow()
            pid = w32.verify_calculator(hwnd)
            bounds = w32.window_bounds(hwnd)

            def checkpoint():
                vision_check(grant["epoch"])
                if w32.USER32.GetForegroundWindow() != hwnd or w32.verify_calculator(hwnd) != pid or w32.window_bounds(hwnd) != bounds:
                    raise RuntimeError("Calculator identity or geometry changed.")

            mapping = read_keypad(hwnd, pid, bounds, checkpoint)
            buttons = [{"automation_id": k, "bounds": list(v)} for k, v in sorted(mapping.items())]
            audit("calculator_elements:completed")
            return {"application": "Windows Calculator", "button_count": len(buttons), "buttons": buttons, "read_only": True}
        finally:
            VISION_LOCK.release()

    @mcp.tool()
    def calculator_semantic_plan(left: int, operator: str, right: int) -> dict:
        """Plan one bounded integer arithmetic operation without touching Windows."""
        return calc_plan(left, operator, right)

    @mcp.tool()
    def calculator_semantic_execute(left: int, operator: str, right: int) -> dict:
        """Execute a semantic arithmetic workflow on verified Windows Calculator."""
        approved = calc_plan(left, operator, right)
        _acquire_lock()
        try:
            hwnd = w32.USER32.GetForegroundWindow()
            exe_name = w32.process_path(w32.window_pid(hwnd)).name
            grant = auth.require_hands(exe_name=exe_name)
            pid = w32.verify_calculator(hwnd)
            bounds = w32.window_bounds(hwnd)

            def checkpoint():
                hands_check(grant["epoch"])
                if w32.USER32.GetForegroundWindow() != hwnd or w32.verify_calculator(hwnd) != pid or w32.window_bounds(hwnd) != bounds:
                    raise RuntimeError("Calculator identity or geometry changed.")

            def keys():
                return read_keypad(hwnd, pid, bounds, checkpoint)

            def move(point):
                checkpoint()
                target = wintypes.POINT(*point)
                hit = w32.USER32.WindowFromPoint(target)
                if not hit or w32.window_pid(hit) != pid or not w32.inside_window(hwnd, target):
                    raise RuntimeError("Calculator key is obscured.")
                w32.smooth_pointer(hwnd, target, checkpoint, steps=8, step_delay=0.01)

            def dispatch(point):
                w32.send_click_at(hwnd, point[0], point[1], checkpoint, button="left", smooth=False)

            result = calc_execute(approved, checkpoint, keys, move, dispatch, audit, wait=lambda _: time.sleep(0.1))
            audit("calculator_semantic:dispatched")
            return result
        finally:
            VISION_LOCK.release()

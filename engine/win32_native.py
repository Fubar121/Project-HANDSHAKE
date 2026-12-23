"""HS-038 native Windows (Win32 ctypes) primitives for desktop awareness and input."""
from __future__ import annotations

import ctypes
import os
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

USER32 = ctypes.WinDLL("user32", use_last_error=True)
KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)


class MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KeybdInput(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class InputUnion(ctypes.Union):
    _fields_ = [("mi", MouseInput), ("ki", KeybdInput)]


class NativeInput(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("data", InputUnion)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

# Function signatures
USER32.GetForegroundWindow.restype = wintypes.HWND
USER32.SetForegroundWindow.argtypes = [wintypes.HWND]
USER32.SetForegroundWindow.restype = wintypes.BOOL
USER32.BringWindowToTop.argtypes = [wintypes.HWND]
USER32.BringWindowToTop.restype = wintypes.BOOL
USER32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
USER32.ShowWindow.restype = wintypes.BOOL
USER32.IsZoomed.argtypes = [wintypes.HWND]
USER32.IsZoomed.restype = wintypes.BOOL
USER32.IsIconic.argtypes = [wintypes.HWND]
USER32.IsIconic.restype = wintypes.BOOL
USER32.IsWindow.argtypes = [wintypes.HWND]
USER32.IsWindow.restype = wintypes.BOOL
USER32.IsWindowVisible.argtypes = [wintypes.HWND]
USER32.IsWindowVisible.restype = wintypes.BOOL
USER32.MoveWindow.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.BOOL]
USER32.MoveWindow.restype = wintypes.BOOL
USER32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
USER32.GetWindowTextLengthW.restype = ctypes.c_int
USER32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
USER32.GetWindowTextW.restype = ctypes.c_int
USER32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
USER32.GetClassNameW.restype = ctypes.c_int
USER32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
USER32.GetWindowThreadProcessId.restype = wintypes.DWORD
USER32.EnumWindows.argtypes = [ENUMPROC, wintypes.LPARAM]
USER32.EnumWindows.restype = wintypes.BOOL
USER32.EnumChildWindows.argtypes = [wintypes.HWND, ENUMPROC, wintypes.LPARAM]
USER32.EnumChildWindows.restype = wintypes.BOOL
USER32.SendMessageTimeoutW.argtypes = [
    wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t,
    wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
]
USER32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
USER32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
USER32.GetCursorPos.restype = wintypes.BOOL
USER32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
USER32.SetCursorPos.restype = wintypes.BOOL
USER32.OpenClipboard.argtypes = [wintypes.HWND]
USER32.OpenClipboard.restype = wintypes.BOOL
USER32.CloseClipboard.restype = wintypes.BOOL
USER32.EmptyClipboard.restype = wintypes.BOOL
USER32.GetClipboardData.argtypes = [wintypes.UINT]
USER32.GetClipboardData.restype = wintypes.HANDLE
USER32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
USER32.SetClipboardData.restype = wintypes.HANDLE
USER32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
USER32.FindWindowW.restype = wintypes.HWND
USER32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
USER32.GetClientRect.restype = wintypes.BOOL
USER32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
USER32.GetWindowRect.restype = wintypes.BOOL
USER32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
USER32.ClientToScreen.restype = wintypes.BOOL
USER32.WindowFromPoint.argtypes = [wintypes.POINT]
USER32.WindowFromPoint.restype = wintypes.HWND
USER32.IsChild.argtypes = [wintypes.HWND, wintypes.HWND]
USER32.IsChild.restype = wintypes.BOOL
USER32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(NativeInput), ctypes.c_int]
USER32.SendInput.restype = wintypes.UINT
USER32.GetAsyncKeyState.argtypes = [ctypes.c_int]
USER32.GetAsyncKeyState.restype = ctypes.c_short
USER32.GetSystemMetrics.argtypes = [ctypes.c_int]
USER32.GetSystemMetrics.restype = ctypes.c_int
USER32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
USER32.AttachThreadInput.restype = wintypes.BOOL
USER32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
USER32.GetGUIThreadInfo.restype = wintypes.BOOL

KERNEL32.GetCurrentThreadId.argtypes = []
KERNEL32.GetCurrentThreadId.restype = wintypes.DWORD

KERNEL32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
KERNEL32.OpenProcess.restype = wintypes.HANDLE
KERNEL32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
KERNEL32.QueryFullProcessImageNameW.restype = wintypes.BOOL
KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
KERNEL32.CloseHandle.restype = wintypes.BOOL
KERNEL32.GetSystemDirectoryW.argtypes = [wintypes.LPWSTR, wintypes.UINT]
KERNEL32.GetSystemDirectoryW.restype = wintypes.UINT
KERNEL32.GetWindowsDirectoryW.argtypes = [wintypes.LPWSTR, wintypes.UINT]
KERNEL32.GetWindowsDirectoryW.restype = wintypes.UINT
KERNEL32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(MemoryStatus)]
KERNEL32.GlobalMemoryStatusEx.restype = wintypes.BOOL
KERNEL32.GetTickCount64.restype = ctypes.c_ulonglong
KERNEL32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
KERNEL32.GlobalAlloc.restype = wintypes.HGLOBAL
KERNEL32.GlobalLock.argtypes = [wintypes.HGLOBAL]
KERNEL32.GlobalLock.restype = ctypes.c_void_p
KERNEL32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
KERNEL32.GlobalUnlock.restype = wintypes.BOOL
KERNEL32.GlobalFree.argtypes = [wintypes.HGLOBAL]
KERNEL32.GlobalFree.restype = wintypes.HGLOBAL

# Virtual-key table for safe, explicit hotkey chords
VK_MAP = {
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B,
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
    "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "capslock": 0x14, "printscreen": 0x2C,
    "volume_mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF,
    "media_next": 0xB0, "media_prev": 0xB1, "media_stop": 0xB2, "media_play_pause": 0xB3,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{chr(c).lower(): c for c in range(ord("A"), ord("Z") + 1)},
    **{str(d): 0x30 + d for d in range(10)},
}

# Allowlisted system applications (name -> (subdir, executable))
APP_ALLOWLIST = {
    "notepad": ("system", "notepad.exe"),
    "calculator": ("system", "calc.exe"),
    "explorer": ("windows", "explorer.exe"),
    "mspaint": ("system", "mspaint.exe"),
    "cmd": ("system", "cmd.exe"),
    "powershell": ("system", "WindowsPowerShell\\v1.0\\powershell.exe"),
    "snippingtool": ("system", "SnippingTool.exe"),
    "taskmgr": ("system", "Taskmgr.exe"),
    "vscode": ("localappdata", "Programs\\Microsoft VS Code\\Code.exe"),
}


def window_pid(hwnd) -> int:
    pid = wintypes.DWORD()
    USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def process_path(pid: int) -> Path:
    handle = KERNEL32.OpenProcess(0x1000, False, pid)
    if not handle:
        raise RuntimeError("Cannot verify process identity.")
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        if not KERNEL32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            raise RuntimeError("Cannot verify executable.")
        return Path(buf.value).resolve()
    finally:
        KERNEL32.CloseHandle(handle)


def window_title(hwnd) -> str:
    length = min(USER32.GetWindowTextLengthW(hwnd), 512)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    USER32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def window_class(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    if not USER32.GetClassNameW(hwnd, buf, len(buf)):
        raise RuntimeError("Cannot verify window class.")
    return buf.value


def window_bounds(hwnd) -> tuple[int, int, int, int]:
    """Screen-space client bounds (left, top, width, height)."""
    rect = wintypes.RECT()
    if not USER32.GetClientRect(hwnd, ctypes.byref(rect)):
        raise RuntimeError("Window dimensions unavailable.")
    origin = wintypes.POINT(0, 0)
    if not USER32.ClientToScreen(hwnd, ctypes.byref(origin)):
        raise RuntimeError("Coordinate translation failed.")
    return (origin.x, origin.y, rect.right - rect.left, rect.bottom - rect.top)


def foreground_target() -> tuple[int, int, str, str, tuple[int, int, int, int]]:
    hwnd = USER32.GetForegroundWindow()
    if not hwnd or not USER32.IsWindowVisible(hwnd):
        raise RuntimeError("No visible foreground window.")
    pid = window_pid(hwnd)
    exe = process_path(pid)
    bounds = window_bounds(hwnd)
    if not (32 <= bounds[2] <= 16384 and 32 <= bounds[3] <= 16384):
        raise RuntimeError("Unsupported foreground window dimensions.")
    return int(hwnd), int(pid), str(exe), exe.name, bounds


def list_visible_windows(limit: int = 40) -> list[dict]:
    results = []

    @ENUMPROC
    def callback(hwnd, _):
        if len(results) >= limit:
            return False
        if not USER32.IsWindowVisible(hwnd):
            return True
        title = window_title(hwnd)
        if not title:
            return True
        try:
            pid = window_pid(hwnd)
            exe = process_path(pid).name
            rect = wintypes.RECT()
            USER32.GetWindowRect(hwnd, ctypes.byref(rect))
            results.append({
                "hwnd": int(hwnd),
                "pid": int(pid),
                "exe": exe,
                "title": title[:200],
                "bounds": [rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top],
                "maximized": bool(USER32.IsZoomed(hwnd)),
                "minimized": bool(USER32.IsIconic(hwnd)),
            })
        except (OSError, RuntimeError):
            pass
        return True

    USER32.EnumWindows(callback, 0)
    return results


class ForegroundChangedError(RuntimeError):
    """Raised when foreground focus shifts away from the target window mid-action."""

    def __init__(self, message: str, chars_sent: int = 0, enter_pending: bool = False):
        super().__init__(message)
        self.chars_sent = int(chars_sent)
        self.enter_pending = bool(enter_pending)


def focus_window(hwnd: int, verify: bool = False, timeout_ms: int = 450) -> dict:
    """Restore/focus hwnd with AttachThreadInput handoff when blocked and optional verification."""
    if not USER32.IsWindow(hwnd):
        raise RuntimeError("Window no longer exists.")
    started = time.perf_counter()
    if USER32.IsIconic(hwnd):
        USER32.ShowWindow(hwnd, 9)  # SW_RESTORE
    USER32.BringWindowToTop(hwnd)
    USER32.SetForegroundWindow(hwnd)

    used_attach = False
    if USER32.GetForegroundWindow() != hwnd:
        cur_tid = KERNEL32.GetCurrentThreadId()
        fg_hwnd = USER32.GetForegroundWindow()
        fg_tid = USER32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        tgt_tid = USER32.GetWindowThreadProcessId(hwnd, None)
        attached = []
        try:
            for tid in (fg_tid, tgt_tid):
                if tid and tid != cur_tid and tid not in attached:
                    if USER32.AttachThreadInput(cur_tid, tid, True):
                        attached.append(tid)
                        used_attach = True
            USER32.BringWindowToTop(hwnd)
            USER32.SetForegroundWindow(hwnd)
        finally:
            for tid in reversed(attached):
                USER32.AttachThreadInput(cur_tid, tid, False)

    deadline = started + max(0, int(timeout_ms)) / 1000.0
    while USER32.GetForegroundWindow() != hwnd and time.perf_counter() < deadline:
        time.sleep(0.015)

    actual = int(USER32.GetForegroundWindow() or 0)
    verified = actual == int(hwnd)
    child_focus = 0
    if verified:
        tgt_tid = USER32.GetWindowThreadProcessId(hwnd, None)
        focus_deadline = max(deadline, time.perf_counter() + 0.14)
        while tgt_tid and time.perf_counter() < focus_deadline:
            gui = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
            if USER32.GetGUIThreadInfo(tgt_tid, ctypes.byref(gui)) and gui.hwndFocus:
                child_focus = int(gui.hwndFocus)
                break
            time.sleep(0.01)
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    if verify and not verified:
        blocker_title = window_title(actual)[:80] if actual else "none"
        raise RuntimeError(
            f"Windows did not yield foreground focus to target hwnd={hwnd} "
            f"(actual foreground hwnd={actual}, title={blocker_title!r})."
        )
    return {
        "hwnd": int(hwnd),
        "verified": verified,
        "child_focus_hwnd": child_focus,
        "elapsed_ms": elapsed_ms,
        "used_attach_thread": used_attach,
        "actual_foreground_hwnd": actual,
    }


def window_action(hwnd: int, action: str, x=None, y=None, width=None, height=None) -> dict:
    if not USER32.IsWindow(hwnd):
        raise RuntimeError("Window no longer exists.")
    if action == "focus":
        return focus_window(hwnd, verify=True)
    elif action == "maximize":
        focus_result = focus_window(hwnd, verify=True)
        USER32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
        return focus_result
    elif action == "minimize":
        USER32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
        return {"hwnd": int(hwnd), "verified": True}
    elif action == "restore":
        USER32.ShowWindow(hwnd, 9)  # SW_RESTORE
        return focus_window(hwnd, verify=True)
    elif action == "move_resize":
        if any(type(v) is not int for v in (x, y, width, height)):
            raise RuntimeError("move_resize requires integer x, y, width, height.")
        if not (100 <= width <= 16384 and 100 <= height <= 16384):
            raise RuntimeError("Invalid window size.")
        if not (-16384 <= x <= 16384 and -16384 <= y <= 16384):
            raise RuntimeError("Invalid window position.")
        if USER32.IsZoomed(hwnd) or USER32.IsIconic(hwnd):
            USER32.ShowWindow(hwnd, 9)
        if not USER32.MoveWindow(hwnd, x, y, width, height, True):
            raise RuntimeError("MoveWindow failed.")
        return focus_window(hwnd, verify=True)
    else:
        raise RuntimeError("Unsupported window action. Use focus, maximize, minimize, restore, or move_resize.")


def _system_dir() -> Path:
    buf = ctypes.create_unicode_buffer(32768)
    size = KERNEL32.GetSystemDirectoryW(buf, len(buf))
    if not 0 < size < len(buf):
        raise RuntimeError("Cannot verify Windows system directory.")
    return Path(buf.value).resolve()


def _windows_dir() -> Path:
    buf = ctypes.create_unicode_buffer(32768)
    size = KERNEL32.GetWindowsDirectoryW(buf, len(buf))
    if not 0 < size < len(buf):
        raise RuntimeError("Cannot verify Windows directory.")
    return Path(buf.value).resolve()


def _program_files_dir() -> Path:
    shell32 = ctypes.WinDLL("shell32")
    buf = ctypes.create_unicode_buffer(260)
    shell32.SHGetFolderPathW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR]
    shell32.SHGetFolderPathW.restype = ctypes.c_long
    if shell32.SHGetFolderPathW(None, 0x0026, None, 0, buf) != 0 or not buf.value:
        raise RuntimeError("Cannot verify Program Files directory.")
    return Path(buf.value).resolve()


def launch_allowlisted_app(app: str) -> dict:
    key = app.strip().lower()
    if key not in APP_ALLOWLIST:
        raise RuntimeError(f"Application not allowlisted. Choose one of: {', '.join(sorted(APP_ALLOWLIST))}.")
    kind, rel = APP_ALLOWLIST[key]
    if kind == "system":
        base = _system_dir()
    elif kind == "windows":
        base = _windows_dir()
    elif kind == "localappdata":
        base = Path(os.environ["LOCALAPPDATA"]).resolve()
    else:
        raise RuntimeError("Invalid application base directory.")
    executable = (base / rel).resolve()
    if not executable.is_file():
        raise RuntimeError(f"Application '{key}' is not installed.")
    allowed_env = {
        "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
        "TEMP", "TMP", "PROGRAMDATA", "USERNAME", "USERDOMAIN", "SESSIONNAME",
        "HOMEDRIVE", "HOMEPATH", "PROGRAMFILES", "PROGRAMFILES(X86)",
    }
    child_env = {k: v for k, v in os.environ.items() if k.upper() in allowed_env}
    child_env["PATH"] = str(_system_dir())
    proc = subprocess.Popen([str(executable)], shell=False, cwd=str(base), env=child_env)
    return {"status": "LAUNCH_DISPATCHED", "application": key, "process_id": proc.pid, "shell_execution": False}


def verify_notepad(hwnd) -> int:
    if not hwnd or not USER32.IsWindowVisible(hwnd):
        raise RuntimeError("No visible target window.")
    pid = window_pid(hwnd)
    exe = process_path(pid)
    windows = _windows_dir()
    trusted = {windows / "notepad.exe", windows / "System32" / "notepad.exe"}
    apps = _program_files_dir() / "WindowsApps"
    packaged = (
        exe.is_relative_to(apps)
        and len(exe.relative_to(apps).parts) >= 2
        and exe.relative_to(apps).parts[0].lower().startswith("microsoft.windowsnotepad_")
    )
    if exe.name.lower() != "notepad.exe" or not (exe in trusted or packaged):
        raise RuntimeError("Only installed Windows Notepad is permitted.")
    return pid


def editor_controls(hwnd, pid):
    found = []

    @ENUMPROC
    def callback(child, _):
        name = window_class(child).lower()
        if USER32.IsWindowVisible(child) and window_pid(child) == pid and name in {"edit", "richedit50w", "richeditd2dpt"}:
            found.append(child)
        return True

    USER32.EnumChildWindows(hwnd, callback, 0)
    if len(found) != 1:
        raise RuntimeError("Exactly one supported editor is required.")
    return found[0]


def send_editor_message(hwnd, msg, wparam=0, lparam=0):
    result = ctypes.c_size_t()
    if not USER32.SendMessageTimeoutW(hwnd, msg, wparam, lparam, 0x0002, 2000, ctypes.byref(result)):
        raise RuntimeError("Editor did not respond.")
    return result.value


def verify_calculator_executable(hwnd) -> int:
    if not hwnd or not USER32.IsWindowVisible(hwnd):
        raise RuntimeError("No visible Calculator window.")
    pid = window_pid(hwnd)
    exe = process_path(pid)
    apps = _program_files_dir() / "WindowsApps"
    if not exe.is_relative_to(apps):
        raise RuntimeError("Only installed Windows Calculator is allowed.")
    parts = exe.relative_to(apps).parts
    if len(parts) < 2 or not parts[0].lower().startswith("microsoft.windowscalculator_") or exe.name.lower() not in {"calculatorapp.exe", "calculator.exe"}:
        raise RuntimeError("Calculator process identity rejected.")
    return pid


def calculator_package_identity(pid: int) -> int:
    handle = KERNEL32.OpenProcess(0x1000, False, pid)
    if not handle:
        raise RuntimeError("Cannot verify Calculator package.")
    try:
        fn = KERNEL32.GetPackageFamilyName
        fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.UINT), wintypes.LPWSTR]
        fn.restype = ctypes.c_long
        buf = ctypes.create_unicode_buffer(256)
        length = wintypes.UINT(len(buf))
        if fn(handle, ctypes.byref(length), buf) != 0 or buf.value.lower() != "microsoft.windowscalculator_8wekyb3d8bbwe":
            raise RuntimeError("Calculator package identity rejected.")
        return pid
    finally:
        KERNEL32.CloseHandle(handle)


def verify_calculator(hwnd) -> int:
    if not hwnd or not USER32.IsWindowVisible(hwnd):
        raise RuntimeError("No visible Calculator window.")
    pid = window_pid(hwnd)
    exe = process_path(pid)
    if exe.name.lower() in {"calculatorapp.exe", "calculator.exe"}:
        return calculator_package_identity(verify_calculator_executable(hwnd))
    frame_exe = (_system_dir() / "ApplicationFrameHost.exe").resolve()
    if exe != frame_exe or window_class(hwnd) != "ApplicationFrameWindow":
        raise RuntimeError("Only installed Windows Calculator is allowed.")
    children = []

    @ENUMPROC
    def collect(child, _):
        children.append(child)
        return True

    USER32.EnumChildWindows(hwnd, collect, 0)
    matches = []
    for child in children:
        if not USER32.IsWindowVisible(child) or not USER32.IsChild(hwnd, child):
            continue
        if window_class(child) != "Windows.UI.Core.CoreWindow":
            continue
        try:
            child_pid = verify_calculator_executable(child)
            calculator_package_identity(child_pid)
            matches.append(child_pid)
        except RuntimeError:
            continue
    if len(matches) != 1:
        raise RuntimeError("Unique verified Calculator child not found.")
    return matches[0]


def read_cursor() -> wintypes.POINT:
    point = wintypes.POINT()
    if not USER32.GetCursorPos(ctypes.byref(point)):
        raise RuntimeError("Cursor position unavailable.")
    return point


def inside_window(container, point: wintypes.POINT) -> bool:
    target = USER32.WindowFromPoint(point)
    return bool(target and (target == container or USER32.IsChild(container, target)))


def check_modifiers_clear():
    for key in (1, 2, 4, 5, 6, 16, 17, 18, 91, 92):
        if USER32.GetAsyncKeyState(key) & 0x8000:
            raise RuntimeError("Release mouse buttons and modifier keys.")


def smooth_pointer(hwnd, target: wintypes.POINT, check_revoked, steps: int = 12, step_delay: float = 0.015):
    start = read_cursor()
    for step in range(1, steps + 1):
        check_revoked()
        if USER32.GetForegroundWindow() != hwnd:
            raise RuntimeError("Foreground window changed.")
        fraction = step / steps
        px = round(start.x + (target.x - start.x) * fraction)
        py = round(start.y + (target.y - start.y) * fraction)
        if not USER32.SetCursorPos(px, py):
            raise RuntimeError("Mouse movement failed.")
        time.sleep(step_delay)


def send_click_at(hwnd, x: int, y: int, check_revoked, button: str = "left", double: bool = False, smooth: bool = False):
    if button not in ("left", "right", "middle"):
        raise RuntimeError("Button must be left, right, or middle.")
    down_flag, up_flag = {
        "left": (0x0002, 0x0004),
        "right": (0x0008, 0x0010),
        "middle": (0x0020, 0x0040),
    }[button]
    check_revoked()
    check_modifiers_clear()
    target = wintypes.POINT(int(x), int(y))
    if USER32.GetForegroundWindow() != hwnd:
        raise RuntimeError("Foreground window changed.")
    if not inside_window(hwnd, target):
        raise RuntimeError("Target point is outside or obscured over the foreground window.")
    if smooth:
        smooth_pointer(hwnd, target, check_revoked)
    else:
        if not USER32.SetCursorPos(target.x, target.y):
            raise RuntimeError("Mouse movement failed.")
    check_revoked()
    if USER32.GetForegroundWindow() != hwnd or not inside_window(hwnd, read_cursor()):
        raise RuntimeError("Target changed before click.")
    count = 2 if double else 1
    for i in range(count):
        check_revoked()
        events = (NativeInput * 2)()
        events[0].type = 0
        events[0].data.mi.dwFlags = down_flag
        events[1].type = 0
        events[1].data.mi.dwFlags = up_flag
        sent = USER32.SendInput(2, events, ctypes.sizeof(NativeInput))
        if sent == 1:
            release = NativeInput()
            release.type = 0
            release.data.mi.dwFlags = up_flag
            USER32.SendInput(1, ctypes.byref(release), ctypes.sizeof(NativeInput))
        if sent != 2:
            raise RuntimeError("Windows did not accept click events.")
        if i == 0 and double:
            time.sleep(0.05)


def send_scroll(hwnd, delta_y: int, delta_x: int, check_revoked):
    check_revoked()
    if USER32.GetForegroundWindow() != hwnd:
        raise RuntimeError("Foreground window changed.")
    events = []
    if delta_y:
        ev = NativeInput()
        ev.type = 0
        ev.data.mi.dwFlags = 0x0800  # MOUSEEVENTF_WHEEL
        ev.data.mi.mouseData = ctypes.c_uint32(int(delta_y) * 120).value
        events.append(ev)
    if delta_x:
        ev = NativeInput()
        ev.type = 0
        ev.data.mi.dwFlags = 0x1000  # MOUSEEVENTF_HWHEEL
        ev.data.mi.mouseData = ctypes.c_uint32(int(delta_x) * 120).value
        events.append(ev)
    if not events:
        raise RuntimeError("Provide nonzero delta_y or delta_x.")
    arr = (NativeInput * len(events))(*events)
    if USER32.SendInput(len(events), arr, ctypes.sizeof(NativeInput)) != len(events):
        raise RuntimeError("Scroll input failed.")


def send_unicode_text(hwnd, text: str, check_revoked, enter: bool = False, start_index: int = 0, char_delay_ms: int = 0):
    if not isinstance(text, str) or not 1 <= len(text) <= 2000:
        raise RuntimeError("Text must be 1 to 2000 characters.")
    if any(ord(c) < 32 and c not in "\t\r\n" for c in text):
        raise RuntimeError("Unsupported control characters in text.")
    check_revoked()
    check_modifiers_clear()
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    delay_s = max(0, min(int(char_delay_ms), 30)) / 1000.0
    idx = max(0, min(int(start_index), len(normalized)))
    while idx < len(normalized):
        ch = normalized[idx]
        check_revoked()
        if USER32.GetForegroundWindow() != hwnd:
            raise ForegroundChangedError(
                f"Foreground window changed during typing at char {idx}/{len(normalized)}.",
                chars_sent=idx,
                enter_pending=True,
            )
        if ch == "\n":
            vk = 0x0D
            down, up = NativeInput(), NativeInput()
            down.type = 1
            down.data.ki.wVk = vk
            up.type = 1
            up.data.ki.wVk = vk
            up.data.ki.dwFlags = 0x0002  # KEYEVENTF_KEYUP
        elif ch == "\t":
            vk = 0x09
            down, up = NativeInput(), NativeInput()
            down.type = 1
            down.data.ki.wVk = vk
            up.type = 1
            up.data.ki.wVk = vk
            up.data.ki.dwFlags = 0x0002
        else:
            code = ord(ch)
            down, up = NativeInput(), NativeInput()
            down.type = 1
            down.data.ki.wScan = code
            down.data.ki.dwFlags = 0x0004  # KEYEVENTF_UNICODE
            up.type = 1
            up.data.ki.wScan = code
            up.data.ki.dwFlags = 0x0004 | 0x0002
        if USER32.SendInput(1, ctypes.byref(down), ctypes.sizeof(NativeInput)) != 1:
            raise RuntimeError("Keyboard input failed.")
        dwell_s = 0.003 if delay_s else 0.001
        try:
            time.sleep(dwell_s)
        finally:
            USER32.SendInput(1, ctypes.byref(up), ctypes.sizeof(NativeInput))
        idx += 1
        rem_delay = delay_s - dwell_s
        if rem_delay > 0:
            time.sleep(rem_delay)
    if enter:
        check_revoked()
        if USER32.GetForegroundWindow() != hwnd:
            raise ForegroundChangedError(
                "Foreground window changed before Enter.",
                chars_sent=idx,
                enter_pending=True,
            )
        events = (NativeInput * 2)()
        events[0].type = 1
        events[0].data.ki.wVk = 0x0D
        events[1].type = 1
        events[1].data.ki.wVk = 0x0D
        events[1].data.ki.dwFlags = 0x0002
        if USER32.SendInput(2, events, ctypes.sizeof(NativeInput)) != 2:
            raise RuntimeError("Enter key input failed.")


def send_hotkey(keys: list[str], check_revoked, hwnd: int | None = None):
    if not isinstance(keys, list) or not 1 <= len(keys) <= 4:
        raise RuntimeError("Provide 1 to 4 key names (e.g. ['ctrl', 's']).")
    vks = []
    for k in keys:
        if not isinstance(k, str):
            raise RuntimeError("Key names must be strings.")
        vk = VK_MAP.get(k.strip().lower())
        if vk is None:
            raise RuntimeError(f"Unsupported key name: {k}")
        if vk not in vks:
            vks.append(vk)
    check_revoked()
    check_modifiers_clear()
    pressed = []
    try:
        for vk in vks:
            check_revoked()
            if hwnd is not None and USER32.GetForegroundWindow() != hwnd:
                raise ForegroundChangedError("Foreground window changed during hotkey.")
            ev = NativeInput()
            ev.type = 1
            ev.data.ki.wVk = vk
            if USER32.SendInput(1, ctypes.byref(ev), ctypes.sizeof(NativeInput)) != 1:
                raise RuntimeError("Hotkey press failed.")
            pressed.append(vk)
    finally:
        # Always release pressed keys in reverse order to prevent stuck modifiers.
        for vk in reversed(pressed):
            ev = NativeInput()
            ev.type = 1
            ev.data.ki.wVk = vk
            ev.data.ki.dwFlags = 0x0002
            USER32.SendInput(1, ctypes.byref(ev), ctypes.sizeof(NativeInput))


# ---- Multi-monitor discovery, clipboard, drag, and Start button ----

class MonitorInfoExW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
USER32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), MONITORENUMPROC, wintypes.LPARAM]
USER32.EnumDisplayMonitors.restype = wintypes.BOOL
USER32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MonitorInfoExW)]
USER32.GetMonitorInfoW.restype = wintypes.BOOL


def list_monitors() -> list[dict]:
    monitors = []

    @MONITORENUMPROC
    def callback(hmon, hdc, lprc, lparam):
        info = MonitorInfoExW()
        info.cbSize = ctypes.sizeof(MonitorInfoExW)
        if USER32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            w = info.rcWork
            monitors.append({
                "index": len(monitors) + 1,
                "device": info.szDevice,
                "primary": bool(info.dwFlags & 1),
                "bounds": [r.left, r.top, r.right - r.left, r.bottom - r.top],
                "work_area": [w.left, w.top, w.right - w.left, w.bottom - w.top],
            })
        return True

    USER32.EnumDisplayMonitors(None, None, callback, 0)
    return monitors


def clipboard_read(max_chars: int = 65536) -> str:
    CF_UNICODETEXT = 13
    if not USER32.OpenClipboard(None):
        raise RuntimeError("Clipboard is busy or unavailable.")
    try:
        handle = USER32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = KERNEL32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            text = ctypes.wstring_at(ptr)
            return text[:max_chars]
        finally:
            KERNEL32.GlobalUnlock(handle)
    finally:
        USER32.CloseClipboard()


def clipboard_write(text: str, max_chars: int = 65536):
    if not isinstance(text, str) or len(text) > max_chars:
        raise RuntimeError(f"Clipboard text must be a string up to {max_chars} characters.")
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    data = (text + "\0").encode("utf-16-le")
    if not USER32.OpenClipboard(None):
        raise RuntimeError("Clipboard is busy or unavailable.")
    handle = None
    try:
        if not USER32.EmptyClipboard():
            raise RuntimeError("Failed to clear clipboard.")
        handle = KERNEL32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            raise RuntimeError("Failed to allocate clipboard memory.")
        ptr = KERNEL32.GlobalLock(handle)
        if not ptr:
            KERNEL32.GlobalFree(handle)
            handle = None
            raise RuntimeError("Failed to lock clipboard memory.")
        ctypes.memmove(ptr, data, len(data))
        KERNEL32.GlobalUnlock(handle)
        if not USER32.SetClipboardData(CF_UNICODETEXT, handle):
            KERNEL32.GlobalFree(handle)
            handle = None
            raise RuntimeError("Failed to set clipboard text.")
        handle = None  # Owned by OS after SetClipboardData succeeds
    finally:
        if handle:
            KERNEL32.GlobalFree(handle)
        USER32.CloseClipboard()


def send_drag(x1: int, y1: int, x2: int, y2: int, check_revoked, button: str = "left", steps: int = 16):
    if button not in ("left", "right", "middle"):
        raise RuntimeError("Button must be left, right, or middle.")
    down_flag, up_flag = {
        "left": (0x0002, 0x0004),
        "right": (0x0008, 0x0010),
        "middle": (0x0020, 0x0040),
    }[button]
    check_revoked()
    check_modifiers_clear()
    if not USER32.SetCursorPos(int(x1), int(y1)):
        raise RuntimeError("Failed to position cursor for drag.")
    down = NativeInput()
    down.type = 0
    down.data.mi.dwFlags = down_flag
    if USER32.SendInput(1, ctypes.byref(down), ctypes.sizeof(NativeInput)) != 1:
        raise RuntimeError("Mouse down failed.")
    try:
        for i in range(1, max(1, steps) + 1):
            check_revoked()
            t = i / max(1, steps)
            px = round(x1 + (x2 - x1) * t)
            py = round(y1 + (y2 - y1) * t)
            USER32.SetCursorPos(px, py)
            time.sleep(0.015)
    finally:
        up = NativeInput()
        up.type = 0
        up.data.mi.dwFlags = up_flag
        USER32.SendInput(1, ctypes.byref(up), ctypes.sizeof(NativeInput))


def click_taskbar_start(check_revoked) -> dict:
    import sys
    check_revoked()
    tray = USER32.FindWindowW("Shell_TrayWnd", None)
    if not tray:
        raise RuntimeError("Windows taskbar (Shell_TrayWnd) not found.")
    sys.coinit_flags = 0
    from comtypes.client import CreateObject, GetModule
    mod = GetModule(str(_system_dir() / "UIAutomationCore.dll"))
    api = CreateObject(mod.CUIAutomation, interface=mod.IUIAutomation)
    root = api.ElementFromHandle(tray)
    cond = api.CreateAndCondition(
        api.CreatePropertyCondition(30003, 50000),
        api.CreatePropertyCondition(30005, "Start"),
    )
    btn = root.FindFirst(4, cond)
    if not btn:
        btn = root.FindFirst(4, api.CreatePropertyCondition(30011, "StartButton"))
    if not btn:
        raise RuntimeError("Start button not found on taskbar.")
    r = btn.CurrentBoundingRectangle
    cx = (int(r.left) + int(r.right)) // 2
    cy = (int(r.top) + int(r.bottom)) // 2
    start = read_cursor()
    for i in range(1, 16):
        check_revoked()
        t = i / 15
        USER32.SetCursorPos(round(start.x + (cx - start.x) * t), round(start.y + (cy - start.y) * t))
        time.sleep(0.012)
    check_revoked()
    check_modifiers_clear()
    events = (NativeInput * 2)()
    events[0].type = 0
    events[0].data.mi.dwFlags = 0x0002
    events[1].type = 0
    events[1].data.mi.dwFlags = 0x0004
    sent = USER32.SendInput(2, events, ctypes.sizeof(NativeInput))
    if sent == 1:
        rel = NativeInput()
        rel.type = 0
        rel.data.mi.dwFlags = 0x0004
        USER32.SendInput(1, ctypes.byref(rel), ctypes.sizeof(NativeInput))
    if sent != 2:
        raise RuntimeError("Start button click failed.")
    return {"status": "START_CLICKED", "point": [cx, cy], "bounds": [int(r.left), int(r.top), int(r.right), int(r.bottom)]}

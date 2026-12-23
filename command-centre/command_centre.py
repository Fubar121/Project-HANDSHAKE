"""HS-038 Freefall native Windows Command Centre.
Local Win32 controls only: no PowerShell, browser, or remote interface.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from ctypes import wintypes as W
from datetime import datetime, timezone
from pathlib import Path

ctl = None


def installed_controls():
    root = Path(__file__).resolve().parents[1]
    if root.name != "HS-038" or root != Path(os.environ["LOCALAPPDATA"]).resolve() / "DEEP-Labs" / "HS-038":
        raise SystemExit("Run the installed HS-038 Command Centre only.")
    engine = root / "engine"
    source = (engine / "handshake_engine.py").read_text(encoding="utf-8")
    if 'VERSION = "0.7.0-freefall"' not in source or not (root / "config").is_dir():
        raise SystemExit("Unsupported engine or config unavailable.")
    sys.path.insert(0, str(engine))
    from control_core import Controls
    return Controls(root / "config", root / "logs" / "command-centre.jsonl", r"Global\DEEP.Labs.HANDSHAKE.HS038.Workshop")


def _log_error(exc: Exception):
    try:
        if ctl is not None:
            entry = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "tool": "operator:ui_error",
                "version": "HS-038-FREEFALL",
                "mode": "local",
                "error_type": type(exc).__name__,
                "message": str(exc)[:240],
            }
            with ctl.log.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(entry) + "\n")
    except OSError:
        pass


u = ctypes.WinDLL("user32", use_last_error=True)
k = ctypes.WinDLL("kernel32", use_last_error=True)
g = ctypes.WinDLL("gdi32", use_last_error=True)
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class WNDCLASS(ctypes.Structure):
    _fields_ = [
        ("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
        ("hInstance", W.HINSTANCE), ("hIcon", W.HICON), ("hCursor", W.HANDLE), ("hbrBackground", W.HBRUSH),
        ("lpszMenuName", W.LPCWSTR), ("lpszClassName", W.LPCWSTR),
    ]


def sig(lib, name, args, result):
    fn = getattr(lib, name)
    fn.argtypes = args
    fn.restype = result
    return fn


create = sig(u, "CreateWindowExW", [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, ctypes.c_void_p], W.HWND)
defproc = sig(u, "DefWindowProcW", [W.HWND, W.UINT, W.WPARAM, W.LPARAM], LRESULT)
reg = sig(u, "RegisterClassW", [ctypes.POINTER(WNDCLASS)], W.ATOM)
message = sig(u, "MessageBoxW", [W.HWND, W.LPCWSTR, W.LPCWSTR, W.UINT], ctypes.c_int)
settext = sig(u, "SetWindowTextW", [W.HWND, W.LPCWSTR], W.BOOL)
gettextlen = sig(u, "GetWindowTextLengthW", [W.HWND], ctypes.c_int)
gettext = sig(u, "GetWindowTextW", [W.HWND, W.LPWSTR, ctypes.c_int], ctypes.c_int)
setfocus = sig(u, "SetFocus", [W.HWND], W.HWND)
setfg = sig(u, "SetForegroundWindow", [W.HWND], W.BOOL)
send = sig(u, "SendMessageW", [W.HWND, W.UINT, W.WPARAM, W.LPARAM], LRESULT)
enable = sig(u, "EnableWindow", [W.HWND, W.BOOL], W.BOOL)
show = sig(u, "ShowWindow", [W.HWND, ctypes.c_int], W.BOOL)
timer = sig(u, "SetTimer", [W.HWND, ctypes.c_size_t, W.UINT, ctypes.c_void_p], ctypes.c_size_t)
killtimer = sig(u, "KillTimer", [W.HWND, ctypes.c_size_t], W.BOOL)
reghotkey = sig(u, "RegisterHotKey", [W.HWND, ctypes.c_int, W.UINT, W.UINT], W.BOOL)
unreghotkey = sig(u, "UnregisterHotKey", [W.HWND, ctypes.c_int], W.BOOL)
destroy = sig(u, "DestroyWindow", [W.HWND], W.BOOL)
postquit = sig(u, "PostQuitMessage", [ctypes.c_int], None)
getmsg = sig(u, "GetMessageW", [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT], W.BOOL)
translate = sig(u, "TranslateMessage", [ctypes.POINTER(W.MSG)], W.BOOL)
dispatch = sig(u, "DispatchMessageW", [ctypes.POINTER(W.MSG)], LRESULT)
instance = sig(k, "GetModuleHandleW", [W.LPCWSTR], W.HINSTANCE)(None)
brush = sig(g, "CreateSolidBrush", [W.DWORD], W.HBRUSH)(0x19120B)
textcolor = sig(g, "SetTextColor", [W.HDC, W.DWORD], W.DWORD)
bkcolor = sig(g, "SetBkColor", [W.HDC, W.DWORD], W.DWORD)
stock = sig(g, "GetStockObject", [ctypes.c_int], W.HANDLE)(17)
cursor = sig(u, "LoadCursorW", [W.HINSTANCE, ctypes.c_void_p], W.HANDLE)(None, 32512)

controls = {}

# Control IDs
ID_FREEFALL_30 = 5
ID_HANDS_15, ID_HANDS_30, ID_HANDS_60, ID_HANDS_STOP = 11, 12, 13, 14
ID_VISION_15, ID_VISION_30, ID_VISION_60, ID_VISION_STOP = 21, 22, 23, 24
ID_WORKSHOP_STOP = 31
ID_VOICE_PTT, ID_VOICE_WAKE, ID_VOICE_STOP, ID_VOICE_KEY = 41, 42, 43, 44
ID_EMERGENCY = 99
ACTION_IDS = {ID_FREEFALL_30, ID_HANDS_15, ID_HANDS_30, ID_HANDS_60, ID_HANDS_STOP,
              ID_VISION_15, ID_VISION_30, ID_VISION_60, ID_VISION_STOP, ID_WORKSHOP_STOP,
              ID_VOICE_PTT, ID_VOICE_WAKE, ID_VOICE_STOP, ID_VOICE_KEY, ID_EMERGENCY}

HK_KILL_PAUSE, HK_KILL_K, HK_VOICE_PTT = 1, 2, 3
WM_HOTKEY = 0x0312
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x0001, 0x0002, 0x0004, 0x4000
VK_PAUSE, VK_K, VK_SPACE = 0x13, 0x4B, 0x20
_hotkeys_registered = False
_voice_proc = None
_ai_api_key = os.environ.get("OPENAI_API_KEY", "").strip()
_key_cls_registered = False


def _prompt_ai_key(parent_hwnd) -> str | None:
    """Modal Win32 masked key input (held strictly in volatile RAM, never saved to disk)."""
    global _key_cls_registered
    state = {"done": False, "result": None, "edit": None}

    @WNDPROC
    def dlg_proc(dhwnd, dmsg, dwparam, dlparam):
        if dmsg == 0x111 and (dwparam >> 16) == 0:
            cid = dwparam & 0xFFFF
            if cid == 1:
                n = gettextlen(state["edit"])
                buf = ctypes.create_unicode_buffer(n + 2)
                gettext(state["edit"], buf, n + 1)
                state["result"] = buf.value.strip()
                state["done"] = True
                destroy(dhwnd)
                return 0
            if cid == 2:
                state["result"] = ""
                state["done"] = True
                destroy(dhwnd)
                return 0
            if cid == 3:
                state["result"] = None
                state["done"] = True
                destroy(dhwnd)
                return 0
        if dmsg == 0x138:
            textcolor(dwparam, 0xF8F5F0)
            bkcolor(dwparam, 0x19120B)
            return brush
        if dmsg in (0x10, 2):
            state["done"] = True
            if dmsg == 0x10:
                destroy(dhwnd)
            return 0
        return defproc(dhwnd, dmsg, dwparam, dlparam)

    if not _key_cls_registered:
        cls = WNDCLASS(0, dlg_proc, 0, 0, instance, None, cursor, brush, None, "DeepHandshakeKeyPrompt")
        if reg(ctypes.byref(cls)):
            _key_cls_registered = True

    dhwnd = create(0, "DeepHandshakeKeyPrompt", "OpenAI Key for Voice Brain (RAM only)", 0x10C80000, 180, 220, 480, 185, parent_hwnd, None, instance, None)
    if not dhwnd:
        return None
    lbl = create(0, "STATIC", "Paste OpenAI API key (sk-...). Never written to disk:", 0x50000000, 16, 14, 435, 22, dhwnd, None, instance, None)
    send(lbl, 0x30, stock, 1)
    # WS_CHILD | WS_VISIBLE | WS_BORDER | WS_TABSTOP | ES_AUTOHSCROLL | ES_PASSWORD = 0x508100A0
    edit_h = create(0, "EDIT", "", 0x508100A0, 16, 42, 432, 26, dhwnd, None, instance, None)
    send(edit_h, 0x30, stock, 1)
    state["edit"] = edit_h
    for cid, text, x in ((1, "Save in RAM", 16), (2, "Clear Key", 168), (3, "Cancel", 320)):
        b = create(0, "BUTTON", text, 0x50010000, x, 88, 128, 32, dhwnd, cid, instance, None)
        send(b, 0x30, stock, 1)

    enable(parent_hwnd, False)
    show(dhwnd, 5)
    setfocus(edit_h)
    msg = W.MSG()
    while not state["done"]:
        st = getmsg(ctypes.byref(msg), None, 0, 0)
        if st <= 0:
            break
        translate(ctypes.byref(msg))
        dispatch(ctypes.byref(msg))
    enable(parent_hwnd, True)
    setfg(parent_hwnd)
    return state["result"]


def _start_voice_listener():
    global _voice_proc
    if not _hotkeys_registered or ctl is None:
        return
    if _voice_proc is not None and _voice_proc.poll() is None:
        return
    root = Path(ctl.config).parent
    listener = root / "engine" / "voice_listener.py"
    if not listener.is_file():
        return
    py313 = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "Programs" / "Python" / "Python313" / "python.exe"
    py_exe = py313 if py313.is_file() else Path(sys.executable)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    _voice_proc = subprocess.Popen(
        [str(py_exe), "-I", "-B", str(listener), "--root", str(root)],
        cwd=str(root),
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )
    if _voice_proc.stdin is not None:
        try:
            payload = json.dumps({"openai_api_key": _ai_api_key}, ensure_ascii=True).encode("utf-8")
            _voice_proc.stdin.write(payload)
            _voice_proc.stdin.flush()
            _voice_proc.stdin.close()
        except OSError:
            pass


def _stop_voice_listener():
    global _voice_proc
    if ctl is not None and _hotkeys_registered:
        for name in ("voice.live.json", "voice.ptt.trigger"):
            (Path(ctl.config) / name).unlink(missing_ok=True)
    if _voice_proc is not None and _voice_proc.poll() is None:
        try:
            _voice_proc.terminate()
        except OSError:
            pass
    _voice_proc = None


def _trigger_ptt_hotkey():
    if not _hotkeys_registered or ctl is None:
        return
    if ctl.status().get("voice_active", False):
        _start_voice_listener()
        (Path(ctl.config) / "voice.ptt.trigger").write_bytes(b"1")


def child(hwnd, kind, label, x, y, w, h, cid=0):
    style = 0x50000000 | (0x00010000 if kind == "BUTTON" else 0)
    handle = create(0, kind, label, style, x, y, w, h, hwnd, cid or None, instance, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    send(handle, 0x30, stock, 1)
    if cid:
        controls[cid] = handle
    return handle


def refresh():
    if 1 not in controls:
        return
    status = ctl.status()
    settext(controls[1], status["hands"])
    settext(controls[2], status["vision"])
    settext(controls[3], status["workshop"])
    enable(controls[ID_HANDS_STOP], not status["hands_disabled"] or status["hands_active"])
    enable(controls[ID_VISION_STOP], not status["vision_disabled"] or status["vision_active"])
    enable(controls[ID_WORKSHOP_STOP], not status["workshop_stopped"])
    if 4 in controls and "voice" in status:
        settext(controls[4], status["voice"])
        enable(controls[ID_VOICE_STOP], not status.get("voice_disabled", True) or status.get("voice_active", False))
    if ID_VOICE_KEY in controls:
        settext(controls[ID_VOICE_KEY], "AI Key: READY" if _ai_api_key else "Set AI Key")


def confirm(hwnd, text: str) -> bool:
    return message(hwnd, text, "HANDSHAKE Freefall | Confirm", 0x134) == 6


def action(hwnd, cid: int):
    if cid == ID_FREEFALL_30:
        if confirm(hwnd, "Start a 30-minute FREEFALL session (HANDS + VISION, all foreground apps)?\n\nUse the RESERVE CHUTE button anytime to stop immediately."):
            ctl.start_freefall(30)
    elif cid == ID_HANDS_15:
        if confirm(hwnd, "Start a 15-minute HANDS Freefall session (all foreground apps)?"):
            ctl.start_hands(15)
    elif cid == ID_HANDS_30:
        if confirm(hwnd, "Start a 30-minute HANDS Freefall session (all foreground apps)?"):
            ctl.start_hands(30)
    elif cid == ID_HANDS_60:
        if confirm(hwnd, "Start a 60-minute HANDS Freefall session (all foreground apps)?"):
            ctl.start_hands(60)
    elif cid == ID_HANDS_STOP:
        ctl.disable_hands()
    elif cid == ID_VISION_15:
        if confirm(hwnd, "Start a 15-minute VISION session?"):
            ctl.start_vision(15)
    elif cid == ID_VISION_30:
        if confirm(hwnd, "Start a 30-minute VISION session?"):
            ctl.start_vision(30)
    elif cid == ID_VISION_60:
        if confirm(hwnd, "Start a 60-minute VISION session?"):
            ctl.start_vision(60)
    elif cid == ID_VISION_STOP:
        ctl.disable_vision()
    elif cid == ID_WORKSHOP_STOP:
        ctl.disable_workshop()
    elif cid == ID_VOICE_PTT:
        if confirm(hwnd, "Enable Push-to-Talk voice window (15m)?\n\nHold or tap Ctrl+Alt+Space to speak; Reserve Chute stays active via Ctrl+Alt+K."):
            ctl.start_voice(mode="ptt", minutes=15)
            _start_voice_listener()
    elif cid == ID_VOICE_WAKE:
        if confirm(hwnd, "Enable Wake Word ('Handshake', 15m)?\n\nListens continuously offline and triggers on 'Handshake'. Say 'Reserve Chute' or hit Ctrl+Alt+K to stop anytime."):
            ctl.start_voice(mode="wake", minutes=15)
            _start_voice_listener()
    elif cid == ID_VOICE_KEY:
        global _ai_api_key
        entered = _prompt_ai_key(hwnd)
        if entered is not None:
            _ai_api_key = entered
            ctl._record("voice_ai_key_updated", configured=bool(_ai_api_key))
            if _hotkeys_registered and ctl.status().get("voice_active", False):
                _stop_voice_listener()
                _start_voice_listener()
    elif cid == ID_VOICE_STOP:
        ctl.disable_voice()
        _stop_voice_listener()
    elif cid == ID_EMERGENCY:
        ctl.emergency()
        _stop_voice_listener()
    refresh()


@WNDPROC
def wndproc(hwnd, msg, wparam, lparam):
    try:
        if msg == WM_HOTKEY:
            hk_id = int(wparam)
            if hk_id in (HK_KILL_PAUSE, HK_KILL_K):
                ctl.emergency()
                _stop_voice_listener()
                ctl._record("hardware_kill_hotkey", hotkey_id=hk_id)
                refresh()
                return 0
            if hk_id == HK_VOICE_PTT:
                _trigger_ptt_hotkey()
                ctl._record("voice_ptt_hotkey", active=ctl.status().get("voice_active", False))
                refresh()
                return 0
        if msg == 0x111 and (wparam >> 16) == 0:
            cid = wparam & 0xFFFF
            if cid in ACTION_IDS:
                action(hwnd, cid)
                return 0
        if msg == 0x113:
            if wparam == 2:
                killtimer(hwnd, 2)
                destroy(hwnd)
                return 0
            refresh()
            return 0
        if msg == 0x138:
            textcolor(wparam, 0xF8F5F0)
            bkcolor(wparam, 0x19120B)
            return brush
        if msg == 2:
            global _ai_api_key
            _ai_api_key = ""
            killtimer(hwnd, 1)
            _stop_voice_listener()
            if _hotkeys_registered:
                for hk_id in (HK_KILL_PAUSE, HK_KILL_K, HK_VOICE_PTT):
                    unreghotkey(hwnd, hk_id)
            postquit(0)
            return 0
    except Exception as exc:
        _log_error(exc)
        message(hwnd, f"Operation failed: {type(exc).__name__}\nCheck status locally.", "HANDSHAKE | Attention", 0x10)
        return 0
    return defproc(hwnd, msg, wparam, lparam)


def main(test_controls=None):
    global ctl, _hotkeys_registered
    ctl = installed_controls() if test_controls is None else test_controls
    wc = WNDCLASS(0, wndproc, 0, 0, instance, None, cursor, brush, None, "DeepHandshakeHS038Freefall")
    if not reg(ctypes.byref(wc)):
        raise ctypes.WinError(ctypes.get_last_error())
    hwnd = create(0, wc.lpszClassName, ".DEEP LABS | HANDSHAKE Freefall Command Centre | HS-038", 0x00CA0000, 100, 100, 760, 525, None, None, instance, None)
    if not hwnd:
        raise ctypes.WinError(ctypes.get_last_error())

    child(hwnd, "STATIC", ".DEEP LABS   /   HANDSHAKE HS-038 FREEFALL", 20, 16, 460, 24)
    child(hwnd, "BUTTON", "START FREEFALL (30m)", 510, 12, 210, 34, ID_FREEFALL_30)

    child(hwnd, "STATIC", "HANDS", 20, 66, 110, 24)
    child(hwnd, "STATIC", "", 135, 66, 585, 24, 1)
    for cid, label, x in ((ID_HANDS_15, "Start 15m", 20), (ID_HANDS_30, "Start 30m", 198), (ID_HANDS_60, "Start 60m", 376), (ID_HANDS_STOP, "Stop HANDS", 554)):
        child(hwnd, "BUTTON", label, x, 94, 166, 36, cid)

    child(hwnd, "STATIC", "VISION", 20, 150, 110, 24)
    child(hwnd, "STATIC", "", 135, 150, 585, 24, 2)
    for cid, label, x in ((ID_VISION_15, "Start 15m", 20), (ID_VISION_30, "Start 30m", 198), (ID_VISION_60, "Start 60m", 376), (ID_VISION_STOP, "Stop VISION", 554)):
        child(hwnd, "BUTTON", label, x, 178, 166, 36, cid)

    child(hwnd, "STATIC", "WORKSHOP", 20, 234, 110, 24)
    child(hwnd, "STATIC", "", 135, 234, 390, 24, 3)
    child(hwnd, "BUTTON", "Stop Workshop", 554, 228, 166, 34, ID_WORKSHOP_STOP)
    child(hwnd, "STATIC", "Use Workshop.cmd for scoped code editing and reviewed Python execution.", 20, 268, 700, 22)

    child(hwnd, "STATIC", "VOICE", 20, 304, 110, 24)
    child(hwnd, "STATIC", "", 135, 304, 585, 24, 4)
    for cid, label, x in ((ID_VOICE_PTT, "Arm PTT (15m)", 20), (ID_VOICE_WAKE, "Arm Wake (15m)", 198), (ID_VOICE_KEY, "Set AI Key", 376), (ID_VOICE_STOP, "Stop Voice", 554)):
        child(hwnd, "BUTTON", label, x, 332, 166, 36, cid)

    child(hwnd, "BUTTON", "RESERVE CHUTE  -  EMERGENCY STOP ALL MODES (Ctrl+Alt+K)", 20, 388, 700, 48, ID_EMERGENCY)
    child(hwnd, "STATIC", "Local controls only. Sessions expire automatically and clear on engine restart.", 20, 448, 700, 22)

    if test_controls is None:
        reghotkey(hwnd, HK_KILL_PAUSE, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_PAUSE)
        reghotkey(hwnd, HK_KILL_K, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_K)
        reghotkey(hwnd, HK_VOICE_PTT, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_SPACE)
        _hotkeys_registered = True

    refresh()
    if _hotkeys_registered and ctl.status().get("voice_active", False):
        _start_voice_listener()
    timer(hwnd, 1, 1000, None)
    if test_controls is not None:
        settext(hwnd, "HS-038 | TEMPORARY UI TEST (no live controls)")
        timer(hwnd, 2, 1500, None)
    show(hwnd, 5)
    msg = W.MSG()
    while True:
        status = getmsg(ctypes.byref(msg), None, 0, 0)
        if status <= 0:
            break
        translate(ctypes.byref(msg))
        dispatch(ctypes.byref(msg))
    if status < 0:
        raise ctypes.WinError(ctypes.get_last_error())


if __name__ == "__main__":
    main()

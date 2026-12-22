"""Bounded, read-only Windows UI Automation worker. Internal use only."""
import sys
if __name__=="__main__":
    print("UIA_STAGE=ENTRY",file=sys.stderr,flush=True)
import ctypes
import json
import os
import sys
from ctypes import wintypes
from pathlib import Path


UIA_STAGES=("ENTRY","START","IMPORT","MODULE","CREATE","ROOT","CONDITION","FIND","PROPERTIES","DONE")
def stage(name):
    if name not in UIA_STAGES: raise RuntimeError("Invalid diagnostic stage.")
    print("UIA_STAGE="+name,file=sys.stderr,flush=True)

# Only known static Calculator keypad automation IDs, not history or display values.
KEYS = {f"num{i}Button": str(i) for i in range(10)}
KEYS.update({
    "plusButton": "+", "minusButton": "-", "multiplyButton": "×",
    "divideButton": "÷", "equalButton": "=", "clearButton": "C",
    "clearEntryButton": "CE", "backSpaceButton": "Backspace",
    "decimalSeparatorButton": ".", "negateButton": "+/-", "percentButton": "%",
})

def collect(hwnd, expected_pid, client):
    if os.name != "nt":
        raise RuntimeError("Windows only")
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetForegroundWindow.restype = wintypes.HWND
    if user.GetForegroundWindow() != hwnd:
        raise RuntimeError("Foreground changed")
    # Microsoft UI Automation core, from the Windows system directory.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetSystemDirectoryW.argtypes = [wintypes.LPWSTR, wintypes.UINT]
    kernel.GetSystemDirectoryW.restype = wintypes.UINT
    buf = ctypes.create_unicode_buffer(32768)
    n = kernel.GetSystemDirectoryW(buf, len(buf))
    if not 0 < n < len(buf):
        raise RuntimeError("System directory unavailable")
    stage("START")
    sys.coinit_flags=0
    stage("IMPORT")
    from comtypes.client import GetModule, CreateObject
    stage("MODULE")
    module = GetModule(str(Path(buf.value) / "UIAutomationCore.dll"))
    stage("CREATE")
    api = CreateObject(module.CUIAutomation, interface=module.IUIAutomation)
    stage("ROOT")
    root = api.ElementFromHandle(hwnd)
    stage("CONDITION")
    condition = api.CreatePropertyCondition(30003, 50000)  # ControlType = Button
    for prop,value in ((30002,expected_pid),(30019,False),(30022,False)):
        condition=api.CreateAndCondition(condition,api.CreatePropertyCondition(prop,value))
    cache=api.CreateCacheRequest()
    for prop in (30002,30003,30001,30010,30011,30019,30022):
        cache.AddProperty(prop)
    if user.GetForegroundWindow()!=hwnd: raise RuntimeError("Foreground changed")
    stage("FIND")
    elements=root.FindAllBuildCache(4,condition,cache)
    stage("PROPERTIES")
    size = int(elements.Length)
    if not 0 <= size <= 128:
        raise RuntimeError("Unexpected UI tree size")
    found = []
    seen = set()
    ambiguous = set()
    left, top, width, height = client
    for i in range(size):
        if user.GetForegroundWindow() != hwnd:
            raise RuntimeError("Foreground changed")
        element = elements.GetElement(i)
        if int(element.CachedProcessId) != expected_pid:
            continue
        if int(element.CachedControlType)!=50000 or element.CachedIsPassword or not element.CachedIsEnabled or element.CachedIsOffscreen:
            continue
        automation_id = str(element.CachedAutomationId or "")
        if automation_id not in KEYS:
            continue
        rect = element.CachedBoundingRectangle
        xyxy = [int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)]
        x0, y0, x1, y1 = xyxy
        if not (left <= x0 < x1 <= left + width and top <= y0 < y1 <= top + height):
            continue
        if automation_id in seen:
            ambiguous.add(automation_id)
            continue
        seen.add(automation_id)
        found.append({"automation_id": automation_id, "key": KEYS[automation_id], "bounds": xyxy})
    if user.GetForegroundWindow() != hwnd:
        raise RuntimeError("Foreground changed")
    stage("DONE")
    return [item for item in found if item["automation_id"] not in ambiguous]

def main():
    if len(sys.argv) != 7:
        raise SystemExit(2)
    try:
        hwnd,pid,left,top,w,h = map(int, sys.argv[1:])
        if hwnd <= 0 or pid <= 0 or not (100 <= w <= 16384 and 100 <= h <= 16384):
            raise RuntimeError("Invalid window parameters")
        result = collect(hwnd,pid,(left,top,w,h))
        print(json.dumps({"buttons":result}, ensure_ascii=True))
    except Exception:
        # Avoid transmitting system paths or arbitrary UI provider error text.
        raise SystemExit(3)

if __name__ == "__main__":
    main()

"""Read-only, bounded UI Automation worker for approved foreground controls."""
import sys
if __name__=="__main__":
    print("UIA_STAGE=ENTRY",file=sys.stderr,flush=True)
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import sys

ROLES={50000:"button",50002:"checkbox",50005:"hyperlink",50011:"menu_item",
       50013:"radio_button",50019:"tab_item",50031:"split_button"}
MAX_CONTROLS=64
MAX_DISCOVERED=512
MAX_LABEL=80

UIA_STAGES=("ENTRY","START","IMPORT","MODULE","CREATE","ROOT","CONDITION","FIND","PROPERTIES","DONE")
def stage(name):
    if name not in UIA_STAGES: raise RuntimeError("Invalid diagnostic stage.")
    print("UIA_STAGE="+name,file=sys.stderr,flush=True)



def clean_label(value):
    return "".join(c if c.isprintable() else " " for c in str(value or ""))[:MAX_LABEL].strip()


def valid_bounds(rect, bounds):
    if (not isinstance(rect,list) or len(rect)!=4
            or any(type(x) is not int for x in rect)):
        return False
    x0,y0,x1,y1=rect
    left,top,width,height=bounds
    return left<=x0<x1<=left+width and top<=y0<y1<=top+height


def control_id(role,label,rect):
    return hashlib.sha256(json.dumps([role,label,rect],ensure_ascii=True,
                                     separators=(",",":")).encode()).hexdigest()[:16]


def build_response(records, expected_pid, bounds):
    """Filter synthetic or UIA records; never include field values or text patterns."""
    if len(records)>MAX_DISCOVERED:
        raise RuntimeError("UI tree exceeds discovery limit.")
    found=[]
    seen=set()
    truncated=False
    for row in records:
        role=ROLES.get(row.get("type"))
        rect=row.get("bounds")
        if (not role or row.get("pid")!=expected_pid or row.get("password") is not False
                or row.get("offscreen") is not False or not valid_bounds(rect,bounds)
                or type(row.get("enabled")) is not bool):
            continue
        label=clean_label(row.get("label"))
        if not label:
            continue
        ident=control_id(role,label,rect)
        if ident in seen: continue
        if len(found)>=MAX_CONTROLS:
            truncated=True
            break
        seen.add(ident)
        found.append({"control_id":ident,"role":role,"label":label,
                      "enabled":row["enabled"],"bounds":rect})
    return {"controls":found,"truncated":truncated}


def validate_response(data,bounds):
    if (not isinstance(data,dict) or set(data)!={"controls","truncated"}
            or type(data["truncated"]) is not bool or not isinstance(data["controls"],list)
            or len(data["controls"])>MAX_CONTROLS):
        raise RuntimeError("Invalid desktop control response.")
    seen=set()
    for item in data["controls"]:
        if not isinstance(item,dict) or set(item)!={"control_id","role","label","enabled","bounds"}:
            raise RuntimeError("Unexpected desktop control fields.")
        role,label,rect=item["role"],item["label"],item["bounds"]
        if (role not in ROLES.values() or not isinstance(label,str) or not label
                or clean_label(label)!=label or type(item["enabled"]) is not bool
                or not valid_bounds(rect,bounds)):
            raise RuntimeError("Invalid control metadata.")
        ident=control_id(role,label,rect)
        if item["control_id"]!=ident or ident in seen:
            raise RuntimeError("Invalid or repeated control identifier.")
        seen.add(ident)
    return data


def collect(hwnd, expected_pid, bounds):
    if os.name!="nt": raise RuntimeError("Windows only.")
    user=ctypes.WinDLL("user32",use_last_error=True)
    user.GetForegroundWindow.restype=wintypes.HWND
    def check():
        if user.GetForegroundWindow()!=hwnd: raise RuntimeError("Foreground changed.")
    check()
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    kernel.GetSystemDirectoryW.argtypes=[wintypes.LPWSTR,wintypes.UINT]
    kernel.GetSystemDirectoryW.restype=wintypes.UINT
    buf=ctypes.create_unicode_buffer(32768)
    n=kernel.GetSystemDirectoryW(buf,len(buf))
    if not 0<n<len(buf): raise RuntimeError("System directory unavailable.")
    stage("START")
    sys.coinit_flags=0  # dedicated MTA worker, no UI thread
    stage("IMPORT")
    from comtypes.client import GetModule,CreateObject
    stage("MODULE")
    module=GetModule(str(Path(buf.value)/"UIAutomationCore.dll"))
    stage("CREATE")
    api=CreateObject(module.CUIAutomation,interface=module.IUIAutomation)
    stage("ROOT")
    root=api.ElementFromHandle(hwnd)
    stage("CONDITION")
    condition=None
    for kind in ROLES:
        part=api.CreatePropertyCondition(30003,kind)
        condition=part if condition is None else api.CreateOrCondition(condition,part)
    for prop,value in ((30002,expected_pid),(30019,False),(30022,False)):
        condition=api.CreateAndCondition(condition,api.CreatePropertyCondition(prop,value))
    cache=api.CreateCacheRequest()
    for prop in (30002,30003,30005,30010,30019,30022,30001):
        cache.AddProperty(prop)
    check()
    stage("FIND")
    elements=root.FindAllBuildCache(4,condition,cache)
    stage("PROPERTIES")
    count=int(elements.Length)
    if not 0<=count<=MAX_DISCOVERED: raise RuntimeError("UI tree exceeds discovery limit.")
    records=[]
    for i in range(count):
        check()
        try:
            e=elements.GetElement(i)
            pid=int(e.CachedProcessId)
            role=int(e.CachedControlType)
            if pid!=expected_pid or role not in ROLES or e.CachedIsPassword or e.CachedIsOffscreen:
                continue
            rect=e.CachedBoundingRectangle
            xyxy=[int(rect.left),int(rect.top),int(rect.right),int(rect.bottom)]
            if not valid_bounds(xyxy,bounds): continue
            records.append({"pid":pid,"type":role,"password":False,"offscreen":False,
                            "bounds":xyxy,
                            "enabled":bool(e.CachedIsEnabled),"label":clean_label(e.CachedName)})
        except Exception:
            # A changed or unavailable individual provider element contributes nothing.
            continue
    check()
    result=build_response(records,expected_pid,bounds)
    stage("DONE")
    return result


if __name__=="__main__":
    try:
        if len(sys.argv)!=7: raise ValueError()
        hwnd,pid,left,top,w,h=map(int,sys.argv[1:])
        if hwnd<=0 or pid<=0 or not(32<=w<=16384 and 32<=h<=16384):
            raise ValueError()
        print(json.dumps(collect(hwnd,pid,(left,top,w,h)),ensure_ascii=True))
    except Exception:
        # Provider errors and environment paths are not sent to the remote caller.
        raise SystemExit(3)

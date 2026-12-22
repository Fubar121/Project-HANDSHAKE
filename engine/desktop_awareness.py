"""Supervised foreground-control observation; no input dispatch or arbitrary commands."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from desktop_controls_worker import validate_response

WORKER_TIMEOUT=15
MAX_OUTPUT=32768

from worker_diagnostics import run_bounded, last_stage, probe_python



def run_worker(target, checkpoint):
    hwnd,pid,_,_,bounds=target
    worker=Path(__file__).resolve().with_name("desktop_controls_worker.py")
    if not worker.is_file(): raise RuntimeError("Desktop controls worker missing.")
    env={k:v for k,v in os.environ.items() if k.upper() in
         {"SYSTEMROOT","WINDIR","SYSTEMDRIVE","USERPROFILE","LOCALAPPDATA",
          "APPDATA","TEMP","TMP","PROGRAMDATA","PROGRAMFILES","PROGRAMFILES(X86)"}}
    env["PATH"]=str(Path(os.environ["SystemRoot"])/"System32")
    args=[sys.executable,"-I","-B",str(worker),str(hwnd),str(pid),*map(str,bounds)]
    probe_python(worker,env,checkpoint)
    out=run_bounded(args,worker,env,checkpoint,WORKER_TIMEOUT,"Desktop UI Automation")
    try: return validate_response(json.loads(out),bounds)
    except (ValueError,TypeError,KeyError,RuntimeError):
        raise RuntimeError("Invalid desktop UI Automation response.") from None


def observe(get_target,approve,revoked,collect,audit,delay=5,wait=time.sleep):
    """Observe visible foreground controls; supports instant session mode (approve=None, delay=0)."""
    target=get_target()
    _,_,_,app,bounds=target
    if not 0<=delay<=30: raise RuntimeError("Invalid observation delay.")
    if approve is not None:
        approve("Read visible button/menu/tab control labels in "+app+
                ". Labels may contain private information. No field values, document text, "
                "or password fields are read. Return to the same window within "+str(delay)+" seconds.")

    def checkpoint():
        if revoked(): raise RuntimeError("VISION authorization revoked.")
        if get_target()!=target: raise RuntimeError("Foreground window, identity or geometry changed.")

    if delay:
        for _ in range(delay*10):
            if revoked(): raise RuntimeError("VISION authorization revoked.")
            wait(.1)
    checkpoint()
    data=validate_response(collect(target,checkpoint),bounds)
    checkpoint()
    audit("desktop_controls:completed")
    return {"application":app,"scope":"FOREGROUND_VISIBLE_CONTROL_LABELS",
            "read_only":True,"labels_untrusted":True,"control_ids_actionable":False,
            "status":"OBSERVED" if data["controls"] else "NO_SUPPORTED_CONTROLS",
            "coordinate_space":"SCREEN_RECTANGLES","window_bounds":list(bounds),
            "controls":data["controls"],"control_count":len(data["controls"]),
            "truncated":data["truncated"]}

"""Bounded semantic arithmetic workflows for the verified Windows Calculator."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time


from worker_diagnostics import run_bounded, last_stage

OPS={"add":("plusButton","+"),"subtract":("minusButton","-"),
     "multiply":("multiplyButton","×"),"divide":("divideButton","÷")}
KEYS={f"num{i}Button":str(i) for i in range(10)}
KEYS.update({value[0]:value[1] for value in OPS.values()})
KEYS.update(equalButton="=",clearButton="C",clearEntryButton="CE",backSpaceButton="Backspace",
            decimalSeparatorButton=".",negateButton="+/-",percentButton="%")


def plan(left,operator,right):
    """Pure plan; operands are bounded nonnegative integers, no arbitrary actions."""
    if (type(left) is not int or type(right) is not int
            or not 0<=left<=9999 or not 0<=right<=9999 or operator not in OPS):
        raise RuntimeError("Choose two integers from 0 to 9999 and add/subtract/multiply/divide.")
    if operator=="add": expected=left+right
    elif operator=="subtract": expected=left-right
    elif operator=="multiply": expected=left*right
    else:
        if not right or left%right: raise RuntimeError("Division requires a nonzero exact integer quotient.")
        expected=left//right
    ids=["clearButton",*[f"num{i}Button" for i in str(left)],OPS[operator][0],
         *[f"num{i}Button" for i in str(right)],"equalButton"]
    return {"left":left,"operator":operator,"right":right,
            "expression":f"{left} {OPS[operator][1]} {right}",
            "expected_result":expected,"steps":ids,"labels":[KEYS[i] for i in ids],
            "execution_authorized":False}


def validate_keys(data,bounds):
    if not isinstance(data,dict) or set(data)!={"buttons"} or not isinstance(data["buttons"],list) or len(data["buttons"])>25:
        raise RuntimeError("Invalid Calculator keypad response.")
    left,top,w,h=bounds
    result={}
    for row in data["buttons"]:
        if not isinstance(row,dict) or set(row)!={"automation_id","key","bounds"}:
            raise RuntimeError("Invalid keypad element.")
        ident,rect=row["automation_id"],row["bounds"]
        if (not isinstance(ident,str) or ident not in KEYS or row["key"]!=KEYS[ident]
                or ident in result or not isinstance(rect,list) or len(rect)!=4
                or any(type(x) is not int for x in rect)):
            raise RuntimeError("Unexpected or duplicate keypad identity.")
        x0,y0,x1,y1=rect
        if not (left<=x0<x1<=left+w and top<=y0<y1<=top+h):
            raise RuntimeError("Keypad rectangle outside verified window.")
        result[ident]=tuple(rect)
    return result


def read_keypad(hwnd,pid,bounds,checkpoint):
    """Fixed existing UIA discovery worker; no caller-supplied command or UI values."""
    worker=Path(__file__).resolve().with_name("calculator_uia_worker.py")
    if not worker.is_file(): raise RuntimeError("Calculator UI Automation worker missing.")
    env={k:v for k,v in os.environ.items() if k.upper() in
         {"SYSTEMROOT","WINDIR","SYSTEMDRIVE","USERPROFILE","LOCALAPPDATA","APPDATA",
          "TEMP","TMP","PROGRAMDATA","PROGRAMFILES","PROGRAMFILES(X86)"}}
    env["PATH"]=str(Path(os.environ["SystemRoot"])/"System32")
    args=[sys.executable,"-I","-B",str(worker),str(hwnd),str(pid),*map(str,bounds)]
    out=run_bounded(args,worker,env,checkpoint,12,"Calculator keypad discovery")
    try: return validate_keys(json.loads(out),bounds)
    except (ValueError,TypeError,KeyError,RuntimeError):
        raise RuntimeError("Calculator keypad identity validation failed.") from None


def execute(approved,checkpoint,keys,move,dispatch,audit,wait=time.sleep):
    """Run only the preapproved static calculator sequence; abort on any ambiguity."""
    if approved!=plan(approved["left"],approved["operator"],approved["right"]):
        raise RuntimeError("Unrecognized arithmetic plan.")
    checkpoint()
    mapping=keys()
    if not all(ident in mapping for ident in approved["steps"]):
        raise RuntimeError("Not all required Calculator keys are visible.")
    completed=[]
    for ident in approved["steps"]:
        checkpoint()
        current=keys()
        if ident not in current: raise RuntimeError("Approved Calculator key disappeared.")
        rect=current[ident]
        x0,y0,x1,y1=rect
        point=((x0+x1-1)//2,(y0+y1-1)//2)
        move(point)
        # Never click using stale geometry following smooth mouse movement.
        checkpoint()
        if keys().get(ident)!=rect: raise RuntimeError("Calculator key moved or disappeared.")
        checkpoint()
        dispatch(point)
        completed.append(ident)
        audit("calculator_semantic:step_"+ident)
        wait(.3)
    checkpoint()
    return {"status":"SEQUENCE_DISPATCHED","expression":approved["expression"],
            "steps_dispatched":len(completed),"key_ids":completed,
            "expected_result":approved["expected_result"],"actual_result_verified":False,
            "authorization_consumed":True}

"""HS-038: deterministic selection from approved desktop observations.
Planning only: no UI calls, input, filesystem, subprocess or authorization grants.
Control IDs are correlation identifiers, never executable handles.
"""
from dataclasses import dataclass
from hashlib import sha256
import json

ROLES=frozenset(("button","checkbox","hyperlink","menu_item","radio_button","tab_item","split_button"))
FIELDS=frozenset(("control_id","role","label","enabled","bounds"))

def fail(message):
    raise RuntimeError(message)

def rectangle(value):
    if not isinstance(value,(tuple,list)) or len(value)!=4 or any(type(x) is not int for x in value):
        fail("Invalid control geometry.")
    if any(abs(x)>1000000 for x in value): fail("Invalid control geometry.")
    return tuple(value)

def label_ok(value):
    return isinstance(value,str) and 0<len(value)<=80 and value.strip()==value and all(x.isprintable() for x in value)

def control_id(role,label,rect):
    return sha256(json.dumps([role,label,list(rect)],ensure_ascii=True,separators=(",",":")).encode()).hexdigest()[:16]

@dataclass(frozen=True)
class Control:
    control_id:str
    role:str
    label:str
    enabled:bool
    bounds:tuple

@dataclass(frozen=True)
class Plan:
    target:tuple
    control:Control

def target_key(target):
    if not isinstance(target,(tuple,list)) or len(target)!=5:
        fail("Invalid foreground identity.")
    hwnd,pid,exe,app,bounds=target
    if (type(hwnd) is not int or hwnd<=0 or type(pid) is not int or pid<=0 or
        not isinstance(exe,str) or not exe or len(exe)>32768 or
        not isinstance(app,str) or not app or len(app)>260):
        fail("Invalid foreground identity.")
    left,top,w,h=rectangle(bounds)
    if not 32<=w<=16384 or not 32<=h<=16384: fail("Invalid foreground dimensions.")
    return hwnd,pid,exe,app,(left,top,w,h)

def parse_controls(data,bounds):
    left,top,w,h=rectangle(bounds)
    if not 32<=w<=16384 or not 32<=h<=16384: fail("Invalid foreground dimensions.")
    if (not isinstance(data,dict) or set(data)!={"controls","truncated"} or
        type(data["truncated"]) is not bool or not isinstance(data["controls"],list) or
        len(data["controls"])>64):
        fail("Invalid control snapshot.")
    if data["truncated"]:
        fail("Incomplete control snapshot; cannot establish unique selection.")
    controls=[]
    seen=set()
    for row in data["controls"]:
        if not isinstance(row,dict) or set(row)!=FIELDS:
            fail("Invalid control metadata.")
        role,label,ident,enabled=row["role"],row["label"],row["control_id"],row["enabled"]
        if not isinstance(role,str) or role not in ROLES or not label_ok(label) or type(enabled) is not bool:
            fail("Invalid control metadata.")
        x0,y0,x1,y1=rect=rectangle(row["bounds"])
        if not (left<=x0<x1<=left+w and top<=y0<y1<=top+h):
            fail("Control outside verified foreground bounds.")
        if not isinstance(ident,str) or ident!=control_id(role,label,rect) or ident in seen:
            fail("Invalid or duplicate control ID.")
        seen.add(ident)
        controls.append(Control(ident,role,label,enabled,rect))
    return tuple(controls)

def overlaps(a,b):
    ax0,ay0,ax1,ay1=a
    bx0,by0,bx1,by1=b
    return max(ax0,bx0)<min(ax1,bx1) and max(ay0,by0)<min(ay1,by1)

def select(data,bounds,label,role):
    if not label_ok(label) or not isinstance(role,str) or role not in ROLES:
        fail("Choose an exact supported control label and role.")
    controls=parse_controls(data,bounds)
    matches=[x for x in controls if x.label==label and x.role==role]
    if len(matches)!=1: fail("Control missing or ambiguous; no selection.")
    found=matches[0]
    if not found.enabled: fail("Selected control is disabled.")
    if any(x!=found and overlaps(x.bounds,found.bounds) for x in controls):
        fail("Selected control overlaps another observed control.")
    return found

def make_plan(target,data,label,role):
    identity=target_key(target)
    return Plan(identity,select(data,identity[-1],label,role))

def revalidate(plan,target,data):
    # The plan is an engine-owned object, not an authorization or a caller-supplied ID.
    if not isinstance(plan,Plan) or target_key(target)!=plan.target:
        fail("Foreground identity or geometry changed.")
    current=select(data,plan.target[-1],plan.control.label,plan.control.role)
    if current!=plan.control: fail("Selected control identity or bounds changed.")
    return current

def preview(observation,label,role):
    """Select from an already locally approved public observation, never dispatch."""
    if not isinstance(observation,dict) or observation.get("scope")!="FOREGROUND_VISIBLE_CONTROL_LABELS":
        fail("Approved desktop observation required.")
    if (observation.get("read_only") is not True or observation.get("labels_untrusted") is not True or
        observation.get("control_ids_actionable") is not False or
        observation.get("coordinate_space")!="SCREEN_RECTANGLES"):
        fail("Invalid observation contract.")
    if observation.get("status")!="OBSERVED" or not isinstance(observation.get("application"),str):
        fail("No supported controls observed.")
    rows=observation.get("controls")
    if not isinstance(rows,list) or type(observation.get("control_count")) is not int or len(rows)!=observation["control_count"]:
        fail("Invalid observation count.")
    control=select({"controls":rows,"truncated":observation.get("truncated")},observation.get("window_bounds"),label,role)
    return {"status":"PLANNED_ONLY","application":observation["application"],
            "control":{"control_id":control.control_id,"role":control.role,"label":control.label,
                       "bounds":list(control.bounds),"enabled":True},
            "labels_untrusted":True,"execution_authorized":False,"control_ids_actionable":False,
            "requires_fresh_identity_and_local_approval":True}

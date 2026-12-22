"""HS-038 Workshop: scoped file tools and a local-review Python job queue.

This is a cooperative boundary, NOT an OS sandbox. The local runner executes
reviewed Python with the privileges of the Windows account running it.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import stat
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from functools import wraps
from datetime import datetime, timezone
from pathlib import Path

from authorization import authorization_mutex

BUILD = "HS-038"
ROOT = Path(__file__).resolve().parents[1]
MAX_FILE = 128 * 1024
MAX_SNAPSHOT = 48 * 1024
MAX_FILES = 8
MAX_OUTPUT = 16 * 1024
MAX_ENTRIES = 150
SESSION_SECONDS = 900
SESSION_MINUTES = (15, 30, 60, 120)
JOB_SECONDS = 300
RUN_SECONDS = 30
ALLOWED_EXTENSIONS = {".py", ".pyi", ".txt", ".md", ".json", ".toml", ".yaml",
                      ".yml", ".ini", ".cfg", ".html", ".css", ".js", ".ts",
                      ".tsx", ".jsx", ".csv", ".sql", ".xml", ".rs", ".go",
                      ".c", ".h", ".cpp", ".cs", ".java", ".sh", ".ps1"}
SAFE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_. -]{0,79}")
DOS_DEVICES = {"CON", "PRN", "AUX", "NUL", *("COM%d" % i for i in range(1,10)),
               *("LPT%d" % i for i in range(1,10))}
SENSITIVE = re.compile(r"(^|[_. -])(secret[s]?|credential[s]?|password[s]?|token[s]?|"
                       r"api[_-]?key[s]?|private[_-]?key[s]?)([_. -]|$)", re.I)
MUTEX = r"Global\DEEP.Labs.HANDSHAKE.HS038.Workshop"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def dump(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def checked_component(name: str):
    if (not SAFE_NAME.fullmatch(name) or name.endswith((".", " "))
        or name.split(".")[0].rstrip(" ").upper() in DOS_DEVICES
        or SENSITIVE.search(name) or name.lower() in {"__pycache__", "node_modules", "venv"}):
        raise RuntimeError("Unsafe or excluded path component.")


def check_node(p: Path, *, directory=False):
    info = p.lstat()
    if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400):
        raise RuntimeError("Links and reparse points are not permitted.")
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise RuntimeError("Expected a directory.")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise RuntimeError("Expected a regular, single-link file.")
    return info


def ensure_directory(p: Path):
    # Walk each ancestor, including the installation and workspace itself.
    for part in reversed((p, *p.parents)):
        check_node(part, directory=True)


def read_bytes(p: Path, maximum: int) -> bytes:
    ensure_directory(p.parent)
    info = check_node(p)
    if info.st_size > maximum:
        raise RuntimeError("File exceeds the size limit.")
    with p.open("rb") as f:
        data = f.read(maximum + 1)
    if len(data) > maximum:
        raise RuntimeError("File exceeds the size limit.")
    return data


def utf8(data: bytes) -> str:
    value = data.decode("utf-8")
    if any(ord(c) < 32 and c not in "\t\r\n" for c in value):
        raise RuntimeError("Binary/control-character files are excluded.")
    return value


def atomic_file(path: Path, data: bytes):
    ensure_directory(path.parent)
    if path.exists() or path.is_symlink():
        check_node(path)
    temp = path.with_name(".hs-" + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class Workshop:
    def __init__(self, root: Path = ROOT, lock_factory=None):
        self.root = root
        self.config = root / "config"
        self.workspace = root / "development"
        self.private = root / "workshop-private"
        self.jobs = self.private / "jobs"
        self.backups = self.private / "backups"
        self.stop = self.config / "developer.disabled"
        self.grant = self.config / "developer.grant.json"
        self.delay_file = self.config / "action-delay.json"
        self.audit_log = root / "logs" / "workshop.jsonl"
        self.lock_factory = lock_factory or (lambda: authorization_mutex(self.config, name=MUTEX))
        # Install creates these. Do not silently recreate a missing stop or trusted root.
        for directory in (self.config, self.workspace, self.private, self.jobs, self.backups, self.audit_log.parent):
            ensure_directory(directory)

    @contextmanager
    def lock(self):
        with self.lock_factory():
            yield

    def audit(self, action, **metadata):
        ensure_directory(self.audit_log.parent)
        if self.audit_log.exists() or self.audit_log.is_symlink():
            check_node(self.audit_log)
        active = self._state()
        entry = {"timestamp": datetime.now(timezone.utc).isoformat(),
                 "tool": "workshop:" + action, "version": BUILD, "mode": "developer", **metadata}
        if active:
            entry["session_epoch"] = active["epoch"]
        with self.audit_log.open("ab") as f:
            f.write(dump(entry) + b"\n")
            f.flush()
            os.fsync(f.fileno())

    def _state(self):
        if self.stop.exists() or self.stop.is_symlink():
            return None
        try:
            grant = json.loads(read_bytes(self.grant, 2048))
            now = time.time()
            if (grant["mode"] not in ("observe", "develop")
                or not re.fullmatch(r"[0-9a-f]{32}", grant["epoch"])
                or not grant["issued"] <= now < grant["expires"]
                or type(grant["minutes"]) is not int
                or grant["minutes"] not in SESSION_MINUTES
                or grant["expires"] - grant["issued"] != grant["minutes"] * 60):
                return None
            scope = grant["scope"]
            if not isinstance(scope,str) or (not scope and grant["minutes"] != 15):
                return None
            if scope:
                self.resolve(scope,directory=True,enforce_scope=False)
            return grant
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            return None

    def require(self, mode="observe", epoch=None):
        grant = self._state()
        if not grant or (mode == "develop" and grant["mode"] != "develop"):
            raise RuntimeError("Developer Mode disabled, expired, or insufficient. Enable locally.")
        if epoch is not None and epoch != grant["epoch"]:
            raise RuntimeError("Developer authorization changed.")
        return grant

    def local_stop(self):
        # Latch stop before waiting for any in-progress cooperative operation.
        atomic_file(self.stop, b"")
        with self.lock():
            atomic_file(self.stop, b"")
            self.grant.unlink(missing_ok=True)
            self.audit("local_stop")

    def local_enable(self, mode, scope="", minutes=15):
        if mode not in ("observe", "develop"):
            raise RuntimeError("Invalid mode.")
        if type(minutes) is not int or minutes not in SESSION_MINUTES:
            raise RuntimeError("Choose 15, 30, 60 or 120 minutes.")
        if not isinstance(scope,str) or (not scope and minutes != 15):
            raise RuntimeError("Extended sessions require a specific project folder.")
        with self.lock():
            if scope:
                self.resolve(scope,directory=True,enforce_scope=False)
            now = time.time()
            grant = {"mode": mode, "epoch": uuid.uuid4().hex, "scope":scope,
                     "minutes":minutes,"issued": now, "expires": now + minutes*60}
            self.audit("local_enable", permission=mode, selected_scope=scope, minutes=minutes, session_epoch=grant["epoch"])
            atomic_file(self.grant, dump(grant))
            self.stop.unlink(missing_ok=True)
            return grant

    def delay(self):
        try:
            n = json.loads(read_bytes(self.delay_file, 128))["seconds"]
            if type(n) is int and 0 <= n <= 30:
                return n
        except FileNotFoundError:
            return 5
        except (OSError, ValueError, KeyError, RuntimeError):
            pass
        raise RuntimeError("Invalid local countdown setting.")

    def local_delay(self, seconds):
        if type(seconds) is not int or not 0 <= seconds <= 30:
            raise RuntimeError("Delay must be 0 to 30 seconds.")
        with self.lock():
            atomic_file(self.delay_file, dump({"seconds": seconds}))
            self.audit("local_delay", seconds=seconds)

    def status(self):
        with self.lock():
            grant = self._state()
            return {"build": BUILD, "enabled": bool(grant),
                    "mode": grant["mode"] if grant else "disabled",
                    "seconds_remaining": max(0, int(grant["expires"]-time.time())) if grant else 0,
                    "workspace": "HS-038/development", "action_delay_seconds": self.delay(),
                    "project_scope": grant["scope"] if grant else None,
                    "session_minutes": grant["minutes"] if grant else 0,
                    "local_review_required_for_python": True,
                    "arbitrary_shell": False, "os_sandbox": False,
                    "file_size_limit_bytes": MAX_FILE}

    @staticmethod
    def scope_allows(path,scope):
        return not scope or path==scope or path.startswith(scope+"/")

    def effective_directory(self,path):
        grant=self.require()
        return path if path else grant["scope"]

    def resolve(self, relative, *, directory=False, create_parents=False, enforce_scope=True):
        if not isinstance(relative, str) or len(relative) > 240 or "\\" in relative:
            raise RuntimeError("Use relative forward-slash workspace paths.")
        if enforce_scope:
            grant=self.require()
            if directory and not relative:
                relative=grant["scope"]
            if not self.scope_allows(relative,grant["scope"]):
                raise RuntimeError("Path outside locally authorized project.")
        ensure_directory(self.workspace)
        if relative == "" and directory:
            return self.workspace
        parts = relative.split("/")
        for part in parts:
            checked_component(part)
        if not directory and Path(parts[-1]).suffix.lower() not in ALLOWED_EXTENSIONS:
            raise RuntimeError("File extension is not allowed.")
        p = self.workspace
        for i, part in enumerate(parts):
            p = p / part
            is_dir = directory or i < len(parts)-1
            if p.exists() or p.is_symlink():
                check_node(p, directory=is_dir)
            elif is_dir:
                if create_parents:
                    p.mkdir()
                    check_node(p, directory=True)
                else:
                    raise RuntimeError("Directory not found.")
        return p

    def _read(self, relative):
        path = self.resolve(relative)
        data = read_bytes(path, MAX_FILE)
        return data, utf8(data)

    def read(self, relative):
        with self.lock():
            self.require()
            data, value = self._read(relative)
            self.audit("read", path=relative, sha256=sha(data))
            return {"path": relative, "text": value, "sha256": sha(data), "bytes": len(data)}

    def list(self, relative="", recursive=False):
        with self.lock():
            self.require()
            root = self.resolve(relative, directory=True)
            entries = []
            visited = 0
            truncated = False
            pending = [root]
            while pending and not truncated:
                current = pending.pop(0)
                for p in current.iterdir():
                    visited += 1
                    if visited > 2500 or len(entries) >= MAX_ENTRIES:
                        truncated = True
                        break
                    try:
                        checked_component(p.name)
                        if p.is_dir():
                            check_node(p, directory=True)
                            entries.append({"path": p.relative_to(self.workspace).as_posix(), "kind":"directory"})
                            if recursive:
                                pending.append(p)
                        elif p.suffix.lower() in ALLOWED_EXTENSIONS:
                            info = check_node(p)
                            entries.append({"path": p.relative_to(self.workspace).as_posix(), "kind":"file", "bytes": info.st_size})
                    except (OSError, RuntimeError):
                        continue
            self.audit("list", path=relative, count=len(entries))
            return {"entries": sorted(entries,key=lambda x:x["path"]), "truncated":truncated}

    def search(self, query, relative=""):
        if not isinstance(query,str) or not 1 <= len(query) <= 200:
            raise RuntimeError("Search requires 1 to 200 characters.")
        with self.lock():
            self.require()
            root = self.resolve(relative, directory=True)
            matches, pending = [], [root]
            scanned, visited, total = 0, 0, 0
            truncated = False
            while pending and not truncated:
                for p in pending.pop(0).iterdir():
                    visited += 1
                    if visited > 2500 or scanned >= 150 or total >= 2*1024*1024 or len(matches)>=100:
                        truncated = True
                        break
                    try:
                        checked_component(p.name)
                        if p.is_dir():
                            check_node(p, directory=True)
                            pending.append(p)
                            continue
                        if p.suffix.lower() not in ALLOWED_EXTENSIONS:
                            continue
                        rel=p.relative_to(self.workspace).as_posix()
                        data, content=self._read(rel)
                        scanned+=1
                        total+=len(data)
                        for i,line in enumerate(content.splitlines(),1):
                            if query.casefold() in line.casefold() or query.casefold() in p.name.casefold():
                                matches.append({"path":rel,"line":i,"text":line[:300]})
                                if len(matches)>=100:
                                    truncated=True
                                    break
                    except (OSError, UnicodeError, RuntimeError):
                        continue
                    if truncated:
                        break
            self.audit("search", path=relative, count=len(matches))
            return {"matches":matches,"truncated":truncated,"files_scanned":scanned}

    def _write(self, relative, data, expected):
        if len(data)>MAX_FILE:
            raise RuntimeError("File exceeds the size limit.")
        utf8(data)
        path=self.resolve(relative,create_parents=True)
        old=None
        if path.exists() or path.is_symlink():
            old=read_bytes(path,MAX_FILE)
            utf8(old)
        actual=sha(old) if old is not None else "NEW"
        if expected!=actual:
            raise RuntimeError("File changed or expected SHA-256 is wrong; read again.")
        backup=None
        if old is not None:
            backup=uuid.uuid4().hex
            atomic_file(self.backups/(backup+".json"),dump({"path":relative,"sha256":actual,"text":utf8(old)}))
        self.require("develop")
        # Catch ordinary edits made by a local editor since we read the file.
        current=sha(read_bytes(path,MAX_FILE)) if path.exists() or path.is_symlink() else "NEW"
        if current!=actual:
            raise RuntimeError("File changed during the operation; read again.")
        self.audit("write_intent",path=relative,before=actual,after=sha(data),backup_id=backup)
        atomic_file(path,data)
        if read_bytes(path,MAX_FILE)!=data:
            raise RuntimeError("Write readback did not match.")
        self.audit("write_verified",path=relative,sha256=sha(data),backup_id=backup)
        return {"path":relative,"sha256":sha(data),"bytes":len(data),"backup_id":backup,"verified":True}

    def write(self, relative, text, expected_sha256):
        if not isinstance(text,str):
            raise RuntimeError("Expected UTF-8 source text.")
        with self.lock():
            self.require("develop")
            return self._write(relative,text.encode("utf-8"),expected_sha256)

    def patch(self, relative, old_text, new_text, expected_sha256):
        if not isinstance(old_text,str) or not old_text or not isinstance(new_text,str):
            raise RuntimeError("Patch requires a nonempty old text and new text.")
        with self.lock():
            self.require("develop")
            original,text=self._read(relative)
            if sha(original)!=expected_sha256 or text.count(old_text)!=1:
                raise RuntimeError("Patch must match exactly once against the expected SHA-256.")
            return self._write(relative,text.replace(old_text,new_text,1).encode("utf-8"),expected_sha256)

    def restore(self, relative, backup_id, expected_sha256):
        if not re.fullmatch(r"[0-9a-f]{32}",backup_id):
            raise RuntimeError("Invalid backup ID.")
        with self.lock():
            self.require("develop")
            self.resolve(relative)
            backup=json.loads(read_bytes(self.backups/(backup_id+".json"),MAX_FILE*6+4096))
            data=backup["text"].encode("utf-8")
            if backup["path"]!=relative or backup["sha256"]!=sha(data):
                raise RuntimeError("Backup does not match this path or its checksum.")
            return self._write(relative,data,expected_sha256)

    def syntax(self, relative):
        with self.lock():
            self.require()
            if not relative.lower().endswith(".py"):
                raise RuntimeError("Syntax check only supports Python source.")
            data, value=self._read(relative)
            try:
                compile(value,relative,"exec",dont_inherit=True)
                reply={"ok":True}
            except SyntaxError as e:
                reply={"ok":False,"line":e.lineno,"column":e.offset,"message":e.msg}
            self.audit("syntax",path=relative,ok=reply["ok"])
            return {"path":relative,"sha256":sha(data),**reply}

    def _job_path(self, job_id):
        if not re.fullmatch(r"[0-9a-f]{32}",job_id):
            raise RuntimeError("Invalid job ID.")
        return self.jobs/(job_id+".json")

    def _load_job(self, job_id):
        record=json.loads(read_bytes(self._job_path(job_id), MAX_SNAPSHOT*6+MAX_OUTPUT*6+16384))
        if record["id"]!=job_id or sha(dump(record["snapshot"]))!=record["sha256"]:
            raise RuntimeError("Job snapshot integrity check failed.")
        return record

    def _save_job(self, record):
        atomic_file(self._job_path(record["id"]),dump(record))

    def _snapshot(self, entry, files, grant):
        if not isinstance(files,list) or len(files)>MAX_FILES-1:
            raise RuntimeError("Include at most seven additional Python files.")
        paths=[entry,*files]
        if not all(isinstance(x,str) and x.lower().endswith(".py") for x in paths):
            raise RuntimeError("Only explicit Python source files are supported.")
        if len(set(x.casefold() for x in paths))!=len(paths):
            raise RuntimeError("Duplicate snapshot path.")
        sources={}
        size=0
        for relative in paths:
            self.require(epoch=grant["epoch"])
            data,value=self._read(relative)
            size+=len(data)
            if size>MAX_SNAPSHOT:
                raise RuntimeError("Job source snapshot exceeds 48 KiB.")
            sources[relative]=value
        self.require(epoch=grant["epoch"])
        return {"entry":entry,"sources":sources},size

    def _check_snapshot(self, snapshot, size):
        checks=[]
        for path,source in snapshot["sources"].items():
            result={"path":path,"sha256":sha(source.encode("utf-8"))}
            try:
                compile(source,path,"exec",dont_inherit=True)
                result["ok"]=True
            except SyntaxError as exc:
                result.update(ok=False,line=exc.lineno,column=exc.offset,message=exc.msg)
            checks.append(result)
        return {"entry":snapshot["entry"],"ok":all(x["ok"] for x in checks),
                "sha256":sha(dump(snapshot)),"bytes":size,"files":checks,
                "queued":False,"executed":False}

    def preflight_python(self, entry, files):
        with self.lock():
            grant=self.require()
            snapshot,size=self._snapshot(entry,files,grant)
            result=self._check_snapshot(snapshot,size)
            self.require(epoch=grant["epoch"])
            self.audit("python_preflight",sha256=result["sha256"],ok=result["ok"])
            return result

    def queue(self, entry, files, expected_snapshot_sha256=""):
        with self.lock():
            grant=self.require("develop")
            count=0
            for p in self.jobs.glob("*.json"):
                if count>=20:
                    raise RuntimeError("Job history limit reached; archive jobs locally when stopped.")
                count+=1
            snapshot,size=self._snapshot(entry,files,grant)
            snapshot_sha=sha(dump(snapshot))
            if expected_snapshot_sha256:
                if expected_snapshot_sha256!=snapshot_sha:
                    raise RuntimeError("Snapshot changed since preflight; preflight again.")
                if not self._check_snapshot(snapshot,size)["ok"]:
                    raise RuntimeError("Snapshot preflight has syntax errors.")
            record={"id":uuid.uuid4().hex,"epoch":grant["epoch"],"created":time.time(),
                    "status":"PENDING_LOCAL_REVIEW","snapshot":snapshot,"sha256":snapshot_sha}
            self.require("develop",grant["epoch"])
            self.audit("queue",job_id=record["id"],sha256=record["sha256"])
            self._save_job(record)
            return {"job_id":record["id"],"status":record["status"],"sha256":record["sha256"],
                    "instruction":"Local operator must review and type RUN plus the displayed hash in Workshop."}

    def job_status(self, job_id):
        with self.lock():
            grant=self.require()
            r=self._load_job(job_id)
            if grant["scope"] and (r["epoch"]!=grant["epoch"] or
                    not all(self.scope_allows(path,grant["scope"]) for path in r["snapshot"]["sources"])):
                raise RuntimeError("Job outside current authorized project session.")
            status=r["status"]
            if status in {"PENDING_LOCAL_REVIEW","RUNNING"}:
                g=self._state()
                age_limit=JOB_SECONDS+RUN_SECONDS+30 if status=="RUNNING" else JOB_SECONDS
                if not g or g["epoch"]!=r["epoch"] or time.time()-r["created"]>=age_limit:
                    status="UNKNOWN_INTERRUPTED" if status=="RUNNING" else "EXPIRED"
            return {"job_id":job_id,"sha256":r["sha256"],"status":status,
                    "result":r.get("result") if status in {"COMPLETED","STOPPED","FAILED"} else None}

    def pending(self):
        with self.lock():
            grant=self.require("develop")
            result=[]
            for p in self.jobs.glob("*.json"):
                try:
                    r=self._load_job(p.stem)
                    if (r["status"]=="PENDING_LOCAL_REVIEW" and r["epoch"]==grant["epoch"]
                        and 0<=time.time()-r["created"]<JOB_SECONDS):
                        result.append({"id":r["id"],"entry":r["snapshot"]["entry"],"sha256":r["sha256"]})
                except (OSError,RuntimeError,ValueError,KeyError):
                    continue
            return result

    def _pending_job(self,job_id):
        record=self._load_job(job_id)
        self.require("develop",record["epoch"])
        if record["status"]!="PENDING_LOCAL_REVIEW" or not 0<=time.time()-record["created"]<JOB_SECONDS:
            raise RuntimeError("Job is no longer pending.")
        return record

    def review(self,job_id):
        with self.lock():
            record=self._pending_job(job_id)
        print("\nReview the complete immutable source snapshot below.")
        print("Python runs as your Windows user, NOT in an OS sandbox.")
        print("It could access your files/network. Only approve code you trust.")
        print("Output is returned to the connected assistant. No credentials supplied to child.")
        print("Entry:",record["snapshot"]["entry"],"SHA-256:",record["sha256"])
        for name,source in record["snapshot"]["sources"].items():
            print("\n---", name, "---")
            for i,line in enumerate(source.splitlines(keepends=True),1):
                print(f"{i:4} | {ascii(line)}")
        answer=input("\nType RUN "+record["sha256"][:12]+" to execute; anything else rejects: ").strip()
        with self.lock():
            current=self._pending_job(job_id)
            if current["sha256"]!=record["sha256"]:
                raise RuntimeError("Job changed after review.")
            if answer!="RUN "+record["sha256"][:12]:
                current["status"]="REJECTED"
                self.audit("local_reject",job_id=job_id)
                self._save_job(current)
                return
            # Consume approval before delay or process creation.
            current["status"]="RUNNING"
            self.audit("local_approve",job_id=job_id,sha256=current["sha256"])
            self._save_job(current)
        try:
            wait=self.delay()
            for remaining in range(wait,0,-1):
                print(f"Running in {remaining}s (Ctrl+C cancels)",flush=True)
                for _ in range(10):
                    self.require("develop",current["epoch"])
                    time.sleep(.1)
            self.require("develop",current["epoch"])
            result=run_reviewed(self,current)
            state="STOPPED" if result["stopped"] else "COMPLETED"
        except (Exception,KeyboardInterrupt) as exc:
            state="STOPPED" if self._state() is None or isinstance(exc,KeyboardInterrupt) else "FAILED"
            result={"message":"Execution stopped or unavailable: "+type(exc).__name__}
        with self.lock():
            current["status"]=state
            current["result"]=result
            self._save_job(current)
            self.audit("execution_finished",job_id=job_id,status=state)
        print(state, json.dumps(result,ensure_ascii=True))

    def recent(self):
        with self.lock():
            grant=self.require()
            try:
                check_node(self.audit_log)
                with self.audit_log.open("rb") as f:
                    f.seek(max(0,f.seek(0,os.SEEK_END)-32768))
                    rows=f.read().splitlines()[-30:]
            except FileNotFoundError:
                rows=[]
            result=[]
            for line in rows:
                try:
                    event=json.loads(line)
                    if grant["scope"] and event.get("session_epoch")!=grant["epoch"]:
                        continue
                    event.pop("session_epoch",None)
                    result.append(event)
                except (ValueError,AttributeError): pass
            return {"events":result}


def run_reviewed(workshop, record):
    """Local-only runner; the MCP process never spawns executable user code."""
    if os.name!="nt":
        raise RuntimeError("Execution requires the Windows local operator.")
    if ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Do not run Workshop elevated.")
    import win32api
    import win32con
    import win32job
    with tempfile.TemporaryDirectory(prefix="reviewed-",dir=workshop.private) as tmp:
        base=Path(tmp)
        for rel,value in record["snapshot"]["sources"].items():
            # Snapshot paths were validated when queued; validate again.
            for part in rel.split("/"):
                checked_component(part)
            p=base.joinpath(*rel.split("/"))
            p.parent.mkdir(parents=True,exist_ok=True)
            atomic_file(p,value.encode("utf-8"))
        entry=base.joinpath(*record["snapshot"]["entry"].split("/"))
        env={k:v for k,v in os.environ.items() if k.upper() in
             {"SYSTEMROOT","WINDIR","TEMP","TMP","SYSTEMDRIVE","NUMBER_OF_PROCESSORS","PROCESSOR_ARCHITECTURE"}}
        env["PATH"]=str(Path(os.environ["SystemRoot"])/"System32")
        env["PYTHONUTF8"]="1"
        job=win32job.CreateJobObject(None,"")
        proc=None
        reader=None
        output=bytearray()
        overflowing=threading.Event()
        stopped=False
        reason=None
        try:
            limits=win32job.QueryInformationJobObject(job,win32job.JobObjectExtendedLimitInformation)
            limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(job,win32job.JobObjectExtendedLimitInformation,limits)
            # Child waits for a gate before executing snapshot code. Assign job before opening gate.
            proc=subprocess.Popen([sys.executable,"-I","-B",str(Path(__file__).with_name("review_worker.py")),str(base),str(entry)],
                cwd=base,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                shell=False,creationflags=subprocess.CREATE_NO_WINDOW)
            handle=win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE,False,proc.pid)
            try: win32job.AssignProcessToJobObject(job,handle)
            finally: handle.Close()
            def drain():
                while True:
                    data=proc.stdout.read(4096)
                    if not data: break
                    allowed=MAX_OUTPUT-len(output)
                    output.extend(data[:max(0,allowed)])
                    if len(data)>allowed: overflowing.set()
            reader=threading.Thread(target=drain,daemon=True)
            reader.start()
            with workshop.lock():
                workshop.require("develop",record["epoch"])
                proc.stdin.write(b"RUN\n")
                proc.stdin.flush()
                proc.stdin.close()
            start=time.monotonic()
            while proc.poll() is None:
                try: workshop.require("develop",record["epoch"])
                except RuntimeError:
                    stopped,reason=True,"authorization revoked or expired"
                    break
                if overflowing.is_set():
                    stopped,reason=True,"output limit"
                    break
                if time.monotonic()-start>=RUN_SECONDS:
                    stopped,reason=True,"time limit"
                    break
                time.sleep(.1)
        finally:
            # Closing the job kills children too; kill the gate process if assignment failed.
            try:
                job.Close()
            finally:
                if proc is not None:
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait(timeout=5)
                    if reader: reader.join(timeout=5)
                    if proc.stdout: proc.stdout.close()
                    if proc.stdin and not proc.stdin.closed: proc.stdin.close()
        return {"exit_code":proc.returncode,"output":bytes(output).decode("utf-8",errors="replace"),
                "output_truncated":overflowing.is_set(),"stopped":stopped,"reason":reason}


def register(mcp, workshop):
    def trace(fn):
        @wraps(fn)
        def call(*args,**kwargs):
            with workshop.lock():
                workshop.audit("tool_requested",operation=fn.__name__)
            try:
                return fn(*args,**kwargs)
            except Exception as exc:
                with workshop.lock():
                    workshop.audit("tool_refused",operation=fn.__name__,error_type=type(exc).__name__)
                raise
        return call

    @mcp.tool()
    @trace
    def developer_status() -> dict:
        """Check local Workshop permission and expiry; never grants access."""
        return workshop.status()

    @mcp.tool()
    @trace
    def developer_list(path: str="", recursive: bool=False) -> dict:
        """List allowed source files in the locally authorized development workspace."""
        return workshop.list(path,recursive)

    @mcp.tool()
    @trace
    def developer_read(path: str) -> dict:
        """Read UTF-8 source and SHA-256 within the development workspace."""
        return workshop.read(path)

    @mcp.tool()
    @trace
    def developer_search(query: str, path: str="") -> dict:
        """Bounded literal search of allowed source files and filenames."""
        return workshop.search(query,path)

    @mcp.tool()
    @trace
    def developer_write(path: str, text: str, expected_sha256: str) -> dict:
        """Create with expected_sha256 NEW, or replace exact read SHA-256; backs up original."""
        return workshop.write(path,text,expected_sha256)

    @mcp.tool()
    @trace
    def developer_patch(path: str, old_text: str, new_text: str, expected_sha256: str) -> dict:
        """Replace one exact occurrence in a source file, with SHA-256 and backup."""
        return workshop.patch(path,old_text,new_text,expected_sha256)

    @mcp.tool()
    @trace
    def developer_preview_patch(path: str, old_text: str, new_text: str, expected_sha256: str) -> dict:
        """Preview one exact source edit with current and proposed hashes; never writes."""
        from patch_preview import preview_patch
        with workshop.lock():
            workshop.require()
            data, source = workshop._read(path)
            result = preview_patch(path, source, old_text, new_text, expected_sha256)
            workshop.audit("preview_patch", path=path, before=sha(data),
                           after=result["proposed_sha256"], truncated=result["diff_truncated"])
            return result

    @mcp.tool()
    @trace
    def developer_project_manifest(path: str="") -> dict:
        """Fingerprint eligible source files in a bounded project directory; no writes."""
        from project_manifest import collect
        with workshop.lock():
            return collect(workshop,workshop.effective_directory(path))

    @mcp.tool()
    @trace
    def developer_project_compare(path: str, baseline: dict[str,str]) -> dict:
        """Compare current source hashes with a supplied project manifest; no writes."""
        from project_manifest import collect, compare
        with workshop.lock():
            grant=workshop.require()
            path=workshop.effective_directory(path)
            current=collect(workshop,path)
            result=compare(path,baseline,current["files"])
            workshop.require(epoch=grant["epoch"])
            workshop.audit("project_compare",path=path,
                           added=len(result["added"]),removed=len(result["removed"]),
                           modified=len(result["modified"]))
            return result

    @mcp.tool()
    @trace
    def developer_restore(path: str, backup_id: str, expected_sha256: str) -> dict:
        """Restore a matching file backup against the current SHA-256."""
        return workshop.restore(path,backup_id,expected_sha256)

    @mcp.tool()
    @trace
    def developer_check_python(path: str) -> dict:
        """Compile Python source for syntax diagnostics without executing it."""
        return workshop.syntax(path)

    @mcp.tool()
    @trace
    def developer_python_preflight(entry: str, files: list[str]) -> dict:
        """Check exact Python job source syntax and snapshot hash without queueing or executing."""
        return workshop.preflight_python(entry,files)

    @mcp.tool()
    @trace
    def developer_queue_python(entry: str, files: list[str], expected_snapshot_sha256: str="") -> dict:
        """Request locally reviewed immutable Python execution; optionally require a successful exact preflight."""
        return workshop.queue(entry,files,expected_snapshot_sha256)

    @mcp.tool()
    @trace
    def developer_job_status(job_id: str) -> dict:
        """Check local-review job status and retrieve its bounded approved output."""
        return workshop.job_status(job_id)

    @mcp.tool()
    @trace
    def developer_audit() -> dict:
        """Show recent Workshop audit events, not source content."""
        return workshop.recent()


def console(workshop):
    print(".DEEP LABS | HS-038 THE WORKSHOP")
    print("Development workspace:",workshop.workspace)
    print("Commands: observe, develop, status, review JOB_ID, jobs, delay N, stop, quit")
    print("Default observe/develop: entire development workspace, 15 minutes.")
    print("Extended session: develop PROJECT MINUTES (15, 30, 60, 120).")
    print("Use an existing project folder. Quit revokes the session.")
    print("Project scope protects file tools, not the Windows privileges of reviewed Python.")
    try:
        while True:
            try:
                parts=shlex.split(input("Workshop> ").strip())
                if not parts: continue
                if parts==["quit"]: break
                if parts==["status"]: print(json.dumps(workshop.status(),indent=2))
                elif parts[0] in ("observe","develop") and len(parts) in (1,3):
                    scope=parts[1] if len(parts)==3 else ""
                    minutes=int(parts[2]) if len(parts)==3 else 15
                    if minutes not in SESSION_MINUTES:
                        raise RuntimeError("Choose 15, 30, 60 or 120 minutes.")
                    if scope:
                        workshop.resolve(scope,directory=True,enforce_scope=False)
                    if not scope and minutes!=15:
                        raise RuntimeError("Extended sessions require a project folder.")
                    print("Authorize "+("read AND edit" if parts[0]=="develop" else "read")+
                          " for "+str(minutes)+" minutes in "+(scope or "entire development workspace")+".")
                    print("Each Python job still requires individual source review and approval.")
                    if input("Type ENABLE to grant: ")=="ENABLE":
                        workshop.local_enable(parts[0],scope,minutes)
                        print("Enabled:",parts[0],scope or "(workspace)",minutes,"minutes")
                elif parts==["stop"]:
                    workshop.local_stop()
                    print("Developer stop asserted.")
                elif parts==["jobs"]:
                    for r in workshop.pending(): print(r["id"],r["entry"],r["sha256"])
                elif len(parts)==2 and parts[0]=="review": workshop.review(parts[1])
                elif len(parts)==2 and parts[0]=="delay":
                    workshop.local_delay(int(parts[1]))
                    print("Delay:",workshop.delay())
                else: print("Unknown command. Use status, observe, develop, jobs, review JOB_ID, delay N, stop, quit.")
            except (RuntimeError,OSError,ValueError,KeyError) as exc:
                print("Refused:",str(exc))
    except (EOFError,KeyboardInterrupt): pass
    finally:
        workshop.local_stop()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--stop",action="store_true")
    args=parser.parse_args()
    if os.name!="nt" or not sys.stdin.isatty() and not args.stop:
        sys.exit("Use the local Windows console.")
    workshop=Workshop()
    if args.stop:
        workshop.local_stop()
        print("Developer stop asserted.")
    else:
        console(workshop)

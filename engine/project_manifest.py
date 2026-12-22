"""HS-027: scoped source fingerprints and project-level change comparison."""
import hashlib
import json
import re

MAX_FILES = 150
MAX_TOTAL_BYTES = 4 * 1024 * 1024
SAFE_PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_. -]{0,79}(?:/[A-Za-z0-9_][A-Za-z0-9_. -]{0,79})*")
HEX = re.compile(r"[0-9a-f]{64}")


def validate_manifest(root, files):
    if not isinstance(files, dict) or len(files) > MAX_FILES:
        raise RuntimeError("Manifest must contain at most 150 source files.")
    prefix = root + "/" if root else ""
    for path, digest in files.items():
        if (not isinstance(path, str) or len(path) > 240
                or not SAFE_PATH.fullmatch(path) or not path.startswith(prefix)
                or any(part.endswith((".", " ")) for part in path.split("/"))
                or not isinstance(digest, str) or not HEX.fullmatch(digest)):
            raise RuntimeError("Invalid or out-of-project manifest entry.")
    return dict(sorted(files.items()))


def fingerprint(root, files):
    checked = validate_manifest(root, files)
    data = json.dumps({"root":root,"files":checked}, sort_keys=True,
                      separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return hashlib.sha256(data).hexdigest()


def compare(root, baseline, current):
    old = validate_manifest(root, baseline)
    new = validate_manifest(root, current)
    common = old.keys() & new.keys()
    return {"root":root,
            "baseline_sha256":fingerprint(root, old),
            "current_sha256":fingerprint(root, new),
            "added":sorted(new.keys()-old.keys()),
            "removed":sorted(old.keys()-new.keys()),
            "modified":sorted(p for p in common if old[p]!=new[p]),
            "unchanged":sum(old[p]==new[p] for p in common),
            "written":False}


def collect(workshop, root):
    """Hash eligible UTF-8 sources through the existing Workshop path boundary."""
    with workshop.lock():
        grant = workshop.require()
        listing = workshop.list(root, True)
        if listing["truncated"]:
            raise RuntimeError("Project listing exceeds limits; choose a smaller directory.")
        files = {}
        total = 0
        for entry in listing["entries"]:
            if entry["kind"] != "file":
                continue
            workshop.require(epoch=grant["epoch"])
            if len(files)>=MAX_FILES or total+entry["bytes"]>MAX_TOTAL_BYTES:
                raise RuntimeError("Project snapshot exceeds limits; choose a smaller directory.")
            raw, _ = workshop._read(entry["path"])
            if len(raw)!=entry["bytes"]:
                raise RuntimeError("Project file changed during collection; retry.")
            total += len(raw)
            if total>MAX_TOTAL_BYTES:
                raise RuntimeError("Project snapshot exceeds byte budget.")
            files[entry["path"]] = hashlib.sha256(raw).hexdigest()
        workshop.require(epoch=grant["epoch"])
        result={"root":root,"files":validate_manifest(root,files),
                "sha256":fingerprint(root,files),"file_count":len(files),
                "bytes":total,"scope":"eligible_utf8_source_files_only",
                "atomic_os_snapshot":False,"written":False}
        workshop.audit("project_manifest",path=root,sha256=result["sha256"],count=len(files))
        return result

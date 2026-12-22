"""HS-026: bounded read-only patch preview, with exact hash preconditions."""
import hashlib
import difflib

MAX_BYTES = 128 * 1024
MAX_DIFF_CHARS = 8000
MAX_DIFF_LINES = 160
MAX_SOURCE_LINES = 2000


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def preview_patch(path, source, old_text, new_text, expected_sha256):
    """Compute the proposed edit without touching the filesystem."""
    if not isinstance(old_text, str) or not old_text or not isinstance(new_text, str):
        raise RuntimeError("Patch requires a nonempty old text and new text.")
    actual = digest(source)
    if actual != expected_sha256 or source.count(old_text) != 1:
        raise RuntimeError("Patch must match exactly once against the expected SHA-256.")
    candidate = source.replace(old_text, new_text, 1)
    data = candidate.encode("utf-8")
    if len(data) > MAX_BYTES:
        raise RuntimeError("File exceeds the size limit.")
    if any(ord(c) < 32 and c not in "\t\r\n" for c in candidate):
        raise RuntimeError("Binary/control-character files are excluded.")
    old_lines = source.splitlines(keepends=True)
    new_lines = candidate.splitlines(keepends=True)
    chunks = []
    length = 0
    truncated = False
    if max(len(old_lines), len(new_lines)) > MAX_SOURCE_LINES:
        truncated = True
    else:
        for line in difflib.unified_diff(old_lines, new_lines,
                                        fromfile=path+" (current)",
                                        tofile=path+" (proposed)", n=3):
            if not line.endswith("\n"):
                line += "\n"
            if len(chunks) >= MAX_DIFF_LINES or length + len(line) > MAX_DIFF_CHARS:
                truncated = True
                break
            chunks.append(line)
            length += len(line)
    return {"path":path, "current_sha256":actual,
            "proposed_sha256":digest(candidate), "proposed_bytes":len(data),
            "diff":"".join(chunks), "diff_truncated":truncated,
            "changed":source!=candidate, "written":False}

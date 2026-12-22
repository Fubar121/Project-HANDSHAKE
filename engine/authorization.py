"""HS-015: cooperative Windows cross-process authorization primitives.

Not a boundary against arbitrary programs running as the same Windows user.
No MCP tools, UI actions or network operations are defined in this module.
"""
import ctypes
from ctypes import wintypes
from contextlib import contextmanager
import os
import re
import uuid

MUTEX_NAME = r"Global\DEEP.Labs.HANDSHAKE.HS015"
TIMEOUT_MS = 2000

def read_epoch(path):
    try:
        value = path.read_text(encoding="ascii")
    except FileNotFoundError:
        return "initial"
    except (OSError, UnicodeError) as exc:
        raise RuntimeError("Authorization generation unreadable.") from exc
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise RuntimeError("Authorization generation invalid.")
    return value

def rotate_epoch(path):
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="ascii") as stream:
            stream.write(uuid.uuid4().hex)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)

@contextmanager
def authorization_mutex(config, name=MUTEX_NAME, timeout_ms=TIMEOUT_MS):
    if os.name != "nt":
        raise RuntimeError("Windows authorization mutex unavailable.")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    create.restype = wintypes.HANDLE
    wait = kernel.WaitForSingleObject
    wait.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    wait.restype = wintypes.DWORD
    release = kernel.ReleaseMutex
    release.argtypes = [wintypes.HANDLE]
    release.restype = wintypes.BOOL
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    handle = create(None, False, name)
    if not handle:
        raise RuntimeError("Authorization mutex unavailable.")
    acquired = False
    try:
        result = wait(handle, timeout_ms)
        if result == 0x80:
            acquired = True
            # The previous owner may have died with partially updated state.
            # Latch stops and deny; a local operator must explicitly reset.
            for filename in ("hands.disabled", "vision.disabled", "developer.disabled"):
                (config / filename).touch(exist_ok=True)
            for grant in ("hands.armed", "hands.session.json", "vision.session.json", "developer.grant.json"):
                (config / grant).unlink(missing_ok=True)
            raise RuntimeError("Authorization mutex abandoned; local stop asserted.")
        if result != 0:
            raise RuntimeError("Authorization mutex acquisition failed or timed out.")
        acquired = True
        yield
    finally:
        try:
            if acquired and not release(handle):
                raise RuntimeError("Authorization mutex release failed.")
        finally:
            close(handle)

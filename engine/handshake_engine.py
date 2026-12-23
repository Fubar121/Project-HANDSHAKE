"""HS-038 Freefall MCP engine entrypoint."""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from mcp.server.fastmcp import FastMCP

import desktop_tools
import power_tools
import win32_native as w32
from developer_mode import Workshop, register as register_workshop
from session_auth import SessionAuth
from voice_control import VoiceAuth, list_capture_devices

VERSION = "0.7.0-freefall"
AUTHORIZATION_BUILD = "HS-038-FREEFALL"
ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / "workspace"
CONFIG = ROOT / "config"
LOG = ROOT / "logs" / "audit.jsonl"

WORKSPACE.mkdir(parents=True, exist_ok=True)
LOG.parent.mkdir(parents=True, exist_ok=True)

mcp = FastMCP("HANDSHAKE")
AUTH = SessionAuth(CONFIG)
VOICE_AUTH = VoiceAuth(CONFIG)
WORKSHOP = Workshop(ROOT)


def audit(tool: str, detail: dict | None = None):
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "tool": tool,
        "version": VERSION,
        "mode": "freefall",
    }
    if detail is not None:
        entry["detail"] = detail
    with LOG.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry) + "\n")


def _gb(value: int) -> float:
    return round(value / (1024 ** 3), 2)


@mcp.tool()
def handshake_ping() -> dict:
    """Verify the HANDSHAKE Freefall engine is responding."""
    audit("handshake_ping")
    return {
        "project": "HANDSHAKE",
        "brand": ".DEEP Labs",
        "version": VERSION,
        "status": "ONLINE",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@mcp.tool()
def system_info() -> dict:
    """Return non-sensitive Windows system information."""
    audit("system_info")
    return {
        "os": platform.system(),
        "release": platform.release(),
        "os_version": platform.version(),
        "architecture": platform.machine(),
        "processor": platform.processor(),
        "logical_processors": os.cpu_count(),
        "python": platform.python_version(),
    }


@mcp.tool()
def system_health() -> dict:
    """Return memory, workspace disk usage, and system uptime."""
    audit("system_health")
    memory = w32.MemoryStatus()
    memory.dwLength = ctypes.sizeof(memory)
    if not w32.KERNEL32.GlobalMemoryStatusEx(ctypes.byref(memory)):
        raise ctypes.WinError(ctypes.get_last_error())
    uptime = w32.KERNEL32.GetTickCount64() // 1000
    disk = shutil.disk_usage(WORKSPACE)
    return {
        "memory": {
            "total_gb": _gb(memory.ullTotalPhys),
            "available_gb": _gb(memory.ullAvailPhys),
            "used_percent": memory.dwMemoryLoad,
        },
        "disk": {
            "total_gb": _gb(disk.total),
            "used_gb": _gb(disk.used),
            "free_gb": _gb(disk.free),
            "used_percent": round(disk.used / disk.total * 100, 1),
        },
        "uptime_seconds": uptime,
        "uptime_hours": round(uptime / 3600, 2),
    }


@mcp.tool()
def workspace_status() -> dict:
    """Report the dedicated HANDSHAKE workspace status."""
    audit("workspace_status")
    entries = list(WORKSPACE.iterdir())
    return {
        "workspace": f"{ROOT.name}/workspace",
        "available": WORKSPACE.is_dir(),
        "entries": len(entries),
        "files": sum(p.is_file() for p in entries),
        "directories": sum(p.is_dir() for p in entries),
    }


@mcp.tool()
def engine_status() -> dict:
    """Report HANDSHAKE Freefall session state, permissions, and capabilities."""
    audit("engine_status")
    workshop_status = WORKSHOP.status()
    sessions = AUTH.summary()
    voice_status = VOICE_AUTH.summary()
    mic_status = list_capture_devices()
    return {
        "version": VERSION,
        "mode": "FREEFALL_SESSION",
        "authorization_build": AUTHORIZATION_BUILD,
        "sessions": sessions,
        "voice": {**voice_status, **mic_status},
        "workshop": workshop_status,
        "audit_logging": True,
        "system_information": True,
        "shell_execution": False,
        "os_sandbox": False,
        "capabilities": {
            "session_based_grants": True,
            "emergency_stop_chute": True,
            "cross_process_mutex": True,
            "persistent_revocation": True,
            "semantic_click": True,
            "coordinate_click": True,
            "unicode_typing": True,
            "hotkeys": True,
            "scroll": True,
            "window_management": True,
            "allowlisted_application_launch": True,
            "multi_monitor_capture": True,
            "clipboard_access": True,
            "focus_theft_detection": True,
            "bounded_focus_recovery": True,
            "voice_push_to_talk": True,
            "voice_wake_word": True,
            "voice_workflow_dispatch": True,
            "confirm_before_send_rail": True,
            "hardware_kill_hotkey": True,
            "web_search_and_fetch": True,
            "message_drafts": True,
            "local_file_search": True,
            "media_controls": True,
            "screen_capture": sessions["vision_enabled"],
            "hands_active": sessions["hands_enabled"],
            "hands_disabled": sessions["hands_disabled"],
            "vision_disabled": sessions["vision_disabled"],
            "scoped_developer_mode": True,
            "local_review_python_queue": True,
            "remote_file_writes": workshop_status["mode"] == "develop",
            "shell_execution": False,
            "os_sandbox": False,
        },
    }


desktop_tools.register(mcp, AUTH, audit, VERSION)
power_tools.register(mcp, AUTH, audit, ROOT)
register_workshop(mcp, WORKSHOP)


def main():
    parser = argparse.ArgumentParser(description="HANDSHAKE Freefall MCP engine")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--version", action="version", version=VERSION)
    actions.add_argument("--self-test", action="store_true", help="Run local diagnostics and exit")
    actions.add_argument("--paths", action="store_true", help="Display local installation paths")
    actions.add_argument("--serve", action="store_true", help="Start the MCP stdio server")
    args = parser.parse_args()

    if args.paths:
        print(json.dumps({
            "version": VERSION,
            "root": str(ROOT),
            "engine": str(Path(__file__).resolve()),
            "workspace": str(WORKSPACE),
            "config": str(CONFIG),
            "audit_log": str(LOG),
            "python": sys.executable,
            "hands_stop": str(AUTH.hands_stop),
            "vision_stop": str(AUTH.vision_stop),
            "hands_session": str(AUTH.hands_grant),
            "vision_session": str(AUTH.vision_grant),
            "developer_stop": str(WORKSHOP.stop),
            "development_workspace": str(WORKSHOP.workspace),
        }, indent=2))
        return

    if args.self_test:
        print(json.dumps({
            "ping": handshake_ping(),
            "system": system_info(),
            "health": system_health(),
            "workspace": workspace_status(),
            "security": engine_status(),
        }, indent=2))
        return

    # Fail-closed startup: previous sessions never survive engine restart.
    AUTH.clear_on_startup()
    VOICE_AUTH.clear_on_startup()
    WORKSHOP.local_stop()
    audit("engine:startup_disarmed")
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

"""Read-only status and negative authorization tests against a temporary HS-038 Freefall copy."""
import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

EXPECTED_TOOLS = {
    "handshake_ping", "system_info", "system_health", "workspace_status", "engine_status",
    "desktop_info", "list_monitors", "vision_status", "hands_status",
    "active_window", "list_windows", "capture_screen", "desktop_controls", "desktop_control_plan",
    "desktop_cursor", "clipboard_read", "fetch_webpage", "find_files",
    "desktop_click", "desktop_click_point", "desktop_type", "desktop_hotkey", "desktop_scroll", "desktop_window", "launch_app",
    "clipboard_write", "desktop_paste", "desktop_drag", "desktop_click_start", "open_url", "web_search", "draft_message", "media_control",
    "notepad_write", "calculator_info", "calculator_elements", "calculator_semantic_plan", "calculator_semantic_execute",
    "developer_status", "developer_list", "developer_read", "developer_search",
    "developer_write", "developer_patch", "developer_restore", "developer_check_python",
    "developer_queue_python", "developer_job_status", "developer_audit",
    "developer_preview_patch", "developer_project_manifest", "developer_project_compare", "developer_python_preflight",
}

VISION_ACTIONS = {
    "active_window": {},
    "list_windows": {},
    "capture_screen": {},
    "desktop_controls": {},
    "desktop_control_plan": {"label": "OK", "role": "button"},
    "desktop_cursor": {},
    "clipboard_read": {},
    "fetch_webpage": {"url": "https://example.com"},
    "find_files": {"query": "test"},
}

HANDS_ACTIONS = {
    "launch_app": {"app": "notepad"},
    "desktop_type": {"text": "test"},
    "desktop_hotkey": {"keys": ["enter"]},
    "desktop_scroll": {"delta_y": -1},
    "desktop_window": {"action": "focus"},
    "clipboard_write": {"text": "hi"},
    "desktop_paste": {"text": "hi"},
    "desktop_drag": {"x1": 10, "y1": 10, "x2": 20, "y2": 20},
    "desktop_click_start": {},
    "open_url": {"url": "https://example.com"},
    "web_search": {"query": "test"},
    "draft_message": {"channel": "email", "recipient": "a@example.com", "body": "hi"},
    "media_control": {"action": "mute"},
}

DEV_ACTIONS = {
    "developer_list": {},
    "developer_read": {"path": "demo.py"},
    "developer_search": {"query": "demo"},
    "developer_write": {"path": "demo.py", "text": "print(1)", "expected_sha256": "NEW"},
    "developer_patch": {"path": "demo.py", "old_text": "x", "new_text": "y", "expected_sha256": "NEW"},
    "developer_restore": {"path": "demo.py", "backup_id": "a" * 32, "expected_sha256": "NEW"},
    "developer_check_python": {"path": "demo.py"},
    "developer_queue_python": {"entry": "demo.py", "files": []},
    "developer_job_status": {"job_id": "a" * 32},
    "developer_audit": {},
    "developer_preview_patch": {"path": "demo.py", "old_text": "a", "new_text": "b", "expected_sha256": "NEW"},
    "developer_project_manifest": {"path": ""},
    "developer_project_compare": {"path": "", "baseline": {}},
    "developer_python_preflight": {"entry": "demo.py", "files": []},
}


async def verify():
    source = Path.cwd().resolve()
    assert (source / "engine" / "handshake_engine.py").is_file()
    with tempfile.TemporaryDirectory(prefix="hs038-freefall-test-") as d:
        root = Path(d)
        shutil.copytree(source / "engine", root / "engine", ignore=shutil.ignore_patterns("__pycache__"))
        config = root / "config"
        config.mkdir()
        for name in ("development", "workshop-private/jobs", "workshop-private/backups", "logs"):
            (root / name).mkdir(parents=True)
        for flag in ("hands.disabled", "vision.disabled", "developer.disabled"):
            (config / flag).touch()

        params = StdioServerParameters(
            command=sys.executable,
            args=["-I", "-B", str(root / "engine/handshake_engine.py"), "--serve"],
        )
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as client:
                await client.initialize()
                tools = await client.list_tools()
                names = {t.name for t in tools.tools}
                assert names == EXPECTED_TOOLS, f"Mismatch: extra={names - EXPECTED_TOOLS}, missing={EXPECTED_TOOLS - names}"
                assert len(tools.tools) == 53

                plan = await client.call_tool("calculator_semantic_plan", {"left": 127, "operator": "multiply", "right": 36})
                assert not plan.isError
                assert json.loads(plan.content[0].text)["expected_result"] == 4572

                status = await client.call_tool("engine_status", {})
                assert not status.isError
                engine = json.loads(status.content[0].text)
                assert engine["version"] == "0.7.0-freefall"
                assert engine["mode"] == "FREEFALL_SESSION"
                assert not engine["sessions"]["hands_enabled"]
                assert not engine["sessions"]["vision_enabled"]
                assert not engine["workshop"]["enabled"]
                assert engine["capabilities"]["shell_execution"] is False
                assert engine["capabilities"]["session_based_grants"] is True

                async def refused(name, args, expected):
                    reply = await client.call_tool(name, args)
                    message = " ".join(getattr(x, "text", "") for x in reply.content)
                    if not reply.isError or expected.lower() not in message.lower():
                        raise RuntimeError(f"{name}: unexpected response: {message}")
                    print("PASS:", name, message)

                for n, args in VISION_ACTIONS.items():
                    await refused(n, args, "disabled")
                for n, args in HANDS_ACTIONS.items():
                    await refused(n, args, "disabled")
                for n, args in DEV_ACTIONS.items():
                    await refused(n, args, "Developer Mode disabled")

        print("HS-038 Freefall isolated MCP security regression passed (53 tools).")


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(verify(), timeout=60))

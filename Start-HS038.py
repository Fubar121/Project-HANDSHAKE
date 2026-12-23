"""HS-038 Freefall private launcher for the checked HS-038 installation. Default: offline."""
import argparse
import getpass
import hashlib
import json
import os
import re
import subprocess
import sys
import warnings
from pathlib import Path

HOME = Path.home()
ROOT = Path(os.environ["LOCALAPPDATA"]).resolve() / "DEEP-Labs" / "HS-038"
PY = ROOT / "runtime/python.exe"
ENGINE = ROOT / "engine/handshake_engine.py"
CLIENT = HOME / "Downloads/tunnel-client-v0.0.23-windows-amd64/tunnel-client.exe"
OLD = HOME / "HANDSHAKE/Start-HANDSHAKE.ps1"
PINS = {
    ENGINE: "E03A5D69BAD58F400E92479F1A768D7E0C71F38B7566784439785061B910BDE7",
    ENGINE.with_name("authorization.py"): "02A9596777517A5038BD7F44CCEDDC2A3545DDEEA2F75526AE6A9B4DA41ECDAB",
    ENGINE.with_name("session_auth.py"): "38AEA2FA2F5F00A846889469EA260A17E2526B6CDA18C94EE74295B82FFA65A6",
    ENGINE.with_name("win32_native.py"): "A9542820D0FF992FAFB88C0ABF6D78C47928AFE339DAA14DF8CDE692F7024F42",
    ENGINE.with_name("focus_guard.py"): "1B1C4DBA251AFA89FAE4A2F21572F06BF2859327623C29E47F69F9A2575CD9FB",
    ENGINE.with_name("voice_control.py"): "CC7C5FCC9CD0952B901D1E0468964215B226FD991FCFF1C6930057DB2E9E769E",
    ENGINE.with_name("voice_brain.py"): "23B363203F1E5119681465D64CDEB3BA71050279E8EE20DA7ABBEB6CB9496E97",
    ENGINE.with_name("voice_listener.py"): "01BE23160A571F8FB064D24811575D8535699417196B3F708F0AF50CB680E08F",
    ENGINE.with_name("voice_dispatcher.py"): "E2F324D6F9B7BD2EE432CDD9614C05C30E9C76B798810A6E7E683508F79F88FF",
    ENGINE.with_name("control_core.py"): "2BC24058356E5EE3E58B8D4746941ED6788981C2CDCA3E3C21D5A663D27DB79A",
    ENGINE.with_name("desktop_tools.py"): "174E5B7B0BB64C05B093432D0BBF808E4D1DB5EA3D7F21E6D68FF081058B9D7A",
    ENGINE.with_name("power_tools.py"): "BAFA3F8954E5FB85813EEE9574C48424FD8AEF0D39FE90440B81E03295961CA1",
    ENGINE.with_name("desktop_awareness.py"): "971BF209640B1C665C8D6DA04E82F090A6E04438E11C27B087D4ED98E3888D41",
    ENGINE.with_name("desktop_controls_worker.py"): "E1279D4D5B982D62F61F404956594F60764D7F61F837CD8C4F696325A72B80F6",
    ENGINE.with_name("semantic_control_plan.py"): "4832D39701752C9C1036387B7190622F5739D018A3E05C5026ABF76799ED9AE1",
    ENGINE.with_name("calculator_semantic.py"): "7B7850A73D82159725D4BA8846F175960556C3D521031E70318A7769AF4E0CF5",
    ENGINE.with_name("calculator_uia_worker.py"): "F689C721EA6A0225585034B31ABA29FD6D79DD3F52129FA11570115CDFB00D3F",
    ENGINE.with_name("worker_diagnostics.py"): "9FA0363F618CC068DA406E07E8D56D4090034ECDA87188CF15F45CE8A098CF80",
    ENGINE.with_name("patch_preview.py"): "5D669290617934C0A16AE3C7D362F5473C0140106FEB326B9C496C82127139AB",
    ENGINE.with_name("project_manifest.py"): "B10125866FC328A9F008BF2111C28BFCD5296D40CDEADF36ADA5D521067BEC77",
    ENGINE.with_name("developer_mode.py"): "9B4A922ADBA46A26657AA9BD014B337EBB7ACF8E902CDE6ED27571ADEEEF7A97",
    ENGINE.with_name("review_worker.py"): "B8BCED0F5406879EEDAB5CDC3F6227F80E73E199BB13596150C142EFB401B9C5",
    ROOT / "command-centre/command_centre.py": "BD9150C9EEF38069FDC4EADB7D17D2F09DF90FE1B58D122F98C3FF367AE39A45",
    CLIENT: "C1A06B0EE0F6F5C50EEF66069D97A1936188420717F20F9461E39D5F127932A4",
    PY: "7C2FC2B303A4EE3CC14CC17B47BC6E8BCA98C78792EDD123B846A560DA44B203",
}


def require(ok, msg):
    if not ok:
        raise SystemExit("HS-038 stopped: " + msg)


def stops():
    config = ROOT / "config"
    for name in ("hands.disabled", "vision.disabled", "developer.disabled", "voice.disabled"):
        require((config / name).is_file(), "Missing " + name + ". Use Reserve Chute / Emergency Stop.")
    for grant in ("hands.armed", "hands.session.json", "vision.session.json", "developer.grant.json", "voice.session.json"):
        require(not (config / grant).exists(), f"Active grant {grant} present. Stop locally first.")


def check():
    require(Path(sys.executable) == PY, "Use the HS-038 runtime.")
    stops()
    for path, digest in PINS.items():
        with path.open("rb") as f:
            require(hashlib.file_digest(f, "sha256").hexdigest().upper() == digest, "Changed " + path.name)
    ids = re.findall(r'(?mi)^[ \t]*\$tunnelId\s*=\s*"([a-z0-9_-]{8,128})"\s*$', OLD.read_text(encoding="utf-8-sig"))
    require(len(ids) == 1, "Expected one literal tunnel ID in Start-HANDSHAKE.ps1.")
    paths = json.loads(subprocess.check_output([PY, "-I", "-B", ENGINE, "--paths"], cwd=ROOT, timeout=20))
    for name, path in dict(
        root=ROOT,
        python=PY,
        engine=ENGINE,
        config=ROOT / "config",
        hands_stop=ROOT / "config/hands.disabled",
        vision_stop=ROOT / "config/vision.disabled",
        hands_session=ROOT / "config/hands.session.json",
        vision_session=ROOT / "config/vision.session.json",
        audit_log=ROOT / "logs/audit.jsonl",
        developer_stop=ROOT / "config/developer.disabled",
        development_workspace=ROOT / "development",
    ).items():
        require(Path(paths[name]) == path, "Incorrect " + name)
    require(paths["version"] == "0.7.0-freefall", "Unexpected engine version.")
    require(all(re.fullmatch(r"[A-Za-z]:/[\w./-]+", p.as_posix()) for p in (PY, ENGINE)), "Unsupported path.")
    stops()
    return ids[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connect", action="store_true", help="Start the foreground tunnel with all three stops active.")
    args = parser.parse_args()
    tunnel = check()
    print("HS-038 FREEFALL PREFLIGHT PASS | all three stops active | no active sessions")
    if not args.connect:
        print("Offline check only. No tunnel started.")
        return 0
    require(sys.stdin.isatty(), "Use an interactive Windows console.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass("Local tunnel API key (hidden): ").strip()
    require(key and "\x00" not in key, "Invalid entry.")
    require(check() == tunnel, "Tunnel configuration changed.")
    env = {
        k: v for k, v in os.environ.items()
        if k.upper() in {
            "SYSTEMROOT", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP",
            "PROGRAMDATA", "COMSPEC", "SYSTEMDRIVE", "USERNAME", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS",
        }
    }
    env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
    env["CONTROL_PLANE_API_KEY"] = key
    command = f"{PY.as_posix()} -I -B {ENGINE.as_posix()} --serve"
    argv = [
        CLIENT, "run", "--control-plane.tunnel-id", tunnel, "--control-plane.api-key", "env:CONTROL_PLANE_API_KEY",
        "--mcp.command", command, "--mcp.stdio-send-initialized-notification", "--mcp.oauth-discovery", "disabled",
        "--health.listen-addr", "127.0.0.1:8780", "--log.level", "info",
    ]
    print("Starting HS-038 Freefall. Open Command Centre when ready. Ctrl+C to stop.", flush=True)
    stops()
    with subprocess.Popen(argv, cwd=CLIENT.parent, env=env) as client:
        del env["CONTROL_PLANE_API_KEY"], key
        try:
            return client.wait()
        except KeyboardInterrupt:
            try:
                client.wait(timeout=5)
            except subprocess.TimeoutExpired:
                client.terminate()
            return 130


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, EOFError, Warning) as exc:
        sys.exit("HS-038 stopped: " + type(exc).__name__ + ". Check installed files and console.")

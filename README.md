# PROJECT HANDSHAKE
### .DEEP Labs — Supervised desktop interaction

HANDSHAKE is a Windows companion project for supervised AI-to-desktop interaction. It connects a conversational AI to a narrow set of local engine tools through an MCP connection while keeping sensitive interactions under local operator control.

**Status:** alpha research and development. Not production-ready.

## Releases

- Engine 0.4.4-alpha: live Calculator demonstration completed, seven locally approved clicks and independent visual result verification.
- Command Centre 0.5.0-alpha: Windows first boot demonstrated; engine status independently confirmed HANDS and VISION disabled after operator activated stop.
- Command Centre 0.5.1-alpha: candidate UI improvements, awaiting Windows acceptance testing.

## Architecture

    AI conversation
        |
    Authenticated MCP bridge / secure tunnel
        |
    Locally running HANDSHAKE engine
        |
    Restricted application-specific actions
        |
    Local operator approval and interlocks

Command Centre is a separate local Windows PowerShell/WinForms application. It observes local state and does not replace the engine, tunnel, or existing approval prompts.

## Candidate installation

1. Use an existing verified HANDSHAKE 0.4.4-alpha installation, or set up a new local project as described below.
2. Review the included PowerShell source.
3. Extract and start the Command Centre script using Windows PowerShell 5.1. Do not override organization-managed execution policy; obtain authorization for the target machine.
4. Run the script with `-Inspect` for read-only configuration compatibility output.
5. Follow the acceptance checklist.

## Limitations

- The original engine source is included unchanged; it is Windows-only and is not a standalone remote authentication server.
- A local tunnel health response does not establish end-to-end connectivity on its own.
- The stop buttons assert file-based engine interlocks; this is cooperative cancellation at engine checkpoints, not a hardware kill switch.
- No unrestricted shell, global keyboard automation, unattended desktop actions, or background screenshot capture is introduced by the Command Centre.
- Calculator coordinates in the current engine must be calibrated for the known window layout.
- This project is not represented as a novel invention or the first implementation of desktop AI.

## Next development milestones

1. Confirm Command Centre 0.5.1 UI and local interlocks on Windows.
2. Review and package the current engine source, test fixtures, and clean setup instructions.
3. Implement read-only semantic UI element discovery for supported apps.
4. Introduce element-targeted actions only after validating identity, scope, approval, and post-action results.

## Distribution

Apache License 2.0; see LICENSE. No credentials, tunnel identifiers, real audit logs, desktop captures, or private configuration is included. Third-party libraries are separate dependencies under their own licenses.


## Fresh local installation

Use Windows on a machine you control and are authorized to operate. Extract or clone the project into the HANDSHAKE directory in your user profile; do not overwrite a verified installation.

From Windows PowerShell at the repository root:

```powershell
.\scripts\Initialize-Local.ps1
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -I -B .\engine\handshake_v044.py --self-test
.\command-centre\HANDSHAKE-Command-Centre-v0.5.1.ps1 -Inspect
```

The initializer leaves both interlocks asserted. Review and approve any local reset explicitly. Dependency versions still need to be recorded from the demonstrated installation; arbitrary future package versions are not guaranteed to work.

The engine runs MCP over standard input/output. Self-test does not start a remote connection. A remote integration must use an authenticated, separately configured MCP transport; do not expose the engine via an unauthenticated network endpoint. The local Command Centre checks the tunnel health endpoint on loopback port 8780 when available.

To run the offline structural checks: `python -m unittest discover -s tests`. These do not test native Windows behavior.

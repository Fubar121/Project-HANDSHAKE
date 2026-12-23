# Project HANDSHAKE — HS-038 Freefall (`0.7.0-freefall`)

### .DEEP Labs — Supervised, Low-Friction Windows AI Control

**HANDSHAKE** connects a conversational AI assistant to Windows through a Model Context Protocol (MCP) engine designed around **human authority, fail-closed state transitions, and instant revocation**.

- **Repository:** [Fubar121/Project-HANDSHAKE](https://github.com/Fubar121/Project-HANDSHAKE)
- **YouTube Series Playlist:** [Project - Handshake (.DEEP Labs)](https://www.youtube.com/playlist?list=PLOgCeNQOASfU)
  - **Episode 1:** [I Gave ChatGPT Hands on Windows (But Kept the Kill Switch)](https://www.youtube.com/watch?v=EdMRpRSw1X4) (`6:48`)
  - **Episode 2:** [The Window Stole Focus: Stopping AI Hijacks on Windows](https://www.youtube.com/watch?v=TCSuX-AeKqc) (`3:57`)
- **Live Repo Capture (`1080p`, 30 fps):** [demo/hs038-freefall-demo.mp4](demo/hs038-freefall-demo.mp4)

---

## Why It Was Created

Most DIY AI desktop bridges hand a model unrestricted `subprocess` access and blind `pyautogui` calls with no crash recovery or tamper verification. **HANDSHAKE** was built so the local human operator always holds the controls:

- **Cross-process Win32 mutexes & revocation epochs** (`engine/authorization.py`, `engine/session_auth.py`): if a process dies holding the mutex (`WAIT_ABANDONED`), all modes fail closed and latch stop files.
- **SHA-256 tamper pinning** (`Start-HS038.py`): verifies exact SHA-256 hashes of every engine file, Command Centre, Python runtime, and tunnel client before launching.
- **Zero unrestricted shell:** even in Workshop developer mode, Python execution requires immutable snapshot hashing, explicit human review, and runs non-elevated inside a Windows Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`).

## The Freefall Upgrade (`0.7.0-freefall`)

Earlier builds (`v0.4.4-alpha` through `HS-037`) gated individual actions behind single-use arm tokens and modal confirmation popups. **Freefall** replaces that per-click friction with **timed, scoped sessions** (`15`, `30`, `60`, or `120` minutes, optionally allowlisted by app executable) so the assistant can flow smoothly across multi-monitor workflows—while your **Reserve Chute** (`Emergency Stop`) in the native Win32 Command Centre cuts all access in milliseconds.

---

## Focus-Lock, Thief Detection & Bounded Recovery

When another window interrupts an active desktop workflow mid-action, **HANDSHAKE** detects the foreground change fail-closed (`engine/focus_guard.py`), records the interrupting process/window telemetry, and safely recovers only when explicitly opted in (`auto_recover=True`):

- **Verified `AttachThreadInput` handoff + WinUI3 child-focus settle (`engine/win32_native.py`):** avoids silent `SetForegroundWindow()` taskbar flashes and waits for `GetGUIThreadInfo().hwndFocus` before typing.
- **Zero-duplicate per-character resume:** per-character foreground guards inside `send_unicode_text()` track exact character progress (`chars_sent`) and use separated `SendInput` down/dwell/up transitions so recovered typing resumes cleanly without dropped or duplicated characters.
- **Bounded recovery & anti-tug-of-war:** retries are off by default, capped at `max_recoveries <= 3`, gated by `Reserve Chute` authorization checks, abort immediately on rapid re-steal (`< 250 ms`, assuming human override), and re-run full UIA inspection before semantic clicks.

---

## Local Voice Control & Hardware Kill Switch (Ep. 3)

**HANDSHAKE** now includes local offline voice control (`engine/voice_control.py`) and an OS-wide Win32 kill switch inside the native Command Centre (`command-centre/command_centre.py`):

- **Local Push-to-Talk & Timed Wake Word:** Uses Win32 `winmm.dll` bounded PCM capture (graceful fail-closed probe when zero microphones are connected), optional offline `faster-whisper` (`tiny.en` INT8, raw `float32` PCM bypass) + built-in Windows `System.Speech` grammar fallback, and strict RMS silence gating.
- **Unconditional Phonetic Emergency Stop:** Catches spoken stop aliases (including homophones like `"reserve shoot"`, `"reserve chute"`, `"emergency stop"`, and `"abort all"`) even when voice mode is disarmed.
- **OS-Wide Win32 Hardware Kill Switch (`RegisterHotKey`):** Pressing **`Ctrl+Alt+K`** or **`Ctrl+Shift+Pause`** anywhere on Windows triggers `Reserve Chute` immediately (`~5 ms` observed), locking Hands, Vision, Workshop, and Voice simultaneously.
- **Voice-to-Workflow Dispatcher (`engine/voice_dispatcher.py`, Ep. 4 Finale):** Routes natural speech (*"Find files named bob"*, *"Open Gmail and email John"*) across four strict safety tiers (`READONLY`, `REVERSIBLE`, `IRREVERSIBLE_CONFIRM`, and `EMERGENCY`), blocking automatic blind `Send` clicks behind an explicit confirmation rail and auto-clearing pending drafts on `Reserve Chute`.

---

## What It Can Do (53 MCP Tools)

- **Core & Health (`5`):** `handshake_ping`, `system_info`, `system_health`, `workspace_status`, `engine_status`
- **Multi-Monitor Vision & Read Tools (`12`):**
  - `desktop_info`, `list_monitors`, `vision_status`, `active_window`, `list_windows`
  - `capture_screen` — full multi-monitor virtual desktop (`all_screens=True`), single display (`monitor=1/2`), or custom screen region (memory-only, no screenshots saved to disk)
  - `desktop_controls`, `desktop_control_plan` — read-only UI Automation control tree inspection (password fields and field values excluded)
  - `desktop_cursor`, `clipboard_read`, `fetch_webpage` (SSRF-protected public HTTP/HTTPS text reader), `find_files` (alias-scoped search skipping symlinks and sensitive filenames)
- **Freefall Desktop Control (`21`):**
  - `hands_status` (includes session focus-theft & recovery telemetry), `desktop_click` (UIA-verified + pre-click revalidation + optional target focus-lock/recovery), `desktop_click_point`, `desktop_drag`, `desktop_scroll`
  - `desktop_type` (Unicode `SendInput` with per-character foreground checks & key dwell), `desktop_paste` (clipboard + `Ctrl+V`), `desktop_hotkey` (guaranteed reverse-order key release), `desktop_window` (`focus` with `AttachThreadInput` verification / `maximize`/`minimize`/`restore`/`move_resize`), `desktop_click_start`, `launch_app`
  - `clipboard_write`, `open_url`, `web_search`, `draft_message` (`email`/`sms`/`whatsapp` drafts—never sends silently), `media_control`
  - `notepad_write`, `calculator_info`, `calculator_elements`, `calculator_semantic_plan`, `calculator_semantic_execute`
- **Workshop Scoped Development (`15`):**
  - `developer_status`, `developer_list`, `developer_read`, `developer_search`, `developer_write`, `developer_patch`, `developer_preview_patch`, `developer_project_manifest`, `developer_project_compare`, `developer_restore`, `developer_check_python`, `developer_python_preflight`, `developer_queue_python`, `developer_job_status`, `developer_audit`

---

## Architecture

```
AI Client (MCP over stdio / authenticated tunnel)
        │
        ▼
engine/handshake_engine.py  (0.7.0-freefall — 53 tools)
   ├── engine/session_auth.py + authorization.py   (Win32 mutex + timed sessions + epochs)
   ├── engine/focus_guard.py                       (target binding, thief telemetry, bounded recovery)
   ├── engine/voice_control.py                     (WinMM mic probe, PTT / Wake Word, phonetic kill)
   ├── engine/voice_dispatcher.py                  (Voice-to-Workflow router + Confirm-Before-Send rail)
   ├── engine/desktop_tools.py + win32_native.py   (multi-monitor vision, UIA & SendInput)
   ├── engine/power_tools.py                       (clipboard, search, fetch, drafts, media)
   └── engine/developer_mode.py                    (scoped edits + Job Object runner)
        ▲
        │  shared config/ flags & Win32 mutex
command-centre/command_centre.py  (Native Win32 local UI + RegisterHotKey Reserve Chute)
```

---

## Running & Verifying Locally (Windows)

```powershell
# 1. Install dependencies into a local Python 3.13 environment (or use bundled HS-038 runtime)
py -3.13 -m venv runtime
.\runtime\Scripts\python.exe -m pip install -r requirements.txt

# 2. Run all 17 offline test suites + 53-tool MCP security regression
.\Verify.cmd

# 3. Run SHA-256 preflight & path checks (requires all stops latched)
.\Preflight.cmd

# 4. Launch Command Centre (enable Freefall sessions or trigger Reserve Chute)
.\Open-CommandCentre.cmd
```

## Release History

- **`Skydive With Rails — Voice Workflows & Confirm Gates` (HS-040 Ep. 4 / `v1.0` Finale):** Added `voice_dispatcher.py` (tiered `READONLY` / `REVERSIBLE` / `IRREVERSIBLE_CONFIRM` routing for safe file search + Gmail Compose drafts with confirm-before-send rails), Bluetooth HFP first-packet handshake + `normalize_pcm_gain` auto-gain, updated `Start-HS038.py` SHA-256 pins, and `test_voice_dispatcher.py` (`17` offline suites).
- **`Local Voice & Hardware Kill Switch` (HS-038 Ep. 3):** Added `voice_control.py` (WinMM capture, Whisper INT8 + `System.Speech` offline dispatch, phonetic emergency stop aliases), OS-wide `Ctrl+Alt+K` / `Ctrl+Shift+Pause` `RegisterHotKey` Reserve Chute inside `command_centre.py`, updated SHA-256 tamper pins in `Start-HS038.py`, and `test_voice_control.py` (`16` offline suites).
- **`Focus-Lock & Bounded Recovery` (HS-038 Ep. 2 upgrade):** Added `focus_guard.py`, `AttachThreadInput` + `GetGUIThreadInfo` focus verification, per-character zero-duplicate resume with `SendInput` key dwell, anti-tug-of-war rapid re-steal abort, and `test_focus_guard.py` (`15` offline suites).
- **`v0.7.0-freefall` (HS-038):** Modular engine refactor, timed Freefall sessions + Reserve Chute, native Win32 Command Centre, multi-monitor capture, and 53 MCP tools (`demo/hs038-freefall-demo.mp4`).
- **`v0.5.1-alpha`:** PowerShell/WinForms Command Centre & single-use arming prototype.
- **`v0.4.4-alpha`:** Initial supervised Calculator & Notepad MCP demonstration.

## License

Apache License 2.0 — see [LICENSE](LICENSE).

# Security Boundaries (`0.7.0-freefall`)

HANDSHAKE (`HS-038 Freefall`) is a cooperative local Windows safety harness, **not** an OS sandbox or security-certified boundary against malicious code running under the same Windows user account.

## Core Safeguards

- **Fail-closed startup:** Every engine startup clears active `hands.session.json`, `vision.session.json`, and `developer.grant.json` grants, asserts Workshop stop, and rotates revocation epochs (`engine/handshake_engine.py`).
- **Cross-process Win32 mutex & crash recovery:** `Global\DEEP.Labs.HANDSHAKE.HS015` and `Global\DEEP.Labs.HANDSHAKE.HS038.Workshop` coordinate all state transitions. On `WAIT_ABANDONED`, all three stop files (`hands.disabled`, `vision.disabled`, `developer.disabled`) are latched and all grants are deleted (`engine/authorization.py`).
- **Timed, revocable Freefall sessions:** HANDS and VISION grants (`15`, `30`, `60`, or `120` minutes) carry a cryptographic epoch and optional executable-name scope (`engine/session_auth.py`). Every multi-step action checks `hands_revoked()` / `vision_revoked()` continuously between steps.
- **Instant Reserve Chute (`Emergency Stop`):** One click in Command Centre (`command-centre/command_centre.py`) latches all three stop files, removes all session/developer grants, and rotates all epochs under mutexes.
- **SHA-256 tamper pinning:** `Start-HS038.py` checks exact SHA-256 digests of every engine module, Command Centre, Python runtime, and tunnel client before connecting.
- **Scoped Workshop & Job Object execution:** File tools validate every path ancestor against symlinks, reparse points, hardlinks, DOS devices, and sensitive filenames (`engine/developer_mode.py`). Reviewed Python runs only after explicit local hash approval inside a non-elevated child process bound to a Windows Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`).
- **Web fetch & URL hygiene:** `open_url` allows only `http`, `https`, `mailto`, `sms`, and `tel`; `fetch_webpage` resolves target hosts and blocks private, loopback, link-local, multicast, and reserved IP ranges (`engine/power_tools.py`).

## Known Limitations

- Cooperative boundary: a separate process running as the same Windows user with filesystem write access can alter local flag files.
- Do not expose the MCP stdio engine over an unauthenticated network endpoint; tunnel authentication lives outside `handshake_engine.py`.
- Offline tests and negative MCP regressions verify refusal logic and safety invariants, not a formal penetration test.

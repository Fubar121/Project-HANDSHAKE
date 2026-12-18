# Security boundaries

HANDSHAKE is an experimental local tool, not a security-certified desktop control platform.

- Keep the remote tool surface explicitly allowlisted and authenticate the connection.
- Keep tunnel credentials outside source control and rotate any exposed credentials.
- Require local confirmation for each sensitive operation. Arming is single-use and does not replace local approval.
- Do not add blanket shell execution or unrestricted desktop input.
- Use test applications and synthetic data in public demonstrations.
- Keep the emergency interlocks available locally. Do not reset stop flags while an operation is still executing.
- A stop flag does not immediately interrupt every operating system call. Engine cancellation remains cooperative.
- Report status based on measured state, not anticipated results.
- Before publishing, review all source for credentials, personal identifiers, paths specific to a machine, and confidential implementation details.
- Do not publish workplace data or deploy to managed systems without authorization.

The Command Centre package reads the local engine source only to identify its literal VISION stop-file definition. If it cannot resolve that definition safely, VISION controls remain unavailable. HANDS interlocks remain independent.

## Known alpha limitations from source review

- Connection authentication lives outside the stdio engine. The engine must not be connected to an unauthenticated remote endpoint.
- Local flag files are trusted state; a separate local process with filesystem write access can alter them. These flags do not defend against a compromised Windows account.
- A pending arm flag can survive a restart. The fresh-install initializer starts stopped/disarmed, but this engine version does not implement automatic startup disarming or authorization expiry.
- Calculator coordinates are checked for numerical bounds, process identity, foreground window, and geometry stability, but the engine does not prove the coordinates correspond to the advertised button labels. Verify a clean starting display and known layout before execution.
- The current engine reports dispatch rather than independently verified calculation success. A separately approved screenshot is required for visual verification.
- Source review and offline checks are not a penetration test.

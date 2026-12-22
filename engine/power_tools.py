"""HS-038 Freefall everyday power-user tools: clipboard, web search, docs fetch,
messaging drafts, file discovery, drag, Start menu, cursor info, and media keys.

Read-only tools require an active VISION session.
Action tools require an active HANDS Freefall session.
"""
from __future__ import annotations

import html
import ipaddress
import os
import re
import socket
import stat
import time
import urllib.parse
import urllib.request
from pathlib import Path

import win32_native as w32

ALLOWED_URL_SCHEMES = {"http", "https", "mailto", "sms", "tel"}
SEARCH_ENGINES = {
    "google": "https://www.google.com/search?q=",
    "bing": "https://www.bing.com/search?q=",
    "duckduckgo": "https://duckduckgo.com/?q=",
    "github": "https://github.com/search?q=",
    "youtube": "https://www.youtube.com/results?search_query=",
    "stackoverflow": "https://stackoverflow.com/search?q=",
    "reddit": "https://www.reddit.com/search/?q=",
}
MEDIA_KEYS = {
    "play_pause": "media_play_pause",
    "next": "media_next",
    "prev": "media_prev",
    "stop": "media_stop",
    "volume_up": "volume_up",
    "volume_down": "volume_down",
    "mute": "volume_mute",
}
SENSITIVE_FILE = re.compile(
    r"(^|[_. -])(secret[s]?|credential[s]?|password[s]?|token[s]?|"
    r"api[_-]?key[s]?|private[_-]?key[s]?)([_. -]|$)|\.(env|pem|key|pfx|kdbx)$",
    re.I,
)
SKIP_DIRS = {"__pycache__", "node_modules", ".git", "venv", ".venv"}
MAX_FETCH_BYTES = 128 * 1024
MAX_TEXT_OUT = 16000


def validate_open_url(url: str) -> str:
    if not isinstance(url, str) or not 1 <= len(url) <= 2000 or any(ord(c) < 32 for c in url):
        raise RuntimeError("Invalid URL.")
    parsed = urllib.parse.urlparse(url.strip())
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_URL_SCHEMES:
        raise RuntimeError(f"URL scheme '{scheme}' not allowed. Allowed: {', '.join(sorted(ALLOWED_URL_SCHEMES))}.")
    if scheme in {"http", "https"} and not parsed.netloc:
        raise RuntimeError("HTTP/HTTPS URL requires a host.")
    return url.strip()


def build_search_url(query: str, engine: str = "google") -> str:
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 500:
        raise RuntimeError("Search query must be 1 to 500 characters.")
    key = engine.strip().lower()
    base = SEARCH_ENGINES.get(key)
    if not base:
        raise RuntimeError(f"Unsupported search engine. Choose one of: {', '.join(sorted(SEARCH_ENGINES))}.")
    return base + urllib.parse.quote_plus(query.strip())


def build_message_draft_url(channel: str, recipient: str, body: str, subject: str = "") -> str:
    ch = channel.strip().lower()
    recip = recipient.strip()
    if not recip or len(recip) > 200 or any(ord(c) < 32 for c in recip):
        raise RuntimeError("Invalid recipient.")
    if not isinstance(body, str) or len(body) > 2000:
        raise RuntimeError("Message body must be up to 2000 characters.")
    if ch == "email":
        params = {}
        if subject:
            params["subject"] = subject[:200]
        if body:
            params["body"] = body
        qs = urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
        return f"mailto:{urllib.parse.quote(recip)}" + (f"?{qs}" if qs else "")
    if ch == "sms":
        cleaned = re.sub(r"[^0-9+]", "", recip)
        if not cleaned:
            raise RuntimeError("SMS recipient must contain digits.")
        return f"sms:{cleaned}" + (f"?body={urllib.parse.quote(body)}" if body else "")
    if ch == "whatsapp":
        digits = re.sub(r"\D", "", recip)
        if not digits:
            raise RuntimeError("WhatsApp recipient must contain phone digits (with country code).")
        return f"https://wa.me/{digits}" + (f"?text={urllib.parse.quote(body)}" if body else "")
    raise RuntimeError("Channel must be email, sms, or whatsapp.")


def _assert_public_host(hostname: str):
    if not hostname:
        raise RuntimeError("URL hostname missing.")
    try:
        infos = socket.getaddrinfo(hostname, None, proto=socket.IPPROTO_TCP)
    except OSError:
        raise RuntimeError("Could not resolve hostname.") from None
    if not infos:
        raise RuntimeError("Hostname did not resolve to any address.")
    for info in infos:
        addr = ipaddress.ip_address(info[4][0])
        if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_reserved or addr.is_unspecified:
            raise RuntimeError("Fetching local or private network addresses is blocked.")


def _html_to_text(raw: str) -> str:
    cleaned = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw)
    cleaned = re.sub(r"(?s)<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = re.sub(r"[ \t\r\f\v]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", re.sub(r" *\n *", "\n", cleaned))
    return cleaned.strip()


def fetch_public_webpage(url: str) -> dict:
    checked = validate_open_url(url)
    parsed = urllib.parse.urlparse(checked)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise RuntimeError("fetch_webpage supports http/https URLs only.")
    _assert_public_host(parsed.hostname)
    req = urllib.request.Request(checked, headers={"User-Agent": "HS-038-Freefall/0.7"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        final_url = resp.geturl()
        final_parsed = urllib.parse.urlparse(final_url)
        if final_parsed.scheme.lower() not in {"http", "https"}:
            raise RuntimeError("Blocked redirect to unsupported scheme.")
        _assert_public_host(final_parsed.hostname)
        content_type = resp.headers.get("Content-Type", "")
        raw = resp.read(MAX_FETCH_BYTES + 1)
        truncated = len(raw) > MAX_FETCH_BYTES
        raw = raw[:MAX_FETCH_BYTES]
    text = raw.decode("utf-8", errors="replace")
    if "html" in content_type.lower():
        text = _html_to_text(text)
    if len(text) > MAX_TEXT_OUT:
        text = text[:MAX_TEXT_OUT]
        truncated = True
    return {"url": final_url, "content_type": content_type, "text": text, "truncated": truncated}


def _folder_alias(root: Path, name: str) -> Path:
    home = Path.home()
    aliases = {
        "desktop": home / "Desktop",
        "documents": home / "Documents",
        "downloads": home / "Downloads",
        "development": root / "development",
        "workspace": root / "workspace",
    }
    target = aliases.get(name.strip().lower())
    if target is None:
        raise RuntimeError(f"Unknown folder alias. Choose one of: {', '.join(sorted(aliases))}.")
    if not target.is_dir():
        raise RuntimeError(f"Folder '{name}' is not available.")
    return target.resolve()


def search_local_files(root: Path, query: str, folder: str = "desktop", max_results: int = 50) -> dict:
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 100:
        raise RuntimeError("Query must be 1 to 100 characters.")
    base = _folder_alias(root, folder)
    needle = query.strip().casefold()
    limit = max(1, min(int(max_results), 100))
    matches = []
    visited = 0
    truncated = False
    pending = [(base, 0)]
    while pending and not truncated:
        current, depth = pending.pop(0)
        if depth > 4:
            continue
        try:
            entries = list(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            visited += 1
            if visited > 3000 or len(matches) >= limit:
                truncated = True
                break
            try:
                info = entry.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                    continue
                if entry.name.lower() in SKIP_DIRS or SENSITIVE_FILE.search(entry.name):
                    continue
                if stat.S_ISDIR(info.st_mode):
                    if depth < 4:
                        pending.append((entry, depth + 1))
                elif stat.S_ISREG(info.st_mode) and needle in entry.name.casefold():
                    matches.append({
                        "path": str(entry),
                        "name": entry.name,
                        "bytes": info.st_size,
                    })
            except OSError:
                continue
    return {"folder": folder, "query": query, "count": len(matches), "matches": matches, "truncated": truncated}


def register(mcp, auth, audit, root: Path):
    def hands_check(epoch: str):
        if auth.hands_revoked(epoch=epoch):
            raise RuntimeError("HANDS session revoked or expired.")

    def vision_check(epoch: str):
        if auth.vision_revoked(epoch=epoch):
            raise RuntimeError("VISION session revoked or expired.")

    # ---- Vision (read-only) power tools ----

    @mcp.tool()
    def desktop_cursor() -> dict:
        """Return current cursor coordinates and the monitor containing it."""
        grant = auth.require_vision()
        p = w32.read_cursor()
        monitors = w32.list_monitors()
        monitor_idx = None
        for m in monitors:
            x, y, w, h = m["bounds"]
            if x <= p.x < x + w and y <= p.y < y + h:
                monitor_idx = m["index"]
                break
        vision_check(grant["epoch"])
        audit("desktop_cursor")
        return {"x": p.x, "y": p.y, "monitor": monitor_idx}

    @mcp.tool()
    def clipboard_read() -> dict:
        """Read UTF-8 text from the Windows clipboard (max 64 KiB)."""
        grant = auth.require_vision()
        text = w32.clipboard_read()
        vision_check(grant["epoch"])
        audit("clipboard_read")
        return {"text": text, "length": len(text)}

    @mcp.tool()
    def fetch_webpage(url: str) -> dict:
        """Read a public HTTP/HTTPS webpage as clean text (blocks local/private IPs)."""
        grant = auth.require_vision()
        result = fetch_public_webpage(url)
        vision_check(grant["epoch"])
        audit("fetch_webpage")
        return result

    @mcp.tool()
    def find_files(query: str, folder: str = "desktop", max_results: int = 50) -> dict:
        """Search filenames inside desktop, documents, downloads, development, or workspace."""
        grant = auth.require_vision()
        result = search_local_files(root, query, folder=folder, max_results=max_results)
        vision_check(grant["epoch"])
        audit("find_files")
        return result

    # ---- Hands Freefall action tools ----

    @mcp.tool()
    def clipboard_write(text: str) -> dict:
        """Copy text to the Windows clipboard (max 64 KiB)."""
        grant = auth.require_hands()
        w32.clipboard_write(text)
        hands_check(grant["epoch"])
        audit("clipboard_write")
        return {"status": "COPIED", "length": len(text)}

    @mcp.tool()
    def desktop_paste(text: str, enter: bool = False) -> dict:
        """Copy text to clipboard and paste it into the focused window (fast & reliable for code/messages)."""
        grant = auth.require_hands()
        w32.clipboard_write(text)
        w32.send_hotkey(["ctrl", "v"], lambda: hands_check(grant["epoch"]))
        if enter:
            time.sleep(0.05)
            w32.send_hotkey(["enter"], lambda: hands_check(grant["epoch"]))
        audit("desktop_paste")
        return {"status": "PASTED", "length": len(text), "enter": enter}

    @mcp.tool()
    def desktop_drag(x1: int, y1: int, x2: int, y2: int, button: str = "left", steps: int = 16) -> dict:
        """Smoothly drag the mouse from (x1, y1) to (x2, y2) across any monitor."""
        grant = auth.require_hands()
        w32.send_drag(x1, y1, x2, y2, lambda: hands_check(grant["epoch"]), button=button, steps=min(max(1, steps), 60))
        audit("desktop_drag")
        return {"status": "DRAGGED", "from": [x1, y1], "to": [x2, y2], "button": button}

    @mcp.tool()
    def desktop_click_start() -> dict:
        """Locate and smoothly click the Windows Start button on the taskbar."""
        grant = auth.require_hands()
        result = w32.click_taskbar_start(lambda: hands_check(grant["epoch"]))
        audit("desktop_click_start")
        return result

    @mcp.tool()
    def open_url(url: str) -> dict:
        """Open a safe URL (http, https, mailto, sms, tel) in the default browser or app."""
        grant = auth.require_hands()
        checked = validate_open_url(url)
        hands_check(grant["epoch"])
        os.startfile(checked)
        audit("open_url")
        return {"status": "OPENED", "url": checked}

    @mcp.tool()
    def web_search(query: str, engine: str = "google") -> dict:
        """Open a web search in the default browser (google, bing, duckduckgo, github, youtube, stackoverflow, reddit)."""
        grant = auth.require_hands()
        url = build_search_url(query, engine=engine)
        hands_check(grant["epoch"])
        os.startfile(url)
        audit("web_search")
        return {"status": "SEARCH_OPENED", "engine": engine, "query": query, "url": url}

    @mcp.tool()
    def draft_message(channel: str, recipient: str, body: str, subject: str = "") -> dict:
        """Open a pre-filled message draft in email, sms, or whatsapp (never sends silently)."""
        grant = auth.require_hands()
        url = build_message_draft_url(channel, recipient, body, subject=subject)
        hands_check(grant["epoch"])
        os.startfile(url)
        audit("draft_message:" + channel.strip().lower())
        return {"status": "DRAFT_OPENED", "channel": channel.strip().lower(), "recipient": recipient}

    @mcp.tool()
    def media_control(action: str) -> dict:
        """Control system media/volume: play_pause, next, prev, stop, volume_up, volume_down, or mute."""
        grant = auth.require_hands()
        vk_name = MEDIA_KEYS.get(action.strip().lower())
        if not vk_name:
            raise RuntimeError(f"Unsupported media action. Choose one of: {', '.join(sorted(MEDIA_KEYS))}.")
        w32.send_hotkey([vk_name], lambda: hands_check(grant["epoch"]))
        audit("media_control:" + action.strip().lower())
        return {"status": "OK", "action": action.strip().lower()}

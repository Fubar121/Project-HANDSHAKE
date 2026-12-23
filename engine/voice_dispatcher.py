"""HS-040 Skydive-with-Rails Voice-to-Workflow Dispatcher.

Translates verified local voice transcripts into bounded, session-authorized Windows workflows:
- READONLY (`find_files`, `status`): requires active VISION session (auto-skips symlinks & secrets).
- REVERSIBLE (`launch_app`, `open_url`, `web_search`, `open_gmail_draft`): requires active HANDS session
  and enforces focus/allowlist rails.
- IRREVERSIBLE (`send_email` / external commit): NEVER fires automatically from voice; always pauses
  at a fail-closed confirmation rail unless the human sends an explicit confirmation token.
- EMERGENCY (`reserve_chute`): always overrides every lock and disables all modes immediately.
"""
from __future__ import annotations

import os
import re
import urllib.parse
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from power_tools import build_message_draft_url, build_search_url, search_local_files, validate_open_url
from session_auth import SessionAuth
from voice_brain import create_xlsx_workbook, parse_spoken_email_and_name, sanitize_sheet_title
from voice_control import normalize_spoken, parse_voice_intent
from win32_native import APP_ALLOWLIST, launch_allowlisted_app

FOLDER_ALIASES = ("desktop", "documents", "downloads", "development", "workspace")


def build_gmail_compose_url(to: str = "", subject: str = "", body: str = "") -> str:
    """Build a safe HTTPS Gmail web compose URL without executing external sends."""
    params = {"view": "cm", "fs": "1"}
    if to:
        params["to"] = to.strip()[:200]
    if subject:
        params["su"] = subject.strip()[:200]
    if body:
        params["body"] = body.strip()[:2000]
    return "https://mail.google.com/mail/?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


def _extract_email(text: str, contacts: dict[str, str] | None = None) -> tuple[str, str]:
    """Resolve explicit spoken/written email or safe named contact alias."""
    addr, spoken_name = parse_spoken_email_and_name(text)
    if addr:
        return addr, spoken_name or addr.split("@", 1)[0]

    contacts_map = {k.lower(): v for k, v in (contacts or {}).items()}
    for k, v in contacts_map.items():
        if re.search(rf"\b{re.escape(k)}\b", text.lower()):
            return v, k
    for m_to in re.finditer(r"\bto\s+([a-z][a-z0-9_-]{1,30})\b", text.lower()):
        name = m_to.group(1)
        if name not in ("a", "an", "the", "new", "and", "it", "my", "me", "you"):
            return "", name
    return "", ""


_SEARCH_FILLER_PREFIX = re.compile(
    r"^(?:(?:anything|everything|something|things|files?|documents?|info|information)\s+)?"
    r"(?:(?:having\s+to\s+do\s+with|related\s+to|pertaining\s+to|mentioning|concerning|about|named|called|for)\s+)+",
    re.I,
)
_SEARCH_STOPWORDS = {"file", "files", "my", "folder", "a", "the", "anything", "something", "everything", "things", "with", "about"}


def _extract_file_search(norm: str) -> tuple[str, str, bool]:
    """Extract (query, folder, open_explorer) from spoken file search phrases."""
    open_explorer = any(tok in norm for tok in ("open files", "open explorer", "file explorer", "open folder"))
    folder = "all"
    for alias in FOLDER_ALIASES:
        if re.search(rf"\b(?:in|inside|on|under)\s+(?:my\s+)?{alias}\b", norm) or re.search(rf"\b{alias}\b", norm):
            folder = alias
            break

    # Peel trailing phrase after explicit triggers and strip conversational filler words
    patterns = [
        r"(?:having\s+to\s+do\s+with|related\s+to|named|called)\s+([a-z0-9_.\s-]{1,60})$",
        r"(?:search|find|look)(?:\s+my)?(?:\s+files?)?(?:\s+(?:in|inside|on|under)\s+(?:my\s+)?(?:desktop|documents|downloads|development|workspace))?(?:\s+files?)?\s+for\s+(.+)$",
        r"(?:search|find)\s+files?\s+(.+)$",
    ]
    query = ""
    for pat in patterns:
        m = re.search(pat, norm)
        if m:
            tail = _SEARCH_FILLER_PREFIX.sub("", m.group(1).strip()).strip()
            for tok in tail.split():
                if tok not in _SEARCH_STOPWORDS:
                    query = tok
                    break
            if query:
                break
    return query, folder, open_explorer


def plan_spoken_workflow(
    transcript: str,
    *,
    require_wake: bool = False,
    contacts: dict[str, str] | None = None,
) -> dict:
    """Convert raw speech transcript into a structured, safety-tiered workflow plan."""
    parsed = parse_voice_intent(transcript, require_wake=require_wake)
    intent = parsed["intent"]
    if intent in ("empty", "ignored_no_wake", "wake_only"):
        return {"action": intent, "tier": parsed["priority"], "parsed": parsed}
    if intent == "reserve_chute":
        return {"action": "reserve_chute", "tier": "EMERGENCY", "parsed": parsed}
    if intent == "disable_hands":
        return {"action": "disable_hands", "tier": "SAFETY", "parsed": parsed}
    if intent == "query_status":
        return {"action": "query_status", "tier": "READONLY", "parsed": parsed}

    cmd = normalize_spoken(parsed["command_text"] or transcript)

    # 1. Safe web search ("search the web for bananas", "search youtube for ...", "google bananas")
    web_m = (
        re.search(r"\bsearch\s+(?:the\s+|on\s+)?(web|google|youtube|github)\s+(?:for|about)\s+(.+)$", cmd)
        or re.search(r"\bsearch\s+(?:for|about)\s+(.+?)\s+on\s+(?:the\s+)?(web|google|youtube|github)\b", cmd)
        or re.search(r"^(?:google|search\s+google\s+for)\s+(.+)$", cmd)
    )
    if web_m:
        if len(web_m.groups()) == 1:
            engine, query = "google", web_m.group(1).strip()
        elif web_m.group(1) in ("web", "google", "youtube", "github"):
            engine = "google" if web_m.group(1) == "web" else web_m.group(1)
            query = web_m.group(2).strip()
        else:
            query = web_m.group(1).strip()
            engine = "google" if web_m.group(2) == "web" else web_m.group(2)
        if query:
            return {
                "action": "open_url",
                "tier": "REVERSIBLE",
                "url": build_search_url(query, engine=engine),
                "query": query,
                "engine": engine,
                "parsed": parsed,
            }

    # 2. File search workflow ("open files and search for a file named bob", "find bob in downloads")
    if any(k in cmd for k in ("find file", "find a file", "search file", "search for", "search my files", "named", "open files", "file explorer")):
        query, folder, open_explorer = _extract_file_search(cmd)
        if not query and not open_explorer:
            return {"action": "unmapped_command", "tier": "FAIL_CLOSED", "reason": "Missing search filename.", "parsed": parsed}
        return {
            "action": "file_search_workflow",
            "tier": "READONLY" if not open_explorer else "REVERSIBLE",
            "query": query,
            "folder": folder,
            "open_explorer": open_explorer,
            "parsed": parsed,
        }

    # 3. Email / Gmail compose workflow ("open gmail and create a new email and send it to john saying ...")
    if any(k in cmd for k in ("gmail", "email", "mail")):
        wants_send = bool(re.search(r"\bsend\b", cmd))
        recipient_email, recipient_label = _extract_email(cmd, contacts=contacts)
        body = ""
        body_m = re.search(r"\b(?:saying|body|message|that says)\s+(.+)$", cmd)
        if body_m:
            body = body_m.group(1).strip()
        subj = ""
        subj_m = re.search(r"\b(?:subject|about)\s+(.+?)(?:\s+(?:saying|body|message)\b|$)", cmd)
        if subj_m:
            subj = subj_m.group(1).strip()
        elif body:
            subj = "Quick note from HANDSHAKE"

        use_gmail_web = ("gmail" in cmd) or ("outlook" not in cmd and "mail app" not in cmd)
        compose_url = (
            build_gmail_compose_url(to=recipient_email, subject=subj, body=body)
            if use_gmail_web or not recipient_email
            else build_message_draft_url("email", recipient_email, body, subject=subj)
        )
        return {
            "action": "email_compose_workflow",
            "tier": "IRREVERSIBLE_CONFIRM" if wants_send else "REVERSIBLE",
            "provider": "gmail_web" if use_gmail_web else "mailto",
            "compose_url": compose_url,
            "recipient_email": recipient_email,
            "recipient_label": recipient_label,
            "subject": subj,
            "body": body,
            "wants_send": wants_send,
            "confirmation_required": wants_send,
            "blocked_auto_action": "send_email" if wants_send else None,
            "parsed": parsed,
        }

    # 4. Allowlisted app launch ("open notepad", "open calculator", "open vscode")
    for app_key in sorted(APP_ALLOWLIST):
        if re.search(rf"\b(?:open|launch|start)\s+{re.escape(app_key)}\b", cmd):
            return {
                "action": "launch_app",
                "tier": "REVERSIBLE",
                "app": app_key,
                "parsed": parsed,
            }

    # 5. Spreadsheet creation ("create a spreadsheet", "make a blank excel sheet", "create a google sheet")
    if re.search(r"\b(?:create|make|new|open|start)\s+(?:a\s+|an\s+|me\s+a\s+)?(?:blank\s+)?(?:spread\s*sheet|spreadsheet|excel\s*sheet|workbook|google\s*sheet)\b", cmd):
        target = "google_sheets" if "google sheet" in cmd else "excel"
        return {
            "action": "create_spreadsheet",
            "tier": "REVERSIBLE",
            "title": "Spreadsheet",
            "headers": [],
            "rows": [],
            "target": target,
            "parsed": parsed,
        }

    # 6. Start menu shortcut ("open/push/click the start button")
    if re.search(r"\b(?:open|push|press|click|hit)\s+(?:the\s+)?start\s+(?:button|menu)\b", cmd):
        return {
            "action": "launch_app",
            "tier": "REVERSIBLE",
            "app": "explorer",
            "parsed": parsed,
        }

    return {
        "action": "unmapped_command",
        "tier": "FAIL_CLOSED",
        "reason": "Spoken phrase did not match an allowlisted voice workflow; route via connected AI instead.",
        "parsed": parsed,
    }


def summarize_outcome(res: dict) -> str:
    """Turn a VoiceDispatcher result dict into a compact status label."""
    status = res.get("status", "")
    plan = res.get("plan") or {}
    action = plan.get("action", "")
    if status == "COMPLETED":
        if action == "launch_app":
            return f"Opened {plan.get('app', 'app')}"
        if action == "open_url":
            return "Opened search in browser"
        if action == "create_spreadsheet":
            if res.get("path"):
                return f"Opened {Path(res['path']).name} in Excel"
            return "Opened blank Google Sheet"
        if action == "file_search_workflow":
            sr = res.get("search_result") or {}
            cnt = int(sr.get("count", 0))
            if cnt > 0:
                first = Path(sr["matches"][0]["path"]).name
                return f"Found {cnt} match(es): {first}"
            if plan.get("open_explorer"):
                return "Opened File Explorer"
            return f"0 files matching '{plan.get('query', '')}'"
    if status in ("DRAFT_OPENED", "DRAFT_OPENED_CONFIRM_REQUIRED"):
        return "Gmail compose draft opened (Send locked)"
    if status == "OK":
        s = res.get("sessions") or {}
        h = "ON" if s.get("hands_enabled") else "OFF"
        v = "ON" if s.get("vision_enabled") else "OFF"
        return f"Status: HANDS {h}, VISION {v}"
    if status == "HANDS_DISABLED":
        return "HANDS stopped by voice"
    if status == "EMERGENCY_STOPPED":
        return "RESERVE CHUTE TRIGGERED"
    if status == "BLOCKED_UNMAPPED":
        return "Not an allowlisted voice workflow"
    return status or "Done"


@dataclass
class VoiceDispatcher:
    """Executes planned spoken workflows safely within SessionAuth + Skydive confirmation rails."""

    root: Path
    auth: SessionAuth
    audit_fn: object = None
    open_url_fn: object = None
    launch_app_fn: object = None
    launch_file_fn: object = None
    emergency_fn: object = None
    contacts: dict[str, str] = field(default_factory=dict)
    pending_confirmations: dict[str, dict] = field(default_factory=dict)

    def __post_init__(self):
        if self.open_url_fn is None:
            self.open_url_fn = lambda url: os.startfile(validate_open_url(url))
        if self.launch_app_fn is None:
            self.launch_app_fn = launch_allowlisted_app
        if self.launch_file_fn is None:
            self.launch_file_fn = lambda path: os.startfile(str(path))

    def _audit(self, event: str, detail: dict | None = None):
        if self.audit_fn:
            self.audit_fn(event, detail)

    def clear_pending(self):
        self.pending_confirmations.clear()

    def dispatch_transcript(self, transcript: str, *, require_wake: bool = False) -> dict:
        plan = plan_spoken_workflow(transcript, require_wake=require_wake, contacts=self.contacts)
        return self.execute_plan(plan, transcript=transcript)

    def execute_plan(self, plan: dict, transcript: str = "") -> dict:
        action = plan["action"]

        if action == "reserve_chute":
            self.clear_pending()
            if self.emergency_fn:
                self.emergency_fn()
            else:
                self.auth.disable_hands()
                self.auth.disable_vision()
            self._audit("voice_dispatch:reserve_chute", {"transcript": transcript})
            return {"status": "EMERGENCY_STOPPED", "plan": plan}

        if action == "disable_hands":
            self.clear_pending()
            self.auth.disable_hands()
            self._audit("voice_dispatch:disable_hands", {"transcript": transcript})
            return {"status": "HANDS_DISABLED", "plan": plan}

        if action in ("empty", "ignored_no_wake", "wake_only"):
            return {"status": action.upper(), "plan": plan}

        if action == "query_status":
            return {"status": "OK", "plan": plan, "sessions": self.auth.summary()}

        if action == "unmapped_command":
            self._audit("voice_dispatch:rejected_unmapped", {"transcript": transcript})
            return {"status": "BLOCKED_UNMAPPED", "plan": plan}

        if action == "file_search_workflow":
            self.auth.require_vision()
            res = None
            if plan["query"]:
                targets = FOLDER_ALIASES if plan["folder"] == "all" else (plan["folder"],)
                all_matches = []
                searched = []
                for f_alias in targets:
                    try:
                        partial = search_local_files(self.root, plan["query"], folder=f_alias)
                        searched.append(f_alias)
                        all_matches.extend(partial["matches"])
                    except RuntimeError:
                        continue
                res = {
                    "folder": plan["folder"],
                    "folders_searched": searched,
                    "query": plan["query"],
                    "count": len(all_matches),
                    "matches": all_matches[:50],
                }
            explorer_res = None
            if plan["open_explorer"]:
                self.auth.require_hands()
                explorer_res = self.launch_app_fn("explorer")
            self._audit("voice_dispatch:file_search", {"folder": plan["folder"], "query": plan["query"], "hits": res["count"] if res else 0})
            return {"status": "COMPLETED", "plan": plan, "search_result": res, "explorer": explorer_res}

        if action == "launch_app":
            self.auth.require_hands()
            launched = self.launch_app_fn(plan["app"])
            self._audit("voice_dispatch:launch_app", {"app": plan["app"]})
            return {"status": "COMPLETED", "plan": plan, "launch": launched}

        if action == "open_url":
            self.auth.require_hands()
            self.open_url_fn(plan["url"])
            self._audit("voice_dispatch:open_url", {"url": plan["url"]})
            return {"status": "COMPLETED", "plan": plan, "url": plan["url"]}

        if action == "create_spreadsheet":
            self.auth.require_hands()
            target = plan.get("target", "excel")
            if target == "google_sheets":
                url = "https://sheets.new"
                self.open_url_fn(url)
                self._audit("voice_dispatch:create_spreadsheet", {"target": "google_sheets"})
                return {"status": "COMPLETED", "plan": plan, "url": url}
            ws = (Path(self.root) / "workspace").resolve()
            ws.mkdir(parents=True, exist_ok=True)
            stem = sanitize_sheet_title(plan.get("title", "Spreadsheet"))
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            dest = (ws / f"{stem}_{stamp}.xlsx").resolve()
            if dest.parent != ws:
                raise RuntimeError("Invalid spreadsheet path.")
            create_xlsx_workbook(
                dest,
                sheet_name=stem,
                headers=plan.get("headers") or [],
                rows=plan.get("rows") or [],
            )
            self.launch_file_fn(dest)
            self._audit("voice_dispatch:create_spreadsheet", {"target": "excel", "file": dest.name})
            return {"status": "COMPLETED", "plan": plan, "path": str(dest)}

        if action == "email_compose_workflow":
            self.auth.require_hands()
            self.open_url_fn(plan["compose_url"])
            confirm_id = None
            status = "DRAFT_OPENED"
            if plan["confirmation_required"]:
                confirm_id = uuid.uuid4().hex[:8]
                self.pending_confirmations[confirm_id] = {
                    "action": "send_email",
                    "to": plan["recipient_email"] or plan["recipient_label"],
                    "subject": plan["subject"],
                }
                status = "DRAFT_OPENED_CONFIRM_REQUIRED"
            self._audit(
                "voice_dispatch:email_compose",
                {"provider": plan["provider"], "confirm_required": plan["confirmation_required"], "confirm_id": confirm_id},
            )
            return {
                "status": status,
                "plan": plan,
                "compose_url": plan["compose_url"],
                "confirmation_id": confirm_id,
                "rail_message": (
                    "Compose draft opened cleanly. Irreversible 'Send' is blocked until human confirms or clicks Send."
                    if plan["confirmation_required"]
                    else "Compose draft opened cleanly."
                ),
            }

        raise RuntimeError(f"Unsupported planned action: {action}")

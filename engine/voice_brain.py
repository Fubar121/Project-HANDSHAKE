"""HS-041 Conversational AI Voice Brain (OpenAI Tool Planner, Contacts, Multi-Turn Clarification, .xlsx Builder).

Turns local Whisper transcripts into ChatGPT-smart multi-turn tool plans while preserving
HANDSHAKE's fail-closed SessionAuth, confirmation rails, and instant local safety reflexes:
- Instant local bypass for Reserve Chute / Emergency Stop (never waits for cloud calls).
- Optional OpenAI API planner (API key held strictly in volatile memory, never saved to disk)
  with graceful offline/local multi-turn fallback.
- Local ContactBook (config/contacts.json, gitignored) with ambiguous/missing-email clarification.
- Pure-stdlib OOXML .xlsx spreadsheet generator (opens directly in Microsoft Excel).
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from session_auth import _atomic_write, _check_regular
from voice_control import normalize_spoken, parse_voice_intent

DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"
MAX_CONTACTS = 500
MAX_HISTORY_TURNS = 8

SAFE_FILE_STEM = re.compile(r"[^A-Za-z0-9_-]+")


def sanitize_sheet_title(title: str) -> str:
    cleaned = SAFE_FILE_STEM.sub("_", (title or "Spreadsheet").strip()).strip("_")
    return (cleaned or "Spreadsheet")[:40]


def create_xlsx_workbook(
    dest_path: Path,
    *,
    sheet_name: str = "Sheet1",
    headers: list[str] | None = None,
    rows: list[list[object]] | None = None,
) -> Path:
    """Write a clean valid OOXML .xlsx file using pure Python stdlib (zero external deps)."""
    dest_path = Path(dest_path)
    if dest_path.suffix.lower() != ".xlsx":
        dest_path = dest_path.with_suffix(".xlsx")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists() or dest_path.is_symlink():
        _check_regular(dest_path)

    all_rows: list[list[object]] = []
    if headers:
        all_rows.append(list(headers))
    if rows:
        all_rows.extend(list(r) for r in rows)

    def col_letter(idx: int) -> str:
        out = ""
        n = idx + 1
        while n > 0:
            n, rem = divmod(n - 1, 26)
            out = chr(65 + rem) + out
        return out

    row_xml = []
    for r_idx, row in enumerate(all_rows, start=1):
        cells = []
        for c_idx, val in enumerate(row):
            if val is None or val == "":
                continue
            ref = f"{col_letter(c_idx)}{r_idx}"
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                cells.append(f'<c r="{ref}"><v>{val}</v></c>')
            else:
                txt = xml_escape(str(val)[:2000])
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{txt}</t></is></c>')
        if cells:
            row_xml.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    safe_sheet = xml_escape((sheet_name or "Sheet1")[:31])
    sheet_data = "".join(row_xml)
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{sheet_data}</sheetData>"
        "</worksheet>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{safe_sheet}" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        "</Relationships>"
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="1"><fill><patternFill patternType="none"/></fill></fills>'
        '<borders count="1"><border/></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/></cellXfs>'
        "</styleSheet>"
    )

    tmp_path = dest_path.with_name(f".{dest_path.name}.tmp")
    try:
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", content_types)
            zf.writestr("_rels/.rels", rels)
            zf.writestr("xl/workbook.xml", workbook_xml)
            zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
            zf.writestr("xl/styles.xml", styles_xml)
            zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
        os.replace(tmp_path, dest_path)
    finally:
        tmp_path.unlink(missing_ok=True)
    return dest_path


class ContactBook:
    """Local JSON contact store for name lookup & disambiguation (config/contacts.json)."""

    def __init__(self, config_dir: Path):
        self.config_dir = Path(config_dir)
        self.path = self.config_dir / "contacts.json"

    def load(self) -> list[dict[str, str]]:
        if not self.path.exists():
            return []
        try:
            _check_regular(self.path)
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            items = raw.get("contacts", []) if isinstance(raw, dict) else []
            out: list[dict[str, str]] = []
            for item in items[:MAX_CONTACTS]:
                if isinstance(item, dict) and item.get("name") and item.get("email"):
                    out.append({"name": str(item["name"]).strip()[:80], "email": str(item["email"]).strip().lower()[:160]})
            return out
        except Exception:
            return []

    def as_map(self) -> dict[str, str]:
        return {c["name"].lower(): c["email"] for c in self.load()}

    def save(self, contacts: list[dict[str, str]]):
        self.config_dir.mkdir(parents=True, exist_ok=True)
        payload = {"contacts": contacts[:MAX_CONTACTS]}
        data = json.dumps(payload, ensure_ascii=True, indent=2).encode("utf-8")
        _atomic_write(self.path, data)

    def lookup(self, query: str) -> dict:
        q = " ".join((query or "").strip().lower().split())
        if not q:
            return {"status": "missing", "matches": []}
        contacts = self.load()
        exact = [c for c in contacts if c["name"].lower() == q]
        if len(exact) == 1:
            return {"status": "exact", "matches": exact}
        if len(exact) > 1:
            return {"status": "ambiguous", "matches": exact}

        q_tokens = q.split()
        partial = []
        for c in contacts:
            cname = c["name"].lower()
            words = cname.split()
            if all(any(w.startswith(qt) for w in words) for qt in q_tokens) or q in cname:
                partial.append(c)
        if len(partial) == 1:
            return {"status": "exact", "matches": partial}
        if len(partial) > 1:
            return {"status": "ambiguous", "matches": partial[:6]}
        return {"status": "missing", "matches": []}

    def upsert(self, name: str, email: str) -> dict[str, str]:
        clean_email = (email or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9_.+-]+@[a-z0-9-]+\.[a-z0-9-.]+", clean_email):
            raise ValueError("Invalid email address.")
        clean_name = " ".join((name or clean_email.split("@", 1)[0]).strip().split())[:80]
        contacts = self.load()
        for entry in contacts:
            if entry["email"].lower() == clean_email or entry["name"].lower() == clean_name.lower():
                entry["name"] = clean_name
                entry["email"] = clean_email
                self.save(contacts)
                return dict(entry)
        entry = {"name": clean_name, "email": clean_email}
        contacts.append(entry)
        self.save(contacts)
        return entry


def parse_spoken_email_and_name(text: str) -> tuple[str, str]:
    """Extract email + optional display name from natural dictation like 'John McVicker at Gmail.com'."""
    raw = (text or "").strip()
    low = raw.lower()

    # 1. Explicit @ format
    m_lit = re.search(r"([a-z0-9_.+-]+@[a-z0-9-]+\.[a-z0-9-.]+)", low)
    if m_lit:
        addr = m_lit.group(1)
        prefix = raw[: m_lit.start()].strip(" ,:-")
        return addr, prefix

    # 2. "<words> at <domain>.<tld>" (Whisper frequently transcribes "@" as " at " while keeping ".com")
    m_at_tld = re.search(r"\b([a-z0-9_.\s-]{2,50}?)\s+at\s+([a-z0-9-]+(?:\.[a-z0-9-]+)+)\b", low)
    if m_at_tld:
        raw_slice = " ".join(raw[m_at_tld.start(1) : m_at_tld.end(1)].split())
        display_name = re.sub(r"^(?:his email is|her email is|email is|the email is|it is|its|it's|to)\s+", "", raw_slice, flags=re.I).strip()
        raw_user = display_name.lower()
        if raw_user:
            local_part = re.sub(r"[^a-z0-9_.+-]+", "", raw_user.replace(" ", ""))
            if local_part:
                addr = f"{local_part}@{m_at_tld.group(2)}"
                return addr, display_name

    # 3. "<words> at <domain> dot <tld>"
    m_dot = re.search(r"\b([a-z0-9_.\s-]{2,50}?)\s+at\s+([a-z0-9-]+)\s+dot\s+([a-z]{2,10})\b", low)
    if m_dot:
        raw_slice = " ".join(raw[m_dot.start(1) : m_dot.end(1)].split())
        display_name = re.sub(r"^(?:his email is|her email is|email is|the email is|it is|to)\s+", "", raw_slice, flags=re.I).strip()
        raw_user = display_name.lower()
        if raw_user:
            local_part = re.sub(r"[^a-z0-9_.+-]+", "", raw_user.replace(" ", ""))
            if local_part:
                addr = f"{local_part}@{m_dot.group(2)}.{m_dot.group(3)}"
                return addr, display_name

    return "", ""


PLANNER_SYSTEM_PROMPT = """You are Ele, the voice brain of HANDSHAKE on Windows.
You interpret natural spoken user requests (including casual or imperfect Whisper transcripts) and reply ONLY with strict JSON.

Allowed actions:
1. "email_compose": {"to_name": str, "to_email": str, "subject": str, "body": str, "provider": "gmail_web"|"mailto", "wants_send": bool, "save_contact": bool}
2. "create_spreadsheet": {"title": str, "headers": list[str], "rows": list[list], "target": "excel"|"google_sheets"}
3. "file_search": {"query": str, "folder": "all"|"desktop"|"documents"|"downloads"|"development"|"workspace", "open_explorer": bool}
4. "web_search": {"query": str, "engine": "google"|"youtube"|"github"|"bing"|"duckduckgo"}
5. "launch_app": {"app": one of ["calculator","cmd","explorer","mspaint","notepad","powershell","snippingtool","taskmgr","vscode"]}
6. "open_url": {"url": "https://..."}
7. "query_status": {}
8. "disable_hands": {}
9. "ask_user": {"question": str, "missing_slot": "email"|"contact_choice"|"general", "target_name": str, "candidates": list[dict], "draft": dict}
10. "reply_only": {"spoken_reply": str}

Always include top-level keys:
{
  "action": "<one of the 10 above>",
  "args": { ... },
  "spoken_reply": "Brief 1-2 sentence natural spoken response for the user."
}

Critical behavior rules:
- If the user wants to email a named person (e.g. "create an email to John"):
  * Check `contacts` provided in context.
  * If 1 clear match exists, use that contact's `email` in `email_compose`.
  * If 2+ matches exist for that name, MUST choose `ask_user` (`missing_slot="contact_choice"`, list the names concisely in `question` & `spoken_reply`, preserve any subject/body in `draft`).
  * If 0 matches exist and no email address was given, MUST choose `ask_user` (`missing_slot="email"`, `question="I don't see an email for <Name>. What is their email address?"`, preserve `draft`).
- If `pending_clarification` is set and the user answers (e.g. "John McVicker at Gmail.com" or "John McVicker"):
  * Convert spoken addresses cleanly (`"John McVicker at Gmail.com"` -> `"johnmcvicker@gmail.com"`).
  * Complete the pending `email_compose` with `save_contact: true` when a new address is supplied.
- For spreadsheets ("create a spreadsheet", "open a blank excel sheet", "make a google sheet"): use `create_spreadsheet`.
- For file searches ("search my files for anything having to do with Bob"): strip conversational filler down to the real keyword (`query: "bob"`).
- Never claim an email was sent automatically; drafts always keep Send manual.
- Keep `spoken_reply` warm, natural, and under 25 words."""


def call_openai_planner(
    transcript: str,
    *,
    api_key: str,
    contacts: list[dict[str, str]],
    session_status: dict,
    pending: dict | None = None,
    history: list[dict[str, str]] | None = None,
    model: str | None = None,
    timeout_s: float = 12.0,
) -> dict:
    """Call OpenAI Chat Completions with strict JSON response format (stdlib only)."""
    chosen_model = (model or os.environ.get("HS_VOICE_MODEL") or DEFAULT_OPENAI_MODEL).strip()
    context_msg = {
        "transcript": transcript,
        "contacts": contacts[:80],
        "session_status": {
            "hands_enabled": bool(session_status.get("hands_enabled")),
            "vision_enabled": bool(session_status.get("vision_enabled")),
        },
        "pending_clarification": pending,
        "recent_history": (history or [])[-6:],
    }
    body = json.dumps(
        {
            "model": chosen_model,
            "temperature": 0.1,
            "max_tokens": 350,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(context_msg, ensure_ascii=True)},
            ],
        },
        ensure_ascii=True,
    ).encode("utf-8")

    req = urllib.request.Request(
        OPENAI_CHAT_URL,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key.strip()}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:180]
        raise RuntimeError(f"OpenAI HTTP {exc.code}: {err_body}") from exc
    except Exception as exc:
        raise RuntimeError(f"OpenAI request failed: {type(exc).__name__}") from exc

    choices = raw.get("choices") or []
    if not choices:
        raise RuntimeError("OpenAI returned no choices.")
    content = ((choices[0].get("message") or {}).get("content") or "").strip()
    parsed = json.loads(content)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("action"), str):
        raise RuntimeError("OpenAI returned invalid JSON plan.")
    return parsed


@dataclass
class VoiceSessionBrain:
    """Multi-turn voice brain combining instant safety checks, contacts, OpenAI NLU, and offline fallback."""

    root: Path
    dispatcher: object
    contacts: ContactBook | None = None
    openai_api_key: str = ""
    planner_fn: object = None
    history: list[dict[str, str]] = field(default_factory=list)
    pending: dict | None = None

    def __post_init__(self):
        self.root = Path(self.root)
        if self.contacts is None:
            self.contacts = ContactBook(self.root / "config")
        if self.planner_fn is None:
            self.planner_fn = call_openai_planner

    def _record_turn(self, role: str, text: str):
        self.history.append({"role": role, "text": " ".join(str(text).split())[:220]})
        if len(self.history) > MAX_HISTORY_TURNS:
            self.history = self.history[-MAX_HISTORY_TURNS:]

    def _resolve_pending_locally(self, transcript: str) -> dict | None:
        if not self.pending:
            return None
        ptype = self.pending.get("missing_slot", "")
        draft = dict(self.pending.get("draft") or {})
        target_name = self.pending.get("target_name", "")

        if ptype == "contact_choice":
            candidates = self.pending.get("candidates") or []
            norm = normalize_spoken(transcript)
            for idx, cand in enumerate(candidates):
                cname = cand.get("name", "").lower()
                ordinal_hit = (idx == 0 and "first" in norm) or (idx == 1 and "second" in norm) or (idx == 2 and "third" in norm)
                if cname and (cname in norm or any(part in norm for part in cname.split() if len(part) > 2)) or ordinal_hit:
                    self.pending = None
                    return {
                        "action": "email_compose",
                        "args": {
                            "to_name": cand["name"],
                            "to_email": cand["email"],
                            "subject": draft.get("subject", ""),
                            "body": draft.get("body", ""),
                            "provider": draft.get("provider", "gmail_web"),
                            "wants_send": bool(draft.get("wants_send")),
                            "save_contact": False,
                        },
                        "spoken_reply": f"Opening Gmail draft to {cand['name']}.",
                    }

        addr, spoken_name = parse_spoken_email_and_name(transcript)
        if addr:
            chosen_name = spoken_name or target_name or addr.split("@", 1)[0]
            self.pending = None
            provider = "gmail_web" if "gmail" in transcript.lower() else draft.get("provider", "gmail_web")
            return {
                "action": "email_compose",
                "args": {
                    "to_name": chosen_name,
                    "to_email": addr,
                    "subject": draft.get("subject", ""),
                    "body": draft.get("body", ""),
                    "provider": provider,
                    "wants_send": bool(draft.get("wants_send")),
                    "save_contact": True,
                },
                "spoken_reply": f"Got it, opening Gmail draft to {addr}.",
            }
        return None

    def _plan_offline(self, transcript: str, *, require_wake: bool) -> dict:
        pending_res = self._resolve_pending_locally(transcript)
        if pending_res is not None:
            return pending_res

        from voice_dispatcher import plan_spoken_workflow

        # When in follow-up clarification, parse without wake
        plan = plan_spoken_workflow(transcript, require_wake=require_wake, contacts=self.contacts.as_map())
        act = plan["action"]
        if act == "email_compose_workflow":
            to_email = plan.get("recipient_email", "")
            to_label = plan.get("recipient_label", "")
            if not to_email and to_label:
                lookup = self.contacts.lookup(to_label)
                if lookup["status"] == "exact":
                    m = lookup["matches"][0]
                    return {
                        "action": "email_compose",
                        "args": {
                            "to_name": m["name"],
                            "to_email": m["email"],
                            "subject": plan.get("subject", ""),
                            "body": plan.get("body", ""),
                            "provider": plan.get("provider", "gmail_web"),
                            "wants_send": bool(plan.get("wants_send")),
                        },
                        "spoken_reply": f"Opening Gmail draft to {m['name']}.",
                    }
                if lookup["status"] == "ambiguous":
                    names = ", ".join(c["name"] for c in lookup["matches"][:3])
                    return {
                        "action": "ask_user",
                        "args": {
                            "question": f"I found {len(lookup['matches'])} contacts for {to_label.title()}: {names}. Which one?",
                            "missing_slot": "contact_choice",
                            "target_name": to_label.title(),
                            "candidates": lookup["matches"],
                            "draft": {"subject": plan.get("subject", ""), "body": plan.get("body", ""), "provider": plan.get("provider", "gmail_web"), "wants_send": bool(plan.get("wants_send"))},
                        },
                        "spoken_reply": f"I found multiple matches for {to_label.title()}: {names}. Which one?",
                    }
                return {
                    "action": "ask_user",
                    "args": {
                        "question": f"I don't see an email for {to_label.title()}. What is their email address?",
                        "missing_slot": "email",
                        "target_name": to_label.title(),
                        "candidates": [],
                        "draft": {"subject": plan.get("subject", ""), "body": plan.get("body", ""), "provider": plan.get("provider", "gmail_web"), "wants_send": bool(plan.get("wants_send"))},
                    },
                    "spoken_reply": f"I don't see an email for {to_label.title()}. What is his email address?",
                }
            if not to_email and not to_label:
                return {
                    "action": "ask_user",
                    "args": {
                        "question": "Who should I address the email to?",
                        "missing_slot": "email",
                        "target_name": "",
                        "candidates": [],
                        "draft": {"subject": plan.get("subject", ""), "body": plan.get("body", ""), "provider": plan.get("provider", "gmail_web"), "wants_send": bool(plan.get("wants_send"))},
                    },
                    "spoken_reply": "Who should I address the email to?",
                }
            return {
                "action": "email_compose",
                "args": {
                    "to_name": to_label,
                    "to_email": to_email,
                    "subject": plan.get("subject", ""),
                    "body": plan.get("body", ""),
                    "provider": plan.get("provider", "gmail_web"),
                    "wants_send": bool(plan.get("wants_send")),
                },
                "spoken_reply": f"Opening Gmail draft to {to_email}.",
            }
        return {"_legacy_plan": plan}

    def _to_dispatcher_plan(self, brain_plan: dict, transcript: str) -> tuple[dict | None, dict | None]:
        """Convert brain JSON plan into a VoiceDispatcher plan OR an interactive clarification/reply."""
        if "_legacy_plan" in brain_plan:
            return brain_plan["_legacy_plan"], None

        act = brain_plan.get("action", "")
        args = brain_plan.get("args") or {}
        spoken = str(brain_plan.get("spoken_reply") or "").strip()

        if act == "ask_user":
            self.pending = {
                "missing_slot": args.get("missing_slot", "general"),
                "target_name": args.get("target_name", ""),
                "candidates": list(args.get("candidates") or []),
                "draft": dict(args.get("draft") or {}),
            }
            q = str(args.get("question") or spoken or "Could you clarify?").strip()
            return None, {"outcome": "ask_user", "spoken_reply": spoken or q, "action_label": q, "needs_followup": True}

        if act == "reply_only":
            reply = str(args.get("spoken_reply") or spoken or "Okay.").strip()
            return None, {"outcome": "reply_only", "spoken_reply": reply, "action_label": reply, "needs_followup": False}

        if act == "query_status":
            return {"action": "query_status", "tier": "READONLY"}, {"spoken_reply": spoken}

        if act == "disable_hands":
            return {"action": "disable_hands", "tier": "SAFETY"}, {"spoken_reply": spoken or "Hands stopped."}

        if act == "launch_app":
            return {"action": "launch_app", "tier": "REVERSIBLE", "app": str(args.get("app", "")).lower().strip()}, {"spoken_reply": spoken}

        if act == "open_url":
            return {"action": "open_url", "tier": "REVERSIBLE", "url": str(args.get("url", "")).strip()}, {"spoken_reply": spoken}

        if act == "web_search":
            from power_tools import build_search_url

            q = str(args.get("query", "")).strip()
            eng = str(args.get("engine", "google")).strip().lower()
            if not q:
                return None, {"outcome": "ask_user", "spoken_reply": "What would you like me to search for?", "action_label": "Search what?", "needs_followup": True}
            return {"action": "open_url", "tier": "REVERSIBLE", "url": build_search_url(q, engine=eng), "query": q, "engine": eng}, {
                "spoken_reply": spoken or f"Searching {eng} for {q}."
            }

        if act == "file_search":
            return {
                "action": "file_search_workflow",
                "tier": "REVERSIBLE" if args.get("open_explorer") else "READONLY",
                "query": str(args.get("query", "")).strip(),
                "folder": str(args.get("folder", "all")).strip().lower() or "all",
                "open_explorer": bool(args.get("open_explorer")),
            }, {"spoken_reply": spoken}

        if act == "create_spreadsheet":
            target = str(args.get("target", "excel")).strip().lower()
            if target not in ("excel", "google_sheets"):
                target = "excel"
            return {
                "action": "create_spreadsheet",
                "tier": "REVERSIBLE",
                "title": str(args.get("title", "")).strip() or "Spreadsheet",
                "headers": list(args.get("headers") or []),
                "rows": list(args.get("rows") or []),
                "target": target,
            }, {"spoken_reply": spoken or "Created a blank spreadsheet and opened it."}

        if act == "email_compose":
            to_email = str(args.get("to_email", "")).strip()
            to_name = str(args.get("to_name", "")).strip()
            subject = str(args.get("subject", "")).strip()
            body = str(args.get("body", "")).strip()
            provider = str(args.get("provider", "gmail_web")).strip()
            wants_send = bool(args.get("wants_send", False))

            if not to_email and to_name:
                lookup = self.contacts.lookup(to_name)
                if lookup["status"] == "exact":
                    to_email = lookup["matches"][0]["email"]
                    to_name = lookup["matches"][0]["name"]
                elif lookup["status"] == "ambiguous":
                    names = ", ".join(c["name"] for c in lookup["matches"][:3])
                    self.pending = {
                        "missing_slot": "contact_choice",
                        "target_name": to_name,
                        "candidates": lookup["matches"],
                        "draft": {"subject": subject, "body": body, "provider": provider, "wants_send": wants_send},
                    }
                    q = f"I found {len(lookup['matches'])} contacts for {to_name}: {names}. Which one?"
                    return None, {"outcome": "ask_user", "spoken_reply": q, "action_label": q, "needs_followup": True}
                else:
                    self.pending = {
                        "missing_slot": "email",
                        "target_name": to_name,
                        "candidates": [],
                        "draft": {"subject": subject, "body": body, "provider": provider, "wants_send": wants_send},
                    }
                    q = f"I don't see an email for {to_name}. What is their email address?"
                    return None, {"outcome": "ask_user", "spoken_reply": q, "action_label": q, "needs_followup": True}
            elif not to_email and not to_name:
                self.pending = {
                    "missing_slot": "email",
                    "target_name": "",
                    "candidates": [],
                    "draft": {"subject": subject, "body": body, "provider": provider, "wants_send": wants_send},
                }
                q = "Who would you like to email?"
                return None, {"outcome": "ask_user", "spoken_reply": q, "action_label": q, "needs_followup": True}

            if to_email and args.get("save_contact"):
                try:
                    self.contacts.upsert(to_name or to_email.split("@", 1)[0], to_email)
                except ValueError:
                    pass

            from power_tools import build_message_draft_url
            from voice_dispatcher import build_gmail_compose_url

            compose_url = (
                build_gmail_compose_url(to=to_email, subject=subject, body=body)
                if provider == "gmail_web"
                else build_message_draft_url("email", to_email, body, subject=subject)
            )
            return {
                "action": "email_compose_workflow",
                "tier": "IRREVERSIBLE_CONFIRM" if wants_send else "REVERSIBLE",
                "provider": provider,
                "compose_url": compose_url,
                "recipient_email": to_email,
                "recipient_label": to_name or to_email,
                "subject": subject,
                "body": body,
                "wants_send": wants_send,
                "confirmation_required": wants_send,
                "blocked_auto_action": "send_email" if wants_send else None,
            }, {"spoken_reply": spoken or f"Opening Gmail draft to {to_email}."}

        return {"action": "unmapped_command", "tier": "FAIL_CLOSED", "reason": "Unsupported action."}, {"spoken_reply": spoken}

    def handle_turn(self, transcript: str, *, require_wake: bool = False) -> dict:
        """Process one spoken utterance with multi-turn AI planning & fail-closed tool execution."""
        parsed = parse_voice_intent(transcript, require_wake=(require_wake and not bool(self.pending)))
        intent = parsed["intent"]

        # 1. Instant local kill switch & silence/wake gating (NEVER waits on cloud!)
        if intent == "reserve_chute":
            self.pending = None
            res = self.dispatcher.execute_plan({"action": "reserve_chute", "tier": "EMERGENCY", "parsed": parsed}, transcript)
            return {
                "outcome": "emergency",
                "text": transcript,
                "wake_armed": False,
                "needs_followup": False,
                "action_label": "RESERVE CHUTE TRIGGERED",
                "spoken_reply": "Reserve chute triggered. Everything stopped.",
                "result": res,
            }
        if intent == "empty":
            return {"outcome": "ignored_empty", "text": "", "wake_armed": not require_wake, "needs_followup": False, "action_label": "", "spoken_reply": ""}
        if intent == "ignored_no_wake":
            return {
                "outcome": "ignored_no_wake",
                "text": transcript,
                "wake_armed": False,
                "needs_followup": False,
                "action_label": f'No wake ("{transcript[:22]}")',
                "spoken_reply": "",
            }
        if intent == "wake_only":
            return {
                "outcome": "wake_armed",
                "text": transcript,
                "wake_armed": True,
                "needs_followup": True,
                "action_label": "Listening for command...",
                "spoken_reply": "",
            }

        if parsed["wake_triggered"]:
            utterance = re.sub(
                r"^.*?\b(?:(?:hey|ok|okay)\s+)?hand\s*shakes?\b[\s,.:;-]*",
                "",
                transcript.strip(),
                count=1,
                flags=re.I,
            ).strip() or parsed["command_text"]
        else:
            utterance = transcript.strip()
        effective_require_wake = False  # Already verified wake above (or inside pending clarification)
        self._record_turn("user", utterance)

        # 2. Plan via OpenAI (when key loaded in memory) with clean offline multi-turn fallback
        brain_plan = None
        planner_used = "local"
        api_error = ""
        if self.openai_api_key.strip():
            try:
                brain_plan = self.planner_fn(
                    utterance,
                    api_key=self.openai_api_key.strip(),
                    contacts=self.contacts.load(),
                    session_status=self.dispatcher.auth.summary(),
                    pending=self.pending,
                    history=self.history,
                )
                planner_used = "openai"
            except Exception as exc:
                api_error = str(exc)[:140]
                brain_plan = None

        if brain_plan is None:
            brain_plan = self._plan_offline(utterance, require_wake=effective_require_wake)

        exec_plan, meta = self._to_dispatcher_plan(brain_plan, utterance)
        if exec_plan is None:
            reply = meta["spoken_reply"]
            self._record_turn("assistant", reply)
            return {
                "outcome": meta["outcome"],
                "text": transcript,
                "wake_armed": False,
                "needs_followup": bool(meta.get("needs_followup")),
                "action_label": meta.get("action_label", reply)[:70],
                "spoken_reply": reply,
                "planner": planner_used,
                "api_error": api_error,
            }

        try:
            res = self.dispatcher.execute_plan(exec_plan, utterance)
        except Exception as exc:
            msg = str(exc) or type(exc).__name__
            short = "Turn on Freefall (HANDS/VISION) first." if ("hands" in msg.lower() or "vision" in msg.lower()) else msg[:80]
            self._record_turn("assistant", short)
            return {
                "outcome": "blocked",
                "text": transcript,
                "wake_armed": False,
                "needs_followup": False,
                "action_label": short,
                "spoken_reply": short,
                "planner": planner_used,
                "api_error": api_error,
            }

        self.pending = None
        status = res.get("status", "")
        from voice_dispatcher import summarize_outcome

        label = summarize_outcome(res)
        if status == "BLOCKED_UNMAPPED":
            label = f'Unmapped: "{utterance[:28]}"'
            spoken = "I didn't match that to a Windows tool yet. Could you rephrase?"
        else:
            spoken = (meta or {}).get("spoken_reply") or label
        self._record_turn("assistant", spoken)
        return {
            "outcome": "dispatched",
            "text": transcript,
            "wake_armed": False,
            "needs_followup": False,
            "action_label": label,
            "spoken_reply": spoken,
            "result": res,
            "planner": planner_used,
            "api_error": api_error,
        }

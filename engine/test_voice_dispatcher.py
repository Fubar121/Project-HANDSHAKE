"""Offline regression tests for HS-040 Voice-to-Workflow Dispatcher (Skydive With Rails)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from session_auth import SessionAuth  # noqa: E402
from voice_dispatcher import VoiceDispatcher, plan_spoken_workflow  # noqa: E402


class VoiceDispatcherTests(unittest.TestCase):
    def test_gmail_send_stops_at_irreversible_confirm_rail(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root / "config"
            cfg.mkdir()
            auth = SessionAuth(cfg)
            auth.start_freefall(15)
            opened = []
            vd = VoiceDispatcher(
                root=root,
                auth=auth,
                contacts={"john": "john.doe@example.com"},
                open_url_fn=lambda url: opened.append(url),
            )
            out = vd.dispatch_transcript("Open my gmail and create a new email and send it to John saying see you at five")
            self.assertEqual(out["status"], "DRAFT_OPENED_CONFIRM_REQUIRED")
            self.assertEqual(len(opened), 1)
            self.assertIn("https://mail.google.com/mail/", opened[0])
            self.assertIn("to=john.doe%40example.com", opened[0])
            self.assertIn("see%20you%20at%20five", opened[0])
            self.assertTrue(out["plan"]["confirmation_required"])
            self.assertEqual(out["plan"]["blocked_auto_action"], "send_email")
            self.assertIsNotNone(out["confirmation_id"])
            self.assertEqual(len(vd.pending_confirmations), 1)

            # Reserve Chute clears pending confirmations immediately
            res = vd.dispatch_transcript("Reserve shoot emergency stop")
            self.assertEqual(res["status"], "EMERGENCY_STOPPED")
            self.assertEqual(len(vd.pending_confirmations), 0)
            self.assertTrue(auth.hands_stop.exists())

    def test_file_search_workflow_respects_vision_session_and_filters_secrets(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root / "config"
            ws = root / "workspace"
            cfg.mkdir()
            ws.mkdir()
            (ws / "bob_meeting_notes.txt").write_text("notes", encoding="utf-8")
            (ws / "bob_password.txt").write_text("secret!", encoding="utf-8")
            (ws / ".env").write_text("KEY=123", encoding="utf-8")

            auth = SessionAuth(cfg)
            vd = VoiceDispatcher(root=root, auth=auth, launch_app_fn=lambda app: {"launched": app})

            # Fails closed without VISION grant
            with self.assertRaises(RuntimeError):
                vd.dispatch_transcript("Search workspace for a file named bob")

            # Succeeds with VISION only when not opening Explorer, filtering secret files!
            auth.enable_vision(15)
            out = vd.dispatch_transcript("Search workspace for a file named bob")
            self.assertEqual(out["status"], "COMPLETED")
            names = [m["name"] for m in out["search_result"]["matches"]]
            self.assertEqual(names, ["bob_meeting_notes.txt"])

            # Opening Explorer additionally requires HANDS
            with self.assertRaises(RuntimeError):
                vd.dispatch_transcript("Open files and search workspace for a file named bob")

            auth.enable_hands(15)
            out2 = vd.dispatch_transcript("Open files and search workspace for a file named bob")
            self.assertEqual(out2["explorer"], {"launched": "explorer"})
            self.assertEqual(out2["search_result"]["count"], 1)

    def test_unmapped_and_allowlist_safety(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root / "config"
            cfg.mkdir()
            auth = SessionAuth(cfg)
            auth.start_freefall(15)
            launched = []
            vd = VoiceDispatcher(root=root, auth=auth, launch_app_fn=lambda a: launched.append(a) or {"app": a})

            # Unknown shell/destructive text fails closed
            bad = vd.dispatch_transcript("delete system32 and run arbitrary powershell script")
            self.assertEqual(bad["status"], "BLOCKED_UNMAPPED")

            # Allowlisted app works
            ok = vd.dispatch_transcript("Open calculator please")
            self.assertEqual(ok["status"], "COMPLETED")
            self.assertEqual(launched, ["calculator"])

            # Natural "Search the web for bananas" & "Search YouTube for ..." route safely
            urls = []
            vd_web = VoiceDispatcher(root=root, auth=auth, open_url_fn=lambda u: urls.append(u))
            w1 = vd_web.dispatch_transcript("Handshake, search the web for bananas", require_wake=True)
            self.assertEqual(w1["status"], "COMPLETED")
            self.assertEqual(urls[-1], "https://www.google.com/search?q=bananas")

            w2 = vd_web.dispatch_transcript("search google for python", require_wake=False)
            self.assertEqual(w2["status"], "COMPLETED")
            self.assertEqual(urls[-1], "https://www.google.com/search?q=python")

            w3 = vd_web.dispatch_transcript("search for bananas on youtube", require_wake=False)
            self.assertEqual(w3["status"], "COMPLETED")
            self.assertEqual(urls[-1], "https://www.youtube.com/results?search_query=bananas")

            # Wake-word gating rejects background chatter
            chat = vd.dispatch_transcript("open gmail and send email to john", require_wake=True)
            self.assertEqual(chat["status"], "IGNORED_NO_WAKE")


if __name__ == "__main__":
    print("HS-040 | voice dispatcher (skydive with rails) regression")
    unittest.main(verbosity=2)

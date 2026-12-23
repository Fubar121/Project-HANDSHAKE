"""Offline regression tests for HS-041 Conversational AI Voice Brain, Contacts, .xlsx Builder, and Follow-Up Clarification."""
from __future__ import annotations

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from session_auth import SessionAuth  # noqa: E402
from voice_brain import (  # noqa: E402
    ContactBook,
    VoiceSessionBrain,
    create_xlsx_workbook,
    parse_spoken_email_and_name,
)
from voice_dispatcher import VoiceDispatcher, plan_spoken_workflow  # noqa: E402


class VoiceBrainTests(unittest.TestCase):
    def test_spoken_email_and_filler_file_search(self):
        addr, name = parse_spoken_email_and_name("John McVicker at Gmail.com")
        self.assertEqual(addr, "johnmcvicker@gmail.com")
        self.assertEqual(name, "John McVicker")

        plan = plan_spoken_workflow("Search my files for anything having to do with Bob.")
        self.assertEqual(plan["action"], "file_search_workflow")
        self.assertEqual(plan["query"], "bob")

    def test_create_xlsx_workbook_and_dispatcher_spreadsheet(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root / "config"
            cfg.mkdir()
            p = create_xlsx_workbook(root / "sample.xlsx", sheet_name="Budget", headers=["Item", "Cost"], rows=[["Mic", 50]])
            self.assertTrue(p.is_file())
            with zipfile.ZipFile(p, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("[Content_Types].xml", names)
                self.assertIn("xl/worksheets/sheet1.xml", names)
                sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
                self.assertIn("Item", sheet_xml)
                self.assertIn(">50<", sheet_xml)

            auth = SessionAuth(cfg)
            opened_files = []
            vd = VoiceDispatcher(root=root, auth=auth, launch_file_fn=lambda fp: opened_files.append(Path(fp)))
            # Fails closed without HANDS
            with self.assertRaises(RuntimeError):
                vd.dispatch_transcript("Create a blank spreadsheet")

            auth.enable_hands(15)
            out = vd.dispatch_transcript("Create a blank spreadsheet")
            self.assertEqual(out["status"], "COMPLETED")
            self.assertEqual(len(opened_files), 1)
            self.assertTrue(opened_files[0].is_file())
            self.assertEqual(opened_files[0].parent.resolve(), (root / "workspace").resolve())

    def test_multiturn_contact_clarification_and_disambiguation(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root / "config"
            cfg.mkdir()
            auth = SessionAuth(cfg)
            auth.start_freefall(15)
            urls = []
            vd = VoiceDispatcher(root=root, auth=auth, open_url_fn=lambda u: urls.append(u))
            brain = VoiceSessionBrain(root=root, dispatcher=vd)

            # 1. Missing John triggers ask_user clarification instead of opening a blank Gmail tab
            t1 = brain.handle_turn("Create an email to John")
            self.assertEqual(t1["outcome"], "ask_user")
            self.assertTrue(t1["needs_followup"])
            self.assertIn("don't see an email for john", t1["spoken_reply"].lower())
            self.assertEqual(len(urls), 0)

            # 2. Spoken follow-up resolves address, saves ContactBook, and fills Gmail To:
            t2 = brain.handle_turn("John McVicker at Gmail.com", require_wake=True)
            self.assertEqual(t2["outcome"], "dispatched")
            self.assertEqual(len(urls), 1)
            self.assertIn("to=johnmcvicker%40gmail.com", urls[0])
            self.assertEqual(brain.contacts.lookup("john")["status"], "exact")

            # 3. Adding a second John causes clean disambiguation prompt
            brain.contacts.upsert("John Smith", "jsmith@example.com")
            t3 = brain.handle_turn("Create an email to John")
            self.assertEqual(t3["outcome"], "ask_user")
            self.assertIn("john mcvicker", t3["spoken_reply"].lower())
            self.assertIn("john smith", t3["spoken_reply"].lower())

            t4 = brain.handle_turn("the second one")
            self.assertEqual(t4["outcome"], "dispatched")
            self.assertIn("to=jsmith%40example.com", urls[-1])

    def test_openai_planner_hook_and_instant_kill_bypass(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root / "config"
            cfg.mkdir()
            auth = SessionAuth(cfg)
            auth.start_freefall(15)
            opened_files = []
            vd = VoiceDispatcher(root=root, auth=auth, launch_file_fn=lambda fp: opened_files.append(Path(fp)))

            calls = []

            def fake_planner(transcript, **kwargs):
                calls.append(transcript)
                return {
                    "action": "create_spreadsheet",
                    "args": {"title": "Expenses", "headers": ["Date", "Amount"], "rows": [], "target": "excel"},
                    "spoken_reply": "Opening your Expenses spreadsheet.",
                }

            brain = VoiceSessionBrain(root=root, dispatcher=vd, openai_api_key="sk-test-memory-only", planner_fn=fake_planner)

            # Reserve Chute MUST bypass cloud planner locally
            em = brain.handle_turn("Reserve chute emergency stop")
            self.assertEqual(em["outcome"], "emergency")
            self.assertEqual(len(calls), 0)
            self.assertTrue(auth.hands_stop.exists())

            # Re-enable hands & route natural request through OpenAI planner hook
            auth.start_freefall(15)
            res = brain.handle_turn("Hey Handshake, spin up an expenses sheet for me", require_wake=True)
            self.assertEqual(len(calls), 1)
            self.assertEqual(res["outcome"], "dispatched")
            self.assertEqual(res["planner"], "openai")
            self.assertTrue(opened_files[0].name.startswith("Expenses_"))


if __name__ == "__main__":
    print("HS-041 | conversational voice brain, contacts & spreadsheet regression")
    unittest.main(verbosity=2)

"""HS-038 Freefall power_tools unit tests (pure offline, no network or real input)."""
import contextlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root))

import power_tools as pt
from session_auth import SessionAuth


@contextlib.contextmanager
def no_mutex(config, **kwargs):
    yield


class Registry:
    def __init__(self):
        self.tools = {}

    def tool(self):
        def add(fn):
            self.tools[fn.__name__] = fn
            return fn
        return add


class PowerToolsTests(unittest.TestCase):
    def test_validate_open_url(self):
        self.assertEqual(pt.validate_open_url("https://example.com/a?b=1"), "https://example.com/a?b=1")
        self.assertEqual(pt.validate_open_url("mailto:a@example.com"), "mailto:a@example.com")
        self.assertEqual(pt.validate_open_url("sms:+15551234567?body=hi"), "sms:+15551234567?body=hi")
        for bad in ("file:///C:/Windows/win.ini", "javascript:alert(1)", "cmd://calc", "http://"):
            with self.assertRaises(RuntimeError):
                pt.validate_open_url(bad)

    def test_build_search_url(self):
        self.assertIn("google.com/search?q=python+mcp", pt.build_search_url("python mcp", "google"))
        self.assertIn("github.com/search?q=handshake", pt.build_search_url("handshake", "github"))
        with self.assertRaises(RuntimeError):
            pt.build_search_url("test", "unknown_engine")
        with self.assertRaises(RuntimeError):
            pt.build_search_url("   ", "google")

    def test_build_message_draft_url(self):
        em = pt.build_message_draft_url("email", "bob@example.com", "Hello there", subject="Hi")
        self.assertTrue(em.startswith("mailto:bob%40example.com?"))
        self.assertIn("subject=Hi", em)
        self.assertIn("body=Hello%20there", em)
        sms = pt.build_message_draft_url("sms", "+1 (555) 123-4567", "On my way")
        self.assertEqual(sms, "sms:+15551234567?body=On%20my%20way")
        wa = pt.build_message_draft_url("whatsapp", "+1-555-123-4567", "Yo")
        self.assertEqual(wa, "https://wa.me/15551234567?text=Yo")
        with self.assertRaises(RuntimeError):
            pt.build_message_draft_url("carrier_pigeon", "x", "y")

    def test_ssrf_blocks_private_hosts(self):
        for ip in ("127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254"):
            with patch.object(pt.socket, "getaddrinfo", return_value=[(None, None, None, None, (ip, 0))]):
                with self.assertRaisesRegex(RuntimeError, "private"):
                    pt._assert_public_host("internal.test")

    def test_html_to_text(self):
        cleaned = pt._html_to_text("<html><style>x{}</style><script>bad()</script><body><h1>Hello</h1><p>A &amp; B</p></body></html>")
        self.assertIn("Hello", cleaned)
        self.assertIn("A & B", cleaned)
        self.assertNotIn("bad()", cleaned)

    def test_local_file_search_skips_sensitive(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        (base / "development").mkdir()
        (base / "development" / "report_notes.txt").write_text("ok")
        (base / "development" / "api_key_notes.txt").write_text("nope")
        (base / "development" / "notes.env").write_text("nope")
        res = pt.search_local_files(base, "notes", folder="development")
        self.assertEqual([m["name"] for m in res["matches"]], ["report_notes.txt"])
        with self.assertRaises(RuntimeError):
            pt.search_local_files(base, "x", folder="system32")

    def test_registration_and_gates(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = Path(tmp.name)
        auth = SessionAuth(cfg, mutex_factory=no_mutex)
        auth.hands_stop.touch()
        auth.vision_stop.touch()
        reg = Registry()
        pt.register(reg, auth, Mock(), cfg)
        expected = {
            "desktop_cursor", "clipboard_read", "fetch_webpage", "find_files",
            "clipboard_write", "desktop_paste", "desktop_drag", "desktop_click_start",
            "open_url", "web_search", "draft_message", "media_control",
        }
        self.assertEqual(set(reg.tools.keys()), expected)
        with self.assertRaisesRegex(RuntimeError, "disabled"):
            reg.tools["clipboard_read"]()
        with self.assertRaisesRegex(RuntimeError, "disabled"):
            reg.tools["web_search"]("test")


if __name__ == "__main__":
    print("HS-038 | Power tools unit tests", flush=True)
    if not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])).wasSuccessful():
        sys.exit(1)

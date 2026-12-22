"""HS-038 Freefall session authorization and desktop tool integration tests."""
import contextlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root))

from authorization import read_epoch
from session_auth import SessionAuth, normalize_scope, scope_allows


@contextlib.contextmanager
def no_mutex(config, **kwargs):
    yield


class SessionAuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = Path(self.tmp.name)
        self.now = 1000.0
        self.auth = SessionAuth(self.cfg, mutex_factory=no_mutex, clock=lambda: self.now)
        self.auth.hands_stop.touch()
        self.auth.vision_stop.touch()

    def test_default_disabled(self):
        self.assertFalse(self.auth.summary()["hands_enabled"])
        self.assertFalse(self.auth.summary()["vision_enabled"])
        with self.assertRaisesRegex(RuntimeError, "disabled"):
            self.auth.require_hands()
        with self.assertRaisesRegex(RuntimeError, "disabled"):
            self.auth.require_vision()

    def test_freefall_session_and_expiry(self):
        grants = self.auth.start_freefall(30)
        self.assertTrue(self.auth.summary()["hands_enabled"])
        self.assertTrue(self.auth.summary()["vision_enabled"])
        self.assertEqual(self.auth.require_hands("notepad.exe")["epoch"], grants["hands"]["epoch"])
        self.assertEqual(self.auth.require_vision()["epoch"], grants["vision"]["epoch"])
        self.assertFalse(self.auth.hands_revoked(grants["hands"]["epoch"], "notepad.exe"))
        self.now += 1799
        self.assertTrue(self.auth.summary()["hands_enabled"])
        self.now += 2
        self.assertFalse(self.auth.summary()["hands_enabled"])
        self.assertFalse(self.auth.summary()["vision_enabled"])
        with self.assertRaisesRegex(RuntimeError, "expired"):
            self.auth.require_hands()

    def test_scope_enforcement(self):
        self.assertEqual(normalize_scope(" Notepad.exe, chrome.exe, notepad.exe "), "notepad.exe,chrome.exe")
        self.assertEqual(normalize_scope("*"), "")
        self.assertTrue(scope_allows("notepad.exe,chrome.exe", "Notepad.exe"))
        self.assertFalse(scope_allows("notepad.exe,chrome.exe", "cmd.exe"))
        with self.assertRaises(RuntimeError):
            normalize_scope("../evil.exe")
        self.auth.enable_hands(15, scope="notepad.exe")
        self.auth.require_hands("notepad.exe")
        with self.assertRaisesRegex(RuntimeError, "outside the authorized"):
            self.auth.require_hands("powershell.exe")

    def test_disable_rotates_epoch_and_revokes(self):
        g = self.auth.enable_hands(15)
        old_epoch = g["epoch"]
        self.auth.disable_hands()
        self.assertTrue(self.auth.hands_stop.exists())
        self.assertFalse(self.auth.hands_grant.exists())
        self.assertNotEqual(read_epoch(self.auth.hands_epoch), old_epoch)
        self.assertTrue(self.auth.hands_revoked(old_epoch))

    def test_startup_clears_previous_sessions(self):
        self.auth.start_freefall(60)
        self.auth.clear_on_startup()
        self.assertFalse(self.auth.hands_grant.exists())
        self.assertFalse(self.auth.vision_grant.exists())
        self.assertFalse(self.auth.summary()["hands_enabled"])
        self.assertFalse(self.auth.summary()["vision_enabled"])

    def test_invalid_duration_rejected(self):
        for bad in (0, 5, 240, "30"):
            with self.assertRaises(RuntimeError):
                self.auth.enable_hands(bad)


class Registry:
    def __init__(self):
        self.tools = {}

    def tool(self):
        def add(fn):
            self.tools[fn.__name__] = fn
            return fn
        return add


class DesktopToolsRegistrationTests(unittest.TestCase):
    def test_registers_expected_freefall_tools(self):
        import desktop_tools
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        auth = SessionAuth(Path(tmp.name), mutex_factory=no_mutex)
        reg = Registry()
        desktop_tools.register(reg, auth, Mock(), "0.7.0-freefall")
        expected = {
            "desktop_info", "list_monitors", "vision_status", "hands_status",
            "active_window", "list_windows", "capture_screen",
            "desktop_controls", "desktop_control_plan",
            "desktop_click", "desktop_click_point", "desktop_type",
            "desktop_hotkey", "desktop_scroll", "desktop_window", "launch_app",
            "notepad_write", "calculator_info", "calculator_elements",
            "calculator_semantic_plan", "calculator_semantic_execute",
        }
        self.assertEqual(set(reg.tools.keys()), expected)

    def test_hotkey_rejects_bad_keys(self):
        import win32_native as w32
        with self.assertRaisesRegex(RuntimeError, "Unsupported key"):
            w32.send_hotkey(["ctrl", "nonexistent_key"], lambda: None)


if __name__ == "__main__":
    print("HS-038 | Freefall sessions and desktop tools", flush=True)
    if not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])).wasSuccessful():
        sys.exit(1)

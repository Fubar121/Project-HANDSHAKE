"""HS-038 Episode 2 tests: focus-theft detection, zero-duplicate resume, and tug-of-war guardrails."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root))

import win32_native as w32
from focus_guard import FocusLostError, FocusTelemetry, capture_foreground_info, run_with_focus_recovery
from win32_native import ForegroundChangedError


class FocusGuardTests(unittest.TestCase):
    def _thief(self, exe="toast_popup.exe", title="System Notification", hwnd=999):
        return {"hwnd": hwnd, "pid": 4242, "exe": exe, "title": title}

    def test_unprotected_focus_theft_aborts_with_progress_and_thief(self):
        events = []
        telemetry = FocusTelemetry(audit_fn=lambda k, d=None: events.append((k, d)))
        sent = []

        def execute(offset: int):
            msg = "Hello Project HANDSHAKE"
            for i in range(offset, len(msg)):
                if i == 14:
                    raise ForegroundChangedError("Foreground window changed during typing.", chars_sent=i)
                sent.append(msg[i])
            return {"status": "TYPED"}

        with self.assertRaises(FocusLostError) as ctx:
            run_with_focus_recovery(
                action_name="desktop_type",
                target_hwnd=101,
                target_exe="notepad.exe",
                acquire_focus=lambda h: {"hwnd": h, "verified": True},
                check_auth=lambda: None,
                execute_fn=execute,
                inspect_thief=self._thief,
                telemetry=telemetry,
                auto_recover=False,
            )

        self.assertEqual("".join(sent), "Hello Project ")
        self.assertEqual(ctx.exception.detail["offset"], 14)
        self.assertEqual(ctx.exception.detail["thief"]["exe"], "toast_popup.exe")
        summary = telemetry.summary()
        self.assertEqual(summary["interruptions_detected"], 1)
        self.assertEqual(summary["recoveries_succeeded"], 0)
        self.assertEqual(events[0][0], "focus_stolen")

    def test_protected_single_steal_resumes_with_zero_duplicates(self):
        events = []
        telemetry = FocusTelemetry(audit_fn=lambda k, d=None: events.append((k, d)))
        full_text = "Supervised hands with zero duplicate characters!"
        sent = []
        stole_once = {"done": False}
        t = [1.0]

        def clock():
            t[0] += 0.015
            return t[0]

        def execute(offset: int):
            for i in range(offset, len(full_text)):
                if i == 17 and not stole_once["done"]:
                    stole_once["done"] = True
                    raise ForegroundChangedError("Foreground changed", chars_sent=i)
                sent.append(full_text[i])
            return {"status": "TYPED", "characters": len(full_text)}

        result = run_with_focus_recovery(
            action_name="desktop_type",
            target_hwnd=202,
            target_exe="notepad.exe",
            acquire_focus=lambda h: {"hwnd": h, "verified": True, "used_attach_thread": True},
            check_auth=lambda: None,
            execute_fn=execute,
            inspect_thief=self._thief,
            telemetry=telemetry,
            auto_recover=True,
            max_recoveries=2,
            clock=clock,
        )

        self.assertEqual("".join(sent), full_text)
        self.assertEqual(result["focus_interruptions"], 1)
        self.assertEqual(result["recoveries_succeeded"], 1)
        self.assertEqual(result["recovery_events"][0]["offset"], 17)
        self.assertEqual(result["recovery_events"][0]["thief_exe"], "toast_popup.exe")
        self.assertTrue(result["recovery_events"][0]["used_attach_thread"])
        summary = telemetry.summary()
        self.assertEqual(summary["interruptions_detected"], 1)
        self.assertEqual(summary["recoveries_succeeded"], 1)
        self.assertEqual(summary["recoveries_aborted"], 0)
        self.assertEqual([e[0] for e in events], ["focus_stolen", "focus_recovered"])

    def test_rapid_resteal_aborts_to_prevent_human_tug_of_war(self):
        telemetry = FocusTelemetry()
        steal_count = [0]
        now = [10.0]

        def clock():
            # Advances slowly (< 50ms total), triggering rapid_re_steal_ms=250 guard on 2nd steal
            now[0] += 0.01
            return now[0]

        def execute(offset: int):
            steal_count[0] += 1
            raise ForegroundChangedError("Foreground changed", chars_sent=offset + 5)

        with self.assertRaises(FocusLostError) as ctx:
            run_with_focus_recovery(
                action_name="desktop_type",
                target_hwnd=303,
                target_exe="notepad.exe",
                acquire_focus=lambda h: {"hwnd": h, "verified": True},
                check_auth=lambda: None,
                execute_fn=execute,
                inspect_thief=lambda: self._thief(exe="user_clicked.exe", title="Browser"),
                telemetry=telemetry,
                auto_recover=True,
                max_recoveries=3,
                rapid_resteal_ms=250.0,
                clock=clock,
            )

        self.assertEqual(ctx.exception.detail["reason"], "rapid_re_steal_human_override")
        summary = telemetry.summary()
        self.assertEqual(summary["recoveries_succeeded"], 1)
        self.assertEqual(summary["recoveries_aborted"], 1)

    def test_max_recoveries_exceeded_aborts_fail_closed(self):
        telemetry = FocusTelemetry()
        now = [0.0]

        def clock():
            now[0] += 1.0  # > rapid_resteal_ms so bounded count triggers instead
            return now[0]

        def execute(offset: int):
            raise ForegroundChangedError("Foreground changed", chars_sent=offset)

        with self.assertRaises(FocusLostError) as ctx:
            run_with_focus_recovery(
                action_name="desktop_click",
                target_hwnd=404,
                target_exe="calc.exe",
                acquire_focus=lambda h: {"hwnd": h, "verified": True},
                check_auth=lambda: None,
                execute_fn=execute,
                inspect_thief=self._thief,
                telemetry=telemetry,
                auto_recover=True,
                max_recoveries=1,
                rapid_resteal_ms=100.0,
                clock=clock,
            )

        self.assertEqual(ctx.exception.detail["reason"], "max_recoveries_exceeded")
        self.assertEqual(telemetry.summary()["recoveries_succeeded"], 1)
        self.assertEqual(telemetry.summary()["recoveries_aborted"], 1)

    def test_reserve_chute_revocation_blocks_recovery_immediately(self):
        telemetry = FocusTelemetry()
        revoked = [False]

        def check_auth():
            if revoked[0]:
                raise RuntimeError("HANDS session revoked or expired.")

        def execute(_offset: int):
            revoked[0] = True
            raise ForegroundChangedError("Foreground changed", chars_sent=4)

        called_acquire = [False]

        with self.assertRaisesRegex(RuntimeError, "revoked"):
            run_with_focus_recovery(
                action_name="desktop_type",
                target_hwnd=505,
                target_exe="notepad.exe",
                acquire_focus=lambda _h: called_acquire.__setitem__(0, True) or {},
                check_auth=check_auth,
                execute_fn=execute,
                inspect_thief=self._thief,
                telemetry=telemetry,
                auto_recover=True,
                max_recoveries=2,
            )
        self.assertFalse(called_acquire[0])

    def test_capture_foreground_info_handles_vanished_window(self):
        info = capture_foreground_info(
            lambda: 0,
            lambda _h: False,
            lambda _h: 0,
            lambda _p: None,
            lambda _h: "",
        )
        self.assertEqual(info["exe"], "none")
        self.assertEqual(info["hwnd"], 0)

    def test_verified_focus_window_raises_when_blocked(self):
        with (
            patch.object(w32.USER32, "IsWindow", return_value=True),
            patch.object(w32.USER32, "IsIconic", return_value=False),
            patch.object(w32.USER32, "BringWindowToTop", return_value=True),
            patch.object(w32.USER32, "SetForegroundWindow", return_value=False),
            patch.object(w32.USER32, "GetForegroundWindow", return_value=999),
            patch.object(w32.USER32, "GetWindowThreadProcessId", return_value=1),
            patch.object(w32.USER32, "AttachThreadInput", return_value=False),
            patch.object(w32, "window_title", return_value="Blocker Modal"),
        ):
            with self.assertRaisesRegex(RuntimeError, "Blocker Modal"):
                w32.focus_window(123, verify=True, timeout_ms=0)


if __name__ == "__main__":
    print("HS-038 | Episode 2 focus guard & recovery suite", flush=True)
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        sys.exit(1)

"""HS-038 tests: Freefall Controls state machine + worker diagnostics."""
import contextlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root))
from authorization import read_epoch
from control_core import Controls
from worker_diagnostics import last_stage, run_bounded


@contextlib.contextmanager
def no_live_mutex(config, **kwargs):
    yield


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.p = Path(self.temp.name)
        self.now = 1000.0
        self.c = Controls(self.p, self.p / "audit.jsonl", "TEST ONLY", mutex=no_live_mutex, clock=lambda: self.now)
        for p in (self.c.hs, self.c.vs, self.c.ds):
            p.touch()

    def test_start_hands_and_disable(self):
        c = self.c
        c.start_hands(15)
        self.assertFalse(c.hs.exists())
        self.assertTrue(c.hg.exists())
        self.assertTrue(c.status()["hands_active"])
        c.disable_hands()
        self.assertTrue(c.hs.exists())
        self.assertFalse(c.hg.exists())
        self.assertFalse(c.status()["hands_active"])

    def test_vision_session(self):
        c = self.c
        c.start_vision(30)
        self.assertFalse(c.vs.exists())
        self.assertTrue(c.status()["vision_active"])
        c.disable_vision()
        self.assertTrue(c.vs.exists())
        self.assertFalse(c.status()["vision_active"])

    def test_freefall_and_reserve_chute(self):
        c = self.c
        c.start_freefall(30)
        c.ds.unlink()
        c.dg.touch()
        c.arm.touch()
        self.assertTrue(c.status()["hands_active"])
        self.assertTrue(c.status()["vision_active"])
        c.emergency()
        self.assertTrue(all(p.exists() for p in (c.hs, c.vs, c.ds)))
        self.assertFalse(c.hg.exists())
        self.assertFalse(c.vg.exists())
        self.assertFalse(c.dg.exists())
        self.assertFalse(c.arm.exists())
        self.assertNotEqual(read_epoch(c.he), "initial")
        self.assertNotEqual(read_epoch(c.ve), "initial")

    def test_expiry(self):
        c = self.c
        c.start_freefall(15)
        self.now += 901
        self.assertFalse(c.status()["hands_active"])
        self.assertFalse(c.status()["vision_active"])

    def test_disable_workshop(self):
        c = self.c
        c.ds.unlink()
        c.dg.touch()
        c.disable_workshop()
        self.assertTrue(c.ds.exists())
        self.assertFalse(c.dg.exists())


class DiagnosticTests(unittest.TestCase):
    def run_probe(self, code, timeout=2):
        return run_bounded([sys.executable, "-I", "-c", code], root / "test_hs038.py", os.environ.copy(), lambda: None, timeout, "Synthetic UIA")

    def test_timeout_stage(self):
        code = "import sys,time; print('UIA_STAGE=FIND',file=sys.stderr,flush=True); time.sleep(10)"
        with self.assertRaisesRegex(RuntimeError, "timed out. Stage: FIND"):
            self.run_probe(code, 1)

    def test_nonzero_stage(self):
        code = "import sys; print('UIA_STAGE=ROOT',file=sys.stderr,flush=True); print('PRIVATE',file=sys.stderr); sys.exit(3)"
        with self.assertRaisesRegex(RuntimeError, r"unavailable. Stage: ROOT$"):
            self.run_probe(code)

    def test_success(self):
        self.assertEqual(self.run_probe("print('OK')").strip(), b"OK")

    def test_unrecognized(self):
        self.assertEqual(last_stage(b"UIA_STAGE=OTHER"), "NOT_STARTED")


if __name__ == "__main__":
    print("HS-038 | Freefall controls + worker diagnostics", flush=True)
    s = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    if not unittest.TextTestRunner(verbosity=2).run(s).wasSuccessful():
        sys.exit(1)

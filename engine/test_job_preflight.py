"""HS-028: exact-snapshot Python preflight and backward compatibility."""
import tempfile
import threading
import unittest
from pathlib import Path
from developer_mode import Workshop, register


class Registry:
    def __init__(self):
        self.tools={}
    def tool(self):
        def decorator(fn):
            self.tools[fn.__name__]=fn
            return fn
        return decorator


class PreflightTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        for name in ("config","development","workshop-private/jobs",
                     "workshop-private/backups","logs"):
            (root/name).mkdir(parents=True)
        (root/"config/developer.disabled").touch()
        lock=threading.RLock()
        self.w=Workshop(root,lock_factory=lambda:lock)
        registry=Registry()
        register(registry,self.w)
        self.assertEqual(len(registry.tools),15)
        self.preflight=registry.tools["developer_python_preflight"]
        self.queue=registry.tools["developer_queue_python"]
        self.w.local_enable("develop")
        self.main=self.w.write("main.py","raise RuntimeError('not executed during preflight')\n","NEW")
        self.dep=self.w.write("helper.py","value = 42\n","NEW")

    def test_readonly_compilation_and_no_queue(self):
        self.w.local_enable("observe")
        r=self.preflight("main.py",["helper.py"])
        self.assertTrue(r["ok"])
        self.assertEqual(len(r["files"]),2)
        self.assertFalse(r["queued"])
        self.assertFalse(r["executed"])
        self.assertEqual(list(self.w.jobs.iterdir()),[])
        with self.assertRaises(RuntimeError):
            self.queue("main.py",["helper.py"],r["sha256"])
        self.w.local_stop()
        with self.assertRaises(RuntimeError):
            self.preflight("main.py",[])

    def test_stale_snapshot_rejected(self):
        r=self.preflight("main.py",["helper.py"])
        self.w.patch("helper.py","42","43",self.dep["sha256"])
        with self.assertRaisesRegex(RuntimeError,"changed since preflight"):
            self.queue("main.py",["helper.py"],r["sha256"])
        self.assertEqual(list(self.w.jobs.iterdir()),[])
        new=self.preflight("main.py",["helper.py"])
        queued=self.queue("main.py",["helper.py"],new["sha256"])
        self.assertEqual(queued["sha256"],new["sha256"])
        self.assertEqual(queued["status"],"PENDING_LOCAL_REVIEW")

    def test_syntax_failure_blocks_checked_queue(self):
        self.w.write("helper.py","def missing(\n",self.dep["sha256"])
        r=self.preflight("main.py",["helper.py"])
        self.assertFalse(r["ok"])
        self.assertFalse(r["files"][1]["ok"])
        with self.assertRaisesRegex(RuntimeError,"syntax errors"):
            self.queue("main.py",["helper.py"],r["sha256"])
        self.assertEqual(list(self.w.jobs.iterdir()),[])

    def test_legacy_queue_and_scope(self):
        with self.assertRaises(RuntimeError):
            self.preflight("main.py",["MAIN.py"])
        with self.assertRaises(RuntimeError):
            self.preflight("main.py",["../escape.py"])
        legacy=self.queue("main.py",[])
        self.assertEqual(legacy["status"],"PENDING_LOCAL_REVIEW")
        self.assertTrue(any(e["tool"]=="workshop:queue" for e in self.w.recent()["events"]))


if __name__=="__main__":
    print("HS-028 | Exact snapshot test preflight",flush=True)
    unittest.main(verbosity=2)

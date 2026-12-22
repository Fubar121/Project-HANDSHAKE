"""HS-027: source manifest and actual lab tool integration tests."""
import tempfile
import threading
import unittest
from pathlib import Path
from developer_mode import Workshop, register
from project_manifest import compare, fingerprint


class Registry:
    def __init__(self):
        self.tools = {}
    def tool(self):
        def decorator(fn):
            self.tools[fn.__name__] = fn
            return fn
        return decorator


class ManifestTests(unittest.TestCase):
    def test_order_independent(self):
        a = {"p/a.py":"a"*64, "p/b.py":"b"*64}
        b = {"p/b.py":"b"*64, "p/a.py":"a"*64}
        self.assertEqual(fingerprint("p", a), fingerprint("p", b))

    def test_invalid_baseline(self):
        for path in ("other/a.py", "p/../a.py", "p/a.py:stream"):
            with self.assertRaises(RuntimeError):
                fingerprint("p", {path:"a"*64})
        with self.assertRaises(RuntimeError):
            fingerprint("p", {"p/a.py":"incorrect"})

    def test_compare(self):
        baseline = {"p/a.py":"a"*64,"p/b.py":"b"*64,"p/d.py":"d"*64}
        current = {"p/a.py":"c"*64,"p/c.py":"b"*64,"p/d.py":"d"*64}
        result = compare("p",baseline,current)
        self.assertEqual(result["added"],["p/c.py"])
        self.assertEqual(result["removed"],["p/b.py"])
        self.assertEqual(result["modified"],["p/a.py"])
        self.assertEqual(result["unchanged"],1)
        self.assertFalse(result["written"])

    def test_integration(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            for name in ("config","development","workshop-private/jobs",
                         "workshop-private/backups","logs"):
                (root/name).mkdir(parents=True)
            (root/"config/developer.disabled").touch()
            lock = threading.RLock()
            w = Workshop(root,lock_factory=lambda:lock)
            registry = Registry()
            register(registry,w)
            self.assertEqual(len(registry.tools),15)
            capture = registry.tools["developer_project_manifest"]
            delta = registry.tools["developer_project_compare"]
            with self.assertRaises(RuntimeError):
                capture("demo")
            w.local_enable("develop")
            old = w.write("demo/main.py","value = 1\n","NEW")
            w.write("demo/old.py","old = True\n","NEW")
            w.write("outside.py","outside = True\n","NEW")
            (w.workspace/"demo"/".env").write_text("SYNTHETIC_EXCLUDED")
            w.local_enable("observe")
            baseline = capture("demo")
            self.assertEqual(set(baseline["files"]),{"demo/main.py","demo/old.py"})
            self.assertEqual(baseline["file_count"],2)
            self.assertFalse(baseline["written"])
            w.local_enable("develop")
            w.patch("demo/main.py","1","2",old["sha256"])
            w.write("demo/new.py","new = True\n","NEW")
            # Remove only the synthetic test file in this disposable job directory.
            (w.workspace/"demo"/"old.py").unlink()
            w.local_enable("observe")
            result = delta("demo",baseline["files"])
            self.assertEqual(result["modified"],["demo/main.py"])
            self.assertEqual(result["added"],["demo/new.py"])
            self.assertEqual(result["removed"],["demo/old.py"])
            self.assertEqual(w.read("demo/main.py")["text"],"value = 2\n")
            self.assertFalse(result["written"])
            self.assertTrue(any(e["tool"]=="workshop:project_compare"
                                for e in w.recent()["events"]))
            w.local_stop()
            with self.assertRaises(RuntimeError):
                delta("demo",baseline["files"])


if __name__ == "__main__":
    print("HS-027 | Project change tracking", flush=True)
    unittest.main(verbosity=2)

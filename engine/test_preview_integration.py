"""HS-026 integration: exercise real lab registration without starting an MCP server."""
import tempfile
import threading
import unittest
from pathlib import Path
from developer_mode import Workshop, register


class Registry:
    def __init__(self):
        self.tools = {}

    def tool(self):
        def decorator(fn):
            self.tools[fn.__name__] = fn
            return fn
        return decorator


class IntegrationTests(unittest.TestCase):
    def test_registration_permissions_and_readonly(self):
        # Synthetic isolated workspace inside the reviewed job snapshot.
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            for name in ("config", "development", "workshop-private/jobs",
                         "workshop-private/backups", "logs"):
                (root / name).mkdir(parents=True)
            (root / "config/developer.disabled").touch()
            mutex = threading.RLock()
            w = Workshop(root, lock_factory=lambda: mutex)
            registry = Registry()
            register(registry, w)
            self.assertEqual(len(registry.tools),15)
            preview = registry.tools["developer_preview_patch"]
            with self.assertRaises(RuntimeError):
                preview("sample.py", "1", "2", "NEW")
            w.local_enable("develop")
            old = w.write("sample.py", "value = 1\n", "NEW")
            w.local_enable("observe")
            result = preview("sample.py", "1", "2", old["sha256"])
            self.assertFalse(result["written"])
            self.assertIn("+value = 2", result["diff"])
            self.assertEqual(w.read("sample.py")["sha256"], old["sha256"])
            self.assertEqual(list(w.backups.iterdir()), [])
            with self.assertRaises(RuntimeError):
                preview("sample.py", "1", "2", "NEW")
            with self.assertRaises(RuntimeError):
                w.patch("sample.py", "1", "2", old["sha256"])
            self.assertTrue(any(e.get("tool") == "workshop:preview_patch"
                                for e in w.recent()["events"]))
            w.local_stop()
            with self.assertRaises(RuntimeError):
                preview("sample.py", "1", "2", old["sha256"])


if __name__ == "__main__":
    print("HS-026 | Lab tool integration test", flush=True)
    unittest.main(verbosity=2)

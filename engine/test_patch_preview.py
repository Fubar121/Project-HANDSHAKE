"""HS-026: focused tests for the patch preview helper."""
import unittest
from patch_preview import preview_patch, digest, MAX_BYTES


class PreviewTests(unittest.TestCase):
    def test_correct_preview(self):
        original = "def add(a, b):\n    return a - b\n"
        result = preview_patch("demo.py", original, "a - b", "a + b", digest(original))
        self.assertIn("-    return a - b", result["diff"])
        self.assertIn("+    return a + b", result["diff"])
        self.assertEqual(result["proposed_sha256"], digest(original.replace("a - b", "a + b")))
        self.assertFalse(result["written"])

    def test_stale_hash(self):
        with self.assertRaises(RuntimeError):
            preview_patch("demo.py", "hello", "hello", "hi", "NEW")

    def test_ambiguous(self):
        with self.assertRaises(RuntimeError):
            preview_patch("demo.py", "x\nx", "x", "y", digest("x\nx"))

    def test_no_change(self):
        result = preview_patch("demo.py", "hello", "hello", "hello", digest("hello"))
        self.assertFalse(result["changed"])
        self.assertEqual(result["diff"], "")

    def test_size_limit(self):
        with self.assertRaises(RuntimeError):
            preview_patch("demo.py", "a", "a", "b"*(MAX_BYTES+1), digest("a"))

    def test_control_character_rejected(self):
        with self.assertRaises(RuntimeError):
            preview_patch("demo.py", "a", "a", "\x00", digest("a"))

    def test_diff_limit(self):
        result = preview_patch("demo.py", "a", "a", "b"*9000, digest("a"))
        self.assertTrue(result["diff_truncated"])
        self.assertLessEqual(len(result["diff"]), 8000)


if __name__ == "__main__":
    print("HS-026 | Read-only patch preview tests", flush=True)
    unittest.main(verbosity=2)

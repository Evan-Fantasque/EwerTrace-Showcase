import unittest

from scripts.check_public import check


class ReleaseTests(unittest.TestCase):
    def test_rejects_unreviewed_data(self):
        for path in ("bundle/run.json", "trace.jsonl", "tools/sdk.dll", "docs/frame.png", ".env"):
            self.assertIn("unexpected path", list(check(path, b"")))

    def test_detects_sensitive_patterns_without_echoing_them(self):
        for data in [b"user" + b"@" + b"example.invalid", b"c" + b":/sample",
                     b"password=" + b"X" * 20, b"f" * 64, b"\0", b"\xff"]:
            findings = list(check("README.md", data))
            self.assertTrue(findings)
            self.assertNotIn(data, str(findings).encode())

    def test_only_the_reviewed_previews_are_allowed(self):
        for path in ("docs/preview.png", "docs/preview.en.png"):
            self.assertEqual(list(check(path, b"other content")), ["unreviewed preview"])
        self.assertIn("unexpected path", list(check("demo/session.js", b"")))

    def test_accepts_public_source(self):
        self.assertFalse(list(check("ewertrace/agent.py", b"def plan():\n    return []")))

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


class CLI(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name) / "new"

    def call(self, *args, text="", rc=0):
        p = subprocess.run(
            [sys.executable, "-B", "-m", "hanarelay", *args],
            input=text,
            env=dict(os.environ, HANARELAY_HOME=str(self.root)),
            capture_output=True,
            text=True,
            timeout=8,
        )
        self.assertEqual(p.returncode, rc, p.stderr)
        if rc:
            return p.stderr
        return json.loads(p.stdout)

    def test_demo_no_state(self):
        report = self.call("demo")
        self.assertEqual(report["state"], "ready")
        self.assertFalse(self.root.exists())

    def test_background(self):
        p = self.call(
            "submit",
            "test",
            "--role",
            "@stats",
            "--role",
            "@sha256",
            "--background",
            text="all clear",
        )
        self.assertTrue(p["created"])
        for _ in range(40):
            snapshot = self.call("status", "test")
            if snapshot["state"] == "ready":
                break
            time.sleep(0.05)
        self.assertEqual(snapshot["state"], "ready")
        self.assertNotIn("all clear", str(snapshot))
        self.assertIn("words=2", self.call("result", "test")["responses"]["@stats"])
        self.call("accept", "test", text="ok")
        self.call("export", "test", "my-report")
        self.assertEqual((self.root / "my-report.md").read_text(), "ok")

    def test_queue(self):
        self.call("init", "writer", "critic")
        self.call("submit", "a", "--role", "writer", "--review", "critic", text="test")
        self.assertFalse(
            self.call(
                "submit",
                "a",
                "--role",
                "writer",
                "--review",
                "critic",
                "--background",
                text="test",
            )["created"]
        )
        self.assertEqual(self.call("pause", "a")["state"], "paused")
        self.assertEqual(self.call("resume", "a")["state"], "queued")
        self.assertEqual(self.call("cancel", "a")["state"], "cancelled")
        self.assertNotIn(
            "hidden", self.call("submit", "a", "--role", "writer", text="hidden", rc=2)
        )

    def test_no_default_profile(self):
        self.call("init", "default", rc=2)
        self.call("submit", "test", "--role", "bad", text="hidden", rc=2)

    def test_routing(self):
        for k, v in [
            ("chat", "direct"),
            ("progress", "status"),
            ("research", "expert"),
            ("audit", "review"),
            ("bulk", "script"),
        ]:
            self.assertEqual(self.call("route", k)["path"], v)
        self.assertFalse(self.root.exists())

    def test_work_signals_hold(self):
        self.call("submit", "test", "--role", "@stats", text="only a demo")
        self.call("cancel", "test")
        result = subprocess.run(
            [sys.executable, "-B", "-m", "hanarelay", "work", "test"],
            env=dict(os.environ, HANARELAY_HOME=str(self.root)),
            capture_output=True,
            text=True,
            timeout=8,
        )
        self.assertEqual(result.returncode, 3)
        self.assertEqual(json.loads(result.stdout)["state"], "cancelled")

    def test_status_discovery_does_not_leak_input(self):
        self.call("submit", "test", "--role", "@stats", text="a private draft")
        report = self.call("jobs")
        self.assertEqual([j["key"] for j in report], ["test"])
        self.assertNotIn("private", str(report))

    def test_duplicate_briefs_cannot_silently_change_a_request(self):
        self.call("init", "writer")
        self.call(
            "submit",
            "x",
            "--role",
            "writer",
            "--split",
            text='{"text":"evidence","briefs":{"writer":"one","writer":"two"}}',
            rc=2,
        )
        self.assertEqual(self.call("jobs"), [])

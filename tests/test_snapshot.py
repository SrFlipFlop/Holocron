"""Offline recovery through the CLI and the private app."""
from contextlib import contextmanager, closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

import test_capture
from holocron.app import create_server
from holocron.db import initialize
from holocron.worker import process_next


class SnapshotTest(unittest.TestCase):
    request = test_capture.CaptureFlowTest.request

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    @contextmanager
    def app(self, database):
        self.server = create_server("127.0.0.1", 0, database, "test-secret",
                                    credentials=database.with_name("fixture-auth.json"))
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        self.thread.start()
        try:
            yield
        finally:
            test_capture.CaptureFlowTest.stop_server(self)

    def snapshot(self, source, destination):
        return subprocess.run([sys.executable, "-m", "holocron.snapshot", source, destination],
                              capture_output=True, timeout=10)

    def check_library(self):
        for path, markers in {
            "/sources/1": ["Original passage", "passage-1"],
            "/items/1": ["Fixture explanation"],
            "/proposals/1": ["Reviewed example: accept"],
            "/pages/1": ["Original passage"],
            "/items/2/recover": ["Unfinished draft"],
            "/settings": ['value="deep" selected'],
            "/backlog": ["Priority: 9", 'action="/jobs/2/priority"'],
        }.items():
            status, body, _ = self.request(path)
            self.assertEqual(status, 200, path)
            for marker in markers:
                self.assertTrue(marker in body, (path, marker))

    def test_round_trip(self):
        original = self.root / "library #1.sqlite3"
        original.with_name("fixture-auth.json").write_text("fixture-only")
        backup = self.root / "backup"
        restored = self.root / "restored"
        with self.app(original), closing(sqlite3.connect(original)) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT count(*) FROM sqlite_master").fetchone()  # pin WAL
            self.request("/capture", data={"url": "https://example.com/report"})
            process_next(original, lambda _: dict(title="Report", publisher="Example", text="Original passage"),
                         lambda _: dict(brief_summary="Fixture explanation", detailed_summary="Detailed report",
                                        takeaways=[], claims=[dict(text="Original passage", passage_id=1)],
                                        topic="Reports", page_change="Original passage"))
            self.request("/proposals/1/review", data={"decision": "accept", "acknowledge": "yes"})
            self.request("/capture", data={"url": "https://x.com/alice/status/400"})
            self.request("/items/2/recover/draft", data={"coverage": "excerpt", "source_text": "Unfinished draft"})
            self.request("/settings", data={"explanation_depth": "deep"})
            self.request("/jobs/2/priority", data={"priority": "9"})
            self.check_library()
            result = self.snapshot(original, backup)
            self.assertEqual(result.returncode, 0, result.stderr)

        copy = backup / "holocron.sqlite3"
        self.assertEqual(list(backup.iterdir()), [copy])
        self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
        result = self.snapshot(copy, restored)
        self.assertEqual(result.returncode, 0, result.stderr)
        database = restored / copy.name
        self.assertEqual(list(restored.iterdir()), [database])
        with self.app(database):
            token = self.server.csrf_token
        with self.app(database):
            self.assertEqual(self.request("/items/1", password=None)[0], 401)
            self.assertEqual(self.request("/jobs/2/priority", data={"priority": "1", "csrf_token": token})[0], 403)
            self.assertIn("Not configured", self.request("/settings")[1])
            self.check_library()

    def test_bad_input_never_publishes_a_library(self):
        for name, content in [("empty", b""), ("corrupt", b"broken SQLite")]:
            with self.subTest(name=name):
                source = self.root / name
                source.write_bytes(content)
                target = self.root / (name + "-restore")
                result = self.snapshot(source, target)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn(b"Traceback", result.stderr)
                self.assertFalse((target / "holocron.sqlite3").exists())
                self.assertEqual(source.read_bytes(), content)

    def test_refuses_existing_destination(self):
        source = self.root / "source"
        initialize(source)
        target = self.root / "existing"
        target.mkdir()
        existing = target / "holocron.sqlite3"
        existing.write_bytes(b"keep")
        result = self.snapshot(source, target)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"already exists", result.stderr)
        self.assertEqual(existing.read_bytes(), b"keep")

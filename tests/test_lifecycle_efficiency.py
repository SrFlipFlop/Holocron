"""Resource lifecycle through the app and supervisor public entry points."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from holocron import app, runtime


class LifecycleEfficiencyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = Path(self.temp.name) / 'library.sqlite3'
        app.initialize(self.database)

    def test_connection_context_commits_then_closes(self):
        with app.connect(self.database) as connection:
            connection.execute("INSERT INTO source_items(canonical_url,original_url,created_at) VALUES ('https://example.com/', 'https://example.com/', 'now')")
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute('SELECT 1')
        with app.connect(self.database) as reopened:
            self.assertEqual(reopened.execute('SELECT COUNT(*) FROM source_items').fetchone()[0], 1)

    def test_initialized_database_can_be_reused_while_another_writer_is_active(self):
        with app.connect(self.database) as writer:
            writer.execute('BEGIN IMMEDIATE')
            app.initialize(self.database)

    def test_replaced_database_at_same_path_is_initialized_again(self):
        self.database.unlink()
        for suffix in ('-wal', '-shm'):
            Path(str(self.database) + suffix).unlink(missing_ok=True)
        app.initialize(self.database)
        with app.connect(self.database) as connection:
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM source_items').fetchone()[0], 0)

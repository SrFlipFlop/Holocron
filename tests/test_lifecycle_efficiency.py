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

    def test_idle_supervisor_ticks_do_not_rewrite_unchanged_status(self):
        with app.connect(self.database) as connection:
            connection.execute('UPDATE runtime_settings SET analysis_enabled=1, discovery_enabled=1 WHERE id=1')
        supervisor = runtime.Supervisor(self.database, Path(self.temp.name) / 'auth.json',
                                        analyzer=lambda *args, **kwargs: 'idle', pollers=[lambda database: 'idle'])
        self.assertEqual(supervisor.tick_analysis(), 'idle')
        self.assertEqual(supervisor.tick_discovery(), 'idle')
        with app.connect(self.database) as observer:
            before = observer.execute('PRAGMA data_version').fetchone()[0]
            self.assertEqual(supervisor.tick_analysis(), 'idle')
            self.assertEqual(supervisor.tick_discovery(), 'idle')
            self.assertEqual(observer.execute('PRAGMA data_version').fetchone()[0], before)

    def test_idle_http_request_has_a_bounded_lifetime(self):
        import socket
        import threading
        with app.create_server('127.0.0.1', 0, self.database, 'secret', request_timeout=0.05) as server:
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            thread.start()
            try:
                with socket.create_connection(server.server_address, timeout=1) as client:
                    client.sendall(b'GET /inbox HTTP/1.1\r\n')
                    self.assertEqual(client.recv(1024), b'')
                self.assertTrue(server.daemon_threads)
            finally:
                server.shutdown()
                thread.join(2)

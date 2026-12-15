"""Regression tests for source_links graph traversal, resolution guards, and review indexes."""

import tempfile
import unittest
from pathlib import Path

from holocron import app, social, source_links


class SourceLinksTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.database = Path(self.directory.name) / "holocron.db"
        app.initialize(self.database)

    def tearDown(self):
        self.directory.cleanup()

    def _insert_item(self, connection, url, now="2026-12-14T00:00:00+00:00"):
        canon = app.canonical_url(url)
        connection.execute(
            "INSERT INTO source_items (canonical_url, original_url, created_at) VALUES (?, ?, ?)",
            (canon, url, now),
        )
        return connection.execute(
            "SELECT id FROM source_items WHERE canonical_url = ?", (canon,)
        ).fetchone()[0]

    def test_linked_origins_ignores_superseded_historical_edges(self):
        now = "2026-12-14T00:00:00+00:00"
        with app.connect(self.database) as connection:
            upstream = self._insert_item(connection, "https://x.com/alice/status/1", now)
            origin = self._insert_item(connection, "https://t.co/short-1", now)
            old_target = self._insert_item(connection, "https://publisher.example/old-paper", now)
            new_target = self._insert_item(connection, "https://publisher.example/new-paper", now)

            # Upstream points to origin; origin historically pointed to old_target,
            # then was superseded by a newer edge pointing to new_target.
            connection.execute(
                "INSERT INTO source_associations (origin_item_id, target_item_id, relation, note, created_at) "
                "VALUES (?, ?, 'social_post_resolution', 'upstream', ?)",
                (upstream, origin, now),
            )
            connection.execute(
                "INSERT INTO source_associations (origin_item_id, target_item_id, relation, note, created_at) "
                "VALUES (?, ?, 'redirect_resolution', 'old', ?)",
                (origin, old_target, now),
            )
            connection.execute(
                "INSERT INTO source_associations (origin_item_id, target_item_id, relation, note, created_at) "
                "VALUES (?, ?, 'redirect_resolution', 'new', ?)",
                (origin, new_target, now),
            )

            # Neither origin nor upstream may leak into old_target's linked_origins.
            self.assertEqual(source_links.linked_origins(connection, old_target), [])
            new_origin_ids = [row[0] for row in source_links.linked_origins(connection, new_target)]
            self.assertEqual(new_origin_ids, [upstream, origin])

    def test_record_resolution_link_enforces_guard_and_idempotency(self):
        now = "2026-12-14T00:00:00+00:00"
        with app.connect(self.database) as connection:
            origin = self._insert_item(connection, "https://x.com/alice/status/2", now)
            target_a = self._insert_item(connection, "https://publisher.example/paper-a", now)
            target_b = self._insert_item(connection, "https://publisher.example/paper-b", now)

            with self.assertRaises(ValueError):
                source_links.record_resolution_link(
                    connection, origin, target_a, relation="invalid_relation", note="", now=now
                )

            resolved = source_links.record_resolution_link(
                connection, origin, target_a, relation="social_post_resolution", note="first", now=now
            )
            self.assertEqual(resolved, target_a)

            # Linking to the same terminal target is idempotent.
            resolved_again = source_links.record_resolution_link(
                connection, origin, target_a, relation="direct_source_recovery", note="same", now=now
            )
            self.assertEqual(resolved_again, target_a)
            count = connection.execute(
                "SELECT COUNT(*) FROM source_associations WHERE origin_item_id = ?", (origin,)
            ).fetchone()[0]
            self.assertEqual(count, 1)

            # Relinking the same origin to a different target must fail.
            with self.assertRaisesRegex(ValueError, "already linked to a different direct source item"):
                source_links.record_resolution_link(
                    connection, origin, target_b, relation="social_post_resolution", note="conflict", now=now
                )

            # Creating a cycle must fail.
            with self.assertRaisesRegex(ValueError, "circular reference"):
                source_links.record_resolution_link(
                    connection, target_a, origin, relation="direct_source_recovery", note="cycle", now=now
                )

    def test_link_social_resolution_rejects_relinking_already_linked_origin_to_different_target(self):
        now = "2026-12-14T00:00:00+00:00"
        with app.connect(self.database) as connection:
            origin = self._insert_item(connection, "https://x.com/alice/status/3", now)
            target_a_url = "https://publisher.example/paper-1"
            target_b_url = "https://publisher.example/paper-2"

            target_a_id = social.link_social_resolution(
                connection,
                origin,
                target_a_url,
                now=now,
                relation="social_post_resolution",
                note="initial",
            )
            self.assertGreater(target_a_id, 0)

            with self.assertRaisesRegex(ValueError, "already linked to a different direct source item"):
                social.link_social_resolution(
                    connection,
                    origin,
                    target_b_url,
                    now=now,
                    relation="social_post_resolution",
                    note="different",
                )

    def test_review_schema_creates_page_versions_and_review_decisions_indexes(self):
        with app.connect(self.database) as connection:
            indexes = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index'"
                ).fetchall()
            }
            self.assertIn("idx_page_versions_page_id", indexes)
            self.assertIn("idx_review_decisions_proposal_id", indexes)

    def test_social_initialize_migrates_legacy_table_atomically(self):
        legacy_db = Path(self.directory.name) / "legacy.db"
        with app.connect(legacy_db) as connection:
            connection.executescript(
                "CREATE TABLE source_items (id INTEGER PRIMARY KEY, canonical_url TEXT, original_url TEXT, created_at TEXT);"
                "CREATE TABLE social_post_contexts ("
                "item_id INTEGER PRIMARY KEY REFERENCES source_items(id),"
                "platform TEXT NOT NULL, author TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '',"
                "commentary TEXT NOT NULL DEFAULT '', observed_at TEXT NOT NULL,"
                "resolution_state TEXT NOT NULL, candidates_json TEXT NOT NULL DEFAULT '[]'"
                ");"
            )
            connection.execute(
                "INSERT INTO source_items (id, canonical_url, original_url, created_at) "
                "VALUES (1, 'https://x.com/a/1', 'https://x.com/a/1', '2026-12-14T00:00:00Z'),"
                " (2, 'https://x.com/a/2', 'https://x.com/a/2', '2026-12-14T00:00:00Z')"
            )
            connection.execute(
                "INSERT INTO social_post_contexts (item_id, platform, commentary, observed_at, resolution_state) "
                "VALUES (1, 'X', 'short commentary', '2026-12-14T00:00:00Z', 'resolved_link'),"
                " (2, 'X', ?, '2026-12-14T00:00:00Z', 'standalone_post')",
                ("x" * 40000,),
            )
            connection.commit()
            social.initialize(connection)
            self.assertFalse(connection.in_transaction)
            rows = dict(
                connection.execute(
                    "SELECT item_id, commentary_coverage FROM social_post_contexts"
                ).fetchall()
            )
            self.assertEqual(rows, {1: "excerpt", 2: "truncated"})


if __name__ == "__main__":
    unittest.main()

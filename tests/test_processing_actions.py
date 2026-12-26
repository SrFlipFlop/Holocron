"""Behavioral HTTP and SQLite tests for owner retry and refresh decisions (#47)."""

import base64
from datetime import datetime, timedelta, timezone
import http.client
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import urlencode

from holocron import activity, app, processing_actions


class ProcessingActionsHttpTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.database = Path(self.directory.name) / "inbox.sqlite3"
        self.server = app.create_server("127.0.0.1", 0, self.database, "test-secret")
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.directory.cleanup()

    def _post(self, path, fields=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            payload = dict(fields or {})
            payload.setdefault("csrf_token", self.server.csrf_token)
            auth = base64.b64encode(b"owner:test-secret").decode("ascii")
            conn.request(
                "POST",
                path,
                body=urlencode(payload).encode("utf-8"),
                headers={
                    "Authorization": f"Basic {auth}",
                    "Origin": self.base,
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            response = conn.getresponse()
            body = response.read().decode("utf-8", errors="replace")
            return response.status, dict(response.getheaders()), body
        finally:
            conn.close()

    def _capture(self, url, note=""):
        status, headers, body = self._post("/capture", {"url": url, "note": note})
        self.assertEqual(status, 303, body)
        location = headers["Location"]
        return int(location.rsplit("/", 1)[1])

    def _job_id(self, item_id):
        with app.connect(self.database) as conn:
            return conn.execute("SELECT id FROM jobs WHERE item_id = ?", (item_id,)).fetchone()[0]

    def _future_iso(self, *, minutes=30):
        return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()

    def _past_iso(self, *, minutes=30):
        return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()

    def test_retry_respects_active_publisher_backoff_and_known_provider_reset_while_clearing_pauses(self):
        item_backoff = self._capture("https://example.com/backoff-active")
        job_backoff = self._job_id(item_backoff)
        item_transient = self._capture("https://example.com/transient-default")
        job_transient = self._job_id(item_transient)

        backoff_until = self._future_iso(minutes=45)
        provider_reset = self._future_iso(minutes=60)
        default_delay = self._future_iso(minutes=15)
        now_past = self._past_iso(minutes=5)

        with app.connect(self.database) as conn:
            # Active observed publisher backoff on item_backoff.
            activity.record_attempt(
                conn,
                task_type="source_acquisition",
                stage="prepare",
                status="retry_at",
                started_at=now_past,
                ended_at=now_past,
                job_id=job_backoff,
                item_id=item_backoff,
                billing_mode="local_no_inference",
                outcome="Publisher robots.txt 429",
                retry_at=backoff_until,
                observed_retry_at=backoff_until,
            )
            conn.execute(
                "UPDATE jobs SET status = 'needs_owner_action', last_error = 'Publisher 429 wait', "
                "retry_at = ?, blocked_host = 'example.com', blocked_host_reason = 'wait', "
                "blocked_host_approvable = 1 WHERE id = ?",
                (backoff_until, job_backoff),
            )
            conn.execute("UPDATE source_items SET status = 'needs_owner_action' WHERE id = ?", (item_backoff,))
            conn.execute(
                "INSERT INTO automatic_failures (job_id, failures) VALUES (?, 3)",
                (job_backoff,),
            )
            conn.execute(
                "INSERT OR REPLACE INTO provider_auth_pause (id, reason) VALUES (1, 'Expired auth')"
            )
            conn.execute(
                "INSERT OR REPLACE INTO provider_pause (id, reason, retry_at) VALUES (1, 'Unknown reset', NULL)"
            )

        status, headers, body = self._post(f"/jobs/{job_backoff}/retry")
        self.assertEqual(status, 303, body)
        self.assertEqual(headers["Location"], "/backlog")

        with app.connect(self.database) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT status, retry_at, last_error, blocked_host, blocked_host_reason, blocked_host_approvable "
                    "FROM jobs WHERE id = ?",
                    (job_backoff,),
                ).fetchone(),
                ("retry_at", backoff_until, "Publisher 429 wait", None, None, 0),
            )
            self.assertEqual(
                conn.execute("SELECT status FROM source_items WHERE id = ?", (item_backoff,)).fetchone()[0],
                "retry_at",
            )
            self.assertIsNone(conn.execute("SELECT 1 FROM provider_auth_pause WHERE id = 1").fetchone())
            self.assertIsNone(conn.execute("SELECT 1 FROM provider_pause WHERE id = 1").fetchone())
            self.assertIsNone(
                conn.execute("SELECT 1 FROM automatic_failures WHERE job_id = ?", (job_backoff,)).fetchone()
            )

            # Default transient-failure delay (no observed_retry_at) and known provider reset.
            activity.record_attempt(
                conn,
                task_type="source_acquisition",
                stage="prepare",
                status="retry_at",
                started_at=now_past,
                ended_at=now_past,
                job_id=job_transient,
                item_id=item_transient,
                billing_mode="local_no_inference",
                outcome="HTTP 503 default delay",
                retry_at=default_delay,
                observed_retry_at=None,
            )
            conn.execute(
                "UPDATE jobs SET status = 'retry_at', retry_at = ?, last_error = 'HTTP 503 transient' WHERE id = ?",
                (default_delay, job_transient),
            )
            conn.execute("UPDATE source_items SET status = 'retry_at' WHERE id = ?", (item_transient,))
            conn.execute(
                "INSERT INTO automatic_failures (job_id, failures) VALUES (?, 2)",
                (job_transient,),
            )
            conn.execute(
                "INSERT OR REPLACE INTO provider_auth_pause (id, reason) VALUES (1, 'Expired auth again')"
            )
            conn.execute(
                "INSERT OR REPLACE INTO provider_pause (id, reason, retry_at) VALUES (1, 'Known 429 reset', ?)",
                (provider_reset,),
            )

        status, headers, body = self._post(f"/jobs/{job_transient}/retry")
        self.assertEqual(status, 303, body)
        self.assertEqual(headers["Location"], "/backlog")

        with app.connect(self.database) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT status, retry_at, last_error FROM jobs WHERE id = ?",
                    (job_transient,),
                ).fetchone(),
                ("waiting", None, None),
            )
            self.assertEqual(
                conn.execute("SELECT status FROM source_items WHERE id = ?", (item_transient,)).fetchone()[0],
                "captured",
            )
            self.assertIsNone(conn.execute("SELECT 1 FROM provider_auth_pause WHERE id = 1").fetchone())
            self.assertEqual(
                conn.execute("SELECT reason, retry_at FROM provider_pause WHERE id = 1").fetchone(),
                ("Known 429 reset", provider_reset),
            )
            self.assertIsNone(
                conn.execute("SELECT 1 FROM automatic_failures WHERE job_id = ?", (job_transient,)).fetchone()
            )

    def test_superseded_publisher_wait_does_not_delay_analysis_on_retry(self):
        item_superseded = self._capture("https://example.com/superseded-attempt")
        job_superseded = self._job_id(item_superseded)
        item_retained = self._capture("https://example.com/retained-version")
        job_retained = self._job_id(item_retained)

        backoff_until = self._future_iso(minutes=45)
        now_past = self._past_iso(minutes=10)

        with app.connect(self.database) as conn:
            # Case A: older publisher wait superseded by a newer acquisition attempt without observed backoff.
            activity.record_attempt(
                conn,
                task_type="source_acquisition",
                stage="prepare",
                status="retry_at",
                started_at=now_past,
                ended_at=now_past,
                job_id=job_superseded,
                item_id=item_superseded,
                billing_mode="local_no_inference",
                retry_at=backoff_until,
                observed_retry_at=backoff_until,
            )
            activity.record_attempt(
                conn,
                task_type="source_acquisition",
                stage="prepare",
                status="failed",
                started_at=self._past_iso(minutes=5),
                ended_at=self._past_iso(minutes=4),
                job_id=job_superseded,
                item_id=item_superseded,
                billing_mode="local_no_inference",
                outcome="Later non-backoff failure",
            )
            conn.execute(
                "INSERT INTO source_versions (item_id, title, publisher, observed_at, fingerprint, "
                "content_fingerprint, extraction_version, coverage, provenance) "
                "VALUES (?, 'Fetched A', 'Example', ?, 'fp-a', 'fp-a', 'html-v1', 'full', 'fetched')",
                (item_superseded, now_past),
            )
            conn.execute(
                "UPDATE jobs SET status = 'needs_owner_action', last_error = 'Later failure' WHERE id = ?",
                (job_superseded,),
            )
            conn.execute("UPDATE source_items SET status = 'needs_owner_action' WHERE id = ?", (item_superseded,))

            # Case B: active-looking acquisition backoff row exists, but fetched version is retained with no refresh pending.
            activity.record_attempt(
                conn,
                task_type="source_acquisition",
                stage="prepare",
                status="retry_at",
                started_at=now_past,
                ended_at=now_past,
                job_id=job_retained,
                item_id=item_retained,
                billing_mode="local_no_inference",
                retry_at=backoff_until,
                observed_retry_at=backoff_until,
            )
            conn.execute(
                "INSERT INTO source_versions (item_id, title, publisher, observed_at, fingerprint, "
                "content_fingerprint, extraction_version, coverage, provenance) "
                "VALUES (?, 'Fetched B', 'Example', ?, 'fp-b', 'fp-b', 'html-v1', 'full', 'fetched')",
                (item_retained, now_past),
            )
            conn.execute(
                "UPDATE jobs SET status = 'needs_owner_action', refresh_requested = 0, last_error = 'Old wait' WHERE id = ?",
                (job_retained,),
            )
            conn.execute("UPDATE source_items SET status = 'needs_owner_action' WHERE id = ?", (item_retained,))

        for job_id, item_id in ((job_superseded, item_superseded), (job_retained, item_retained)):
            status, headers, body = self._post(f"/jobs/{job_id}/retry")
            self.assertEqual(status, 303, body)
            self.assertEqual(headers["Location"], "/backlog")
            with app.connect(self.database) as conn:
                self.assertEqual(
                    conn.execute(
                        "SELECT status, retry_at, last_error FROM jobs WHERE id = ?",
                        (job_id,),
                    ).fetchone(),
                    ("waiting", None, None),
                )
                self.assertEqual(
                    conn.execute("SELECT status FROM source_items WHERE id = ?", (item_id,)).fetchone()[0],
                    "waiting_for_inference",
                )

    def test_owner_supplied_text_avoids_refetch_on_retry_and_rejects_external_refresh(self):
        item_id = self._capture("https://example.com/pasted-source")
        job_id = self._job_id(item_id)
        backoff_until = self._future_iso(minutes=45)
        now_past = self._past_iso(minutes=5)

        with app.connect(self.database) as conn:
            activity.record_attempt(
                conn,
                task_type="source_acquisition",
                stage="prepare",
                status="retry_at",
                started_at=now_past,
                ended_at=now_past,
                job_id=job_id,
                item_id=item_id,
                billing_mode="local_no_inference",
                retry_at=backoff_until,
                observed_retry_at=backoff_until,
            )
            conn.execute(
                "INSERT INTO source_versions (item_id, title, publisher, observed_at, fingerprint, "
                "content_fingerprint, extraction_version, coverage, provenance) "
                "VALUES (?, 'Owner Text', 'Owner-supplied', ?, 'fp-own', 'fp-own', "
                "'owner-supplied-v1', 'full', 'owner-supplied')",
                (item_id, now_past),
            )
            conn.execute(
                "UPDATE jobs SET status = 'needs_owner_action', refresh_requested = 1, "
                "last_error = 'Prior publisher backoff' WHERE id = ?",
                (job_id,),
            )
            conn.execute("UPDATE source_items SET status = 'needs_owner_action' WHERE id = ?", (item_id,))

        # Retry ignores publisher backoff even if refresh_requested was set, because latest version is owner-supplied.
        status, headers, body = self._post(f"/jobs/{job_id}/retry")
        self.assertEqual(status, 303, body)
        self.assertEqual(headers["Location"], "/backlog")
        with app.connect(self.database) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT status, retry_at, last_error FROM jobs WHERE id = ?",
                    (job_id,),
                ).fetchone(),
                ("waiting", None, None),
            )
            self.assertEqual(
                conn.execute("SELECT status FROM source_items WHERE id = ?", (item_id,)).fetchone()[0],
                "waiting_for_inference",
            )

        # External refresh is rejected with 400 for owner-supplied text.
        status, _, body = self._post(f"/items/{item_id}/refresh")
        self.assertEqual(status, 400)
        self.assertIn("Owner-supplied source text cannot be refreshed from an external URL", body)

    def test_distinct_retry_and_refresh_eligibility_and_pause_preservation(self):
        item_running = self._capture("https://example.com/running")
        job_running = self._job_id(item_running)
        item_proposed = self._capture("https://example.com/proposed")
        job_proposed = self._job_id(item_proposed)
        item_origin = self._capture("https://example.com/origin")
        job_origin = self._job_id(item_origin)
        item_target = self._capture("https://example.com/target")
        now_iso = self._past_iso(minutes=1)
        provider_reset = self._future_iso(minutes=50)

        with app.connect(self.database) as conn:
            conn.execute(
                "UPDATE jobs SET status = 'running', last_error = 'Keep me running' WHERE id = ?",
                (job_running,),
            )
            conn.execute("UPDATE source_items SET status = 'running' WHERE id = ?", (item_running,))

            conn.execute(
                "UPDATE jobs SET status = 'proposed', last_error = 'Old completed note' WHERE id = ?",
                (job_proposed,),
            )
            conn.execute("UPDATE source_items SET status = 'proposed' WHERE id = ?", (item_proposed,))

            conn.execute(
                "INSERT INTO source_associations (origin_item_id, target_item_id, relation, note, created_at) "
                "VALUES (?, ?, 'direct_source_recovery', 'linked', ?)",
                (item_origin, item_target, now_iso),
            )
            conn.execute(
                "UPDATE jobs SET status = 'resolved', last_error = 'Origin note' WHERE id = ?",
                (job_origin,),
            )
            conn.execute("UPDATE source_items SET status = 'resolved' WHERE id = ?", (item_origin,))

            conn.execute(
                "INSERT OR REPLACE INTO provider_auth_pause (id, reason) VALUES (1, 'Auth pause persists')"
            )
            conn.execute(
                "INSERT OR REPLACE INTO provider_pause (id, reason, retry_at) VALUES (1, 'Unknown pause persists', NULL)"
            )
            conn.execute(
                "INSERT INTO automatic_failures (job_id, failures) VALUES (?, 2)",
                (job_proposed,),
            )

        # Retry silently redirects 303 without mutating running, proposed, or resolved jobs.
        for job_id, expected_status in (
            (job_running, "running"),
            (job_proposed, "proposed"),
            (job_origin, "resolved"),
        ):
            status, headers, body = self._post(f"/jobs/{job_id}/retry")
            self.assertEqual(status, 303, body)
            self.assertEqual(headers["Location"], "/backlog")
            with app.connect(self.database) as conn:
                self.assertEqual(
                    conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()[0],
                    expected_status,
                )

        # Refresh rejects running and resolved items with 400.
        self.assertEqual(self._post(f"/items/{item_running}/refresh")[0], 400)
        self.assertEqual(self._post(f"/items/{item_origin}/refresh")[0], 400)

        # Refresh ALLOWS proposed items, sets refresh_requested=1, and does NOT clear pauses or automatic_failures.
        status, headers, body = self._post(f"/items/{item_proposed}/refresh")
        self.assertEqual(status, 303, body)
        self.assertEqual(headers["Location"], f"/items/{item_proposed}")
        with app.connect(self.database) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT status, retry_at, last_error, refresh_requested FROM jobs WHERE id = ?",
                    (job_proposed,),
                ).fetchone(),
                ("waiting", None, None, 1),
            )
            self.assertEqual(
                conn.execute("SELECT status FROM source_items WHERE id = ?", (item_proposed,)).fetchone()[0],
                "captured",
            )
            self.assertEqual(
                conn.execute("SELECT reason FROM provider_auth_pause WHERE id = 1").fetchone()[0],
                "Auth pause persists",
            )
            self.assertEqual(
                conn.execute("SELECT reason FROM provider_pause WHERE id = 1").fetchone()[0],
                "Unknown pause persists",
            )
            self.assertEqual(
                conn.execute("SELECT failures FROM automatic_failures WHERE job_id = ?", (job_proposed,)).fetchone()[0],
                2,
            )

        # Also verify known provider_pause isn't touched by refresh.
        with app.connect(self.database) as conn:
            conn.execute("UPDATE jobs SET status = 'proposed' WHERE id = ?", (job_proposed,))
            conn.execute(
                "INSERT OR REPLACE INTO provider_pause (id, reason, retry_at) VALUES (1, 'Known reset', ?)",
                (provider_reset,),
            )
        self.assertEqual(self._post(f"/items/{item_proposed}/refresh")[0], 303)
        with app.connect(self.database) as conn:
            self.assertEqual(
                conn.execute("SELECT reason, retry_at FROM provider_pause WHERE id = 1").fetchone(),
                ("Known reset", provider_reset),
            )

    def test_retry_and_refresh_upgrade_restricted_manual_scope_only(self):
        manual_item = self._capture("https://example.com/restricted-manual")
        manual_job = self._job_id(manual_item)
        now_iso = self._past_iso(minutes=1)
        with app.connect(self.database) as conn:
            conn.execute(
                "UPDATE jobs SET acquisition_scope = 'restricted', status = 'needs_owner_action' WHERE id = ?",
                (manual_job,),
            )
            conn.execute(
                "INSERT INTO source_items (canonical_url, original_url, status, created_at) "
                "VALUES ('https://example.com/restricted-disc', 'https://example.com/restricted-disc', 'needs_owner_action', ?)",
                (now_iso,),
            )
            disc_item = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO discovery_sources (name, url, terms_url, interval, keywords, approved_at, next_poll) "
                "VALUES ('Feed', 'https://feed.example/rss', 'https://feed.example/terms', 3600, '', ?, ?)",
                (now_iso, now_iso),
            )
            source_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO discoveries (source_id, native_id, item_id, title, excerpt, author, observed_at, relevance, novelty) "
                "VALUES (?, 'n1', ?, 'Disc title', 'Excerpt', 'Author', ?, 'relevant', 'new')",
                (source_id, disc_item, now_iso),
            )
            conn.execute(
                "INSERT INTO jobs (item_id, status, created_at, acquisition_scope) VALUES (?, 'needs_owner_action', ?, 'restricted')",
                (disc_item, now_iso),
            )
            disc_job = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        self.assertEqual(self._post(f"/jobs/{manual_job}/retry")[0], 303)
        self.assertEqual(self._post(f"/jobs/{disc_job}/retry")[0], 303)

        with app.connect(self.database) as conn:
            self.assertEqual(
                conn.execute("SELECT acquisition_scope FROM jobs WHERE id = ?", (manual_job,)).fetchone()[0],
                "personal",
            )
            self.assertEqual(
                conn.execute("SELECT acquisition_scope FROM jobs WHERE id = ?", (disc_job,)).fetchone()[0],
                "restricted",
            )

        # Verify processing_actions contract reports unapplied vs applied outcomes.
        with app.connect(self.database) as conn:
            conn.execute("UPDATE jobs SET status = 'proposed' WHERE id = ?", (manual_job,))
            res_unapplied = processing_actions.retry_job(conn, manual_job)
            self.assertFalse(res_unapplied.applied)
            self.assertEqual(res_unapplied.status, "proposed")
            res_refresh = processing_actions.request_refresh(conn, manual_item)
            self.assertEqual(res_refresh.status, "waiting")
            self.assertEqual(res_refresh.item_id, manual_item)
            self.assertEqual(res_refresh.job_id, manual_job)
            self.assertIsNone(res_refresh.retry_at)


if __name__ == "__main__":
    unittest.main()

"""Regression tests for PR #22 review fixes in activity, reader_ui, and workspace."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from holocron import activity, app, reader_ui, scheduling, workspace


class ActivityUIFixesTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.database = Path(self.directory.name) / "holocron.db"
        app.initialize(self.database)

    def tearDown(self):
        self.directory.cleanup()

    def _insert_item(
        self,
        connection,
        *,
        url="https://example.com/item",
        status="captured",
        job_status="waiting",
        provenance="manual capture",
        created_at="2026-12-12T10:00:00+00:00",
        priority=0,
        last_error=None,
        lease_until=None,
        claim_token=None,
    ):
        canonical = url or f"owner-text:{created_at}:{id(url)}"
        item_id = connection.execute(
            "INSERT INTO source_items (canonical_url, original_url, status, created_at) "
            "VALUES (?, ?, ?, ?)",
            (canonical, url, status, created_at),
        ).lastrowid
        connection.execute(
            "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) "
            "VALUES (?, ?, '', ?, ?)",
            (item_id, url, provenance, created_at),
        )
        job_id = connection.execute(
            "INSERT INTO jobs (item_id, status, created_at, priority, last_error, lease_until, claim_token) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (item_id, job_status, created_at, priority, last_error, lease_until, claim_token),
        ).lastrowid
        return item_id, job_id

    def test_safe_float_rejects_non_finite_values(self):
        self.assertIsNone(activity._safe_float(float("nan")))
        self.assertIsNone(activity._safe_float(float("inf")))
        self.assertIsNone(activity._safe_float(float("-inf")))
        self.assertIsNone(activity._safe_float(-0.01))
        self.assertIsNone(activity._safe_float(True))
        self.assertEqual(activity._safe_float(0), 0.0)
        self.assertEqual(activity._safe_float(1.25), 1.25)

    def test_activity_initialize_creates_processing_attempt_indexes(self):
        with app.connect(self.database) as connection:
            indexes = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'processing_attempts'"
                ).fetchall()
            }
        self.assertIn("idx_processing_attempts_job_id", indexes)
        self.assertIn("idx_processing_attempts_job_status", indexes)
        self.assertIn("idx_processing_attempts_stage_claim", indexes)

    def test_observed_source_retry_at_query_uses_job_id_index_without_temp_btree(self):
        query = (
            "EXPLAIN QUERY PLAN "
            "SELECT task_type, observed_retry_at FROM processing_attempts "
            "WHERE job_id=? AND status != 'superseded' ORDER BY id DESC LIMIT 1"
        )
        with app.connect(self.database) as connection:
            plan_lines = [row[3] for row in connection.execute(query, (1,)).fetchall()]
        plan_text = "\n".join(plan_lines)
        self.assertIn("SEARCH processing_attempts USING INDEX idx_processing_attempts_job_id", plan_text)
        self.assertNotIn("TEMP B-TREE", plan_text.upper())

    def test_observed_source_retry_at_compares_utc_instants_across_timezone_offsets(self):
        with app.connect(self.database) as connection:
            item_id, job_id = self._insert_item(connection, url="https://example.com/tz-past")
            # 11:30+02:00 is 09:30Z, which is EARLIER than 10:00Z despite string "11:30" > "10:00".
            activity.record_attempt(
                connection,
                task_type="source_acquisition",
                stage="prepare",
                status="retry_at",
                started_at="2026-12-12T09:00:00+00:00",
                ended_at="2026-12-12T09:01:00+00:00",
                job_id=job_id,
                item_id=item_id,
                billing_mode="local_no_inference",
                retry_at="2026-12-12T11:30:00+02:00",
                observed_retry_at="2026-12-12T11:30:00+02:00",
            )
            now_iso = "2026-12-12T10:00:00+00:00"
            now_dt = datetime(2026, 12, 12, 10, 0, 0, tzinfo=timezone.utc)
            self.assertIsNone(activity.observed_source_retry_at(connection, job_id, now_iso))
            self.assertIsNone(activity.observed_source_retry_at(connection, job_id, now_dt))

            # Equal UTC instant across different offsets (12:00+02:00 == 10:00Z) is no longer active.
            activity.record_attempt(
                connection,
                task_type="source_acquisition",
                stage="prepare",
                status="retry_at",
                started_at="2026-12-12T09:10:00+00:00",
                ended_at="2026-12-12T09:11:00+00:00",
                job_id=job_id,
                item_id=item_id,
                billing_mode="local_no_inference",
                retry_at="2026-12-12T12:00:00+02:00",
                observed_retry_at="2026-12-12T12:00:00+02:00",
            )
            self.assertIsNone(activity.observed_source_retry_at(connection, job_id, now_iso))
            self.assertIsNone(activity.observed_source_retry_at(connection, job_id, now_dt))

            # 09:30-02:00 is 11:30Z, which is LATER than 10:00Z despite string "09:30" < "10:00".
            future_offset = "2026-12-12T09:30:00-02:00"
            activity.record_attempt(
                connection,
                task_type="source_acquisition",
                stage="prepare",
                status="retry_at",
                started_at="2026-12-12T09:20:00+00:00",
                ended_at="2026-12-12T09:21:00+00:00",
                job_id=job_id,
                item_id=item_id,
                billing_mode="local_no_inference",
                retry_at=future_offset,
                observed_retry_at=future_offset,
            )
            self.assertEqual(activity.observed_source_retry_at(connection, job_id, now_iso), future_offset)
            self.assertEqual(activity.observed_source_retry_at(connection, job_id, now_dt), future_offset)

    def test_activity_initialize_migrates_legacy_processing_attempts_table(self):
        legacy_db = Path(self.directory.name) / "legacy_activity.db"
        with sqlite3.connect(legacy_db) as conn:
            conn.executescript(
                """
                CREATE TABLE processing_attempts (
                    id INTEGER PRIMARY KEY,
                    job_id INTEGER,
                    item_id INTEGER,
                    source_version_id INTEGER,
                    task_type TEXT NOT NULL,
                    stage TEXT NOT NULL DEFAULT 'inference',
                    status TEXT NOT NULL,
                    outcome TEXT,
                    provider TEXT,
                    model TEXT,
                    billing_mode TEXT NOT NULL DEFAULT 'unknown',
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    claim_token TEXT,
                    provider_event_id TEXT,
                    usage_origin TEXT NOT NULL DEFAULT 'unavailable',
                    usage_unit TEXT,
                    input_quantity INTEGER,
                    output_quantity INTEGER,
                    total_quantity INTEGER,
                    cached_input_quantity INTEGER,
                    reasoning_output_quantity INTEGER,
                    estimate_input_quantity INTEGER,
                    estimate_output_quantity INTEGER,
                    estimate_unit TEXT,
                    cost_usd REAL,
                    cost_origin TEXT NOT NULL DEFAULT 'unavailable',
                    usage_note TEXT,
                    rate_limit_note TEXT,
                    retry_at TEXT
                );
                INSERT INTO processing_attempts (
                    id, job_id, item_id, task_type, stage, status, outcome, started_at, retry_at
                ) VALUES (
                    7, 3, 2, 'source_acquisition', 'prepare', 'retry_at',
                    'Legacy transient error', '2026-12-10T10:00:00+00:00', '2026-12-10T10:15:00+00:00'
                );
                """
            )
            before_cols = {row[1] for row in conn.execute("PRAGMA table_info(processing_attempts)")}
            self.assertNotIn("observed_retry_at", before_cols)

            activity.initialize(conn)

            after_cols = {row[1] for row in conn.execute("PRAGMA table_info(processing_attempts)")}
            self.assertIn("observed_retry_at", after_cols)
            indexes = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'processing_attempts'"
                ).fetchall()
            }
            self.assertIn("idx_processing_attempts_job_id", indexes)
            preserved = conn.execute(
                "SELECT id, job_id, task_type, status, outcome, retry_at, observed_retry_at "
                "FROM processing_attempts WHERE id = 7"
            ).fetchone()
            self.assertEqual(
                preserved,
                (7, 3, "source_acquisition", "retry_at", "Legacy transient error", "2026-12-10T10:15:00+00:00", None),
            )

    def test_attempt_detail_renders_observed_retry_at_when_present(self):
        now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
        observed_until = "2026-12-12T14:00:00+00:00"
        with app.connect(self.database) as connection:
            item_id, job_id = self._insert_item(
                connection,
                url="https://example.com/rate-limited",
                status="retry_at",
                job_status="retry_at",
            )
            aid_with = activity.record_attempt(
                connection,
                task_type="source_acquisition",
                stage="prepare",
                status="retry_at",
                started_at="2026-12-12T11:55:00+00:00",
                ended_at="2026-12-12T11:55:02+00:00",
                job_id=job_id,
                item_id=item_id,
                billing_mode="local_no_inference",
                outcome="Publisher robots.txt wait/backoff",
                retry_at=observed_until,
                observed_retry_at=observed_until,
            )
            aid_without = activity.record_attempt(
                connection,
                task_type="source_acquisition",
                stage="prepare",
                status="retry_at",
                started_at="2026-12-12T11:56:00+00:00",
                ended_at="2026-12-12T11:56:02+00:00",
                job_id=job_id,
                item_id=item_id,
                billing_mode="local_no_inference",
                outcome="Transient timeout",
                retry_at="2026-12-12T12:11:00+00:00",
            )
            _, body_with = activity.render(connection, f"/processing/attempts/{aid_with}", now=now)
            _, body_without = activity.render(connection, f"/processing/attempts/{aid_without}", now=now)

        self.assertIn("<dt>Observed publisher wait</dt><dd>2026-12-12T14:00:00+00:00</dd>", body_with)
        self.assertIn("<dt>Next eligible / reset</dt><dd>2026-12-12T14:00:00+00:00</dd>", body_with)
        self.assertIn("<dt>Rate-limit signal</dt>", body_with)
        self.assertNotIn("Observed publisher wait", body_without)

    def test_owner_retry_and_refresh_backoff_scoping_and_diagnostic_preservation(self):
        now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
        observed_until = "2026-12-12T14:00:00+00:00"
        with app.connect(self.database) as connection:
            # Case 1: owner-supplied version must NOT be re-blocked by stale publisher backoff.
            item1, job1 = self._insert_item(
                connection,
                url="https://example.com/owner-supplied-recovery",
                status="needs_owner_action",
                job_status="needs_owner_action",
                last_error="Prior fetch rate limited",
            )
            activity.record_attempt(
                connection,
                task_type="source_acquisition",
                stage="prepare",
                status="retry_at",
                started_at="2026-12-12T11:55:00+00:00",
                ended_at="2026-12-12T11:55:01+00:00",
                job_id=job1,
                item_id=item1,
                billing_mode="local_no_inference",
                retry_at=observed_until,
                observed_retry_at=observed_until,
            )
            connection.execute(
                "INSERT INTO source_versions (item_id, title, publisher, observed_at, fingerprint, "
                "content_fingerprint, extraction_version, coverage, provenance) "
                "VALUES (?, 'Pasted', 'Owner-supplied', '2026-12-12T11:58:00+00:00', 'fp-own', 'fp-own', "
                "'owner-supplied-v1', 'full', 'owner-supplied')",
                (item1,),
            )
            retry_res = app._apply_owner_retry_or_refresh(
                connection, str(job1), item1, refresh_requested=False, now=now
            )
            self.assertIsNone(retry_res)
            self.assertEqual(
                connection.execute("SELECT status, retry_at, last_error FROM jobs WHERE id = ?", (job1,)).fetchone(),
                ("waiting", None, None),
            )
            self.assertEqual(
                connection.execute("SELECT status FROM source_items WHERE id = ?", (item1,)).fetchone()[0],
                "waiting_for_inference",
            )

            # Case 2: fetched version with no pending refresh is not re-blocked by stale backoff,
            # while an explicit refresh DOES honor active backoff AND preserves last_error.
            item2, job2 = self._insert_item(
                connection,
                url="https://example.com/fetched-with-backoff",
                status="retry_at",
                job_status="retry_at",
                last_error="Publisher robots.txt 429 wait/backoff",
            )
            activity.record_attempt(
                connection,
                task_type="source_acquisition",
                stage="prepare",
                status="retry_at",
                started_at="2026-12-12T11:55:00+00:00",
                ended_at="2026-12-12T11:55:01+00:00",
                job_id=job2,
                item_id=item2,
                billing_mode="local_no_inference",
                retry_at=observed_until,
                observed_retry_at=observed_until,
            )
            connection.execute(
                "INSERT INTO source_versions (item_id, title, publisher, observed_at, fingerprint, "
                "content_fingerprint, extraction_version, coverage, provenance) "
                "VALUES (?, 'Fetched', 'Example', '2026-12-12T11:00:00+00:00', 'fp-fetch', 'fp-fetch', "
                "'html-v1', 'full', 'fetched')",
                (item2,),
            )
            # Refresh requests an external fetch -> active backoff applies and last_error is preserved.
            refresh_res = app._apply_owner_retry_or_refresh(
                connection, str(job2), item2, refresh_requested=True, now=now
            )
            self.assertEqual(refresh_res, observed_until)
            self.assertEqual(
                connection.execute(
                    "SELECT status, retry_at, last_error, refresh_requested FROM jobs WHERE id = ?",
                    (job2,),
                ).fetchone(),
                ("retry_at", observed_until, "Publisher robots.txt 429 wait/backoff", 1),
            )
            self.assertEqual(
                connection.execute("SELECT status FROM source_items WHERE id = ?", (item2,)).fetchone()[0],
                "retry_at",
            )

            # Retry while refresh_requested=1 still honors active backoff and preserves last_error.
            retry_while_refresh = app._apply_owner_retry_or_refresh(
                connection, job2, item2, refresh_requested=False, existing_refresh_requested=True, now=now
            )
            self.assertEqual(retry_while_refresh, observed_until)
            self.assertEqual(
                connection.execute(
                    "SELECT status, retry_at, last_error, refresh_requested FROM jobs WHERE id = ?",
                    (job2,),
                ).fetchone(),
                ("retry_at", observed_until, "Publisher robots.txt 429 wait/backoff", 1),
            )

            # Once refresh_requested=0, retry does not need an external fetch -> clears last_error and waits for inference.
            connection.execute("UPDATE jobs SET refresh_requested = 0 WHERE id = ?", (job2,))
            retry_no_refresh = app._apply_owner_retry_or_refresh(
                connection, job2, item2, refresh_requested=False, existing_refresh_requested=False, now=now
            )
            self.assertIsNone(retry_no_refresh)
            self.assertEqual(
                connection.execute(
                    "SELECT status, retry_at, last_error, refresh_requested FROM jobs WHERE id = ?",
                    (job2,),
                ).fetchone(),
                ("waiting", None, None, 0),
            )
            self.assertEqual(
                connection.execute("SELECT status FROM source_items WHERE id = ?", (item2,)).fetchone()[0],
                "waiting_for_inference",
            )

    def test_effective_status_uses_strict_lease_inequality(self):
        now_iso = "2026-12-12T12:00:00+00:00"
        attempt = {"status": "running", "job_id": 1, "claim_token": "tok-1"}
        at_boundary = {1: {"status": "running", "lease_until": now_iso, "claim_token": "tok-1"}}
        past = {1: {"status": "running", "lease_until": "2026-12-12T11:59:59+00:00", "claim_token": "tok-1"}}
        future = {1: {"status": "running", "lease_until": "2026-12-12T12:00:01+00:00", "claim_token": "tok-1"}}

        self.assertEqual(activity._effective_status(attempt, at_boundary, now_iso), "interrupted")
        self.assertEqual(activity._effective_status(attempt, past, now_iso), "interrupted")
        self.assertEqual(activity._effective_status(attempt, future, now_iso), "running")

    def test_render_attempt_detail_filters_single_attempt_without_scanning_all_jobs_or_attempts(self):
        now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
        with app.connect(self.database) as connection:
            target_attempt_id = None
            for idx in range(1, 5):
                item_id, job_id = self._insert_item(
                    connection,
                    url=f"https://example.com/item-{idx}",
                    job_status="running" if idx == 2 else "proposed",
                    lease_until="2026-12-12T12:05:00+00:00" if idx == 2 else None,
                    claim_token=f"tok-{idx}" if idx == 2 else None,
                )
                aid = activity.record_attempt(
                    connection,
                    task_type="source_analysis",
                    status="running" if idx == 2 else "proposed",
                    started_at="2026-12-12T11:58:00+00:00",
                    ended_at=None if idx == 2 else "2026-12-12T11:59:00+00:00",
                    job_id=job_id,
                    item_id=item_id,
                    provider="chatgpt",
                    model="gpt-test",
                    billing_mode="chatgpt_plan",
                    outcome=f"Attempt outcome #{idx}",
                )
                if idx == 2:
                    connection.execute(
                        "UPDATE processing_attempts SET claim_token = ? WHERE id = ?",
                        ("tok-2", aid),
                    )
                    target_attempt_id = aid

            traced = []
            connection.set_trace_callback(traced.append)
            try:
                title, body = activity._render_attempt_detail(connection, target_attempt_id, now=now)
            finally:
                connection.set_trace_callback(None)

        self.assertEqual(title, f"Attempt #{target_attempt_id}")
        self.assertIn("Attempt outcome #2", body)
        self.assertIn("running", body)
        self.assertNotIn("Attempt outcome #1", body)
        self.assertNotIn("Attempt outcome #3", body)
        # Verify single targeted query filtering by WHERE a.id = ... and no full jobs table scan.
        self.assertEqual(len(traced), 1)
        self.assertIn("WHERE a.id =", traced[0])
        self.assertNotIn("SELECT id, status, lease_until, claim_token FROM jobs", " ".join(traced))

    def test_active_attempt_empty_title_fallback(self):
        now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
        with app.connect(self.database) as connection:
            item_id, job_id = self._insert_item(
                connection,
                url="",
                status="analyzing",
                job_status="running",
                lease_until="2026-12-12T12:05:00+00:00",
                claim_token="live-tok",
            )
            activity.start_attempt(
                connection,
                job_id=job_id,
                item_id=item_id,
                task_type="source_analysis",
                stage="inference",
                provider="chatgpt",
                model="gpt-test",
                billing_mode="chatgpt_plan",
                started_at="2026-12-12T11:59:00+00:00",
                claim_token="live-tok",
            )
            _, body = activity.render(connection, "/processing", now=now)
        self.assertIn(f'<a href="/items/{item_id}">Source item #{item_id}</a>', body)

    def test_by_source_rolls_up_multi_version_source_item_with_changed_title_into_one_row(self):
        now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
        with app.connect(self.database) as connection:
            item_id, job_id = self._insert_item(
                connection,
                url="https://example.com/evolving-article",
                status="proposed",
                job_status="proposed",
            )
            v1 = connection.execute(
                "INSERT INTO source_versions (item_id, title, publisher, published_at, observed_at, "
                "extraction_version, fingerprint, content_fingerprint) "
                "VALUES (?, 'Original Draft Title', 'Example', '2026-12-01', '2026-12-12T10:00:00+00:00', "
                "'v1', 'fp1', 'fp1')",
                (item_id,),
            ).lastrowid
            v2 = connection.execute(
                "INSERT INTO source_versions (item_id, title, publisher, published_at, observed_at, "
                "extraction_version, fingerprint, content_fingerprint) "
                "VALUES (?, 'Updated Final Title', 'Example', '2026-12-02', '2026-12-12T11:00:00+00:00', "
                "'v1', 'fp2', 'fp2')",
                (item_id,),
            ).lastrowid
            activity.record_attempt(
                connection,
                task_type="source_analysis",
                status="proposed",
                started_at="2026-12-12T10:05:00+00:00",
                ended_at="2026-12-12T10:06:00+00:00",
                job_id=job_id,
                item_id=item_id,
                source_version_id=v1,
                provider="chatgpt",
                model="gpt-test",
                billing_mode="chatgpt_plan",
                observation={
                    "usage_origin": "provider_reported",
                    "usage_unit": "tokens",
                    "input_quantity": 100,
                    "output_quantity": 50,
                    "total_quantity": 150,
                },
            )
            activity.record_attempt(
                connection,
                task_type="source_analysis",
                status="proposed",
                started_at="2026-12-12T11:05:00+00:00",
                ended_at="2026-12-12T11:06:00+00:00",
                job_id=job_id,
                item_id=item_id,
                source_version_id=v2,
                provider="chatgpt",
                model="gpt-test",
                billing_mode="chatgpt_plan",
                observation={
                    "usage_origin": "provider_reported",
                    "usage_unit": "tokens",
                    "input_quantity": 200,
                    "output_quantity": 75,
                    "total_quantity": 275,
                },
            )
            _, body = activity.render(connection, "/processing", now=now)

        by_source_section = body.split("<h3>By source</h3>")[1].split("<h3>By provider")[0]
        self.assertEqual(by_source_section.count(f'href="/items/{item_id}"'), 1)
        self.assertIn("Updated Final Title", by_source_section)
        self.assertNotIn("Original Draft Title", by_source_section)
        self.assertIn("<td>2</td>", by_source_section)
        self.assertIn("300 in / 125 out (425 total tokens; 2 measured)", by_source_section)

    def test_backlog_ordering_matches_scheduling_manual_provenances_and_reuses_snapshot(self):
        now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
        with app.connect(self.database) as connection:
            # Insert a non-manual item FIRST (lowest job id), then items with each extended manual provenance.
            self._insert_item(
                connection,
                url="https://example.com/rss-discovered",
                provenance="rss discovery",
                created_at="2026-12-12T09:00:00+00:00",
            )
            extended_provenances = (
                "social post resolution",
                "owner-selected social link",
                "redirect resolution",
            )
            for idx, prov in enumerate(extended_provenances, 1):
                self._insert_item(
                    connection,
                    url=f"https://example.com/manual-{idx}",
                    provenance=prov,
                    created_at=f"2026-12-12T10:0{idx}:00+00:00",
                )

            with patch.object(scheduling, "load_snapshot", wraps=scheduling.load_snapshot) as spy:
                _, body = activity.render(connection, "/backlog", now=now)
                self.assertEqual(spy.call_count, 1)

        backlog_section = body.split("<h2>Work backlog</h2>")[1]
        rss_pos = backlog_section.index("https://example.com/rss-discovered")
        for idx in range(1, len(extended_provenances) + 1):
            self.assertLess(
                backlog_section.index(f"https://example.com/manual-{idx}"),
                rss_pos,
                f"Expected manual provenance item #{idx} before rss-discovered",
            )

    def test_processing_and_reader_ui_render_active_auth_and_provider_pauses_and_hide_expired(self):
        now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
        past_iso = (now - timedelta(minutes=10)).isoformat()
        future_iso = (now + timedelta(minutes=30)).isoformat()

        with app.connect(self.database) as connection:
            item_id, _ = self._insert_item(connection, url="https://example.com/paused-item")
            # Seed expired provider_pause only: neither /processing nor /items/<id> should show it.
            connection.execute(
                "INSERT OR REPLACE INTO provider_pause (id, reason, retry_at) VALUES (1, ?, ?)",
                ("Stale 429 cooldown", past_iso),
            )
            with patch("holocron.scheduling.datetime") as clock:
                clock.now.return_value = now
                clock.fromisoformat.side_effect = datetime.fromisoformat
                _, proc_expired = activity.render(connection, "/processing", now=now)
                _, reader_expired = reader_ui.render(connection, f"/items/{item_id}")

            self.assertNotIn("Stale 429 cooldown", proc_expired)
            self.assertNotIn("Provider pause:", proc_expired)
            self.assertNotIn("Stale 429 cooldown", reader_expired)
            self.assertNotIn("Provider pause:", reader_expired)

            # Now seed BOTH active provider_auth_pause and active provider_pause.
            connection.execute(
                "INSERT OR REPLACE INTO provider_auth_pause (id, reason) VALUES (1, ?)",
                ("Provider HTTP 401: session expired",),
            )
            connection.execute(
                "INSERT OR REPLACE INTO provider_pause (id, reason, retry_at) VALUES (1, ?, ?)",
                ("Active 429 cooldown", future_iso),
            )
            with patch("holocron.scheduling.datetime") as clock:
                clock.now.return_value = now
                clock.fromisoformat.side_effect = datetime.fromisoformat
                _, proc_both = activity.render(connection, "/processing", now=now)
                with patch.object(scheduling, "load_snapshot", wraps=scheduling.load_snapshot) as spy:
                    _, reader_both = reader_ui.render(connection, f"/items/{item_id}")
                    self.assertEqual(spy.call_count, 1)

            self.assertIn("Provider authentication pause:", proc_both)
            self.assertIn("Provider HTTP 401: session expired", proc_both)
            self.assertIn("Provider pause:", proc_both)
            self.assertIn("Active 429 cooldown", proc_both)

            self.assertIn("Provider authentication pause:", reader_both)
            self.assertIn("Provider HTTP 401: session expired", reader_both)
            self.assertIn("Provider pause:", reader_both)
            self.assertIn("Active 429 cooldown", reader_both)

    def test_reader_ui_blocks_non_http_capture_history_href_and_redacts_last_error(self):
        with app.connect(self.database) as connection:
            item_id, _ = self._insert_item(
                connection,
                url="https://example.com/safe-page",
                job_status="needs_owner_action",
                last_error="Auth failed with Bearer SECRET_BEARER_XYZ and sk-proj_SECRETKEY12345678",
            )
            connection.execute(
                "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) "
                "VALUES (?, ?, '', 'manual capture', '2026-12-12T10:05:00+00:00')",
                (item_id, "javascript:alert(1)"),
            )
            connection.execute(
                "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) "
                "VALUES (?, ?, '', 'manual capture', '2026-12-12T10:06:00+00:00')",
                (item_id, "data:text/html,<script>alert(1)</script>"),
            )
            _, body = reader_ui.render(connection, f"/items/{item_id}")

        self.assertIn('<a href="https://example.com/safe-page">https://example.com/safe-page</a>', body)
        self.assertNotIn('href="javascript:alert(1)"', body)
        self.assertNotIn('href="data:text/html', body)
        self.assertIn("javascript:alert(1)", body)
        self.assertIn("Worker issue:", body)
        self.assertIn("[redacted]", body)
        self.assertNotIn("SECRET_BEARER_XYZ", body)
        self.assertNotIn("sk-proj_SECRETKEY12345678", body)

    def test_workspace_redacts_errors_uses_social_host_helper_and_reuses_snapshot(self):
        with app.connect(self.database) as connection:
            social_id, _ = self._insert_item(
                connection,
                url="HTTPS://X.COM./researcher/status/999",
                status="captured",
                job_status="waiting",
                last_error="Failed with Bearer TOPSECRET_WS_TOKEN and rt_REFRESHSECRET999",
            )
            spoof_id, _ = self._insert_item(
                connection,
                url="https://linkedin.com.example.com/post/1",
                status="captured",
                job_status="waiting",
            )
            self._insert_item(
                connection,
                url="https://example.com/another-item",
                status="captured",
                job_status="waiting",
            )

            with patch.object(scheduling, "load_snapshot", wraps=scheduling.load_snapshot) as spy:
                _, inbox_body = workspace.render(connection, "/inbox")
                self.assertEqual(spy.call_count, 1)

        self.assertIn("Worker issue:", inbox_body)
        self.assertIn("[redacted]", inbox_body)
        self.assertNotIn("TOPSECRET_WS_TOKEN", inbox_body)
        self.assertNotIn("rt_REFRESHSECRET999", inbox_body)
        # Uppercase + trailing-dot x.com should trigger recovery actions via social.is_social_host().
        self.assertIn(f'href="/items/{social_id}#smart-unblock"', inbox_body)
        # Spoofed host should NOT trigger social recovery actions.
        self.assertNotIn(f'href="/items/{spoof_id}#smart-unblock"', inbox_body)

    def test_workspace_library_empty_query_skips_takeaway_text_claims_and_detailed_summary_queries(self):
        with app.connect(self.database) as connection:
            item_id, _ = self._insert_item(
                connection,
                url="https://example.com/deep-paper",
                status="proposed",
                job_status="proposed",
            )
            vid = connection.execute(
                "INSERT INTO source_versions (item_id, title, publisher, published_at, observed_at, "
                "extraction_version, fingerprint, content_fingerprint) "
                "VALUES (?, 'Deep Systems Paper', 'Systems Press', '2026-12-01', '2026-12-12T10:00:00+00:00', "
                "'v1', 'fp-deep', 'fp-deep')",
                (item_id,),
            ).lastrowid
            aid = connection.execute(
                "INSERT INTO analyses (version_id, brief_summary, detailed_summary, model, prompt_version, created_at) "
                "VALUES (?, 'Brief note.', 'UNIQUE_DETAILED_TERM_42 in detailed summary.', 'fixture', 'v1', '2026-12-12T10:01:00+00:00')",
                (vid,),
            ).lastrowid
            connection.execute(
                "INSERT INTO takeaways (analysis_id, ordinal, kind, text) "
                "VALUES (?, 1, 'claim', 'UNIQUE_TAKEAWAY_TOKEN_99')",
                (aid,),
            )
            connection.execute(
                "INSERT INTO claims (analysis_id, text, passage_ordinal, supported) "
                "VALUES (?, 'UNIQUE_CLAIM_TOKEN_77', 1, 1)",
                (aid,),
            )

            empty_queries = []
            connection.set_trace_callback(empty_queries.append)
            try:
                _, empty_body = workspace.render(connection, "/library")
            finally:
                connection.set_trace_callback(None)

            joined_empty = "\n".join(empty_queries).lower()
            self.assertIn("Deep Systems Paper", empty_body)
            self.assertEqual(joined_empty.count("from takeaways"), 1)
            self.assertIn("select analysis_id, count(*) from takeaways where analysis_id in (", joined_empty)
            self.assertNotIn("from claims", joined_empty)
            self.assertNotIn("detailed_summary", joined_empty)

            # Non-empty search query MUST still search takeaways, claims, and detailed_summary.
            for token in ("UNIQUE_TAKEAWAY_TOKEN_99", "UNIQUE_CLAIM_TOKEN_77", "UNIQUE_DETAILED_TERM_42"):
                _, search_body = workspace.render(connection, f"/library?q={token}")
                self.assertIn("Deep Systems Paper", search_body)


if __name__ == "__main__":
    unittest.main()

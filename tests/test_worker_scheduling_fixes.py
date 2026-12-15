"""Regression tests for PR #22 runtime, scheduling, and worker lifecycle fixes."""

import io
import json
import sqlite3
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from holocron import app, runtime, scheduling, worker


SOURCE_FIXTURE = {
    "title": "Regression Source",
    "publisher": "Example",
    "published_at": None,
    "text": "First retained passage for regression testing.\nSecond retained passage for regression testing.",
}

ANALYSIS_FIXTURE = {
    "brief_summary": "Brief summary of regression source.",
    "detailed_summary": "Detailed summary of regression source.",
    "takeaways": [{"text": "Regression takeaway.", "kind": "claim"}],
    "claims": [{"text": "First retained passage", "passage_id": 1}],
    "topic": "Regression",
    "page_change": "Record regression finding.",
}


def _reference_next_window(now, policy):
    tz = ZoneInfo(policy["timezone"])
    cursor = now.astimezone(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1)
    for _ in range(3 * 24 * 60):
        if scheduling.allowed(cursor, policy, tz=tz):
            return cursor
        cursor += timedelta(minutes=1)
    raise ValueError("No allowed processing time within three days.")


class RuntimeReadOnlyAndPauseTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "holocron.sqlite3"
        self.credentials = Path(self.temp.name) / "chatgpt-auth.json"
        app.initialize(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def test_runtime_settings_succeeds_on_read_only_sqlite_connection(self):
        ro_uri = f"file:{self.database}?mode=ro"
        with sqlite3.connect(ro_uri, uri=True) as ro_conn:
            current = runtime.settings(ro_conn)
        self.assertFalse(current["analysis_enabled"])
        self.assertEqual(current["timezone"], "UTC")
        self.assertEqual(current["hours_start"], "00:00")
        self.assertEqual(current["hours_end"], "00:00")
        self.assertIsNone(current["workload_cap"])

    def test_scheduling_initialize_creates_claim_token_index_and_handles_transactions(self):
        with app.connect(self.database) as connection:
            indexes = {
                row[1]
                for row in connection.execute("PRAGMA index_list(analysis_admissions)").fetchall()
            }
            self.assertIn("idx_analysis_admissions_claim_token", indexes)
            # Standalone transaction path
            scheduling.initialize(connection)
            self.assertFalse(connection.in_transaction)
            # Nested transaction (SAVEPOINT) path
            connection.execute("BEGIN IMMEDIATE")
            scheduling.initialize(connection)
            self.assertTrue(connection.in_transaction)
            connection.commit()

    def test_active_pauses_and_settings_render_surface_auth_and_ignore_expired_provider_pause(self):
        now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
        expired = (now - timedelta(minutes=5)).isoformat()
        future = (now + timedelta(minutes=30)).isoformat()

        with app.connect(self.database) as connection:
            connection.execute(
                "INSERT OR REPLACE INTO provider_pause (id, reason, retry_at) VALUES (1, ?, ?)",
                ("Expired rate limit", expired),
            )
            pauses = scheduling.active_pauses(connection, now)
            self.assertIsNone(pauses["auth_pause"])
            self.assertIsNone(pauses["provider_pause"])
            with patch("holocron.scheduling.datetime") as clock:
                clock.now.return_value = now
                clock.fromisoformat.side_effect = datetime.fromisoformat
                body_expired = runtime.render(connection, self.credentials)
            self.assertNotIn("Expired rate limit", body_expired)

            connection.execute(
                "INSERT OR REPLACE INTO provider_auth_pause (id, reason) VALUES (1, ?)",
                ("Provider HTTP 401; reconnect required.",),
            )
            connection.execute(
                "INSERT OR REPLACE INTO provider_pause (id, reason, retry_at) VALUES (1, ?, ?)",
                ("Active 429 cooldown", future),
            )
            pauses_both = scheduling.active_pauses(connection, now)
            self.assertEqual(pauses_both["auth_pause"], "Provider HTTP 401; reconnect required.")
            self.assertEqual(pauses_both["provider_pause"], ("Active 429 cooldown", future))
            with patch("holocron.scheduling.datetime") as clock:
                clock.now.return_value = now
                clock.fromisoformat.side_effect = datetime.fromisoformat
                body_both = runtime.render(connection, self.credentials)
            self.assertIn("Provider authentication pause:", body_both)
            self.assertIn("Provider HTTP 401; reconnect required.", body_both)
            self.assertIn("Provider pause: Active 429 cooldown", body_both)
            self.assertIn(future, body_both)

    def test_safe_error_uses_activity_redaction(self):
        err = RuntimeError("Failed for owner@private.test with rt_secret123456 and Bearer tok999")
        safe = runtime._safe_error(err)
        self.assertNotIn("owner@private.test", safe)
        self.assertNotIn("rt_secret123456", safe)
        self.assertNotIn("tok999", safe)
        self.assertIn("[redacted]", safe)
        self.assertEqual(runtime._safe_error(ValueError("")), "ValueError")


class NextWindowO1ParityTest(unittest.TestCase):
    def test_next_window_matches_minute_scan_across_daytime_overnight_24h_and_dst(self):
        cases = [
            # 24h all-day window
            ("UTC", "00:00", "00:00", "2026-12-12T12:34:56+00:00"),
            # Daytime window
            ("UTC", "09:00", "17:00", "2026-12-12T08:59:30+00:00"),
            ("UTC", "09:00", "17:00", "2026-12-12T17:00:00+00:00"),
            # Overnight window
            ("Europe/Madrid", "22:00", "06:00", "2026-12-12T12:00:00+00:00"),
            ("Europe/Madrid", "22:00", "06:00", "2026-12-13T05:00:00+00:00"),
            # Europe/Madrid spring-forward gap (2026-03-29 02:00 -> 03:00)
            ("Europe/Madrid", "02:30", "03:30", "2026-03-29T00:30:00+00:00"),
            ("Europe/Madrid", "02:30", "03:30", "2026-03-29T00:59:00+00:00"),
            ("Europe/Madrid", "02:15", "02:45", "2026-03-29T00:30:00+00:00"),
            # Europe/Madrid fall-back fold (2026-10-25 03:00 -> 02:00)
            ("Europe/Madrid", "02:30", "03:30", "2026-10-25T00:00:00+00:00"),
            ("Europe/Madrid", "02:30", "03:30", "2026-10-25T01:00:00+00:00"),
            ("Europe/Madrid", "01:30", "02:30", "2026-10-25T00:40:00+00:00"),
            # America/New_York spring-forward gap (2026-03-08 02:00 -> 03:00)
            ("America/New_York", "02:30", "03:30", "2026-03-08T06:30:00+00:00"),
            ("America/New_York", "02:15", "02:45", "2026-03-08T06:30:00+00:00"),
            # America/New_York fall-back fold (2026-11-01 02:00 -> 01:00)
            ("America/New_York", "01:30", "02:30", "2026-11-01T05:00:00+00:00"),
            ("America/New_York", "01:30", "02:30", "2026-11-01T06:00:00+00:00"),
            ("America/New_York", "00:30", "01:30", "2026-11-01T05:40:00+00:00"),
            # Half-hour DST (Australia/Lord_Howe)
            ("Australia/Lord_Howe", "02:15", "02:45", "2026-10-03T15:00:00+00:00"),
        ]
        for tz_name, start, end, iso in cases:
            with self.subTest(tz=tz_name, start=start, end=end, now=iso):
                policy = {"timezone": tz_name, "hours_start": start, "hours_end": end}
                now = datetime.fromisoformat(iso)
                expected = _reference_next_window(now, policy)
                actual = scheduling.next_window(now, policy)
                actual_with_tz = scheduling.next_window(now, policy, tz=ZoneInfo(tz_name))
                self.assertEqual(actual, expected)
                self.assertEqual(actual_with_tz, expected)


class WorkerFailureAndLifecycleFixesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "holocron.sqlite3"
        self.credentials = Path(self.temp.name) / "chatgpt-auth.json"
        self.credentials.write_text(json.dumps({
            "client_id": "fixture",
            "scopes": ["chatgpt.tokens.use.direct"],
            "expires_at": 0,
            "refresh_token": "fixture-refresh",
        }))
        self.credentials.chmod(0o600)
        app.initialize(self.database)
        with app.connect(self.database) as connection:
            runtime.save(
                connection,
                {
                    "analysis_enabled": "yes",
                    "plan_consent": "yes",
                    "model": "fixture",
                    "timezone": "UTC",
                    "hours_start": "00:00",
                    "hours_end": "00:00",
                },
                self.credentials,
            )

    def tearDown(self):
        self.temp.cleanup()

    def _capture(self, url="https://example.com/item"):
        app.capture(self.database, url, "")

    def test_no_inference_transient_oauth_error_does_not_increment_automatic_failures(self):
        self._capture("https://example.com/oauth-transient")
        base = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
        for attempt in range(4):
            when = base + timedelta(minutes=20 * attempt)
            with patch("holocron.worker.datetime") as clock, patch(
                "holocron.worker.fetch_public_source", return_value=SOURCE_FIXTURE
            ), patch(
                "holocron.chatgpt_auth.urlopen",
                side_effect=urllib.error.URLError("temporary dns glitch"),
            ):
                clock.now.return_value = when
                with self.assertRaises(urllib.error.URLError):
                    worker.process_next(
                        self.database,
                        app_managed=True,
                        runtime_credentials=self.credentials,
                    )
            with app.connect(self.database) as connection:
                job = connection.execute("SELECT status, last_error FROM jobs WHERE id = 1").fetchone()
                failures = connection.execute("SELECT failures FROM automatic_failures WHERE job_id = 1").fetchone()
                admissions = connection.execute("SELECT COUNT(*) FROM analysis_admissions").fetchone()[0]
            self.assertEqual(job[0], "retry_at")
            self.assertNotIn("Automatic retry", job[1] or "")
            self.assertIsNone(failures)
            self.assertEqual(admissions, 0)

    def test_third_503_with_retry_after_does_not_pollute_global_provider_pause(self):
        self._capture("https://example.com/flaky-503")
        base = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)

        def fail_503(_):
            headers = Message()
            headers["Retry-After"] = "600"
            raise urllib.error.HTTPError("https://api.openai.com/v1/responses", 503, "Service Unavailable", headers, None)

        for idx in range(3):
            when = base + timedelta(minutes=15 * idx)
            with patch("holocron.worker.datetime") as clock:
                clock.now.return_value = when
                with self.assertRaises(urllib.error.HTTPError):
                    worker.process_next(
                        self.database,
                        fetcher=lambda _: SOURCE_FIXTURE,
                        analyzer=fail_503,
                        app_managed=True,
                    )

        with app.connect(self.database) as connection:
            job = connection.execute("SELECT status, retry_at, last_error FROM jobs WHERE id = 1").fetchone()
            pause = connection.execute("SELECT reason, retry_at FROM provider_pause WHERE id = 1").fetchone()

        self.assertEqual(job[0], "needs_owner_action")
        self.assertIsNone(job[1])
        self.assertIn("Automatic retry limit reached", job[2])
        self.assertIsNotNone(pause)
        self.assertNotIn("Automatic retry limit reached", pause[0])
        self.assertNotIn("Automatic retry", pause[0])
        self.assertIn("Provider HTTP 503", pause[0])
        self.assertIsNotNone(pause[1])

    def test_429_subscription_sharing_user_not_eligible_with_retry_after_stays_needs_owner_action(self):
        self._capture("https://example.com/not-eligible")
        headers = Message()
        headers["Retry-After"] = "3600"
        body = io.BytesIO(json.dumps({"error": {"code": "subscription_sharing_user_not_eligible"}}).encode())
        http_err = urllib.error.HTTPError(
            "https://api.openai.com/v1/responses", 429, "Too Many Requests", headers, body
        )

        # Simulate chatgpt_analysis extracting error_code and attaching observation
        code = worker._extract_http_error_code(http_err)
        self.assertEqual(code, "subscription_sharing_user_not_eligible")
        self.assertTrue(body.closed)
        http_err.provider_observation = {
            "provider": "chatgpt",
            "model": "fixture",
            "billing_mode": "chatgpt_plan",
            "usage_origin": "unavailable",
            "cost_origin": "not_applicable_plan",
            "error_code": code,
        }

        when = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
        with patch("holocron.worker.datetime") as clock:
            clock.now.return_value = when
            with self.assertRaises(urllib.error.HTTPError):
                worker.process_next(
                    self.database,
                    fetcher=lambda _: SOURCE_FIXTURE,
                    analyzer=lambda _: (_ for _ in ()).throw(http_err),
                    app_managed=True,
                )

        with app.connect(self.database) as connection:
            job = connection.execute("SELECT status, last_error FROM jobs WHERE id = 1").fetchone()
            auth_pause = connection.execute("SELECT reason FROM provider_auth_pause WHERE id = 1").fetchone()
            pause = connection.execute("SELECT reason, retry_at FROM provider_pause WHERE id = 1").fetchone()

        self.assertEqual(job[0], "needs_owner_action")
        self.assertIn("subscription_sharing_user_not_eligible", job[1])
        self.assertIsNotNone(auth_pause)
        self.assertIn("subscription_sharing_user_not_eligible", auth_pause[0])
        self.assertIsNotNone(pause)
        self.assertEqual(pause[1], (when + timedelta(seconds=3600)).isoformat())

    def test_non_408_429_4xx_inference_http_error_fails_fast_as_needs_owner_action(self):
        for status_code in (400, 404, 422):
            with self.subTest(status_code=status_code):
                url = f"https://example.com/bad-{status_code}"
                self._capture(url)
                with app.connect(self.database) as connection:
                    job_id = connection.execute(
                        "SELECT j.id FROM jobs j JOIN source_items i ON i.id = j.item_id WHERE i.canonical_url = ?",
                        (url,),
                    ).fetchone()[0]

                def fail_4xx(_, code=status_code):
                    err = urllib.error.HTTPError(
                        "https://api.openai.com/v1/responses", code, "Client Error", Message(), None
                    )
                    err.provider_observation = {"error_code": "invalid_request_error"}
                    raise err

                with self.assertRaises(urllib.error.HTTPError):
                    worker.process_next(
                        self.database,
                        fetcher=lambda _: SOURCE_FIXTURE,
                        analyzer=fail_4xx,
                        app_managed=True,
                    )

                with app.connect(self.database) as connection:
                    job = connection.execute(
                        "SELECT status, retry_at, last_error FROM jobs WHERE id = ?", (job_id,)
                    ).fetchone()
                    failures = connection.execute(
                        "SELECT failures FROM automatic_failures WHERE job_id = ?", (job_id,)
                    ).fetchone()
                    pause = connection.execute("SELECT 1 FROM provider_pause WHERE id = 1").fetchone()

                self.assertEqual(job[0], "needs_owner_action")
                self.assertIsNone(job[1])
                self.assertIn(f"Provider HTTP {status_code}", job[2])
                self.assertNotIn("Automatic retry", job[2])
                self.assertIsNone(failures)
                self.assertIsNone(pause)

    def test_http_408_inference_error_still_retries(self):
        self._capture("https://example.com/timeout-408")

        def fail_408(_):
            raise urllib.error.HTTPError(
                "https://api.openai.com/v1/responses", 408, "Request Timeout", Message(), None
            )

        with self.assertRaises(urllib.error.HTTPError):
            worker.process_next(
                self.database,
                fetcher=lambda _: SOURCE_FIXTURE,
                analyzer=fail_408,
                app_managed=True,
            )

        with app.connect(self.database) as connection:
            job = connection.execute("SELECT status, retry_at, last_error FROM jobs WHERE id = 1").fetchone()
            failures = connection.execute("SELECT failures FROM automatic_failures WHERE job_id = 1").fetchone()
        self.assertEqual(job[0], "retry_at")
        self.assertIsNotNone(job[1])
        self.assertEqual(failures, (1,))

    def test_prepare_failure_and_crash_preserve_process_now_and_never_leak_admissions(self):
        with app.connect(self.database) as connection:
            runtime.save(
                connection,
                {
                    "analysis_enabled": "yes",
                    "plan_consent": "yes",
                    "model": "fixture",
                    "timezone": "UTC",
                    "hours_start": "22:00",
                    "hours_end": "23:00",
                    "workload_cap": "1",
                },
                self.credentials,
            )
        self._capture("https://example.com/prepare-fail")
        with app.connect(self.database) as connection:
            connection.execute("INSERT INTO process_now(job_id) VALUES (1)")

        when = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
        # 1) Transient prepare error must NOT delete process_now and must NOT insert analysis_admissions.
        with patch("holocron.worker.datetime") as clock:
            clock.now.return_value = when
            with self.assertRaises(OSError):
                worker.process_next(
                    self.database,
                    fetcher=lambda _: (_ for _ in ()).throw(OSError("network hiccup")),
                    analyzer=lambda _: ANALYSIS_FIXTURE,
                    app_managed=True,
                )
        with app.connect(self.database) as connection:
            self.assertIsNotNone(connection.execute("SELECT 1 FROM process_now WHERE job_id = 1").fetchone())
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM analysis_admissions").fetchone()[0], 0)

        # 2) Abrupt crash (KeyboardInterrupt) during prepare must NOT insert analysis_admissions or lose process_now.
        with patch("holocron.worker.datetime") as clock:
            clock.now.return_value = when + timedelta(minutes=20)
            with self.assertRaises(KeyboardInterrupt):
                worker.process_next(
                    self.database,
                    fetcher=lambda _: (_ for _ in ()).throw(KeyboardInterrupt("hard kill")),
                    analyzer=lambda _: ANALYSIS_FIXTURE,
                    app_managed=True,
                )
        with app.connect(self.database) as connection:
            self.assertIsNotNone(connection.execute("SELECT 1 FROM process_now WHERE job_id = 1").fetchone())
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM analysis_admissions").fetchone()[0], 0)

        # 3) After lease expires, job succeeds via preserved process_now, consumes process_now and 1 admission.
        with patch("holocron.worker.datetime") as clock:
            clock.now.return_value = when + timedelta(minutes=30)
            outcome = worker.process_next(
                self.database,
                fetcher=lambda _: SOURCE_FIXTURE,
                analyzer=lambda _: ANALYSIS_FIXTURE,
                app_managed=True,
            )
        self.assertEqual(outcome, "proposed")
        with app.connect(self.database) as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM process_now WHERE job_id = 1").fetchone())
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM analysis_admissions").fetchone()[0], 1)

    def test_validate_rejects_boolean_passage_id(self):
        for bad_id in (True, False):
            bad = dict(ANALYSIS_FIXTURE, claims=[{"text": "Claim", "passage_id": bad_id}])
            with self.assertRaises(ValueError):
                worker._validate(bad, 2)


class SchedulingBoundaryOverflowTest(unittest.TestCase):
    TIMEZONES = ("UTC", "Europe/Madrid", "Asia/Tokyo", "America/New_York")
    WINDOWS = (("00:00", "00:00"), ("09:00", "17:00"), ("22:00", "06:00"))
    MAX_DT = datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
    MAX_ISO = "9999-12-31T23:59:59+00:00"
    MIN_DT = datetime(1, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    MIN_ISO = "0001-01-01T00:00:00+00:00"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "holocron.sqlite3"
        self.credentials = Path(self.temp.name) / "chatgpt-auth.json"
        self.credentials.write_text("{}")
        self.credentials.chmod(0o600)
        app.initialize(self.database)
        app.capture(self.database, "https://example.com/boundary", "")

    def tearDown(self):
        self.temp.cleanup()

    def test_format_time_handles_max_and_min_datetime_boundaries(self):
        for tz_name in self.TIMEZONES:
            policy = {"timezone": tz_name, "hours_start": "00:00", "hours_end": "00:00"}
            tz = ZoneInfo(tz_name)
            for value in (self.MAX_DT, self.MAX_ISO):
                with self.subTest(tz=tz_name, value=value):
                    rendered = scheduling.format_time(value, policy)
                    rendered_with_tz = scheduling.format_time(value, policy, tz=tz)
                    self.assertEqual(rendered, rendered_with_tz)
                    if tz_name in ("Europe/Madrid", "Asia/Tokyo"):
                        self.assertEqual(rendered, "9999-12-31 23:59 +0000 UTC")
                    elif tz_name == "UTC":
                        self.assertEqual(rendered, "9999-12-31 23:59 +0000 UTC")
                    else:
                        self.assertEqual(rendered, "9999-12-31 18:59 -0500 America/New_York")

        ny_policy = {"timezone": "America/New_York", "hours_start": "00:00", "hours_end": "00:00"}
        for value in (self.MIN_DT, self.MIN_ISO):
            with self.subTest(tz="America/New_York", value=value):
                rendered = scheduling.format_time(value, ny_policy)
                self.assertIn("+0000 UTC", rendered)
                self.assertIn("00:00", rendered)

    def test_allowed_handles_max_and_min_datetime_boundaries(self):
        for tz_name in self.TIMEZONES:
            tz = ZoneInfo(tz_name)
            for start, end in self.WINDOWS:
                policy = {"timezone": tz_name, "hours_start": start, "hours_end": end}
                with self.subTest(tz=tz_name, start=start, end=end, instant="max"):
                    result = scheduling.allowed(self.MAX_DT, policy, tz=tz)
                    self.assertEqual(result, scheduling.allowed(self.MAX_DT, policy))
                    if start == end:
                        self.assertTrue(result)
                    elif (start, end) == ("09:00", "17:00"):
                        self.assertFalse(result)
                    elif (start, end) == ("22:00", "06:00"):
                        # America/New_York is 18:59 (outside 22:00-06:00); UTC and overflow fallbacks are 23:59 (inside).
                        self.assertEqual(result, tz_name != "America/New_York")

        ny_tz = ZoneInfo("America/New_York")
        for start, end in self.WINDOWS:
            policy = {"timezone": "America/New_York", "hours_start": start, "hours_end": end}
            with self.subTest(tz="America/New_York", start=start, end=end, instant="min"):
                result = scheduling.allowed(self.MIN_DT, policy, tz=ny_tz)
                if start == end:
                    self.assertTrue(result)
                elif (start, end) == ("09:00", "17:00"):
                    self.assertFalse(result)
                else:
                    self.assertTrue(result)

    def test_next_window_handles_max_and_min_datetime_boundaries(self):
        near_max_no_window = datetime(9999, 12, 31, 22, 30, 0, tzinfo=timezone.utc)
        near_max_has_window = datetime(9999, 12, 30, 18, 0, 0, tzinfo=timezone.utc)

        for tz_name in self.TIMEZONES:
            tz = ZoneInfo(tz_name)
            for start, end in self.WINDOWS:
                policy = {"timezone": tz_name, "hours_start": start, "hours_end": end}
                for instant in (self.MAX_DT, near_max_no_window, near_max_has_window):
                    with self.subTest(tz=tz_name, start=start, end=end, now=instant.isoformat()):
                        nxt = scheduling.next_window(instant, policy, tz=tz)
                        self.assertEqual(nxt, scheduling.next_window(instant, policy))
                        self.assertIsNotNone(nxt.tzinfo)
                        self.assertGreaterEqual(nxt, instant)

        # Confirm a valid candidate before datetime.max is still found when within 3 days of max.
        found = scheduling.next_window(
            near_max_has_window,
            {"timezone": "UTC", "hours_start": "09:00", "hours_end": "17:00"},
        )
        self.assertEqual(found, datetime(9999, 12, 31, 9, 0, tzinfo=timezone.utc))

        # Min datetime boundary in negative-UTC timezone (America/New_York).
        ny_tz = ZoneInfo("America/New_York")
        for start, end in self.WINDOWS:
            policy = {"timezone": "America/New_York", "hours_start": start, "hours_end": end}
            with self.subTest(tz="America/New_York", start=start, end=end, now=self.MIN_ISO):
                nxt = scheduling.next_window(self.MIN_DT, policy, tz=ny_tz)
                self.assertGreater(nxt, self.MIN_DT)
                self.assertTrue(scheduling.allowed(nxt, policy, tz=ny_tz))

    def test_eligibility_and_description_handle_extreme_timestamps(self):
        normal_now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
        with app.connect(self.database) as connection:
            for tz_name in self.TIMEZONES:
                for start, end in self.WINDOWS:
                    with self.subTest(tz=tz_name, start=start, end=end):
                        runtime.save(
                            connection,
                            {
                                "analysis_enabled": "yes",
                                "plan_consent": "yes",
                                "model": "fixture",
                                "timezone": tz_name,
                                "hours_start": start,
                                "hours_end": end,
                                "workload_cap": "",
                            },
                            self.credentials,
                        )
                        connection.execute("DELETE FROM provider_pause")
                        # 1) Extreme now = MAX_DT
                        eligible, reason, next_at = scheduling.eligibility(connection, 1, self.MAX_DT)
                        desc = scheduling.description(connection, 1, self.MAX_DT)
                        self.assertIsInstance(eligible, bool)
                        self.assertIsInstance(reason, str)
                        self.assertIsNotNone(next_at)
                        self.assertIn("9999-12-31", desc)

                        # 2) Normal now with extreme provider_pause retry_at = MAX_ISO
                        connection.execute(
                            "INSERT OR REPLACE INTO provider_pause (id, reason, retry_at) VALUES (1, ?, ?)",
                            ("Far-future cooldown", self.MAX_ISO),
                        )
                        eligible_p, reason_p, next_at_p = scheduling.eligibility(connection, 1, normal_now)
                        desc_p = scheduling.description(connection, 1, normal_now)
                        self.assertFalse(eligible_p)
                        self.assertIn("Far-future cooldown", reason_p)
                        self.assertEqual(next_at_p, self.MAX_ISO)
                        self.assertIn("9999-12-31", desc_p)

            # 3) Workload cap near MAX_DT (boundary + 24h overflow) and MIN_DT (now - 24h underflow) in America/New_York
            connection.execute("DELETE FROM provider_pause")
            runtime.save(
                connection,
                {
                    "analysis_enabled": "yes",
                    "plan_consent": "yes",
                    "model": "fixture",
                    "timezone": "America/New_York",
                    "hours_start": "09:00",
                    "hours_end": "17:00",
                    "workload_cap": "1",
                },
                self.credentials,
            )
            connection.execute(
                "INSERT INTO analysis_admissions (job_id, admitted_at) VALUES (1, ?)",
                (self.MAX_ISO,),
            )
            eligible_cap, reason_cap, next_at_cap = scheduling.eligibility(connection, 1, self.MAX_DT)
            desc_cap = scheduling.description(connection, 1, self.MAX_DT)
            self.assertFalse(eligible_cap)
            self.assertIn("Workload cap reached", reason_cap)
            self.assertIsNotNone(next_at_cap)
            self.assertIn("9999-12-31", desc_cap)

            connection.execute("DELETE FROM analysis_admissions")
            eligible_min, reason_min, next_at_min = scheduling.eligibility(connection, 1, self.MIN_DT)
            desc_min = scheduling.description(connection, 1, self.MIN_DT)
            self.assertFalse(eligible_min)
            self.assertIn("Scheduled wait", reason_min)
            self.assertIsNotNone(next_at_min)
            self.assertIn("Next eligible:", desc_min)


if __name__ == "__main__":
    unittest.main()

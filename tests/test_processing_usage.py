"""End-to-end acceptance tests for Processing & usage activity monitoring (issue #19)."""

import base64
import io
import json
import threading
import unittest
from datetime import datetime, timedelta, timezone
from email.message import Message
from functools import partial
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import test_capture
from holocron.app import connect
from holocron.worker import chatgpt_analysis, process_next


SOURCE_FIXTURE = {
    "title": "Reliable Telemetry Notes",
    "publisher": "Example Lab",
    "published_at": "2026-12-01",
    "text": (
        "Telemetry pipelines must distinguish measured observations from local estimates.\n"
        "Interrupted work cannot report exact token balances after a crash."
    ),
}

ANALYSIS_FIXTURE = {
    "brief_summary": "Measured usage and local estimates must stay separate.",
    "detailed_summary": "The note explains why measured observations, estimates, and unknown values must not be mixed.",
    "takeaways": [
        {"kind": "claim", "text": "Measured usage must remain separate from local estimates."}
    ],
    "claims": [
        {"text": "Telemetry pipelines must distinguish measured observations from local estimates.", "passage_id": 1}
    ],
    "topic": "Observability",
    "page_change": "Record telemetry honesty rules.",
}


class _FakeHTTPResponse(io.BytesIO):
    """Deterministic urllib response body carrying HTTP response headers."""

    def __init__(self, body, headers=None):
        super().__init__(body)
        self.headers = Message()
        for key, value in (headers or {}).items():
            self.headers[key] = value


def _sse_envelope(*events):
    return b"".join(("data: " + json.dumps(event) + "\n\n").encode("utf-8") for event in events)


class ProcessingUsageAcceptanceTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def _fixture_credentials(self):
        credentials = Path(self.directory.name) / "fixture-chatgpt-auth.json"
        credentials.write_text(json.dumps({
            "client_id": "oaiapp_fixture_client",
            "scopes": ["chatgpt.tokens.use.direct"],
            "access_token": "eyJhbGciOiJSUzI1NiJ9.SECRET_ACCESS_PAYLOAD.SIGNATURE_PART",
            "refresh_token": "rt_SECRET_REFRESH_TOKEN_999",
            "id_token": "eyJhbGciOiJSUzI1NiJ9.SECRET_ID_PAYLOAD.SIG",
            "email": "private-owner@secret.example",
            "expires_at": 4102444800,
        }))
        credentials.chmod(0o600)
        return credentials

    def test_completed_chatgpt_analysis_records_measured_usage_and_task_drilldown(self):
        credentials = self._fixture_credentials()
        self.request("/capture", data={
            "url": "https://example.com/telemetry-notes",
            "note": "TOP_SECRET_OWNER_NOTE_DO_NOT_LEAK",
        })
        events = _sse_envelope(
            {"type": "response.output_text.delta", "delta": json.dumps(ANALYSIS_FIXTURE)},
            {
                "type": "response.completed",
                "response": {
                    "id": "resp_measured_001",
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "usage": {
                        "input_tokens": 1250,
                        "output_tokens": 340,
                        "total_tokens": 1590,
                        "input_tokens_details": {"cached_tokens": 200},
                        "output_tokens_details": {"reasoning_tokens": 90},
                    },
                },
            },
        )
        headers = {
            "x-request-id": "req_safe_001",
            "x-ratelimit-remaining-requests": "49",
        }
        now = datetime(2026, 12, 11, 14, 30, 0, tzinfo=timezone.utc)
        analyzer = partial(chatgpt_analysis, credentials=credentials, model="gpt-6.2-sol")
        with patch("holocron.worker.datetime") as clock, patch(
            "holocron.worker.urllib.request.urlopen",
            return_value=_FakeHTTPResponse(events, headers),
        ):
            clock.now.return_value = now
            self.assertEqual(
                process_next(self.database, lambda _: SOURCE_FIXTURE, analyzer, model="gpt-6.2-sol"),
                "proposed",
            )

        self.stop_server()
        self.start_server()

        status, page, _ = self.request("/processing")
        self.assertEqual(status, 200)
        self.assertIn("Processing &amp; usage", page)
        self.assertIn("source_analysis", page)
        self.assertIn("chatgpt", page)
        self.assertIn("gpt-6.2-sol", page)
        self.assertIn("ChatGPT plan", page)
        self.assertIn("1,250", page)
        self.assertIn("340", page)
        self.assertIn("1,590", page)
        self.assertIn("Provider-reported", page)
        self.assertIn("tokens", page)
        self.assertIn('href="/items/1"', page)
        self.assertIn('href="/processing/attempts/1"', page)
        self.assertNotIn("TOP_SECRET_OWNER_NOTE_DO_NOT_LEAK", page)
        self.assertNotIn("SECRET_ACCESS_PAYLOAD", page)
        self.assertNotIn("SECRET_REFRESH_TOKEN_999", page)
        self.assertNotIn("private-owner@secret.example", page)

        detail_status, detail, _ = self.request("/processing/attempts/1")
        self.assertEqual(detail_status, 200)
        self.assertIn("source_analysis", detail)
        self.assertIn("proposed", detail)
        self.assertIn("chatgpt", detail)
        self.assertIn("gpt-6.2-sol", detail)
        self.assertIn("2026-12-11T14:30:00+00:00", detail)
        self.assertIn("1,250", detail)
        self.assertIn("340", detail)
        self.assertIn("1,590", detail)
        self.assertIn("200", detail)
        self.assertIn("90", detail)
        self.assertIn("resp_measured_001", detail)
        self.assertIn("Included in plan", detail)
        self.assertIn('href="/items/1"', detail)
        self.assertIn('href="/sources/1"', detail)
        self.assertNotIn("TOP_SECRET_OWNER_NOTE_DO_NOT_LEAK", detail)
        self.assertNotIn("SECRET_ACCESS_PAYLOAD", detail)

    def test_current_work_queued_age_waiting_reasons_and_acquired_state(self):
        credentials = self._fixture_credentials()
        self.request("/capture", data={"url": "https://example.com/active-item"})
        self.request("/capture", data={"url": "https://example.com/queued-item"})
        self.request("/capture", data={"url": "https://example.com/acquired-item"})
        with connect(self.database) as connection:
            connection.execute("UPDATE jobs SET created_at = ? WHERE item_id = 1", ("2026-12-11T10:00:00+00:00",))
            connection.execute("UPDATE jobs SET created_at = ? WHERE item_id = 2", ("2026-12-11T12:00:00+00:00",))
            connection.execute("UPDATE jobs SET created_at = ?, attempts = 1 WHERE item_id = 3", ("2026-12-11T13:00:00+00:00",))
            connection.execute("UPDATE source_items SET status = 'waiting_for_inference' WHERE id = 3")
            from holocron import activity
            activity.record_attempt(
                connection,
                task_type="source_acquisition",
                stage="prepare",
                status="acquired",
                started_at="2026-12-11T13:05:00+00:00",
                ended_at="2026-12-11T13:05:04+00:00",
                job_id=3,
                item_id=3,
                provider=None,
                model=None,
                billing_mode="local_no_inference",
                outcome="Source acquired; waiting for inference.",
                observation={"usage_origin": "not_applicable", "usage_note": "Acquisition only; no inference."},
            )

        entered = threading.Event()
        release = threading.Event()
        now = datetime(2026, 12, 11, 14, 30, 0, tzinfo=timezone.utc)

        def blocking_analyzer(payload):
            entered.set()
            release.wait(timeout=5)
            return ANALYSIS_FIXTURE

        worker_result = []

        def run_worker():
            with patch("holocron.worker.datetime") as wclock:
                wclock.now.return_value = now
                worker_result.append(
                    process_next(
                        self.database,
                        lambda _: SOURCE_FIXTURE,
                        blocking_analyzer,
                        model="gpt-6.2-sol",
                        provider="chatgpt",
                        billing_mode="chatgpt_plan",
                    )
                )

        thread = threading.Thread(target=run_worker, daemon=True)
        thread.start()
        try:
            self.assertTrue(entered.wait(timeout=3), "worker did not enter inference")
            with patch("holocron.activity.datetime") as aclock:
                aclock.now.return_value = now
                status, page, _ = self.request("/processing")
                backlog_status, backlog_page, _ = self.request("/backlog")
            self.assertEqual(status, 200)
            self.assertEqual(backlog_status, 200)
            self.assertIn('href="/backlog" aria-current="page"', backlog_page)
            self.assertIn("1 running", page)
            self.assertIn("Running: <strong>source_analysis</strong> (inference)", page)
            self.assertIn("age 2h 30m", page)
            self.assertIn("Source acquired; waiting for inference", page)
            self.assertIn("source_acquisition", page)
            self.assertIn("No inference", page)
            self.assertIn('action="/jobs/2/priority"', page)
            self.assertIn('action="/jobs/2/retry"', page)
        finally:
            release.set()
            thread.join(timeout=5)
        self.assertEqual(worker_result, ["proposed"])

        # SIWC usage limit without Retry-After requires owner action without inventing a reset time.
        siwc_events = _sse_envelope({
            "type": "response.failed",
            "response": {
                "id": "resp_siwc_limit_001",
                "status": "failed",
                "error": {"code": "subscription_sharing_usage_limit_exceeded"},
            },
        })
        analyzer = partial(chatgpt_analysis, credentials=credentials, model="gpt-6.2-sol")
        with patch("holocron.worker.urllib.request.urlopen", return_value=_FakeHTTPResponse(siwc_events)):
            with self.assertRaises(RuntimeError):
                process_next(self.database, lambda _: SOURCE_FIXTURE, analyzer, model="gpt-6.2-sol")

        status, page, _ = self.request("/processing")
        self.assertEqual(status, 200)
        self.assertIn("Provider pause:", page)
        self.assertIn("subscription_sharing_usage_limit_exceeded", page)
        self.assertIn("ChatGPT Settings", page)
        self.assertIn("owner retry required", page)

    def test_aggregation_by_task_source_provider_billing_and_period_with_future_tasks(self):
        credentials = self._fixture_credentials()
        self.request("/capture", data={"url": "https://example.com/measured-source"})
        self.request("/capture", data={"url": "https://example.com/unreported-source"})

        measured_events = _sse_envelope(
            {"type": "response.output_text.delta", "delta": json.dumps(ANALYSIS_FIXTURE)},
            {
                "type": "response.completed",
                "response": {
                    "id": "resp_agg_001",
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "usage": {"input_tokens": 1000, "output_tokens": 200, "total_tokens": 1200},
                },
            },
        )
        unreported_events = _sse_envelope(
            {"type": "response.output_text.delta", "delta": json.dumps(ANALYSIS_FIXTURE)},
            {
                "type": "response.completed",
                "response": {"id": "resp_agg_002", "status": "completed", "model": "gpt-6.2-sol"},
            },
        )
        analyzer = partial(chatgpt_analysis, credentials=credentials, model="gpt-6.2-sol")
        day_old = datetime(2026, 12, 9, 10, 0, 0, tzinfo=timezone.utc)
        day_now = datetime(2026, 12, 11, 15, 0, 0, tzinfo=timezone.utc)

        with patch("holocron.worker.datetime") as clock, patch(
            "holocron.worker.urllib.request.urlopen",
            return_value=_FakeHTTPResponse(measured_events),
        ):
            clock.now.return_value = day_old
            self.assertEqual(
                process_next(
                    self.database,
                    lambda _: dict(SOURCE_FIXTURE, title="Measured Source"),
                    analyzer,
                    model="gpt-6.2-sol",
                ),
                "proposed",
            )

        with patch("holocron.worker.datetime") as clock, patch(
            "holocron.worker.urllib.request.urlopen",
            return_value=_FakeHTTPResponse(unreported_events),
        ):
            clock.now.return_value = day_now - timedelta(hours=1)
            self.assertEqual(
                process_next(
                    self.database,
                    lambda _: dict(SOURCE_FIXTURE, title="Unreported Usage Source"),
                    analyzer,
                    model="gpt-6.2-sol",
                ),
                "proposed",
            )

        from holocron import activity
        with connect(self.database) as connection:
            activity.record_attempt(
                connection,
                task_type="wiki_compilation",
                status="completed",
                started_at="2026-12-11T14:15:00+00:00",
                ended_at="2026-12-11T14:15:10+00:00",
                provider="chatgpt",
                model="gpt-6.2-sol",
                billing_mode="chatgpt_plan",
                outcome="Compiled draft knowledge page fixture.",
                observation={
                    "provider_event_id": "resp_wiki_001",
                    "usage_origin": "provider_reported",
                    "usage_unit": "tokens",
                    "input_quantity": 2000,
                    "output_quantity": 500,
                    "total_quantity": 2500,
                    "cost_origin": "not_applicable_plan",
                },
            )
            activity.record_attempt(
                connection,
                task_type="recommendation",
                status="completed",
                started_at="2026-12-11T14:20:00+00:00",
                ended_at="2026-12-11T14:20:05+00:00",
                provider="openai_api",
                model="gpt-api-fixture",
                billing_mode="separately_billed_api",
                outcome="Ranked candidate sources fixture.",
                observation={
                    "provider_event_id": "resp_rec_001",
                    "usage_origin": "provider_reported",
                    "usage_unit": "tokens",
                    "input_quantity": 400,
                    "output_quantity": 100,
                    "total_quantity": 500,
                    "cost_usd": 0.0125,
                    "cost_origin": "provider_reported",
                },
            )
            activity.record_attempt(
                connection,
                task_type="spaced_repetition_drill",
                status="failed",
                started_at="2026-12-01T08:00:00+00:00",
                ended_at="2026-12-01T08:00:02+00:00",
                provider="chatgpt",
                model="gpt-6.2-sol",
                billing_mode="chatgpt_plan",
                outcome="Unknown future task failed without usage.",
                observation={"usage_origin": "unavailable"},
            )
            activity.record_attempt(
                connection,
                task_type="partial_signal_probe",
                status="completed",
                started_at="2026-12-11T14:25:00+00:00",
                ended_at="2026-12-11T14:25:01+00:00",
                provider="chatgpt",
                model="gpt-6.2-sol",
                billing_mode="chatgpt_plan",
                outcome="Provider reported input only.",
                observation={
                    "provider_event_id": "resp_partial_001",
                    "usage_origin": "provider_reported",
                    "usage_unit": "tokens",
                    "input_quantity": 300,
                    "output_quantity": None,
                    "total_quantity": 300,
                    "cost_origin": "not_applicable_plan",
                },
            )

        self.stop_server()
        self.start_server()

        with patch("holocron.activity.datetime") as aclock:
            aclock.now.return_value = day_now
            status, page, _ = self.request("/processing")
            status_24h, page_24h, _ = self.request("/processing?period=24h")
            status_wiki, page_wiki, _ = self.request("/processing?task_type=wiki_compilation")

        self.assertEqual(status, 200)
        self.assertEqual(status_24h, 200)
        self.assertEqual(status_wiki, 200)

        # Future/unknown task types aggregate without enabling new producers.
        for label in ("source_analysis", "wiki_compilation", "recommendation", "spaced_repetition_drill", "partial_signal_probe"):
            self.assertIn(label, page)
        self.assertIn("By source", page)
        self.assertIn("Measured Source", page)
        self.assertIn("Unreported Usage Source", page)
        self.assertIn("Not source-specific", page)

        # Measured, local estimate, and unavailable stay strictly separate.
        self.assertIn("1,000 in / 200 out (1,200 total tokens; 1 measured)", page)
        self.assertIn("1 estimated", page)
        self.assertIn("2,000 in / 500 out (2,500 total tokens; 1 measured)", page)
        self.assertIn("400 in / 100 out (500 total tokens; 1 measured)", page)
        self.assertIn("300 in / unknown out (300 total tokens; 1 measured)", page)
        # Billing separation: plan vs separately billed API with reliable cost.
        self.assertIn("ChatGPT plan (included; not separately billed)", page)
        self.assertIn("Separately billed API", page)
        self.assertIn("$0.0125", page)
        # Time-period UTC days present.
        self.assertIn("2026-12-11", page)
        self.assertIn("2026-12-09", page)
        self.assertIn("2026-12-01", page)

        # 24h filter excludes older days (2026-12-09 and 2026-12-01).
        self.assertIn("wiki_compilation", page_24h)
        self.assertNotIn("2026-12-09", page_24h)
        self.assertNotIn("2026-12-01", page_24h)
        self.assertNotIn("<td><strong>spaced_repetition_drill</strong></td>", page_24h)

        # Task-type filter scopes aggregation tables to wiki_compilation.
        self.assertIn("<td><strong>wiki_compilation</strong></td>", page_wiki)
        self.assertNotIn("<td><strong>recommendation</strong></td>", page_wiki)

    def test_failed_and_incomplete_attempts_retain_usage_without_erasing_history_or_double_counting(self):
        credentials = self._fixture_credentials()
        self.request("/capture", data={"url": "https://example.com/retry-usage"})
        analyzer = partial(chatgpt_analysis, credentials=credentials, model="gpt-6.2-sol")

        # Attempt 1: response.incomplete still reports provider usage.
        incomplete_events = _sse_envelope({
            "type": "response.incomplete",
            "response": {
                "id": "resp_fail_inc_1",
                "status": "incomplete",
                "model": "gpt-6.2-sol",
                "incomplete_details": {"reason": "max_output_tokens"},
                "usage": {"input_tokens": 800, "output_tokens": 400, "total_tokens": 1200},
            },
        })
        with patch("holocron.worker.urllib.request.urlopen", return_value=_FakeHTTPResponse(incomplete_events)):
            with self.assertRaises(RuntimeError):
                process_next(self.database, lambda _: SOURCE_FIXTURE, analyzer, model="gpt-6.2-sol")

        self.request("/jobs/1/retry", data={})

        # Attempt 2: response.completed reports usage, then local takeaway validation fails.
        bad_result = dict(ANALYSIS_FIXTURE, takeaways=[{"kind": "unsupported_kind", "text": "Bad takeaway"}])
        invalid_events = _sse_envelope(
            {"type": "response.output_text.delta", "delta": json.dumps(bad_result)},
            {
                "type": "response.completed",
                "response": {
                    "id": "resp_bad_val_2",
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "usage": {"input_tokens": 800, "output_tokens": 200, "total_tokens": 1000},
                },
            },
        )
        with patch("holocron.worker.urllib.request.urlopen", return_value=_FakeHTTPResponse(invalid_events)):
            with self.assertRaises(ValueError):
                process_next(self.database, lambda _: SOURCE_FIXTURE, analyzer, model="gpt-6.2-sol")

        self.request("/jobs/1/retry", data={})

        # Attempt 3: valid completion commits once and preserves earlier failed usage.
        ok_events = _sse_envelope(
            {"type": "response.output_text.delta", "delta": json.dumps(ANALYSIS_FIXTURE)},
            {
                "type": "response.completed",
                "response": {
                    "id": "resp_ok_3",
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "usage": {"input_tokens": 800, "output_tokens": 300, "total_tokens": 1100},
                },
            },
        )
        with patch("holocron.worker.urllib.request.urlopen", return_value=_FakeHTTPResponse(ok_events)):
            self.assertEqual(
                process_next(self.database, lambda _: SOURCE_FIXTURE, analyzer, model="gpt-6.2-sol"),
                "proposed",
            )

        # Replaying an already-accounted provider event must not silently double-count.
        from holocron import activity
        with connect(self.database) as connection:
            duplicate_id = activity.record_attempt(
                connection,
                task_type="source_analysis",
                status="proposed",
                started_at="2026-12-11T15:00:00+00:00",
                ended_at="2026-12-11T15:00:02+00:00",
                job_id=1,
                item_id=1,
                provider="chatgpt",
                model="gpt-6.2-sol",
                billing_mode="chatgpt_plan",
                observation={
                    "provider_event_id": "resp_ok_3",
                    "usage_origin": "provider_reported",
                    "usage_unit": "tokens",
                    "input_quantity": 800,
                    "output_quantity": 300,
                    "total_quantity": 1100,
                },
            )
        self.assertEqual(duplicate_id, 3)

        self.stop_server()
        self.start_server()

        status, page, _ = self.request("/processing")
        self.assertEqual(status, 200)
        self.assertIn("2,400 in / 900 out (3,300 total tokens; 3 measured)", page)
        self.assertIn('href="/processing/attempts/1"', page)
        self.assertIn('href="/processing/attempts/2"', page)
        self.assertIn('href="/processing/attempts/3"', page)
        # Inspect first failed attempt detail to verify retained usage and safe outcome.
        _, d1, _ = self.request("/processing/attempts/1")
        self.assertIn("800", d1)
        self.assertIn("400", d1)
        self.assertIn("1,200", d1)
        self.assertIn("max_output_tokens", d1)
        _, d2, _ = self.request("/processing/attempts/2")
        self.assertIn("800", d2)
        self.assertIn("200", d2)
        self.assertIn("1,000", d2)
        self.assertIn("unsupported_kind", d2)

    def test_interrupted_call_remains_unknown_after_restart_and_reclaim(self):
        credentials = self._fixture_credentials()
        self.request("/capture", data={"url": "https://example.com/crashed-worker"})
        start_time = datetime(2026, 12, 11, 10, 0, 0, tzinfo=timezone.utc)
        after_expiry = start_time + timedelta(minutes=6)

        # Simulate a worker that crashed mid-inference leaving an active lease and running attempt.
        from holocron import activity
        with connect(self.database) as connection:
            connection.execute(
                "UPDATE jobs SET status = 'running', attempts = 1, lease_until = ?, claim_token = 'crashed-tok' WHERE id = 1",
                ((start_time + timedelta(minutes=5)).isoformat(),),
            )
            connection.execute("UPDATE source_items SET status = 'waiting_for_inference' WHERE id = 1")
            attempt_id = activity.start_attempt(
                connection,
                job_id=1,
                item_id=1,
                task_type="source_analysis",
                stage="inference",
                provider="chatgpt",
                model="gpt-6.2-sol",
                billing_mode="chatgpt_plan",
                started_at=start_time.isoformat(),
                claim_token="crashed-tok",
            )
        self.assertEqual(attempt_id, 1)

        self.stop_server()
        self.start_server()

        # After restart and lease expiry, interrupted attempt is explicitly unknown (never zero).
        with patch("holocron.activity.datetime") as aclock:
            aclock.now.return_value = after_expiry
            _, page_before, _ = self.request("/processing")
            _, detail_before, _ = self.request("/processing/attempts/1")
        self.assertIn("interrupted", page_before)
        self.assertIn("Unavailable (unknown", page_before)
        self.assertIn("<td>Unavailable</td>", page_before)
        self.assertIn("interrupted", detail_before)
        self.assertIn("Unavailable (unknown", detail_before)

        # Reclaiming the expired lease marks attempt #1 interrupted and records attempt #2 honestly.
        ok_events = _sse_envelope(
            {"type": "response.output_text.delta", "delta": json.dumps(ANALYSIS_FIXTURE)},
            {
                "type": "response.completed",
                "response": {
                    "id": "resp_reclaim_2",
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "usage": {"input_tokens": 700, "output_tokens": 150, "total_tokens": 850},
                },
            },
        )
        analyzer = partial(chatgpt_analysis, credentials=credentials, model="gpt-6.2-sol")
        with patch("holocron.worker.datetime") as wclock, patch(
            "holocron.worker.urllib.request.urlopen",
            return_value=_FakeHTTPResponse(ok_events),
        ):
            wclock.now.return_value = after_expiry
            self.assertEqual(
                process_next(self.database, lambda _: SOURCE_FIXTURE, analyzer, model="gpt-6.2-sol"),
                "proposed",
            )

        self.stop_server()
        self.start_server()

        _, page_after, _ = self.request("/processing")
        self.assertIn("700 in / 150 out (850 total tokens; 1 measured)", page_after)
        self.assertIn("<td>1</td><td>Included in plan</td>", page_after)
        _, detail_one, _ = self.request("/processing/attempts/1")
        self.assertIn("interrupted", detail_one)
        self.assertIn("Unavailable (unknown", detail_one)

    def test_private_access_csrf_and_credential_note_redaction_on_monitoring(self):
        credentials = self._fixture_credentials()
        self.request("/capture", data={
            "url": "https://example.com/redaction-check",
            "note": "MY_PRIVATE_MEDICAL_NOTE_XYZ",
        })

        # Unauthenticated and wrong-password access must be rejected with 401.
        for path in ("/processing", "/backlog", "/processing/attempts/1"):
            self.assertEqual(self.request(path, password=None)[0], 401)
            self.assertEqual(self.request(path, password="wrong-password")[0], 401)

        # Cross-site POSTs to backlog controls must be rejected with 403.
        cred_header = "Basic " + base64.b64encode(b"owner:test-secret").decode()
        for target_path, payload in (
            ("/jobs/1/priority", {"priority": "5"}),
            ("/jobs/1/retry", {}),
        ):
            req = Request(
                self.base + target_path,
                data=urlencode(payload).encode(),
                headers={
                    "Authorization": cred_header,
                    "Origin": "https://evil.example",
                    "Sec-Fetch-Site": "cross-site",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            with self.assertRaises(HTTPError) as err:
                urlopen(req)
            self.assertEqual(err.exception.code, 403)

        # Trigger an inference failure whose message contains secrets, tokens, emails, and HTML.
        def leaking_analyzer(_):
            raise RuntimeError(
                'Auth failed: Bearer eyJhbGciOiJSUzI1NiJ9.LEAKED_JWT_BODY.LEAKED_SIG '
                'sk-LIVE_API_SECRET_KEY_99999 {"access_token":"tok_secret_123","refresh_token":"rt_secret_456"} '
                'Basic b3duZXI6dGVzdC1zZWNyZXQ= victim@private-account.example <script>alert(1)</script>'
            )

        with self.assertRaises(RuntimeError):
            process_next(self.database, lambda _: SOURCE_FIXTURE, leaking_analyzer, model="gpt-6.2-sol")

        self.request("/jobs/1/retry", data={})

        # Trigger an HTTP 429 from ChatGPT adapter with secrets in the error response body.
        raw_error_body = json.dumps({
            "error": {
                "code": "subscription_sharing_usage_limit_exceeded",
                "message": "Raw body secret RAW_HTTP_BODY_SECRET access_token=tok_body_999",
            }
        }).encode()
        http_429 = HTTPError(
            "https://api.openai.com/v1/responses",
            429,
            "Too Many Requests",
            Message(),
            io.BytesIO(raw_error_body),
        )
        analyzer = partial(chatgpt_analysis, credentials=credentials, model="gpt-6.2-sol")
        with patch("holocron.worker.urllib.request.urlopen", side_effect=http_429):
            with self.assertRaises(HTTPError):
                process_next(self.database, lambda _: SOURCE_FIXTURE, analyzer, model="gpt-6.2-sol")

        for path in (
            "/processing",
            "/backlog",
            "/processing/attempts/1",
            "/processing/attempts/2",
            "/processing?task_type=%3Cscript%3Ealert(9)%3C/script%3E",
        ):
            status, doc, _ = self.request(path)
            self.assertEqual(status, 200)
            for forbidden in (
                "MY_PRIVATE_MEDICAL_NOTE_XYZ",
                "LEAKED_JWT_BODY",
                "LEAKED_SIG",
                "sk-LIVE_API_SECRET_KEY_99999",
                "tok_secret_123",
                "rt_secret_456",
                "b3duZXI6dGVzdC1zZWNyZXQ=",
                "victim@private-account.example",
                "RAW_HTTP_BODY_SECRET",
                "tok_body_999",
                "SECRET_ACCESS_PAYLOAD",
                "SECRET_REFRESH_TOKEN_999",
                "private-owner@secret.example",
                "<script>alert(1)</script>",
                "<script>alert(9)</script>",
            ):
                self.assertNotIn(forbidden, doc, f"{forbidden!r} leaked in {path}")

        _, d2, _ = self.request("/processing/attempts/2")
        self.assertIn("subscription_sharing_usage_limit_exceeded", d2)

    def test_observed_usage_survives_post_terminal_transport_and_parse_errors(self):
        credentials = self._fixture_credentials()
        self.request("/capture", data={"url": "https://example.com/disconnect-after-usage"})
        self.request("/capture", data={"url": "https://example.com/parse-error-after-usage"})
        analyzer = partial(chatgpt_analysis, credentials=credentials, model="gpt-6.2-sol")

        # Case A: stream drops with ConnectionResetError after response.completed already supplied usage.
        completed_events = _sse_envelope(
            {"type": "response.output_text.delta", "delta": json.dumps(ANALYSIS_FIXTURE)},
            {
                "type": "response.completed",
                "response": {
                    "id": "resp_disconnect_1",
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "usage": {"input_tokens": 42, "output_tokens": 7, "total_tokens": 49},
                },
            },
        )

        class DisconnectAfterCompleted(_FakeHTTPResponse):
            def __iter__(self):
                yield from completed_events.splitlines(keepends=True)
                raise ConnectionResetError("connection reset after terminal event")

        with patch(
            "holocron.worker.urllib.request.urlopen",
            return_value=DisconnectAfterCompleted(completed_events),
        ):
            with self.assertRaises(ConnectionResetError):
                process_next(self.database, lambda _: SOURCE_FIXTURE, analyzer, model="gpt-6.2-sol")

        # Case B: trailing malformed SSE JSON arrives after response.completed already supplied usage.
        trailing_bad_events = (
            _sse_envelope(
                {"type": "response.output_text.delta", "delta": json.dumps(ANALYSIS_FIXTURE)},
                {
                    "type": "response.completed",
                    "response": {
                        "id": "resp_trailing_parse_2",
                        "status": "completed",
                        "model": "gpt-6.2-sol",
                        "usage": {"input_tokens": 100, "output_tokens": 25, "total_tokens": 125},
                    },
                },
            )
            + b"data: {malformed-trailing-json\n\n"
        )
        with patch(
            "holocron.worker.urllib.request.urlopen",
            return_value=_FakeHTTPResponse(trailing_bad_events),
        ):
            with self.assertRaises(ValueError):
                process_next(self.database, lambda _: SOURCE_FIXTURE, analyzer, model="gpt-6.2-sol")

        self.stop_server()
        self.start_server()

        status, page, _ = self.request("/processing")
        self.assertEqual(status, 200)
        self.assertIn("142 in / 32 out (174 total tokens; 2 measured)", page)

        _, d1, _ = self.request("/processing/attempts/1")
        self.assertIn("Provider-reported", d1)
        self.assertIn("resp_disconnect_1", d1)
        self.assertIn("42", d1)
        self.assertIn("7", d1)
        self.assertIn("49", d1)

        _, d2, _ = self.request("/processing/attempts/2")
        self.assertIn("Provider-reported", d2)
        self.assertIn("resp_trailing_parse_2", d2)
        self.assertIn("100", d2)
        self.assertIn("25", d2)
        self.assertIn("125", d2)

    def test_observed_usage_survives_invalid_json_result_shape(self):
        credentials = self._fixture_credentials()
        self.request("/capture", data={
            "url": "https://example.com/null-result-shape",
            "note": "PRIVATE_SHAPE_NOTE_DO_NOT_LEAK",
        })
        self.request("/capture", data={"url": "https://example.com/list-result-shape"})
        analyzer = partial(chatgpt_analysis, credentials=credentials, model="gpt-6.2-sol")

        null_events = _sse_envelope(
            {"type": "response.output_text.delta", "delta": "null"},
            {
                "type": "response.completed",
                "response": {
                    "id": "resp_shape_null",
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "usage": {"input_tokens": 42, "output_tokens": 7, "total_tokens": 49},
                },
            },
        )
        list_events = _sse_envelope(
            {"type": "response.output_text.delta", "delta": "[1, 2]"},
            {
                "type": "response.completed",
                "response": {
                    "id": "resp_shape_list",
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "usage": {"input_tokens": 58, "output_tokens": 13, "total_tokens": 71},
                },
            },
        )

        with patch("holocron.worker.urllib.request.urlopen", return_value=_FakeHTTPResponse(null_events)):
            with self.assertRaisesRegex(ValueError, "Model result must be an object"):
                process_next(self.database, lambda _: SOURCE_FIXTURE, analyzer, model="gpt-6.2-sol")

        with patch("holocron.worker.urllib.request.urlopen", return_value=_FakeHTTPResponse(list_events)):
            with self.assertRaisesRegex(ValueError, "Model result must be an object"):
                process_next(self.database, lambda _: SOURCE_FIXTURE, analyzer, model="gpt-6.2-sol")

        self.stop_server()
        self.start_server()

        status, page, _ = self.request("/processing")
        self.assertEqual(status, 200)
        self.assertIn("100 in / 20 out (120 total tokens; 2 measured)", page)
        self.assertIn("Model result must be an object.", page)
        self.assertNotIn("PRIVATE_SHAPE_NOTE_DO_NOT_LEAK", page)

        _, d1, _ = self.request("/processing/attempts/1")
        self.assertIn("Provider-reported", d1)
        self.assertIn("resp_shape_null", d1)
        self.assertIn("42", d1)
        self.assertIn("7", d1)
        self.assertIn("49", d1)
        self.assertIn("retry_at", d1)
        self.assertIn("Model result must be an object.", d1)
        self.assertNotIn("PRIVATE_SHAPE_NOTE_DO_NOT_LEAK", d1)

        _, d2, _ = self.request("/processing/attempts/2")
        self.assertIn("Provider-reported", d2)
        self.assertIn("resp_shape_list", d2)
        self.assertIn("58", d2)
        self.assertIn("13", d2)
        self.assertIn("71", d2)

    def test_mixed_partial_aggregates_label_incomplete_quantity_coverage(self):
        from holocron import activity

        with connect(self.database) as connection:
            activity.record_attempt(
                connection,
                task_type="partial_mix_task",
                status="completed",
                started_at="2026-12-11T10:00:00+00:00",
                ended_at="2026-12-11T10:00:01+00:00",
                provider="chatgpt",
                model="gpt-6.2-sol",
                billing_mode="chatgpt_plan",
                outcome="Complete usage.",
                observation={
                    "provider_event_id": "resp_mix_1",
                    "usage_origin": "provider_reported",
                    "usage_unit": "tokens",
                    "input_quantity": 10,
                    "output_quantity": 20,
                    "total_quantity": 30,
                    "cost_origin": "not_applicable_plan",
                },
            )
            activity.record_attempt(
                connection,
                task_type="partial_mix_task",
                status="completed",
                started_at="2026-12-11T10:05:00+00:00",
                ended_at="2026-12-11T10:05:01+00:00",
                provider="chatgpt",
                model="gpt-6.2-sol",
                billing_mode="chatgpt_plan",
                outcome="Input-only usage.",
                observation={
                    "provider_event_id": "resp_mix_2",
                    "usage_origin": "provider_reported",
                    "usage_unit": "tokens",
                    "input_quantity": 50,
                    "output_quantity": None,
                    "total_quantity": None,
                    "cost_origin": "not_applicable_plan",
                },
            )
            activity.record_attempt(
                connection,
                task_type="partial_est_task",
                status="completed",
                started_at="2026-12-11T10:10:00+00:00",
                ended_at="2026-12-11T10:10:01+00:00",
                provider="fixture",
                model="fixture",
                billing_mode="fixture",
                outcome="Full local estimate.",
                observation={
                    "usage_origin": "local_estimate",
                    "estimate_input_quantity": 100,
                    "estimate_output_quantity": 40,
                    "estimate_unit": "est. tokens",
                },
            )
            activity.record_attempt(
                connection,
                task_type="partial_est_task",
                status="completed",
                started_at="2026-12-11T10:15:00+00:00",
                ended_at="2026-12-11T10:15:01+00:00",
                provider="fixture",
                model="fixture",
                billing_mode="fixture",
                outcome="Input-only local estimate.",
                observation={
                    "usage_origin": "local_estimate",
                    "estimate_input_quantity": 200,
                    "estimate_output_quantity": None,
                    "estimate_unit": "est. tokens",
                },
            )

        self.stop_server()
        self.start_server()

        status, page, _ = self.request("/processing")
        self.assertEqual(status, 200)
        # Must NOT imply 20 out / 30 total cover both measured attempts.
        self.assertNotIn("60 in / 20 out (30 total tokens; 2 measured)", page)
        self.assertIn("60 in / 20 out (1/2 known) (30 total tokens (1/2 known); 2 measured)", page)
        self.assertIn("0 (+1 partial)", page)
        self.assertIn("~300 in / ~40 out (1/2 known) (est. tokens; 2 estimated)", page)

    def test_supervisor_acquires_while_paused_then_analyzes_and_preserves_unchanged_refresh(self):
        from holocron import runtime

        credentials = self._fixture_credentials()
        self.server.credentials = credentials
        source_html = (
            "<html><head><title>Paused Acquisition Paper</title></head>"
            "<body><p>" + ("Telemetry pipelines must distinguish measured observations from local estimates. " * 4)
            + "</p></body></html>"
        )
        fetch_urls = []

        def fake_read_public(url, *_args, **_kwargs):
            fetch_urls.append(url)
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /\n"
            return source_html

        # Configure approved host with background analysis still disabled.
        self.assertEqual(
            self.request("/settings", data={"allowed_hosts": "example.com", "hosts_consent": "yes", "model": "gpt-6.2-sol"})[0],
            200,
        )
        self.request("/capture", data={
            "url": "https://example.com/paused-then-analyzed",
            "note": "PRIVATE_SUPERVISOR_NOTE_SECRET",
        })

        supervisor = runtime.Supervisor(self.database, credentials)

        # Phase 1: analysis disabled -> Supervisor runs acquire_only=True with zero inference.
        with patch("holocron.worker._read_public", side_effect=fake_read_public), patch(
            "holocron.worker.urllib.request.urlopen",
            side_effect=AssertionError("Inference must not be called while analysis is disabled"),
        ):
            self.assertEqual(supervisor.tick_analysis(), "disabled")

        self.assertIn("Retained readable content", self.request("/items/1")[1])
        status, page_acq, _ = self.request("/processing")
        self.assertEqual(status, 200)
        self.assertIn("0 running", page_acq)
        self.assertIn("<td><strong>source_acquisition</strong></td><td>1</td><td>No inference</td>", page_acq)
        self.assertNotIn("<td><strong>source_analysis</strong></td>", page_acq)
        self.assertIn("Source acquired; waiting for inference", page_acq)
        _, d1, _ = self.request("/processing/attempts/1")
        self.assertIn("source_acquisition", d1)
        self.assertIn("acquired", d1)
        self.assertIn("None (local)", d1)
        self.assertIn("Local (no inference)", d1)
        self.assertIn("No model inference performed", d1)
        self.assertIn('href="/sources/1"', d1)

        # Phase 2: enable analysis -> Supervisor runs inference reusing retained source without refetching.
        self.assertEqual(
            self.request(
                "/settings",
                data={
                    "allowed_hosts": "example.com",
                    "model": "gpt-6.2-sol",
                    "analysis_enabled": "yes",
                    "plan_consent": "yes",
                },
            )[0],
            200,
        )
        completed_events = _sse_envelope(
            {"type": "response.output_text.delta", "delta": json.dumps(ANALYSIS_FIXTURE)},
            {
                "type": "response.completed",
                "response": {
                    "id": "resp_after_acq_1",
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "usage": {"input_tokens": 640, "output_tokens": 160, "total_tokens": 800},
                },
            },
        )
        seen_requests = []

        def fake_inference_open(req, timeout):
            seen_requests.append(req.data.decode("utf-8"))
            return _FakeHTTPResponse(completed_events)

        with patch(
            "holocron.worker._read_public",
            side_effect=AssertionError("Resumed analysis must reuse already-acquired source"),
        ), patch("holocron.worker.urllib.request.urlopen", side_effect=fake_inference_open):
            self.assertEqual(supervisor.tick_analysis(), "proposed")
            self.assertEqual(supervisor.tick_analysis(), "idle")

        self.assertEqual(len(seen_requests), 1)
        self.assertNotIn("PRIVATE_SUPERVISOR_NOTE_SECRET", seen_requests[0])

        # Phase 3: pause analysis again and trigger an unchanged refresh -> acquire_only preserves completed state.
        self.assertEqual(
            self.request("/settings", data={"allowed_hosts": "example.com", "model": "gpt-6.2-sol"})[0],
            200,
        )
        self.assertEqual(self.request("/items/1/refresh", data={})[0], 200)
        with patch("holocron.worker._read_public", side_effect=fake_read_public), patch(
            "holocron.worker.urllib.request.urlopen",
            side_effect=AssertionError("Unchanged refresh while paused must not call inference"),
        ):
            self.assertEqual(supervisor.tick_analysis(), "disabled")

        self.stop_server()
        self.start_server()
        self.server.credentials = credentials

        status, page_final, _ = self.request("/processing")
        self.assertEqual(status, 200)
        self.assertIn("0 running", page_final)
        self.assertIn("<td><strong>source_acquisition</strong></td><td>2</td><td>No inference</td>", page_final)
        self.assertIn("<td><strong>source_analysis</strong></td><td>1</td><td>640 in / 160 out (800 total tokens; 1 measured)</td>", page_final)
        self.assertIn('href="/processing/attempts/1"', page_final)
        self.assertIn('href="/processing/attempts/2"', page_final)
        self.assertIn('href="/processing/attempts/3"', page_final)
        self.assertNotIn("PRIVATE_SUPERVISOR_NOTE_SECRET", page_final)

        _, d3, _ = self.request("/processing/attempts/3")
        self.assertIn("source_acquisition", d3)
        self.assertIn("proposed", d3)
        self.assertIn("No model inference performed", d3)

        item_page = self.request("/items/1")[1]
        self.assertEqual(item_page.count("Measured usage and local estimates must stay separate."), 1)
        self.assertIn("Status: Analyzed", item_page)
        self.assertIn("Work: Analyzed", item_page)
        self.assertEqual(self.request("/analyses/2")[0], 404)
        self.assertEqual(len(seen_requests), 1)

    def test_interrupted_acquisition_keeps_no_inference_while_interrupted_inference_is_unknown(self):
        credentials = self._fixture_credentials()
        self.request("/capture", data={"url": "https://example.com/interrupted-acq"})
        t0 = datetime(2026, 12, 11, 10, 0, 0, tzinfo=timezone.utc)
        t1 = t0 + timedelta(minutes=6)
        t2 = t1 + timedelta(minutes=6)

        def crash_fetch(_):
            raise KeyboardInterrupt("simulated crash during local fetch")

        # Part A: local acquire_only interrupted during fetch -> never entered inference.
        with patch("holocron.worker.datetime") as wclock:
            wclock.now.return_value = t0
            with self.assertRaises(KeyboardInterrupt):
                process_next(self.database, crash_fetch, acquire_only=True)

        self.stop_server()
        self.start_server()

        # Before reclaim (lease expired at +6m): displays interrupted + No inference, NOT unknown model usage.
        with patch("holocron.activity.datetime", wraps=datetime) as aclock, patch("holocron.scheduling.datetime", wraps=datetime) as sclock:
            aclock.now.return_value = sclock.now.return_value = t1
            status, page_before, _ = self.request("/processing")
            _, detail_before, _ = self.request("/processing/attempts/1")
        self.assertEqual(status, 200)
        self.assertIn("interrupted", page_before)
        self.assertIn("No inference (interrupted during local preparation)", page_before)
        self.assertNotIn("Unavailable (unknown", page_before)
        self.assertIn("<td><strong>source_acquisition</strong></td><td>1</td><td>No inference</td><td>None</td><td>0</td>", page_before)
        self.assertIn("No model inference performed", detail_before)
        self.assertIn("no inference call made", detail_before.lower())

        # Reclaim expired acquisition lease -> attempt #1 stays not_applicable durably.
        with patch("holocron.worker.datetime") as wclock:
            wclock.now.return_value = t1
            self.assertEqual(
                process_next(self.database, lambda _: SOURCE_FIXTURE, acquire_only=True),
                "acquired",
            )

        self.stop_server()
        self.start_server()

        with patch("holocron.activity.datetime", wraps=datetime) as aclock, patch("holocron.scheduling.datetime", wraps=datetime) as sclock:
            aclock.now.return_value = sclock.now.return_value = t1
            acq_detail = self.request("/processing/attempts/1")[1]
        for field in ("<dt>Task type</dt><dd>source_acquisition</dd>",
                      "<dt>Stage</dt><dd>prepare</dd>", "<dt>Status</dt><dd>interrupted</dd>",
                      "<dt>Usage provenance</dt><dd>No inference</dd>", "No model inference performed"):
            self.assertIn(field, acq_detail)
        self.assertNotIn("provider reported usage", acq_detail.lower())

        # Part B: genuine inference interrupted mid-call -> explicitly unknown before & after reclaim.
        def crash_inference(_):
            raise KeyboardInterrupt("simulated crash during model inference")

        with patch("holocron.worker.datetime") as wclock:
            wclock.now.return_value = t1
            with self.assertRaises(KeyboardInterrupt):
                process_next(
                    self.database,
                    lambda _: SOURCE_FIXTURE,
                    crash_inference,
                    model="gpt-6.2-sol",
                    provider="chatgpt",
                    billing_mode="chatgpt_plan",
                )

        self.stop_server()
        self.start_server()

        with patch("holocron.activity.datetime", wraps=datetime) as aclock, patch("holocron.scheduling.datetime", wraps=datetime) as sclock:
            aclock.now.return_value = sclock.now.return_value = t2
            _, page_inf_before, _ = self.request("/processing")
            _, detail_inf_before, _ = self.request("/processing/attempts/3")
        self.assertIn("Unavailable (unknown — interrupted before completion)", page_inf_before)
        self.assertIn("<td><strong>source_analysis</strong></td><td>1</td><td>Unavailable</td><td>None</td><td>1</td>", page_inf_before)
        self.assertIn("Unavailable (unknown", detail_inf_before)

        ok_events = _sse_envelope(
            {"type": "response.output_text.delta", "delta": json.dumps(ANALYSIS_FIXTURE)},
            {
                "type": "response.completed",
                "response": {
                    "id": "resp_after_inf_crash",
                    "status": "completed",
                    "model": "gpt-6.2-sol",
                    "usage": {"input_tokens": 300, "output_tokens": 100, "total_tokens": 400},
                },
            },
        )
        analyzer = partial(chatgpt_analysis, credentials=credentials, model="gpt-6.2-sol")
        with patch("holocron.worker.datetime") as wclock, patch(
            "holocron.worker.urllib.request.urlopen",
            return_value=_FakeHTTPResponse(ok_events),
        ):
            wclock.now.return_value = t2
            self.assertEqual(
                process_next(self.database, lambda _: SOURCE_FIXTURE, analyzer, model="gpt-6.2-sol"),
                "proposed",
            )

        self.stop_server()
        self.start_server()

        with patch("holocron.activity.datetime", wraps=datetime) as aclock, patch("holocron.scheduling.datetime", wraps=datetime) as sclock:
            aclock.now.return_value = sclock.now.return_value = t2
            _, page_final, _ = self.request("/processing")
            details = [self.request(f"/processing/attempts/{n}")[1] for n in range(1, 5)]
        expected = [
            ("source_acquisition", "prepare", "interrupted", "No inference"),
            ("source_acquisition", "prepare", "acquired", "No inference"),
            ("source_analysis", "inference", "interrupted", "Unavailable (unknown)"),
            ("source_analysis", "inference", "proposed", "Provider-reported"),
        ]
        for detail, (task, stage, status, usage) in zip(details, expected):
            for field, value in (("Task type", task), ("Stage", stage), ("Status", status), ("Usage provenance", usage)):
                self.assertIn(f"<dt>{field}</dt><dd>{value}</dd>", detail)
        self.assertIn("0 running", page_final)
        self.assertIn("<td><strong>source_acquisition</strong></td><td>2</td><td>No inference</td><td>None</td><td>0</td>", page_final)
        self.assertIn(
            "<td><strong>source_analysis</strong></td><td>2</td><td>300 in / 100 out (400 total tokens; 1 measured)</td><td>None</td><td>1</td>",
            page_final,
        )


if __name__ == "__main__":
    unittest.main()

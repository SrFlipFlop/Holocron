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


if __name__ == "__main__":
    unittest.main()

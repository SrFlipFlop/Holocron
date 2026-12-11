"""Synthetic live-contract regression fixtures, never captured model output.

Run: PYTHONPATH=tests python3 -m unittest test_live_contract_repro -v
The first live rejected response was discarded; these cases cannot identify it.
"""

import html
import io
import json
import unittest
from functools import partial
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import test_capture
from holocron.worker import chatgpt_analysis, process_next


class ReaderText(HTMLParser):
    """Normalize rendered text without relying on heading levels or nested labels."""
    def __init__(self, document):
        super().__init__()
        self.parts = []
        self.feed(document)
        self.text = ' '.join(' '.join(self.parts).split())

    def handle_data(self, data):
        self.parts.append(data)


class LiveContractSymptomTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def run_completed_response(self, takeaways, *, fetcher=None):
        result = {
            "brief_summary": "The database uses a single file.",
            "detailed_summary": "Database storage is a single file; journals may be temporary.",
            "takeaways": takeaways,
            "claims": [{"text": "A complete database is stored in a single disk file.", "passage_id": 1}],
            "topic": "Database files", "page_change": "The database uses a single file.",
        }
        events = b"".join(
            ("data: " + json.dumps(event) + "\n\n").encode()
            for event in [
                {"type": "response.output_text.delta", "delta": json.dumps(result)},
                {"type": "response.completed"},
            ]
        )
        # Exercise real credential loading with generated fixture data only.
        credentials = Path(self.directory.name) / "fixture-auth.json"
        credentials.write_text(json.dumps({
            "client_id": "fixture-client", "scopes": ["chatgpt.tokens.use.direct"],
            "access_token": "fixture-token", "expires_at": 4102444800,
        }))
        credentials.chmod(0o600)

        def provider_response(request, timeout):
            self.assertEqual(request.full_url, "https://api.openai.com/v1/responses")
            self.assertNotIn("PRIVATE_NOTE_SENTINEL", request.data.decode())
            return io.BytesIO(events)

        source = {
            "title": "Single File Database", "publisher": "Example", "published_at": None,
            "text": "A complete database is stored in a single disk file.\n"
                    "Temporary transaction journals may also exist.",
        }
        analyzer = partial(chatgpt_analysis, credentials=credentials, model="fixture-model")
        with patch("holocron.worker.urllib.request.urlopen", side_effect=provider_response):
            return process_next(self.database, fetcher or (lambda _: source), analyzer, model="fixture-model")

    def test_completed_response_with_invalid_takeaway_retains_source_after_restart(self):
        _, _, location = self.request("/capture", data={
            "url": "https://example.com/single-file-database", "note": "PRIVATE_NOTE_SENTINEL"
        })
        expected = ("Invalid takeaway #1.kind: expected claim, interpretation, or application; "
                    "got str 'supported_claim'.")
        with self.assertRaises(ValueError) as error:
            self.run_completed_response([{"text": "The database uses a single file.", "kind": "supported_claim"}])
        self.assertEqual(str(error.exception), expected)

        self.stop_server()
        self.start_server()
        status, item, _ = self.request(urlsplit(location).path)
        self.assertEqual(status, 200)
        self.assertIn(html.escape(expected), item)
        self.assertIn("Retained source version #1", item)
        self.assertNotIn("Brief summary", ReaderText(item).text)
        self.assertNotIn("The database uses a single file.", ReaderText(item).text)
        backlog = self.request("/backlog")[1]
        self.assertIn("State: retry_at", backlog)
        self.assertIn("Attempts: 1", backlog)
        self.assertIn("Lease: none", backlog)
        self.assertIn("0 completed", backlog)
        self.assertNotIn("Provider pause:", backlog)
        source_page = self.request("/sources/1")[1]
        self.assertIn("A complete database is stored in a single disk file.", source_page)
        self.assertIn("Temporary transaction journals may also exist.", source_page)
        self.assertEqual(self.request("/analyses/1")[0], 404)
        self.assertNotIn('href="/proposals/', self.request("/review")[1])

        # An application-timed validation failure must not silently retry.
        # Explicit owner retry reuses retained source evidence.
        self.assertEqual(self.run_completed_response([]), "idle")
        self.request("/jobs/1/retry", data={})

        def no_refetch(_):
            self.fail("Owner retry must reuse the retained source")

        self.assertEqual(self.run_completed_response([
            {"text": "The database uses a single file.", "kind": "claim"},
            {"text": "Portability may simplify exchange.", "kind": "interpretation"},
            {"text": "Consider a database as an application file.", "kind": "application"},
        ], fetcher=no_refetch), "proposed")
        self.stop_server()
        self.start_server()
        item = self.request(urlsplit(location).path)[1]
        rendered_text = ReaderText(item).text
        self.assertIn("Brief summary The database uses a single file.", rendered_text)
        self.assertIn("claim The database uses a single file.", rendered_text)
        self.assertIn("interpretation Portability may simplify exchange.", rendered_text)
        self.assertIn("application Consider a database as an application file.", rendered_text)
        self.assertIn('href="/sources/1#passage-1"', item)
        source_page = self.request('/sources/1#passage-1')[1]
        self.assertIn('id="passage-1"', source_page)
        self.assertIn('A complete database is stored in a single disk file.', source_page)
        self.assertIn('href="/proposals/1"', self.request("/review")[1])
        self.assertIn("Retained source version #1", item)

    def test_malformed_takeaways_report_position_field_and_type_without_prose(self):
        cases = [
            ("nonobject", "PRIVATE_RESULT_SENTINEL", "Invalid takeaway #2: expected object; got str."),
            ("missing kind", {"text": "PRIVATE_RESULT_SENTINEL"},
             "Invalid takeaway #2.kind: expected claim, interpretation, or application; got missing."),
            ("kind type", {"kind": [], "text": "PRIVATE_RESULT_SENTINEL"},
             "Invalid takeaway #2.kind: expected claim, interpretation, or application; got list."),
            ("missing text", {"kind": "claim"},
             "Invalid takeaway #2.text: expected nonempty string; got missing."),
            ("text type", {"kind": "claim", "text": {"private": "PRIVATE_RESULT_SENTINEL"}},
             "Invalid takeaway #2.text: expected nonempty string; got dict."),
            ("blank text", {"kind": "claim", "text": " \n\t"},
             "Invalid takeaway #2.text: expected nonempty string; got str (blank)."),
            ("unsafe kind", {"kind": '<script>PRIVATE_RESULT_SENTINEL</script>' * 100, "text": "PRIVATE_RESULT_SENTINEL"},
             "Invalid takeaway #2.kind: expected claim, interpretation, or application; got str (4000 chars)."),
        ]
        for name, takeaway, expected in cases:
            with self.subTest(name=name):
                self.request("/capture", data={"url": "https://example.com/" + name.replace(" ", "-")})
                with self.assertRaises(ValueError) as error:
                    self.run_completed_response([
                        {"kind": "claim", "text": "First valid takeaway."}, takeaway,
                    ])
                self.assertEqual(str(error.exception), expected)
                self.assertNotIn("PRIVATE_RESULT_SENTINEL", str(error.exception))
                self.assertLess(len(str(error.exception)), 200)
                self.assertIn(html.escape(expected), self.request("/backlog")[1])


if __name__ == "__main__":
    unittest.main()

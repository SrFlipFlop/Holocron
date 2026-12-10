"""Synthetic reproduction of the live trial symptom, not captured model output.

Run: PYTHONPATH=tests python3 -m unittest test_live_contract_repro -v
The live rejected response was discarded. This fixture establishes a repeatable
public-seam feedback loop; its chosen kind does not identify the live cause.
"""

import io
import json
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import test_capture
from holocron.worker import chatgpt_analysis, process_next


class LiveContractSymptomTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def test_completed_response_with_invalid_takeaway_retains_source_after_restart(self):
        _, _, location = self.request(
            "/capture", data={"url": "https://example.com/single-file-database"}
        )
        source = {
            "title": "Single File Database", "publisher": "Example",
            "published_at": None,
            "text": "A complete database is stored in a single disk file.\n"
                    "Temporary transaction journals may also exist.",
        }
        result = {
            "brief_summary": "The database uses a single file.",
            "detailed_summary": "Database storage is a single file; journals may be temporary.",
            "takeaways": [{"text": "The database uses a single file.", "kind": "supported_claim"}],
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
        # A generated credential fixture exercises real credential loading while
        # never reading owner credentials or making an external model request.
        credentials = Path(self.directory.name) / "fixture-auth.json"
        credentials.write_text(json.dumps({
            "client_id": "fixture-client", "scopes": ["chatgpt.tokens.use.direct"],
            "access_token": "fixture-token", "expires_at": 4102444800,
        }))
        credentials.chmod(0o600)

        def provider_response(request, timeout):
            self.assertEqual(request.full_url, "https://api.openai.com/v1/responses")
            return io.BytesIO(events)

        analyzer = partial(chatgpt_analysis, credentials=credentials, model="fixture-model")
        with patch("holocron.worker.urllib.request.urlopen", side_effect=provider_response):
            with self.assertRaisesRegex(ValueError, r"^Invalid takeaway\.$"):
                process_next(self.database, lambda _: source, analyzer, model="fixture-model")

        self.stop_server()
        self.start_server()
        status, item, _ = self.request(urlsplit(location).path)
        self.assertEqual(status, 200)
        self.assertIn("Invalid takeaway.", item)
        self.assertIn("Retained source version #1", item)
        self.assertNotIn("<h3>Brief summary</h3>", item)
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


if __name__ == "__main__":
    unittest.main()

"""HTTP, restart, and worker tests for batch capture and recovery (#17)."""
import base64
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import test_capture


class BatchCaptureAndRecoveryTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def test_multiline_batch_saves_valid_and_duplicate_entries_with_durable_report(self):
        # Inbox capture form exposes multiline URL input and private note separation.
        status, inbox, _ = self.request("/inbox")
        self.assertEqual(status, 200)
        self.assertIn('<textarea id="url" name="url"', inbox)

        # Seed one existing capture so the batch tests both pre-existing and in-batch duplicates.
        _, _, existing_loc = self.request(
            "/capture",
            data={"url": "https://example.com/existing", "note": "Earlier note"},
        )
        existing_path = existing_loc.removeprefix(self.base)

        batch_urls = "\n".join([
            "https://example.com/article-one",
            "https://arxiv.org/abs/2612.02443v1",
            "https://EXAMPLE.com/existing#fragment",
            "https://example.com/article-one#dup-in-batch",
            "http://localhost/private-bad",
            "not-a-url <script>alert(1)</script>",
        ])
        status, page, location = self.request(
            "/capture",
            data={"url": batch_urls, "note": "Weekly TODO <batch>"},
        )
        self.assertEqual(status, 200)
        batch_path = location.removeprefix(self.base)
        self.assertIn("batch=", batch_path)

        # Every valid entry saved, duplicates acknowledged, invalid entries actionable and escaped.
        self.assertIn("Batch capture summary", page)
        self.assertIn("https://example.com/article-one", page)
        self.assertIn("https://arxiv.org/abs/2612.02443v1", page)
        self.assertIn("https://EXAMPLE.com/existing#fragment", page)
        self.assertIn("http://localhost/private-bad", page)
        self.assertIn("not-a-url &lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("Saved", page)
        self.assertIn("Duplicate", page)
        self.assertIn("Invalid", page)
        # 3 distinct valid source items (existing + article-one + arxiv), 3 waiting jobs.
        self.assertIn("3 waiting jobs", page)
        self.assertIn(f'href="{existing_path}"', page)

        # Existing item retained both its original note and the batch note.
        _, existing_item, _ = self.request(existing_path)
        self.assertIn("Earlier note", existing_item)
        self.assertIn("Weekly TODO &lt;batch&gt;", existing_item)

        # Batch outcomes and saved captures remain readable after server restart.
        self.stop_server()
        self.start_server()
        status, reloaded_batch, _ = self.request(batch_path)
        self.assertEqual(status, 200)
        self.assertIn("Batch capture summary", reloaded_batch)
        self.assertIn("https://arxiv.org/abs/2612.02443v1", reloaded_batch)
        self.assertIn("http://localhost/private-bad", reloaded_batch)
        self.assertIn("Duplicate", reloaded_batch)
        self.assertIn("Invalid", reloaded_batch)
        self.assertIn("3 waiting jobs", reloaded_batch)
        # Inbox without query param also links recent batch outcomes.
        _, inbox_after, _ = self.request("/inbox")
        self.assertIn("Recent batch", inbox_after)
        self.assertIn(batch_path, inbox_after)
        # Batch report stays private.
        self.assertEqual(self.request(batch_path, password=None)[0], 401)


if __name__ == "__main__":
    unittest.main()

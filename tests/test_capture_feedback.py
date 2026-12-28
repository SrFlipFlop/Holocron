"""TDD tests for immediate capture outcomes and preserved rejected input (#83)."""

import base64
import http.client
import unittest
from urllib.parse import urlencode

from holocron import app
from holocron.worker import process_next
import test_capture


class CaptureFeedbackTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request
    def _post_raw(self, path, data):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            payload = dict(data)
            payload.setdefault("csrf_token", self.server.csrf_token)
            token = base64.b64encode(b"owner:test-secret").decode("ascii")
            conn.request(
                "POST",
                path,
                body=urlencode(payload).encode("utf-8"),
                headers={
                    "Authorization": f"Basic {token}",
                    "Origin": self.base,
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read().decode("utf-8", errors="replace")
        finally:
            conn.close()

    def _counts(self):
        with app.connect(self.database) as conn:
            return {
                "items": conn.execute("SELECT COUNT(*) FROM source_items").fetchone()[0],
                "jobs": conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],
                "batches": conn.execute("SELECT COUNT(*) FROM capture_batches").fetchone()[0],
                "captures": conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0],
            }

    def test_single_public_url_redirects_directly_without_query_params(self):
        status, headers, _ = self._post_raw(
            "/capture",
            {"url": "https://example.com/single-quick", "note": "Quick save"},
        )
        self.assertEqual(status, 303)
        self.assertRegex(headers.get("Location", ""), r"^/items/\d+$")
        self.assertEqual(self._counts(), {"items": 1, "jobs": 1, "batches": 0, "captures": 1})

    def test_multiline_post_with_embedded_url_saves_nothing_and_prefills_paste_text(self):
        post_text = (
            "Great write-up on durable local queues.\n"
            "Worth checking https://publisher.example/queues/2026.\n"
            "Also compares SQLite WAL recovery behavior."
        )
        private_note = "PRIVATE-NOTE-DO-NOT-SEND-83"
        status, _, body = self._post_raw(
            "/capture",
            {"url": post_text, "note": private_note},
        )
        self.assertEqual(status, 400)
        # Nothing persisted and nothing queued for inference.
        self.assertEqual(self._counts(), {"items": 0, "jobs": 0, "batches": 0, "captures": 0})
        self.assertEqual(
            process_next(
                self.database,
                fetcher=lambda _u: self.fail("fetcher must not run for rejected prose"),
                analyzer=lambda _p: self.fail("analyzer must not run for rejected prose"),
            ),
            "idle",
        )

        # Outcome appears immediately ABOVE the capture form with accessible alert role.
        outcome_idx = body.find('id="capture-outcome"')
        form_idx = body.find('id="url"')
        self.assertNotEqual(outcome_idx, -1)
        self.assertNotEqual(form_idx, -1)
        self.assertLess(outcome_idx, form_idx)
        self.assertIn('role="alert"', body)
        self.assertIn("No source items were saved.", body)
        self.assertIn("one public HTTP or HTTPS URL per line", body)
        self.assertIn("https://publisher.example/queues/2026", body)
        self.assertIn("Paste source text", body)

        # Paste source text panel is open and prefilled with original text intact and private note separate.
        self.assertIn('id="paste-source-text"', body)
        self.assertIn(post_text, body)
        self.assertIn('id="text-source"', body)
        self.assertIn(f'<textarea id="text-note" name="note" rows="2">{private_note}</textarea>', body)
        self.assertIn(f'<textarea id="note" name="note" maxlength="4096" rows="2">{private_note}</textarea>', body)
        # Ensure private note is NOT merged into source_text.
        text_source_start = body.find('id="text-source"')
        text_source_end = body.find("</textarea>", text_source_start)
        self.assertNotIn(private_note, body[text_source_start:text_source_end])

    def test_malformed_single_and_all_invalid_batches_save_nothing_and_preserve_input(self):
        # Single malformed URL
        status, _, body = self._post_raw(
            "/capture",
            {"url": "http://localhost/secret-admin", "note": "Keep my note"},
        )
        self.assertEqual(status, 400)
        self.assertEqual(self._counts()["items"], 0)
        self.assertIn("No source items were saved.", body)
        self.assertIn('role="alert"', body)
        self.assertIn("http://localhost/secret-admin", body)
        self.assertIn("Keep my note", body)

        # All-invalid multiline batch with HTML special chars (escaped, no XSS)
        bad_batch = "ftp://files.example/a\nhttp://127.0.0.1/internal\nnot-a-url-<img src=x>"
        status, _, body = self._post_raw(
            "/capture",
            {"url": bad_batch, "note": "Separate batch note"},
        )
        self.assertEqual(status, 400)
        self.assertEqual(self._counts(), {"items": 0, "jobs": 0, "batches": 0, "captures": 0})
        self.assertIn("No source items were saved.", body)
        self.assertIn("ftp://files.example/a", body)
        self.assertIn("http://127.0.0.1/internal", body)
        self.assertIn("not-a-url-&lt;img src=x&gt;", body)
        self.assertNotIn("<img src=x>", body)
        self.assertIn("Separate batch note", body)

    def test_mixed_batch_shows_outcome_above_form_and_retries_only_rejected_lines(self):
        # Seed an existing URL so batch covers saved, duplicate, and invalid.
        _, _, existing_loc = self.request(
            "/capture",
            data={"url": "https://example.com/already-here", "note": "Old note"},
        )
        existing_id = existing_loc.rstrip("/").split("/")[-1]

        mixed = "\n".join([
            "https://example.com/brand-new",
            "https://EXAMPLE.com/already-here#frag",
            "http://localhost/bad-one",
            "bad-line-two",
        ])
        status, headers, _ = self._post_raw(
            "/capture",
            {"url": mixed, "note": "Batch private note"},
        )
        self.assertEqual(status, 303)
        location = headers.get("Location", "")
        self.assertRegex(location, r"^/inbox\?batch=\d+$")

        batch_path = location
        status, page, _ = self.request(batch_path)
        self.assertEqual(status, 200)
        outcome_idx = page.find('id="capture-outcome"')
        form_idx = page.find('id="url"')
        self.assertNotEqual(outcome_idx, -1)
        self.assertLess(outcome_idx, form_idx)
        self.assertIn('role="alert"', page)
        self.assertIn("1 saved", page)
        self.assertIn("1 duplicate", page)
        self.assertIn("2 invalid", page)
        self.assertIn(f'href="/items/{existing_id}"', page)

        # Retry box contains ONLY the rejected lines, NOT saved or duplicate lines.
        retry_start = page.find('id="retry-rejected-urls"')
        retry_end = page.find("</textarea>", retry_start)
        retry_contents = page[retry_start:retry_end]
        self.assertIn("http://localhost/bad-one", retry_contents)
        self.assertIn("bad-line-two", retry_contents)
        self.assertNotIn("brand-new", retry_contents)
        self.assertNotIn("already-here", retry_contents)

        # Resubmitting corrected lines saves them without duplicating earlier items.
        captures_before = self._counts()["captures"]
        status, _, _ = self.request(
            "/capture",
            data={"url": "https://example.com/fixed-one\nhttps://example.com/fixed-two", "note": "Fixed note"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(self._counts()["items"], 4)
        self.assertEqual(self._counts()["captures"], captures_before + 2)

        # Outcome survives server restart.
        self.stop_server()
        self.start_server()
        status, reloaded, _ = self.request(batch_path)
        self.assertEqual(status, 200)
        self.assertIn("Batch capture summary", reloaded)
        self.assertIn("1 saved", reloaded)
        self.assertIn("1 duplicate", reloaded)
        self.assertIn("2 invalid", reloaded)

    def test_oversized_capture_and_note_explain_limits_without_clipping(self):
        big_text = "word " * 8500  # 42,500 chars > 40,000 limit
        status, _, body = self._post_raw(
            "/capture",
            {"url": big_text, "note": "Separate note intact"},
        )
        self.assertEqual(status, 400)
        self.assertEqual(self._counts()["items"], 0)
        self.assertIn("42,500", body)
        self.assertIn("40,000", body)
        self.assertIn("Nothing was clipped or saved.", body)
        self.assertIn("Separate note intact", body)
        # Verify full original text is preserved without truncation in textarea.
        self.assertEqual(body.count("word "), 8500)

        # Oversized note on /capture
        big_note = "n" * 4500
        status, _, body = self._post_raw(
            "/capture",
            {"url": "https://example.com/valid-with-big-note", "note": big_note},
        )
        self.assertEqual(status, 400)
        self.assertEqual(self._counts()["items"], 0)
        self.assertIn("4,500", body)
        self.assertIn("4,096", body)
        self.assertIn(big_note, body)

        # Oversized source_text on /capture/text preserves verbatim without clipping
        status, _, body = self._post_raw(
            "/capture/text",
            {
                "title": "Oversized paste",
                "url": "",
                "attribution": "Synth Author",
                "coverage": "excerpt",
                "source_text": big_text,
                "note": "Keep this note",
            },
        )
        self.assertEqual(status, 400)
        self.assertEqual(self._counts()["items"], 0)
        self.assertIn("40,000", body)
        self.assertIn("Synth Author", body)
        self.assertIn("Keep this note", body)
        self.assertEqual(body.count("word "), 8500)


if __name__ == "__main__":
    unittest.main()

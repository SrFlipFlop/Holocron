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

    def test_direct_link_recovery_retains_encounters_and_converges_without_duplicate_analysis(self):
        from holocron.worker import fetch_public_source, process_next

        # Capture two inaccessible social posts with distinct personal notes.
        _, _, post1_loc = self.request(
            "/capture",
            data={"url": "https://www.linkedin.com/posts/alice-paper-1", "note": "Alice highlighted section 3"},
        )
        post1_path = post1_loc.removeprefix(self.base)
        _, _, post2_loc = self.request(
            "/capture",
            data={"url": "https://x.com/bob/status/999", "note": "Bob compared benchmarks"},
        )
        post2_path = post2_loc.removeprefix(self.base)

        # Worker fails acquisition on both unapproved hosts -> blocked (needs_owner_action).
        for _ in range(2):
            with self.assertRaises(ValueError):
                process_next(
                    self.database,
                    fetcher=lambda url: fetch_public_source(url, allowed_hosts={"example.com"}),
                    analyzer=lambda _p: self.fail("analyzer must not run when fetch fails"),
                )

        # Inbox and item reader visibly offer recovery actions for blocked captures.
        _, inbox, _ = self.request("/inbox")
        self.assertIn(f'href="{post1_path}#recover-link"', inbox)
        self.assertIn("Add direct source link", inbox)
        _, post1_doc, _ = self.request(post1_path)
        self.assertIn(f'action="{post1_path}/recover/link"', post1_doc)
        self.assertIn("Blocked", post1_doc)

        # Reject invalid/self recovery links cleanly.
        self.assertEqual(
            self.request(f"{post1_path}/recover/link", data={"url": "http://localhost/nope"})[0],
            400,
        )
        self.assertEqual(
            self.request(f"{post1_path}/recover/link", data={"url": "https://www.linkedin.com/posts/alice-paper-1"})[0],
            400,
        )

        # Recover post 1 with the direct public article URL.
        status, target_doc, target_loc = self.request(
            f"{post1_path}/recover/link",
            data={"url": "https://example.com/shared-paper", "note": "Resolved from LinkedIn thread"},
        )
        self.assertEqual(status, 200)
        target_path = target_loc.removeprefix(self.base)
        self.assertNotEqual(target_path, post1_path)
        self.assertIn("https://www.linkedin.com/posts/alice-paper-1", target_doc)
        self.assertIn("Alice highlighted section 3", target_doc)
        self.assertIn("Resolved from LinkedIn thread", target_doc)

        # Process the direct target once through the real worker.
        analyzer_calls = []

        def fake_analyzer(payload):
            analyzer_calls.append(payload)
            return {
                "brief_summary": "Direct paper explanation.",
                "detailed_summary": "Detailed findings from the direct paper.",
                "takeaways": [{"kind": "claim", "text": "Direct evidence is retained."}],
                "claims": [{"text": "Direct evidence is retained.", "passage_id": 1}],
                "topic": "Recovery convergence",
            }

        outcome = process_next(
            self.database,
            fetcher=lambda _url: {
                "title": "Shared Research Paper",
                "publisher": "Example Lab",
                "coverage": "full",
                "text": "Direct evidence is retained in the published article.",
            },
            analyzer=fake_analyzer,
        )
        self.assertEqual(outcome, "proposed")
        self.assertEqual(len(analyzer_calls), 1)
        # Private notes from origin and recovery must never leak to analyzer.
        self.assertNotIn("Alice highlighted section 3", repr(analyzer_calls))
        self.assertNotIn("Resolved from LinkedIn thread", repr(analyzer_calls))

        # Recover post 2 to the SAME direct article (with fragment/case difference) -> converges!
        status, target_doc2, target_loc2 = self.request(
            f"{post2_path}/recover/link",
            data={"url": "https://EXAMPLE.com/shared-paper#abstract", "note": "Resolved from X thread"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(target_loc2, target_loc)
        self.assertIn("https://www.linkedin.com/posts/alice-paper-1", target_doc2)
        self.assertIn("https://x.com/bob/status/999", target_doc2)
        self.assertIn("Alice highlighted section 3", target_doc2)
        self.assertIn("Bob compared benchmarks", target_doc2)
        self.assertIn("Direct paper explanation.", target_doc2)

        # Also capture the direct URL directly -> still converges, no second analysis!
        _, _, direct_loc = self.request(
            "/capture",
            data={"url": "https://example.com/shared-paper", "note": "Direct revisit"},
        )
        self.assertEqual(direct_loc, target_loc)
        # Worker has nothing left to analyze (no duplicate committed analysis for same source version).
        self.assertEqual(
            process_next(
                self.database,
                fetcher=lambda _u: self.fail("fetcher must not re-run"),
                analyzer=lambda _p: self.fail("analyzer must not re-run"),
            ),
            "idle",
        )
        self.assertEqual(len(analyzer_calls), 1)

        # Survives restart: target keeps all encounters/notes/analysis; origin shows resolved link.
        self.stop_server()
        self.start_server()
        _, reloaded_target, _ = self.request(target_path)
        for expected in (
            "Shared Research Paper",
            "Direct paper explanation.",
            "https://www.linkedin.com/posts/alice-paper-1",
            "https://x.com/bob/status/999",
            "Alice highlighted section 3",
            "Bob compared benchmarks",
            "Direct revisit",
        ):
            self.assertIn(expected, reloaded_target)

        _, reloaded_origin, _ = self.request(post1_path)
        self.assertIn("Resolved", reloaded_origin)
        self.assertIn(f'href="{target_path}"', reloaded_origin)
        self.assertIn("Alice highlighted section 3", reloaded_origin)
        self.assertNotIn("Retry job", reloaded_origin)

        # Library search finds the target by its linked encounter notes too.
        _, search_doc, _ = self.request("/library?q=benchmarks")
        self.assertIn(f'href="{target_path}"', search_doc)


if __name__ == "__main__":
    unittest.main()

"""TDD tests for distinguishing a pasted social post from the article it links to (#89)."""

import base64
import http.client
import json
import unittest
from functools import partial
from unittest.mock import patch
from urllib.parse import urlencode

from holocron import app, capture_triage, reader_ui, source_links, workspace_queries
from holocron.public_fetch import HopRedirect
from holocron.worker import fetch_public_source, process_next
import test_capture


class PastedSocialCaptureTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def _post(self, path, data, *, password="test-secret", csrf=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            payload = dict(data)
            if csrf and "csrf_token" not in payload:
                payload["csrf_token"] = self.server.csrf_token
            headers = {
                "Origin": self.base,
                "Content-Type": "application/x-www-form-urlencoded",
            }
            if password is not None:
                token = base64.b64encode(f"owner:{password}".encode()).decode("ascii")
                headers["Authorization"] = f"Basic {token}"
            conn.request("POST", path, body=urlencode(payload).encode("utf-8"), headers=headers)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read().decode("utf-8", errors="replace")
        finally:
            conn.close()

    def _get_json(self, path):
        st, body, _ = self.request(path)
        self.assertEqual(st, 200)
        return json.loads(body)

    def _mock_pages(self, pages, *, redirects=None):
        redirects = redirects or {}

        def fake_read(url, max_bytes, *, html_only=True):
            if url in redirects:
                raise HopRedirect(redirects[url], status=302)
            if url.endswith("/robots.txt"):
                return pages.get(url, "User-agent: *\nAllow: /\n")
            if url not in pages:
                raise AssertionError(f"Unexpected fetch of {url}")
            entry = pages[url]
            if isinstance(entry, Exception):
                raise entry
            return entry

        return patch("holocron.worker._read_public", side_effect=fake_read)

    def test_inline_punctuation_and_permalink_distinction(self):
        post_text = (
            "Thread permalink: https://www.linkedin.com/posts/alice-queues-42!\n"
            "Main report (https://publisher.example/durable-queues).\n"
            "Background: https://en.wikipedia.org/wiki/Cache_(computing),\n"
            "Short link: https://lnkd.in/q2026; check also https://other.example/notes?"
        )
        urls = capture_triage.extract_embedded_urls(post_text)
        by_canon = {u.canonical: u for u in urls}
        self.assertIn("https://www.linkedin.com/posts/alice-queues-42", by_canon)
        self.assertTrue(by_canon["https://www.linkedin.com/posts/alice-queues-42"].is_social_permalink)
        self.assertIn("https://publisher.example/durable-queues", by_canon)
        self.assertFalse(by_canon["https://publisher.example/durable-queues"].is_social_permalink)
        # Balanced parentheses in Wikipedia URL are preserved while trailing comma is trimmed.
        self.assertIn("https://en.wikipedia.org/wiki/Cache_(computing)", by_canon)
        self.assertIn("https://lnkd.in/q2026", by_canon)
        self.assertTrue(by_canon["https://lnkd.in/q2026"].is_shortener)
        self.assertIn("https://other.example/notes", by_canon)

    def test_article_only_retains_post_as_discovery_context_without_inferring_it(self):
        post_text = (
            "POST-COMMENTARY-ONLY-89: Alice thinks durable queues change everything. "
            "Check https://publisher.example/durable-report and https://other.example/secondary."
        )
        permalink = "https://www.linkedin.com/posts/alice-queues-101"
        private_note = "PRIVATE-ARTICLE-ONLY-NOTE-89"

        # CSRF & auth guard
        self.assertEqual(self._post("/capture/social", {"mode": "article_only"}, password=None)[0], 401)
        self.assertEqual(self._post("/capture/social", {"mode": "article_only"}, csrf=False)[0], 403)
        # Same URL as permalink and selected_url rejected
        self.assertEqual(
            self._post(
                "/capture/social",
                {
                    "mode": "article_only",
                    "source_text": post_text,
                    "coverage": "excerpt",
                    "selected_url": permalink,
                    "post_permalink": permalink,
                },
            )[0],
            400,
        )

        st, hdrs, _ = self._post(
            "/capture/social",
            {
                "mode": "article_only",
                "source_text": post_text,
                "coverage": "excerpt",
                "selected_url": "https://publisher.example/durable-report",
                "post_permalink": permalink,
                "title": "Alice post on durable queues",
                "attribution": "Alice",
                "platform": "LinkedIn",
                "note": private_note,
            },
        )
        self.assertEqual(st, 303)
        article_path = hdrs.get("Location", "")
        self.assertRegex(article_path, r"^/items/\d+$")
        article_id = int(article_path.rsplit("/", 1)[-1])

        # Only ONE active job (the article), ZERO inference jobs on discovery post.
        with app.connect(self.database) as conn:
            active_jobs = conn.execute(
                "SELECT item_id, status FROM jobs WHERE status != 'resolved'"
            ).fetchall()
            self.assertEqual(len(active_jobs), 1)
            self.assertEqual(active_jobs[0][0], article_id)

        analyzer_payloads = []
        pages = {
            "https://publisher.example/durable-report": (
                "<html><head><title>Durable Queue Report</title></head><body><article>"
                "<p>ARTICLE-EVIDENCE-89: Write-ahead logs preserve committed transactions across restarts.</p>"
                "</article></body></html>"
            )
        }
        fetcher = partial(fetch_public_source, allowed_hosts={"publisher.example"})
        with self._mock_pages(pages):
            outcome = process_next(
                self.database,
                fetcher=fetcher,
                analyzer=lambda p: (
                    analyzer_payloads.append(p)
                    or {
                        "brief_summary": "WAL preserves committed transactions.",
                        "detailed_summary": "Detailed WAL findings.",
                        "takeaways": [{"kind": "claim", "text": "WAL preserves transactions."}],
                        "claims": [{"text": "WAL preserves transactions.", "passage_id": 1}],
                        "topic": "Storage",
                    }
                ),
            )
            self.assertEqual(outcome, "proposed")
            self.assertEqual(process_next(self.database, fetcher=fetcher, analyzer=lambda _p: self.fail("no second job")), "idle")

        self.assertEqual(len(analyzer_payloads), 1)
        payload_repr = repr(analyzer_payloads[0])
        self.assertIn("ARTICLE-EVIDENCE-89", payload_repr)
        self.assertNotIn("POST-COMMENTARY-ONLY-89", payload_repr)
        self.assertNotIn(private_note, payload_repr)

        # Verify Ready card, reader, and restart persistence
        self.stop_server()
        self.start_server()
        _, home_html, _ = self.request("/?status=ready")
        self.assertIn("Linked article · via LinkedIn post", home_html)
        _, article_html, _ = self.request(article_path)
        self.assertIn("POST-COMMENTARY-ONLY-89", article_html)
        self.assertIn("Discovery &amp; linked encounters", article_html)
        self.assertIn(permalink, article_html)
        self.assertIn(private_note, article_html)

    def test_post_only_analyzes_supplied_excerpt_without_fetching_outbound_link(self):
        post_text = (
            "POST-ONLY-EVIDENCE-89: Our team measured 40% fewer queue stalls after switching to SQLite WAL mode. "
            "Full benchmark at https://publisher.example/never-fetched."
        )
        private_note = "PRIVATE-POST-ONLY-NOTE-89"
        st, hdrs, _ = self._post(
            "/capture/social",
            {
                "mode": "post_only",
                "source_text": post_text,
                "coverage": "excerpt",
                "selected_url": "https://publisher.example/never-fetched",
                "post_permalink": "https://x.com/bob/status/8901",
                "title": "Bob WAL excerpt",
                "attribution": "Bob",
                "platform": "X",
                "note": private_note,
            },
        )
        self.assertEqual(st, 303)
        post_path = hdrs.get("Location", "")
        post_id = int(post_path.rsplit("/", 1)[-1])

        # Outbound link MUST NOT have an item or job.
        with app.connect(self.database) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_items").fetchone()[0], 1)

        analyzer_payloads = []
        outcome = process_next(
            self.database,
            fetcher=lambda url: self.fail(f"Must not fetch outbound link {url}"),
            analyzer=lambda p: (
                analyzer_payloads.append(p)
                or {
                    "brief_summary": "Excerpt reports fewer stalls in WAL mode.",
                    "detailed_summary": "Detailed excerpt summary.",
                    "takeaways": [{"kind": "claim", "text": "WAL mode reduced queue stalls."}],
                    "claims": [{"text": "WAL mode reduced queue stalls.", "passage_id": 1}],
                    "topic": "Storage",
                }
            ),
        )
        self.assertEqual(outcome, "proposed")
        self.assertNotIn(private_note, repr(analyzer_payloads[0]))
        self.assertIn("POST-ONLY-EVIDENCE-89", repr(analyzer_payloads[0]))

        # Ready card and reader explicitly show excerpt scope & never imply linked article was read.
        self.stop_server()
        self.start_server()
        _, home_html, _ = self.request("/?status=ready")
        self.assertIn("Supplied post · excerpt · link not read", home_html)
        _, post_html, _ = self.request(post_path)
        self.assertIn("Origin: Owner-supplied social post", post_html)
        self.assertIn("any linked article was not read as part of this item", post_html)
        self.assertIn("Links mentioned in this post (not read in this item)", post_html)
        self.assertIn("https://publisher.example/never-fetched", post_html)
        # Own post text not duplicated in a separate Discovery post commentary block.
        self.assertNotIn("Discovery post commentary", post_html)

        payload = self._get_json(f"/items/{post_id}/reader")
        self.assertIn("any linked article was not read as part of this item", payload["scope_notice"])
        self.assertEqual(payload["mentioned_links"], ["https://publisher.example/never-fetched"])

    def test_both_creates_distinct_linked_items_with_separate_evidence_and_handles_restart(self):
        post_text = (
            "BOTH-POST-EVIDENCE-89: Short summary thread comparing retry backoff designs. "
            "Original article: https://publisher.example/backoff-study."
        )
        private_note = "PRIVATE-BOTH-NOTE-89"
        st, hdrs, _ = self._post(
            "/capture/social",
            {
                "mode": "both",
                "source_text": post_text,
                "coverage": "excerpt",
                "selected_url": "https://publisher.example/backoff-study",
                "post_permalink": "https://www.linkedin.com/posts/carol-backoff-89",
                "title": "Carol post on backoff",
                "attribution": "Carol",
                "platform": "LinkedIn",
                "note": private_note,
            },
        )
        self.assertEqual(st, 303)
        location = hdrs.get("Location", "")
        self.assertRegex(location, r"^/inbox\?pair=\d+,\d+$")
        ids_part = location.split("pair=", 1)[1]
        post_id, article_id = (int(x) for x in ids_part.split(","))
        self.assertNotEqual(post_id, article_id)

        # Inbox outcome banner links BOTH items separately.
        _, pair_inbox, _ = self.request(location)
        self.assertIn("Saved both items separately", pair_inbox)
        self.assertIn(f'href="/items/{post_id}"', pair_inbox)
        self.assertIn(f'href="/items/{article_id}"', pair_inbox)

        seen_payloads = []
        pages = {
            "https://publisher.example/backoff-study": (
                "<html><head><title>Backoff Study</title></head><body><article>"
                "<p>BOTH-ARTICLE-EVIDENCE-89: Full jitter outperforms fixed exponential backoff under burst load.</p>"
                "</article></body></html>"
            )
        }
        fetcher = partial(fetch_public_source, allowed_hosts={"publisher.example"})
        with self._mock_pages(pages):
            for _ in range(2):
                def _analyze(p):
                    seen_payloads.append(p)
                    return {
                        "brief_summary": "Separate analysis result.",
                        "detailed_summary": "Separate detailed result.",
                        "takeaways": [{"kind": "claim", "text": "Separate evidence."}],
                        "claims": [{"text": "Separate evidence.", "passage_id": 1}],
                        "topic": "Systems",
                    }
                self.assertEqual(process_next(self.database, fetcher=fetcher, analyzer=_analyze), "proposed")
            self.assertEqual(process_next(self.database, fetcher=fetcher, analyzer=lambda _p: self.fail("no duplicate job")), "idle")

        self.assertEqual(len(seen_payloads), 2)
        post_payload = next(p for p in seen_payloads if "BOTH-POST-EVIDENCE-89" in repr(p))
        art_payload = next(p for p in seen_payloads if "BOTH-ARTICLE-EVIDENCE-89" in repr(p))
        self.assertNotIn("BOTH-ARTICLE-EVIDENCE-89", repr(post_payload))
        self.assertNotIn("BOTH-POST-EVIDENCE-89", repr(art_payload))
        self.assertNotIn(private_note, repr(post_payload))
        self.assertNotIn(private_note, repr(art_payload))

        # Re-submitting reuses both items without duplicate jobs.
        st2, hdrs2, _ = self._post(
            "/capture/social",
            {
                "mode": "both",
                "source_text": post_text,
                "coverage": "excerpt",
                "selected_url": "https://publisher.example/backoff-study",
                "post_permalink": "https://www.linkedin.com/posts/carol-backoff-89",
                "title": "Carol post on backoff",
                "attribution": "Carol",
                "platform": "LinkedIn",
                "note": "Revisit note",
            },
        )
        self.assertEqual(st2, 303)
        self.assertEqual(hdrs2.get("Location"), location)
        with app.connect(self.database) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 2)

        # Restart and verify cross-links, distinct citations, Ready cards, and reader JSON.
        self.stop_server()
        self.start_server()
        _, home_html, _ = self.request("/?status=ready")
        self.assertIn("Supplied post · excerpt · article separate", home_html)
        self.assertIn("Linked article · via LinkedIn post", home_html)

        _, post_html, _ = self.request(f"/items/{post_id}")
        self.assertIn("Linked article (separate source item)", post_html)
        self.assertIn(f'href="/items/{article_id}"', post_html)
        _, art_html, _ = self.request(f"/items/{article_id}")
        self.assertIn("Related pasted social post (separate source item)", art_html)
        self.assertIn(f'href="/items/{post_id}"', art_html)

        post_json = self._get_json(f"/items/{post_id}/reader")
        art_json = self._get_json(f"/items/{article_id}/reader")
        self.assertEqual(post_json["paired_articles"][0]["id"], article_id)
        self.assertEqual(art_json["paired_posts"][0]["id"], post_id)
        self.assertNotEqual(post_json["version_id"], art_json["version_id"])

    def test_shortened_link_redirect_and_blocked_destination_in_both_mode(self):
        post_text = (
            "Shortened link test: check out https://lnkd.in/blocked89 for the full report."
        )
        st, hdrs, _ = self._post(
            "/capture/social",
            {
                "mode": "both",
                "source_text": post_text,
                "coverage": "full",
                "selected_url": "https://lnkd.in/blocked89",
                "title": "Shortened post",
                "attribution": "Dan",
                "platform": "LinkedIn",
                "note": "Private shortener note",
            },
        )
        self.assertEqual(st, 303)
        post_id, short_id = (int(x) for x in hdrs["Location"].split("pair=", 1)[1].split(","))

        # First worker run processes the pasted post cleanly even though the destination will be blocked!
        def _analyze(_p):
            return {
                "brief_summary": "Post analyzed independently.",
                "detailed_summary": "Detailed post analysis.",
                "takeaways": [{"kind": "claim", "text": "Post stands alone."}],
                "claims": [{"text": "Post stands alone.", "passage_id": 1}],
                "topic": "Recovery",
            }

        fetcher = partial(fetch_public_source, allowed_hosts={"lnkd.in", "publisher.example"})
        # Post analyzes independently (waiting_for_inference).
        self.assertEqual(process_next(self.database, fetcher=fetcher, analyzer=_analyze), "proposed")
        with app.connect(self.database) as conn:
            self.assertEqual(
                conn.execute("SELECT status FROM source_items WHERE id=?", (post_id,)).fetchone()[0],
                "proposed",
            )

        # Shortened link redirects to publisher.example/paywalled which returns 403 -> normal recovery flow!
        redirects = {"https://lnkd.in/blocked89": "https://publisher.example/paywalled"}
        pages = {"https://publisher.example/paywalled": ValueError("HTTP error 403: Forbidden")}
        with self._mock_pages(pages, redirects=redirects):
            with self.assertRaises(ValueError):
                process_next(self.database, fetcher=fetcher, analyzer=_analyze)

        # Verify blocked destination is in needs_owner_action and post remained proposed!
        with app.connect(self.database) as conn:
            target_id = source_links.terminal_item(conn, short_id)
            self.assertEqual(
                conn.execute("SELECT status FROM source_items WHERE id=?", (target_id,)).fetchone()[0],
                "needs_owner_action",
            )
            self.assertEqual(
                conn.execute("SELECT status FROM source_items WHERE id=?", (post_id,)).fetchone()[0],
                "proposed",
            )

        # Retry target once publisher access recovers (redirect resolves cleanly) -> analyzes without touching post.
        ok_pages = {
            "https://publisher.example/paywalled": (
                "<html><head><title>Recovered Article</title></head><body><article>"
                "<p>RECOVERED-ARTICLE-89: Retrying succeeded after publisher access was restored, "
                "and the full article passage was retained cleanly as separate verifiable evidence "
                "without modifying the previously analyzed pasted social post.</p>"
                "</article></body></html>"
            )
        }
        with app.connect(self.database) as conn:
            target_job_id = conn.execute("SELECT id FROM jobs WHERE item_id=?", (target_id,)).fetchone()[0]
        self.request(f"/jobs/{target_job_id}/retry", data={})
        with self._mock_pages(ok_pages, redirects=redirects):
            self.assertEqual(process_next(self.database, fetcher=fetcher, analyzer=_analyze), "resolved")
            resolved_id = None
            with app.connect(self.database) as conn:
                resolved_id = source_links.terminal_item(conn, short_id)
            self.assertNotEqual(resolved_id, short_id)
            self.assertEqual(process_next(self.database, fetcher=fetcher, analyzer=_analyze), "proposed")
        _, target_html, _ = self.request(f"/items/{resolved_id}")
        self.assertIn("RECOVERED-ARTICLE-89", target_html)

    def test_review_fix_regressions_security_and_contracts(self):
        import time

        # 1. paired_counts_map returns 3-tuple when item_ids is empty
        with app.connect(self.database) as conn:
            self.assertEqual(source_links.paired_counts_map(conn, []), ({}, {}, {}))

        # 2. O(n) URL trimming with 40,000 closing parens completes quickly
        start = time.monotonic()
        trimmed = capture_triage.extract_embedded_urls("https://example.com/" + ")" * 40_000)
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 0.5)
        self.assertEqual([u.canonical for u in trimmed], ["https://example.com/"])

        # 3. Over-length platform (> 40 chars) is rejected instead of silently clipped
        st, _, body = self._post(
            "/capture/social",
            {
                "mode": "post_only",
                "source_text": "Valid synthetic post text with enough characters to pass minimum.",
                "coverage": "excerpt",
                "platform": "P" * 45,
            },
        )
        self.assertEqual(st, 400)
        self.assertIn("40 characters or fewer", body)

        # 4. /capture/social rejects > 40,000 char source_text cleanly before link extraction
        big_paren_text = "https://example.com/" + ")" * 40_050
        st, _, body = self._post(
            "/capture/social",
            {
                "mode": "post_only",
                "source_text": big_paren_text,
                "coverage": "excerpt",
            },
        )
        self.assertEqual(st, 400)
        self.assertIn("40,000", body)

        # 5. Permalink-only paste does NOT prefill selected_url with post_permalink in HTML preview
        permalink_only = "Sharing my thread https://www.linkedin.com/posts/alice-only-permalink-89"
        st, _, html_body = self._post(
            "/capture/preview",
            {"url": permalink_only, "note": ""},
        )
        self.assertEqual(st, 200)
        self.assertNotIn('name="selected_url" value="https://www.linkedin.com/posts/alice-only-permalink-89"', html_body)
        self.assertIn("No outbound article link was detected separate from the post permalink", html_body)

        # 6. workspace_reader.js rejects /\ prefix and renders mentioned_links
        st, _, js = self._get_js("/assets/workspace-reader.js")
        self.assertEqual(st, 200)
        self.assertIn('url.charAt(1) !== "\\\\"', js)
        self.assertIn("data.mentioned_links", js)

    def _get_js(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            token = base64.b64encode(b"owner:test-secret").decode("ascii")
            conn.request("GET", path, headers={"Authorization": f"Basic {token}"})
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read().decode("utf-8", errors="replace")
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()

"""Explicit evidence choices for pasted social posts."""
import unittest

import test_capture
from holocron.worker import process_next


class PastedPostTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    article = "https://short.example/42"
    post = "My field notes on caching (https://short.example/42), see also https://other.example/a."
    fields = dict(source_text=post, permalink="https://linkedin.com/posts/42",
                  destination=article, coverage="excerpt", note="PRIVATE-42",
                  attribution="Ada", title="Cache notes")

    def test_article_only_preserves_context_after_restart(self):
        status, _, _ = self.request("/capture/post", data=dict(self.fields, scope="article"))
        self.assertEqual(status, 200)
        self.stop_server()
        self.start_server()
        _, body, _ = self.request('/items/1')
        self.assertIn("Article only", body)
        self.assertIn(self.post, body)
        self.assertIn("https://linkedin.com/posts/42", body)
        self.assertIn("Ada", body)
        self.assertEqual(self.request("/items/2")[0], 404)

    def analyze(self, payload):
        self.assertNotIn("PRIVATE-42", str(payload))
        evidence = "Post observations" if "My field notes" in str(payload) else "Article findings"
        return dict(brief_summary=evidence, detailed_summary=evidence,
                    takeaways=[dict(text=evidence, kind="claim")],
                    claims=[dict(text=evidence, passage_id=1)])

    def test_post_only_reuses_anonymous_text_without_fetching_any_link(self):
        for attempt in range(2):
            status, _, location = self.request("/capture/post", data=dict(
                self.fields, scope="post", permalink="", destination=""))
            self.assertEqual(status, 200)
            self.assertTrue(location.endswith("/items/1"))
            outcome = process_next(self.database, lambda url: self.fail(url), self.analyze)
            self.assertEqual(outcome, "proposed" if attempt == 0 else "idle")
        body = self.request("/items/1")[1]
        for value in ("Post only", "excerpt", "Post observations", "/sources/1#passage-1"):
            self.assertIn(value, body)

    def test_both_reuses_article_and_keeps_citations_separate(self):
        self.request("/capture", data={"url": self.article})
        status, body, _ = self.request("/capture/post", data=dict(self.fields, scope="both"))
        self.assertEqual(status, 200)
        self.assertIn('href="/items/2"', body)

        def fetch(url):
            self.assertEqual(url, self.article)
            return dict(title="Cache article", publisher="Journal", published_at=None,
                        text="The cache keeps results for twenty minutes.")

        for outcome in ("proposed", "proposed", "idle"):
            self.assertEqual(process_next(self.database, fetch, self.analyze), outcome)
        self.stop_server()
        self.start_server()
        for item, descriptor, summary, version in (
            (1, "Both · Linked article", "Article findings", 2),
            (2, "Both · Supplied post", "Post observations", 1),
        ):
            body = self.request(f"/items/{item}")[1]
            self.assertIn(summary, body)
            self.assertIn(f"/sources/{version}#passage-{version}", body)
            self.assertIn(descriptor, self.request("/?status=ready")[1])
            self.assertIn(descriptor, self.request(f"/items/{item}/reader")[1].replace(r"\u00b7", "·"))

    def test_only_a_distinct_detected_link_can_be_an_article(self):
        for url in ("https://unrelated.example/", self.fields["permalink"], ""):
            status, body, _ = self.request("/capture/post", data=dict(
                self.fields, scope="both", destination=url))
            self.assertEqual(status, 400)
            self.assertIn(self.post, body)
        self.assertEqual(self.request("/items/1")[0], 404)

    def test_preview_offers_explicit_scope_and_distinct_destinations(self):
        status, body, _ = self.request("/capture", data=dict(
            intent="review", url=self.post, note="PRIVATE-42"))
        self.assertEqual(status, 200)
        for choice in ("article", "post", "both"):
            self.assertIn(f'name="scope" value="{choice}"', body)
        self.assertIn('name="permalink"', body)
        self.assertIn('name="destination"', body)
        for url in (self.article, "https://other.example/a"):
            self.assertIn(f'<option value="{url}"', body)
        self.assertEqual(self.request("/items/1")[0], 404)

    def test_blocked_short_link_keeps_discovery_after_retry_and_redirect(self):
        self.request("/capture/post", data=dict(self.fields, scope="article"))
        def blocked(url):
            raise ValueError("Publisher blocked the request")

        with self.assertRaisesRegex(ValueError, "Publisher blocked"):
            process_next(self.database, blocked, self.analyze)
        self.assertIn(self.post, self.request("/items/1")[1])
        self.request("/jobs/1/retry", data={})
        target = "https://journal.example/cache"

        def fetch(url):
            return dict(title="Cache article", publisher="Journal", published_at=None,
                        final_url=target, text="Evidence only from the linked journal article.")

        for outcome in ("resolved", "proposed", "idle"):
            self.assertEqual(process_next(self.database, fetch, self.analyze), outcome)
        body = self.request("/items/2")[1]
        for value in (self.post, "Article findings", "/sources/1#passage-1"):
            self.assertIn(value, body)
        self.assertIn("Article only", self.request("/?status=ready")[1])

    def test_redirect_must_not_turn_discovery_post_into_article_evidence(self):
        self.request("/capture/post", data=dict(self.fields, scope="both"))
        def redirect(url):
            return {"final_url": self.fields["permalink"]}

        with self.assertRaisesRegex(ValueError, "different article"):
            process_next(self.database, redirect, self.analyze)
        self.assertIn("different article", self.request("/items/1")[1])
        self.assertEqual(process_next(self.database, redirect, self.analyze), "proposed")
        self.assertIn("Post observations", self.request("/items/2")[1])

    def test_short_lines_can_be_prose_or_a_post_with_standalone_link(self):
        for text in ("First\nsecond\nthird\nfourth", f"Read\n{self.article}\nToday"):
            status, body, _ = self.request("/capture", data=dict(intent="review", url=text))
            self.assertEqual(status, 200)
            self.assertIn(f">{text}</textarea>", body)
            if self.article in text:
                self.assertIn('action="/capture/post"', body)
                self.assertIn("Batch preview", body)
        self.assertEqual(self.request("/items/1")[0], 404)

    def test_empty_selection_restores_prose_and_note_without_script(self):
        status, body, _ = self.request("/capture", data=dict(
            intent="links", original=self.post, note="PRIVATE-42"))
        self.assertEqual(status, 400)
        self.assertIn(f">{self.post}</textarea>", body)
        self.assertIn(">PRIVATE-42</textarea>", body)
        self.assertIn('name="link" value="https://short.example/42"', body)
        self.assertEqual(self.request("/items/1")[0], 404)

"""HTTP, restart, worker, and security tests for guided manual recovery (#24)."""

from datetime import datetime, timedelta, timezone
import http.client
import json
import shutil
import subprocess
import threading
import unittest
from unittest import mock
import urllib.error
from urllib.parse import urlencode

from holocron import app, public_fetch, runtime
from holocron.worker import fetch_public_source, process_next
import test_capture


class GuidedRecoveryTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request
    def _post_json(self, path, data=None, *, headers=None, password="test-secret"):
        payload = dict(data or {})
        payload.setdefault("csrf_token", self.server.csrf_token)
        body = urlencode(payload).encode("utf-8")
        req_headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "Origin": self.base,
            "Sec-Fetch-Site": "same-origin",
        }
        if password is not None:
            import base64
            token = base64.b64encode(f"owner:{password}".encode("utf-8")).decode("ascii")
            req_headers["Authorization"] = f"Basic {token}"
        if headers:
            req_headers.update(headers)
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.request("POST", path, body=body, headers=req_headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, dict(resp.getheaders()), raw
        finally:
            conn.close()

    def _raw_get(self, path, *, password="test-secret"):
        req_headers = {}
        if password is not None:
            import base64
            token = base64.b64encode(f"owner:{password}".encode("utf-8")).decode("ascii")
            req_headers["Authorization"] = f"Basic {token}"
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.request("GET", path, headers=req_headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, dict(resp.getheaders()), raw
        finally:
            conn.close()

    def test_failure_specific_entry_exposes_stage_and_preserves_missing_robots_behavior(self):
        cases = [
            (
                "https://robots.example/disallowed",
                lambda url, *_a, **_kw: "User-agent: *\nDisallow: /\n" if url.endswith("/robots.txt") else "<p>Never fetched</p>",
                "Publisher robots.txt",
                "Robots disallow",
            ),
            (
                "https://auth.example/members-only",
                lambda url, *_a, **_kw: (
                    "User-agent: *\nAllow: /\n"
                    if url.endswith("/robots.txt")
                    else (_ for _ in ()).throw(urllib.error.HTTPError(url, 401, "Unauthorized", {}, None))
                ),
                "Article fetch",
                "Authentication or access denied",
            ),
            (
                "https://down.example/outage",
                lambda url, *_a, **_kw: (
                    "User-agent: *\nAllow: /\n"
                    if url.endswith("/robots.txt")
                    else (_ for _ in ()).throw(urllib.error.HTTPError(url, 503, "Service Unavailable", {}, None))
                ),
                "Article fetch",
                "Source unavailable or transport failure",
            ),
            (
                "https://heavy.example/oversized",
                lambda url, *_a, **_kw: (
                    "User-agent: *\nAllow: /\n"
                    if url.endswith("/robots.txt")
                    else (_ for _ in ()).throw(ValueError("Source exceeds the configured size limit."))
                ),
                "Article fetch",
                "Oversized or unsupported content",
            ),
            (
                "https://pdf.example/report.pdf",
                lambda url, *_a, **_kw: (
                    "User-agent: *\nAllow: /\n"
                    if url.endswith("/robots.txt")
                    else (_ for _ in ()).throw(ValueError("Source must be an HTML page."))
                ),
                "Article fetch",
                "Oversized or unsupported content",
            ),
        ]

        allowed = {"robots.example", "auth.example", "down.example", "heavy.example", "pdf.example", "norobots.example"}
        for url, reader, expected_stage, expected_category in cases:
            with self.subTest(url=url):
                _, _, loc = self.request("/capture", data={"url": url, "note": "Check failure guide"})
                item_path = loc.removeprefix(self.base)
                with mock.patch("holocron.worker._read_public", side_effect=reader):
                    with self.assertRaises(Exception):
                        process_next(
                            self.database,
                            fetcher=lambda target: fetch_public_source(target, allowed_hosts=allowed),
                            analyzer=lambda _p: self.fail("analyzer must not run on failed fetch"),
                        )
                status, reader_html, _ = self.request(item_path)
                self.assertEqual(status, 200)
                self.assertIn(f'href="{item_path}/recover"', reader_html)
                self.assertIn(expected_stage, reader_html)

                status, guide_html, _ = self.request(f"{item_path}/recover")
                self.assertEqual(status, 200)
                self.assertIn(expected_stage, guide_html)
                self.assertIn(expected_category, guide_html)
                self.assertIn(f'href="{url}"', guide_html)
                self.assertIn('target="_blank"', guide_html)
                self.assertIn('rel="noopener noreferrer"', guide_html)

        # Preserve #23: validated missing robots.txt (404 and 410) still allows article acquisition.
        for code in (404, 410):
            url = f"https://norobots.example/article-{code}"
            _, _, loc = self.request("/capture", data={"url": url})
            item_path = loc.removeprefix(self.base)

            def missing_robots_reader(target_url, *_a, _code=code, **_kw):
                if target_url.endswith("/robots.txt"):
                    raise urllib.error.HTTPError(target_url, _code, "Not Found", {}, None)
                return (
                    "<title>Allowed Article</title>"
                    "<p>Validated missing robots files allow normal bounded article acquisition for Holocron.</p>"
                )

            with mock.patch("holocron.worker._read_public", side_effect=missing_robots_reader):
                outcome = process_next(
                    self.database,
                    fetcher=lambda target: fetch_public_source(target, allowed_hosts=allowed),
                    acquire_only=True,
                )
            self.assertEqual(outcome, "acquired")
            status, item_html, _ = self.request(item_path)
            self.assertEqual(status, 200)
            self.assertIn("Allowed Article", item_html)
            self.assertIn("Retained readable content", item_html)

    def test_durable_draft_autosave_restore_after_restart_error_feedback_and_discard(self):
        _, _, loc = self.request(
            "/capture",
            data={"url": "https://x.com/alice/status/400", "note": "Original capture note"},
        )
        item_path = loc.removeprefix(self.base)
        with self.assertRaises(ValueError):
            process_next(
                self.database,
                fetcher=lambda target: fetch_public_source(target, allowed_hosts={"example.com"}),
                analyzer=lambda _p: self.fail("analyzer must not run"),
            )

        # Opening the guide and saving an unfinished draft triggers zero model calls or new jobs.
        status, guide_html, _ = self.request(f"{item_path}/recover")
        self.assertEqual(status, 200)
        self.assertIn('src="/assets/recovery-draft.js"', guide_html)
        self.assertIn(f'data-draft-url="{item_path}/recover/draft"', guide_html)

        # Static JS asset is authenticated and served cleanly.
        js_status, js_headers, js_body = self._raw_get("/assets/recovery-draft.js")
        self.assertEqual(js_status, 200)
        self.assertIn("application/javascript", js_headers.get("Content-Type", ""))
        self.assertIn("fetch(", js_body)
        anon_js, _, _ = self._raw_get("/assets/recovery-draft.js", password=None)
        self.assertEqual(anon_js, 401)

        # Autosave accepts in-progress edits (including partial URL and short text) and persists locally.
        save_status, save_headers, save_raw = self._post_json(
            f"{item_path}/recover/draft",
            {
                "target_url": "https://example.com/comment-article",
                "title": "Comment-linked Architecture Note <draft>",
                "attribution": "Dr. Ada <author>",
                "coverage": "excerpt",
                "source_text": "Selected passage from the article linked in comments.",
                "note": "SECRET-DRAFT-PRIVATE-NOTE",
            },
        )
        self.assertEqual(save_status, 200)
        self.assertIn("application/json", save_headers.get("Content-Type", ""))
        saved_json = json.loads(save_raw)
        self.assertTrue(saved_json["saved"])
        self.assertTrue(saved_json["updated_at"])

        # Failed save (invalid coverage) returns 400 JSON with saved=false and preserves prior valid draft.
        bad_status, _, bad_raw = self._post_json(
            f"{item_path}/recover/draft",
            {
                "target_url": "https://example.com/broken",
                "coverage": "bogus",
                "source_text": "Should not overwrite valid draft.",
                "note": "Broken note",
            },
        )
        self.assertEqual(bad_status, 400)
        bad_json = json.loads(bad_raw)
        self.assertFalse(bad_json["saved"])
        self.assertTrue(bad_json["error"])

        # Restart the server and verify draft is restored completely without queuing work.
        self.stop_server()
        self.start_server()

        _, inbox_html, _ = self.request("/inbox")
        self.assertIn(f'href="{item_path}/recover"', inbox_html)
        self.assertIn("Continue recovery draft", inbox_html)

        _, reader_html, _ = self.request(item_path)
        self.assertIn("Continue guided recovery draft", reader_html)

        status, restored_html, _ = self.request(f"{item_path}/recover")
        self.assertEqual(status, 200)
        self.assertIn("https://example.com/comment-article", restored_html)
        self.assertIn("Comment-linked Architecture Note &lt;draft&gt;", restored_html)
        self.assertIn("Dr. Ada &lt;author&gt;", restored_html)
        self.assertIn("Selected passage from the article linked in comments.", restored_html)
        self.assertIn("SECRET-DRAFT-PRIVATE-NOTE", restored_html)
        self.assertIn("Draft restored", restored_html)

        # Worker still has zero waiting jobs to run (draft save did not queue anything).
        self.assertEqual(
            process_next(
                self.database,
                fetcher=lambda _u: self.fail("draft save must not queue fetch"),
                analyzer=lambda _p: self.fail("draft save must not queue inference"),
            ),
            "idle",
        )

        # Discard removes the unfinished draft without deleting the original capture.
        status, after_discard, discard_loc = self.request(f"{item_path}/recover/discard", data={})
        self.assertEqual(status, 200)
        self.assertEqual(discard_loc.removeprefix(self.base), item_path)
        self.assertIn("Original capture note", after_discard)
        self.assertNotIn("Continue guided recovery draft", after_discard)

        _, empty_guide, _ = self.request(f"{item_path}/recover")
        self.assertNotIn("https://example.com/comment-article", empty_guide)
        self.assertNotIn("SECRET-DRAFT-PRIVATE-NOTE", empty_guide)

    def test_combined_comment_article_recovery_preserves_commentary_and_skips_refetch(self):
        # Social post with retained commentary and multiple links (owner picks a link found in comments + excerpt).
        post_url = "https://x.com/alice/status/501"
        _, _, post_loc = self.request("/capture", data={"url": post_url, "note": "SECRET-ORIGIN-NOTE"})
        post_path = post_loc.removeprefix(self.base)

        def social_reader(url, *_a, **_kw):
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /\n"
            return (
                '<title>Alice thread</title><meta name="author" content="Alice Researcher"/>'
                "<article><p>Alice commentary: the real paper is linked in the first reply below.</p>"
                '<a href="https://example.com/other-1">Link A</a>'
                '<a href="https://example.com/other-2">Link B</a></article>'
            )

        with mock.patch("holocron.worker._read_public", side_effect=social_reader):
            outcome = process_next(
                self.database,
                fetcher=lambda target: fetch_public_source(target, allowed_hosts={"x.com"}),
                acquire_only=True,
            )
        self.assertEqual(outcome, "needs_owner_action")

        article_url = "https://example.com/comment-linked-paper"
        excerpt = (
            "Primary article evidence: bounded local archives preserve provenance across restarts.\n"
            "Second passage: source claims stay distinct from social commentary."
        )
        # Submit to review first -> redirects to GET /items/1/recover/review without retaining or queuing.
        status, review_html, review_loc = self.request(
            f"{post_path}/recover/review",
            data={
                "target_url": article_url,
                "title": "Bounded Local Archives",
                "attribution": "Prof. Ada",
                "coverage": "excerpt",
                "source_text": excerpt,
                "note": "SECRET-RECOVERY-NOTE",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(review_loc.removeprefix(self.base), f"{post_path}/recover/review")
        for expected in (
            article_url,
            post_url,
            "Alice Researcher",
            "Alice commentary: the real paper is linked in the first reply below.",
            "Bounded Local Archives",
            "Owner-supplied (Prof. Ada)",
            "excerpt",
            "Primary article evidence: bounded local archives preserve provenance across restarts.",
            "SECRET-RECOVERY-NOTE",
            "Nothing has been retained or queued yet.",
            f'action="{post_path}/recover/confirm"',
        ):
            self.assertIn(expected, review_html)

        # Viewing final review does not retain a source version or queue analysis.
        self.assertEqual(
            process_next(
                self.database,
                fetcher=lambda _u: self.fail("review must not trigger fetch"),
                analyzer=lambda _p: self.fail("review must not trigger inference"),
            ),
            "idle",
        )

        # Explicit confirmation links origin -> article, retains text on article, clears draft, and queues once.
        status, target_html, target_loc = self.request(
            f"{post_path}/recover/confirm",
            data={
                "target_url": article_url,
                "title": "Bounded Local Archives",
                "attribution": "Prof. Ada",
                "coverage": "excerpt",
                "source_text": excerpt,
                "note": "SECRET-RECOVERY-NOTE",
            },
        )
        self.assertEqual(status, 200)
        target_path = target_loc.removeprefix(self.base)
        self.assertNotEqual(target_path, post_path)
        for expected in (
            "Bounded Local Archives",
            "Owner-supplied (Prof. Ada)",
            "Coverage: excerpt",
            "Primary article evidence: bounded local archives preserve provenance across restarts.",
            post_url,
            "Alice Researcher",
            "Alice commentary: the real paper is linked in the first reply below.",
            "SECRET-ORIGIN-NOTE",
            "SECRET-RECOVERY-NOTE",
        ):
            self.assertIn(expected, target_html)

        # Origin is resolved and its recovery draft is cleared.
        _, origin_after, _ = self.request(post_path)
        self.assertIn("Resolved", origin_after)
        self.assertIn(f'href="{target_path}"', origin_after)
        with app.connect(self.database) as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM recovery_drafts WHERE item_id = 1 AND active = 1").fetchone())

        # Worker analyzes the supplied article text directly WITHOUT fetching the article URL first.
        payloads = []

        def fake_analyzer(payload):
            payloads.append(payload)
            return {
                "brief_summary": "Article summary from supplied excerpt.",
                "detailed_summary": "Detailed account of bounded local archives.",
                "takeaways": [{"kind": "claim", "text": "Bounded local archives preserve provenance."}],
                "claims": [{"text": "Bounded local archives preserve provenance.", "passage_id": 1}],
                "topic": "Local Archives",
            }

        outcome = process_next(
            self.database,
            fetcher=lambda _u: self.fail("supplied article text must not require a fetch first"),
            analyzer=fake_analyzer,
        )
        self.assertEqual(outcome, "proposed")
        self.assertEqual(len(payloads), 1)
        self.assertEqual(payloads[0]["url"], article_url)
        self.assertEqual(payloads[0]["provenance"], "owner-supplied")
        self.assertEqual(payloads[0]["coverage"], "excerpt")
        # Neither private notes nor social commentary leak into article inference payload.
        serialized = repr(payloads[0])
        self.assertNotIn("SECRET-ORIGIN-NOTE", serialized)
        self.assertNotIn("SECRET-RECOVERY-NOTE", serialized)
        self.assertNotIn("Alice commentary", serialized)
        # No knowledge page published automatically.
        with app.connect(self.database) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM knowledge_pages").fetchone()[0], 0)

    def test_url_only_and_same_source_text_recovery_and_queue_controls(self):
        # 1. URL-only recovery: review truthfully explains pending acquisition; subsequent block stays actionable.
        _, _, blocked_loc = self.request("/capture", data={"url": "https://x.com/bob/status/502", "note": "Bob link"})
        blocked_path = blocked_loc.removeprefix(self.base)
        with self.assertRaises(ValueError):
            process_next(
                self.database,
                fetcher=lambda target: fetch_public_source(target, allowed_hosts={"example.com"}),
                analyzer=lambda _p: self.fail("no inference on blocked fetch"),
            )

        status, review_html, _ = self.request(
            f"{blocked_path}/recover/review",
            data={
                "target_url": "https://blocked-target.example/paper",
                "title": "",
                "attribution": "",
                "coverage": "excerpt",
                "source_text": "",
                "note": "Try direct URL first",
            },
        )
        self.assertEqual(status, 200)
        self.assertIn("Content acquisition is still pending", review_html)
        self.assertIn("NOT fetched this URL yet", review_html)
        self.assertIn("Try direct URL first", review_html)

        status, target_html, target_loc = self.request(f"{blocked_path}/recover/confirm", data={})
        self.assertEqual(status, 200)
        target_path = target_loc.removeprefix(self.base)
        self.assertNotEqual(target_path, blocked_path)
        self.assertIn("https://x.com/bob/status/502", target_html)

        # Target acquisition fails (robots disallow) -> target itself exposes guided recovery cleanly.
        with mock.patch(
            "holocron.worker._read_public",
            side_effect=lambda url, *_a, **_kw: "User-agent: *\nDisallow: /\n",
        ):
            with self.assertRaises(ValueError):
                process_next(
                    self.database,
                    fetcher=lambda target: fetch_public_source(target, allowed_hosts={"blocked-target.example"}),
                    analyzer=lambda _p: self.fail("no inference on robots disallow"),
                )
        _, blocked_target_guide, _ = self.request(f"{target_path}/recover")
        self.assertIn("Publisher robots.txt", blocked_target_guide)
        self.assertIn("Robots disallow", blocked_target_guide)

        # 2. Same-source text recovery preserves target identity without inventing a linked item.
        with app.connect(self.database) as conn:
            count_before = conn.execute("SELECT COUNT(*) FROM source_items").fetchone()[0]
        same_text = "Same-source pasted text: preserves the captured article URL without creating another item."
        status, same_review, _ = self.request(
            f"{target_path}/recover/review",
            data={
                "target_url": "https://blocked-target.example/paper",
                "title": "Blocked Target Paper",
                "attribution": "Target Publisher",
                "coverage": "full",
                "source_text": same_text,
                "note": "SECRET-SAME-SOURCE-NOTE",
            },
        )
        self.assertEqual(status, 200)
        self.assertIn("Same source item", same_review)
        self.assertIn("original identity preserved", same_review)

        status, same_after, same_loc = self.request(f"{target_path}/recover/confirm", data={})
        self.assertEqual(status, 200)
        self.assertEqual(same_loc.removeprefix(self.base), target_path)
        with app.connect(self.database) as conn:
            count_after = conn.execute("SELECT COUNT(*) FROM source_items").fetchone()[0]
            # Confirming does NOT auto-insert into process_now.
            pn_count = conn.execute("SELECT COUNT(*) FROM process_now").fetchone()[0]
        self.assertEqual(count_after, count_before)
        self.assertEqual(pn_count, 0)
        self.assertIn("Blocked Target Paper", same_after)
        self.assertIn("Coverage: full", same_after)
        self.assertIn("Owner-supplied (Target Publisher)", same_after)

        # 3. Normal scheduling/pause controls apply; Process now remains a separate action.
        # Configure analysis_enabled=0 (paused): app-managed supervisor must not run inference.
        outcome = process_next(
            self.database,
            fetcher=lambda _u: self.fail("should not fetch owner-supplied text"),
            analyzer=lambda _p: self.fail("paused analysis must not run inference"),
            app_managed=True,
        )
        self.assertEqual(outcome, "idle")

        # Enable analysis with restrictive allowed hours (03:00-04:00 UTC) while clock is 12:00 UTC.
        with app.connect(self.database) as conn:
            conn.execute(
                "UPDATE runtime_settings SET analysis_enabled = 1, plan_consented_at = '2026-12-15T00:00:00+00:00', "
                "timezone = 'UTC', hours_start = '03:00', hours_end = '04:00' WHERE id = 1"
            )
            target_job_id = conn.execute(
                "SELECT id FROM jobs WHERE item_id = ?",
                (int(target_path.rsplit("/", 1)[1]),),
            ).fetchone()[0]
        outside_hours = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
        with mock.patch("holocron.worker.datetime") as mock_dt:
            mock_dt.now.return_value = outside_hours
            mock_dt.fromisoformat = datetime.fromisoformat
            self.assertEqual(
                process_next(
                    self.database,
                    fetcher=lambda _u: self.fail("no fetch"),
                    analyzer=lambda _p: self.fail("outside allowed hours must wait"),
                    app_managed=True,
                ),
                "idle",
            )
            # Explicit separate Process now action bypasses hours only and runs eligible work.
            pn_status, _, _ = self.request(f"/jobs/{target_job_id}/process-now", data={})
            self.assertEqual(pn_status, 200)
            ran = []
            outcome = process_next(
                self.database,
                fetcher=lambda _u: self.fail("no fetch"),
                analyzer=lambda payload: (
                    ran.append(payload),
                    {
                        "brief_summary": "Analyzed after explicit Process now.",
                        "detailed_summary": "Process now ran under normal controls.",
                        "takeaways": [{"kind": "claim", "text": "Process now stays separate."}],
                        "claims": [{"text": "Process now stays separate.", "passage_id": 1}],
                        "topic": "Controls",
                    },
                )[1],
                app_managed=True,
            )
        self.assertEqual(outcome, "proposed")
        self.assertEqual(len(ran), 1)
        self.assertNotIn("SECRET-SAME-SOURCE-NOTE", repr(ran[0]))

    def test_existing_source_convergence_reuse_new_version_and_idempotent_confirm(self):
        article_url = "https://example.com/shared-research"
        shared_text = (
            "Shared article passage one: convergence attaches multiple encounters cleanly.\n"
            "Shared article passage two: identical retained text reuses completed analysis."
        )
        # 1. Existing article is already fetched and analyzed.
        _, _, art_loc = self.request("/capture", data={"url": article_url, "note": "Direct capture note"})
        art_path = art_loc.removeprefix(self.base)
        analyzer_calls = []

        def analyzer(payload):
            analyzer_calls.append(payload)
            return {
                "brief_summary": f"Summary #{len(analyzer_calls)} for {payload['title']}",
                "detailed_summary": f"Detailed #{len(analyzer_calls)}",
                "takeaways": [{"kind": "claim", "text": f"Claim #{len(analyzer_calls)}"}],
                "claims": [{"text": payload["passages"][0]["text"], "passage_id": 1}],
                "topic": "Convergence",
            }

        self.assertEqual(
            process_next(
                self.database,
                fetcher=lambda _u: {
                    "title": "Shared Research",
                    "publisher": "Research Press",
                    "coverage": "full",
                    "text": shared_text,
                },
                analyzer=analyzer,
            ),
            "proposed",
        )
        self.assertEqual(len(analyzer_calls), 1)

        # 2. New blocked encounter resolves to existing article with IDENTICAL text/coverage -> reuses analysis!
        _, _, enc1_loc = self.request("/capture", data={"url": "https://x.com/enc/status/1", "note": "Encounter 1 note"})
        enc1_path = enc1_loc.removeprefix(self.base)
        with self.assertRaises(ValueError):
            process_next(
                self.database,
                fetcher=lambda target: fetch_public_source(target, allowed_hosts={"example.com"}),
                analyzer=lambda _p: self.fail("no inference"),
            )

        status, rev1, _ = self.request(
            f"{enc1_path}/recover/review",
            data={
                "target_url": "https://EXAMPLE.com/shared-research#section-1",
                "title": "",
                "attribution": "",
                "coverage": "full",
                "source_text": shared_text,
                "note": "Encounter 1 recovery note",
            },
        )
        self.assertEqual(status, 200)
        self.assertIn("Converges with existing", rev1)
        self.assertIn("existing completed analysis will be reused", rev1)

        confirm_payload = {
            "target_url": "https://EXAMPLE.com/shared-research#section-1",
            "title": "",
            "attribution": "",
            "coverage": "full",
            "source_text": shared_text,
            "note": "Encounter 1 recovery note",
        }
        status, target_doc1, target_loc1 = self.request(f"{enc1_path}/recover/confirm", data=confirm_payload)
        self.assertEqual(status, 200)
        self.assertEqual(target_loc1, art_loc)
        self.assertIn("Encounter 1 note", target_doc1)
        self.assertIn("Direct capture note", target_doc1)
        self.assertIn("Summary #1 for Shared Research", target_doc1)

        # Repeated identical confirmation must be idempotent: no duplicate associations, captures, versions, or analyses.
        with app.connect(self.database) as conn:
            counts_before = (
                conn.execute("SELECT COUNT(*) FROM source_associations").fetchone()[0],
                conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0],
                conn.execute("SELECT COUNT(*) FROM source_versions").fetchone()[0],
                conn.execute("SELECT COUNT(*) FROM analyses").fetchone()[0],
            )
        status, _, target_loc_repeat = self.request(f"{enc1_path}/recover/confirm", data=confirm_payload)
        self.assertEqual(status, 200)
        self.assertEqual(target_loc_repeat, art_loc)
        # Empty repeated confirm also stays idempotent.
        status, _, target_loc_repeat2 = self.request(f"{enc1_path}/recover/confirm", data={})
        self.assertEqual(status, 200)
        self.assertEqual(target_loc_repeat2, art_loc)
        with app.connect(self.database) as conn:
            counts_after = (
                conn.execute("SELECT COUNT(*) FROM source_associations").fetchone()[0],
                conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0],
                conn.execute("SELECT COUNT(*) FROM source_versions").fetchone()[0],
                conn.execute("SELECT COUNT(*) FROM analyses").fetchone()[0],
            )
        self.assertEqual(counts_after, counts_before)
        self.assertEqual(
            process_next(
                self.database,
                fetcher=lambda _u: self.fail("reused version must not refetch"),
                analyzer=lambda _p: self.fail("reused completed analysis must not re-analyze"),
            ),
            "idle",
        )
        self.assertEqual(len(analyzer_calls), 1)

        # 3. Third encounter resolves to same article with DIFFERENT supplied text -> retains new version, preserves prior history!
        _, _, enc2_loc = self.request("/capture", data={"url": "https://www.linkedin.com/posts/enc-2", "note": "Encounter 2 note"})
        enc2_path = enc2_loc.removeprefix(self.base)
        with self.assertRaises(ValueError):
            process_next(
                self.database,
                fetcher=lambda target: fetch_public_source(target, allowed_hosts={"example.com"}),
                analyzer=lambda _p: self.fail("no inference"),
            )
        updated_text = "Expanded excerpt from the author's appendix explaining durability trade-offs in full detail."
        status, _, _ = self.request(
            f"{enc2_path}/recover/review",
            data={
                "target_url": article_url,
                "title": "Shared Research (Appendix Excerpt)",
                "attribution": "Appendix Author",
                "coverage": "excerpt",
                "source_text": updated_text,
                "note": "Encounter 2 recovery note",
            },
        )
        self.assertEqual(status, 200)
        status, _, loc2 = self.request(f"{enc2_path}/recover/confirm", data={})
        self.assertEqual(status, 200)
        self.assertEqual(loc2, art_loc)

        self.assertEqual(
            process_next(
                self.database,
                fetcher=lambda _u: self.fail("supplied appendix text should not trigger fetch"),
                analyzer=analyzer,
            ),
            "proposed",
        )
        self.assertEqual(len(analyzer_calls), 2)
        with app.connect(self.database) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_versions WHERE item_id = 1").fetchone()[0], 2)
            # Still strictly one analysis per retained source version.
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM analyses").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(DISTINCT version_id) FROM analyses").fetchone()[0], 2)

        # Prior version and prior analysis remain readable; all discovery paths remain attached.
        _, current_doc, _ = self.request(art_path)
        for expected in (
            "Shared Research (Appendix Excerpt)",
            "Owner-supplied (Appendix Author)",
            "Summary #2",
            "https://x.com/enc/status/1",
            "https://www.linkedin.com/posts/enc-2",
            "Direct capture note",
            "Encounter 1 note",
            "Encounter 2 note",
            "/sources/1",
            "/analyses/1",
        ):
            self.assertIn(expected, current_doc)
        _, old_analysis_doc, _ = self.request("/analyses/1")
        self.assertIn("Summary #1 for Shared Research", old_analysis_doc)

    def test_failed_submission_retains_draft_and_enforces_active_lease_and_security(self):
        _, _, loc = self.request("/capture", data={"url": "https://x.com/sec/status/700", "note": "Keep me"})
        item_path = loc.removeprefix(self.base)
        with self.assertRaises(ValueError):
            process_next(
                self.database,
                fetcher=lambda target: fetch_public_source(target, allowed_hosts={"example.com"}),
                analyzer=lambda _p: self.fail("no inference"),
            )

        # Save a valid draft first.
        save_status, _, _ = self._post_json(
            f"{item_path}/recover/draft",
            {
                "target_url": "https://example.com/valid-target",
                "title": "Saved Valid Title",
                "attribution": "Saved Author",
                "coverage": "excerpt",
                "source_text": "Valid saved draft text that must survive a later failed submission.",
                "note": "Saved private note",
            },
        )
        self.assertEqual(save_status, 200)

        # Failed review submission (private IP URL) returns 400 with actionable error, keeps inputs, and preserves prior draft!
        status, err_html, _ = self.request(
            f"{item_path}/recover/review",
            data={
                "target_url": "http://127.0.0.1/private-bad",
                "title": "Edited Title",
                "attribution": "Saved Author",
                "coverage": "excerpt",
                "source_text": "Valid saved draft text that must survive a later failed submission.",
                "note": "Saved private note",
            },
        )
        self.assertEqual(status, 400)
        self.assertIn('role="alert"', err_html)
        self.assertIn("http://127.0.0.1/private-bad", err_html)
        # Reloading guide still restores previously saved durable draft!
        _, reloaded_guide, _ = self.request(f"{item_path}/recover")
        self.assertIn("https://example.com/valid-target", reloaded_guide)
        self.assertIn("Saved Valid Title", reloaded_guide)

        # Active worker lease on origin rejects confirmation and retains draft until lease clears.
        future_lease = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        with app.connect(self.database) as conn:
            conn.execute(
                "UPDATE jobs SET status = 'running', lease_until = ?, claim_token = 'active-tok' WHERE item_id = 1",
                (future_lease,),
            )
        status, lease_err, _ = self.request(f"{item_path}/recover/confirm", data={})
        self.assertEqual(status, 400)
        self.assertIn("currently processing", lease_err)
        with app.connect(self.database) as conn:
            self.assertIsNotNone(conn.execute("SELECT 1 FROM recovery_drafts WHERE item_id = 1 AND active = 1").fetchone())

        # Clear lease -> retry confirmation succeeds and clears draft!
        with app.connect(self.database) as conn:
            conn.execute("UPDATE jobs SET status = 'needs_owner_action', lease_until = NULL, claim_token = NULL WHERE item_id = 1")
        status, _, confirmed_loc = self.request(f"{item_path}/recover/confirm", data={})
        self.assertEqual(status, 200)
        self.assertNotEqual(confirmed_loc.removeprefix(self.base), item_path)
        with app.connect(self.database) as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM recovery_drafts WHERE item_id = 1 AND active = 1").fetchone())

        # Private access (401), CSRF/Origin rejection (403), CSP isolation, and XSS escaping checks.
        for path in (
            "/items/2/recover",
            "/items/2/recover/review",
            "/assets/recovery-draft.js",
        ):
            self.assertEqual(self._raw_get(path, password=None)[0], 401, path)
        for post_path in (
            "/items/2/recover/draft",
            "/items/2/recover/review",
            "/items/2/recover/confirm",
            "/items/2/recover/discard",
        ):
            self.assertEqual(self._post_json(post_path, {}, password=None)[0], 401, post_path)
            self.assertEqual(
                self._post_json(post_path, {}, headers={"Origin": "https://evil.example"})[0],
                403,
                post_path,
            )
            self.assertEqual(
                self._post_json(post_path, {"csrf_token": "wrong-token"})[0],
                403,
                post_path,
            )

        # CSP on /items/2/recover and blocked /items/2 allows only same-origin script/connect (no unsafe-inline script);
        # non-recovery workspace routes like /settings keep the workspace CSP without connect-src.
        guide_status, guide_headers, _ = self._raw_get("/items/2/recover")
        self.assertEqual(guide_status, 200)
        guide_csp = guide_headers.get("Content-Security-Policy", "")
        self.assertIn("script-src 'self'", guide_csp)
        self.assertIn("connect-src 'self'", guide_csp)
        self.assertNotIn("script-src 'unsafe-inline'", guide_csp)

        item_status, item_headers, _ = self._raw_get("/items/2")
        self.assertEqual(item_status, 200)
        item_csp = item_headers.get("Content-Security-Policy", "")
        self.assertEqual(
            item_csp,
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'",
        )
        self.assertNotIn("script-src 'unsafe-inline'", item_csp)

        settings_status, settings_headers, _ = self._raw_get("/settings")
        self.assertEqual(settings_status, 200)
        settings_csp = settings_headers.get("Content-Security-Policy", "")
        # Engine polls same-origin status on the legacy settings route too.
        self.assertEqual(settings_csp, item_csp)
        self.assertNotIn("script-src 'unsafe-inline'", settings_csp)

        # XSS payload in every draft field is strictly escaped on both guide and review screens.
        xss = '<script>alert("xss")</script>'
        self._post_json(
            "/items/2/recover/draft",
            {
                "target_url": "https://example.com/safe-xss-check",
                "title": xss,
                "attribution": xss,
                "coverage": "excerpt",
                "source_text": f"Untrusted text {xss} with enough length to pass review validation.",
                "note": f"Private {xss}",
            },
        )
        for view_path in ("/items/2/recover", "/items/2/recover/review"):
            _, html_doc, _ = self.request(view_path)
            self.assertNotIn(xss, html_doc, view_path)
            self.assertIn("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;", html_doc, view_path)

    def test_edge_cases_target_lease_inference_failure_cap_and_nojs_fallback(self):
        # 1. Target active-lease protection retains origin draft until target finishes.
        _, _, target_loc = self.request("/capture", data={"url": "https://example.com/busy-target"})
        target_id = int(target_loc.rsplit("/", 1)[1])
        _, _, origin_loc = self.request("/capture", data={"url": "https://x.com/busy/status/1"})
        origin_path = origin_loc.removeprefix(self.base)
        origin_id = int(origin_path.rsplit("/", 1)[1])
        # Save draft via no-JS form POST (no Accept: application/json -> 303 redirect to ?saved=1).
        status, saved_html, saved_loc = self.request(
            f"{origin_path}/recover/draft",
            data={
                "target_url": "https://example.com/busy-target",
                "title": "Busy Target Draft",
                "attribution": "Busy Author",
                "coverage": "excerpt",
                "source_text": "Supplied text waiting for busy target active lease to clear.",
                "note": "No-JS fallback note",
            },
        )
        self.assertEqual(status, 200)
        self.assertIn("?saved=1", saved_loc)
        self.assertIn("Draft saved locally", saved_html)

        future_lease = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        with app.connect(self.database) as conn:
            conn.execute(
                "UPDATE jobs SET status = 'running', lease_until = ?, claim_token = 'target-tok' WHERE item_id = ?",
                (future_lease, target_id),
            )
        status, err_html, _ = self.request(f"{origin_path}/recover/confirm", data={})
        self.assertEqual(status, 400)
        self.assertIn("Target source is currently processing", err_html)
        with app.connect(self.database) as conn:
            self.assertIsNotNone(conn.execute("SELECT 1 FROM recovery_drafts WHERE item_id = ? AND active = 1", (origin_id,)).fetchone())

        # Circular link check: target -> origin after origin -> target is rejected cleanly.
        with app.connect(self.database) as conn:
            conn.execute(
                "UPDATE jobs SET status = 'waiting', lease_until = NULL, claim_token = NULL WHERE item_id = ?",
                (target_id,),
            )
        self.assertEqual(self.request(f"{origin_path}/recover/confirm", data={})[0], 200)
        status, circ_err, _ = self.request(
            f"/items/{target_id}/recover/review",
            data={"target_url": "https://x.com/busy/status/1", "source_text": "", "coverage": "excerpt"},
        )
        self.assertEqual(status, 400)
        self.assertIn("circular", circ_err.lower())

        # 2. Rolling workload cap is respected after guided recovery confirmation.
        now = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
        with app.connect(self.database) as conn:
            conn.execute(
                "UPDATE runtime_settings SET analysis_enabled = 1, plan_consented_at = '2026-12-15T00:00:00+00:00', "
                "timezone = 'UTC', hours_start = '00:00', hours_end = '00:00', workload_cap = 1 WHERE id = 1"
            )
            job_id = conn.execute("SELECT id FROM jobs WHERE item_id = ?", (target_id,)).fetchone()[0]
            conn.execute(
                "INSERT INTO analysis_admissions (job_id, admitted_at) VALUES (?, ?)",
                (job_id, (now - timedelta(hours=1)).isoformat()),
            )
        with mock.patch("holocron.worker.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.fromisoformat = datetime.fromisoformat
            self.assertEqual(
                process_next(
                    self.database,
                    fetcher=lambda _u: self.fail("no fetch"),
                    analyzer=lambda _p: self.fail("rolling workload cap must hold queued recovery"),
                    app_managed=True,
                ),
                "idle",
            )

        # 3. Inference-only failure (provider 429 after acquisition succeeded) is NOT classified as acquisition failure.
        _, _, inf_loc = self.request("/capture", data={"url": "https://example.com/provider-limited"})
        inf_id = int(inf_loc.rsplit("/", 1)[1])
        with app.connect(self.database) as conn:
            conn.execute("UPDATE runtime_settings SET workload_cap = NULL WHERE id = 1")
            conn.execute("UPDATE jobs SET status = 'proposed' WHERE item_id = ?", (target_id,))
        with self.assertRaises(urllib.error.HTTPError):
            process_next(
                self.database,
                fetcher=lambda _u: {
                    "title": "Provider Limited Article",
                    "publisher": "Example",
                    "coverage": "full",
                    "text": "Acquired cleanly before provider 429 occurred during inference stage.",
                },
                analyzer=lambda _p: (_ for _ in ()).throw(
                    urllib.error.HTTPError("https://api.example/v1", 429, "Too Many Requests", {}, None)
                ),
            )
        from holocron import recovery as recovery_mod
        with app.connect(self.database) as conn:
            explanation = recovery_mod.explain_acquisition_failure(conn, inf_id)
        self.assertFalse(explanation["is_acquisition_failure"])

    def test_recovery_draft_js_autosave_visibility_flush_and_truthful_error_against_live_server(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node runtime unavailable for client script execution")

        _, _, loc = self.request("/capture", data={"url": "https://x.com/js/status/900", "note": "Origin JS note"})
        item_path = loc.removeprefix(self.base)
        js_status, _, js_source = self._raw_get("/assets/recovery-draft.js")
        self.assertEqual(js_status, 200)

        import base64
        auth_header = "Basic " + base64.b64encode(b"owner:test-secret").decode("ascii")
        harness = r"""
const assert = require("assert");
const vm = require("vm");
const base = process.env.TEST_BASE;
const draftPath = process.env.TEST_DRAFT_PATH;
const csrf = process.env.TEST_CSRF;
const auth = process.env.TEST_AUTH;
const scriptSource = process.env.TEST_SCRIPT;

function makeEmitter() {
  const listeners = new Map();
  return {
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    emit(type, event = { type }) {
      for (const fn of listeners.get(type) || []) fn(event);
    },
  };
}

function makeField(name, value = "") {
  return Object.assign(makeEmitter(), { name, value });
}

const fields = {
  target_url: makeField("target_url", ""),
  title: makeField("title", ""),
  attribution: makeField("attribution", ""),
  coverage: makeField("coverage", "excerpt"),
  source_text: makeField("source_text", ""),
  note: makeField("note", ""),
};
const csrfInput = { value: csrf };
const revInput = { value: "0" };
let dataRevision = "0";
const form = Object.assign(makeEmitter(), {
  getAttribute(attr) {
    if (attr === "data-draft-url") return draftPath;
    if (attr === "data-draft-revision") return dataRevision;
    if (attr === "data-item-id") return "1";
    return null;
  },
  setAttribute(attr, val) {
    if (attr === "data-draft-revision") dataRevision = String(val);
  },
  querySelector(sel) {
    if (sel === 'input[name="csrf_token"]') return csrfInput;
    if (sel === 'input[name="draft_revision"]') return revInput;
    return null;
  },
  elements: { namedItem(name) { return fields[name] || null; } },
});
const storageMap = new Map();
const localStorageMock = {
  getItem(k) { return storageMap.has(k) ? storageMap.get(k) : null; },
  setItem(k, v) { storageMap.set(k, String(v)); },
  removeItem(k) { storageMap.delete(k); },
};
const statusAttrs = new Map();
const statusEl = {
  textContent: "",
  className: "",
  setAttribute(k, v) { statusAttrs.set(k, String(v)); },
  getAttribute(k) { return statusAttrs.get(k); },
};

const doc = Object.assign(makeEmitter(), {
  visibilityState: "visible",
  getElementById(id) {
    if (id === "guided-recovery-form") return form;
    if (id === "draft-status") return statusEl;
    return null;
  },
});
const win = Object.assign(makeEmitter(), {
  setTimeout,
  clearTimeout,
  localStorage: localStorageMock,
});

const fetchCalls = [];
let simulateNetworkFail = false;
async function liveFetch(url, opts) {
  fetchCalls.push({ url, opts: { ...opts } });
  if (simulateNetworkFail) {
    throw new Error("Simulated offline failure");
  }
  const headers = Object.assign({}, opts.headers || {}, {
    Authorization: auth,
    Origin: base,
    "Sec-Fetch-Site": "same-origin",
  });
  return globalThis.fetch(base + url, {
    method: opts.method,
    headers,
    body: opts.body,
  });
}

const sandbox = {
  document: doc,
  window: win,
  fetch: liveFetch,
  URLSearchParams,
  console,
};
vm.runInNewContext(scriptSource, sandbox);

function waitFor(pred, timeoutMs = 4000) {
  const start = Date.now();
  return new Promise((resolve, reject) => {
    const tick = () => {
      if (pred()) return resolve();
      if (Date.now() - start > timeoutMs) return reject(new Error("Timed out waiting; status=" + statusEl.getAttribute("data-draft-state") + " text=" + statusEl.textContent));
      setTimeout(tick, 20);
    };
    tick();
  });
}

(async () => {
  // 1. Typing triggers saving -> saved against live server.
  fields.target_url.value = "https://example.com/js-autosaved";
  fields.title.value = "JS Autosaved Title";
  fields.attribution.value = "JS Author";
  fields.coverage.value = "excerpt";
  fields.source_text.value = "Autosaved source passage verified through live loopback fetch.";
  fields.note.value = "JS private note";
  fields.source_text.emit("input");
  assert.strictEqual(statusEl.getAttribute("data-draft-state"), "saving");
  await waitFor(() => statusEl.getAttribute("data-draft-state") === "saved");
  assert(statusEl.textContent.includes("Draft saved locally"), statusEl.textContent);

  // Clicking Review immediately fires change and submit before the save returns.
  const before = Number(revInput.value);
  const review = {};
  const submissions = [];
  form.requestSubmit = button => submissions.push([button, Number(revInput.value)]);
  fields.title.value = "Edited before review";
  fields.title.emit("change");
  let prevented = false;
  form.emit("submit", { submitter: review, preventDefault() { prevented = true; } });
  assert(prevented);
  assert.strictEqual(submissions.length, 0);
  await waitFor(() => statusEl.getAttribute("data-draft-state") === "saved");
  assert.deepStrictEqual(submissions, [[review, before + 1]]);

  // 2. Server validation failure (invalid coverage) shows truthful error state, never saved.
  fields.coverage.value = "invalid-cov";
  fields.coverage.emit("change");
  await waitFor(() => statusEl.getAttribute("data-draft-state") === "error");
  assert.strictEqual(statusEl.getAttribute("role"), "alert");
  assert(statusEl.textContent.includes("Draft not saved:"), statusEl.textContent);

  // 3. Network error also shows truthful error state.
  fields.coverage.value = "full";
  simulateNetworkFail = true;
  fields.title.value = "Offline Edit";
  fields.title.emit("change");
  await waitFor(() => statusEl.getAttribute("data-draft-state") === "error" && statusEl.textContent.includes("Simulated offline failure"));

  // 4. Tab switch (visibilitychange -> hidden) flushes dirty edit immediately with keepalive for normal size.
  simulateNetworkFail = false;
  fields.title.value = "Flushed On Tab Switch";
  fields.title.emit("input");
  doc.visibilityState = "hidden";
  doc.emit("visibilitychange");
  await waitFor(() => statusEl.getAttribute("data-draft-state") === "saved");
  const lastCall = fetchCalls[fetchCalls.length - 1];
  assert.strictEqual(lastCall.opts.keepalive, true);

  // 5. Very large body (> 60KB encoded) omits keepalive, stashes localStorage backup on unload,
  //    and survives simulated unload cancellation by restoring and persisting on reload!
  const hugeText = "A".repeat(32000) + "😀".repeat(3000);
  fields.source_text.value = hugeText;
  fields.source_text.emit("input");
  simulateNetworkFail = true;
  win.emit("pagehide");
  const bigCall = fetchCalls[fetchCalls.length - 1];
  assert(bigCall.opts.body.length > 60000);
  assert.strictEqual(bigCall.opts.keepalive, undefined);
  assert(storageMap.has("holocron:recovery-draft:1"), "Expected synchronous localStorage backup for large unload");
  // Simulate reloading the page cleanly at the SAME serverRevision with network restored -> JS restores hugeText and saves to server!
  simulateNetworkFail = false;
  const fields2 = {
    target_url: makeField("target_url", "https://example.com/js-autosaved"),
    title: makeField("title", "Flushed On Tab Switch"),
    attribution: makeField("attribution", "JS Author"),
    coverage: makeField("coverage", "full"),
    source_text: makeField("source_text", "Old server text before huge paste"),
    note: makeField("note", "JS private note"),
  };
  const revInput2 = { value: dataRevision };
  const form2 = Object.assign(makeEmitter(), {
    getAttribute(attr) {
      if (attr === "data-draft-url") return draftPath;
      if (attr === "data-draft-revision") return dataRevision;
      if (attr === "data-item-id") return "1";
      return null;
    },
    setAttribute(attr, val) {
      if (attr === "data-draft-revision") dataRevision = String(val);
    },
    querySelector(sel) {
      if (sel === 'input[name="csrf_token"]') return csrfInput;
      if (sel === 'input[name="draft_revision"]') return revInput2;
      return null;
    },
    elements: { namedItem(name) { return fields2[name] || null; } },
  });
  const doc2 = Object.assign(makeEmitter(), {
    visibilityState: "visible",
    getElementById(id) {
      if (id === "guided-recovery-form") return form2;
      if (id === "draft-status") return statusEl;
      return null;
    },
  });
  const win2 = Object.assign(makeEmitter(), { setTimeout, clearTimeout, localStorage: localStorageMock });
  vm.runInNewContext(scriptSource, { document: doc2, window: win2, fetch: liveFetch, URLSearchParams, console });
  assert.strictEqual(fields2.source_text.value, hugeText);
  await waitFor(() => statusEl.getAttribute("data-draft-state") === "saved" && !storageMap.has("holocron:recovery-draft:1"));

  // Restore concise text for final restart readback check.
  fields2.source_text.value = "Final autosaved text before restart.";
  fields2.source_text.emit("change");
  await waitFor(() => statusEl.getAttribute("data-draft-state") === "saved" && fetchCalls[fetchCalls.length - 1].opts.body.includes("Final+autosaved+text"));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
        env = {
            "PATH": "/usr/bin:/bin",
            "TEST_BASE": self.base,
            "TEST_DRAFT_PATH": f"{item_path}/recover/draft",
            "TEST_CSRF": self.server.csrf_token,
            "TEST_AUTH": auth_header,
            "TEST_SCRIPT": js_source,
        }
        proc = subprocess.run([node, "-e", harness], env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

        # Restart server and verify the JS-flushed draft survived restart!
        self.stop_server()
        self.start_server()
        _, restored_html, _ = self.request(f"{item_path}/recover")
        for expected in (
            "https://example.com/js-autosaved",
            "Flushed On Tab Switch",
            "JS Author",
            "Final autosaved text before restart.",
            "JS private note",
        ):
            self.assertIn(expected, restored_html)

    def test_peer_review_regressions_fencing_confirm_replay_csrf_literal_and_storage_errors(self):
        import re as _re
        import sqlite3

        _, _, loc = self.request("/capture", data={"url": "https://example.com/fenced-source", "note": "Keep origin"})
        item_path = loc.removeprefix(self.base)

        # 1. Server-fenced draft revisions reject out-of-order autosaves and late saves after discard/confirm.
        s1, _, r1 = self._post_json(
            f"{item_path}/recover/draft",
            {
                "draft_revision": "0",
                "client_token": "tab-1",
                "client_seq": "2",
                "source_text": "Newer edit B arrives first and must stay persisted.",
                "coverage": "excerpt",
            },
        )
        self.assertEqual(s1, 200)
        rev_b = json.loads(r1)["revision"]

        # Delayed older edit A (seq 1 < 2, rev 0 < rev_b) must be rejected with 409 stale.
        s2, _, r2 = self._post_json(
            f"{item_path}/recover/draft",
            {
                "draft_revision": "0",
                "client_token": "tab-1",
                "client_seq": "1",
                "source_text": "Delayed older edit A must NOT overwrite B.",
                "coverage": "excerpt",
            },
        )
        self.assertEqual(s2, 409)
        self.assertTrue(json.loads(r2)["stale"])
        _, guide_doc, _ = self.request(f"{item_path}/recover")
        self.assertIn("Newer edit B arrives first", guide_doc)
        self.assertNotIn("Delayed older edit A", guide_doc)

        # Discard bumps revision tombstone; late autosave AND stale review submit cannot resurrect discarded draft.
        self.assertEqual(self.request(f"{item_path}/recover/discard", data={})[0], 200)
        s3, _, r3 = self._post_json(
            f"{item_path}/recover/draft",
            {
                "draft_revision": str(rev_b),
                "client_token": "tab-1",
                "client_seq": "3",
                "source_text": "Late autosave after discard must NOT resurrect draft.",
                "coverage": "excerpt",
            },
        )
        self.assertEqual(s3, 409)
        self.assertTrue(json.loads(r3)["stale"])
        rev_stale_status, rev_stale_html, _ = self.request(
            f"{item_path}/recover/review",
            data={
                "draft_revision": str(rev_b),
                "source_text": "Stale review submit after discard must NOT resurrect draft.",
                "coverage": "excerpt",
            },
        )
        self.assertEqual(rev_stale_status, 409)
        self.assertIn('data-draft-state="error"', rev_stale_html)
        self.assertNotIn('data-draft-dirty="1"', rev_stale_html)
        self.assertIn(f'data-draft-revision="{rev_b}"', rev_stale_html)
        self.assertNotIn('data-draft-state="saved"', rev_stale_html)
        _, guide_after_discard, _ = self.request(f"{item_path}/recover")
        self.assertNotIn("Late autosave after discard", guide_after_discard)
        self.assertNotIn("Stale review submit after discard", guide_after_discard)

        # 2. Literal 'name=csrf_token' in pasted text MUST NOT suppress real CSRF token injection!
        tricky_text = (
            'Documentation example: name=csrf_token and name="csrf_token" and '
            '<input type="hidden" name="csrf_token" value="spoofed"> inside source text.'
        )
        status, review_html, _ = self.request(
            f"{item_path}/recover/review",
            data={
                "target_url": "",
                "title": "CSRF name=csrf_token Doc",
                "attribution": "Author name=csrf_token",
                "coverage": "full",
                "source_text": tricky_text,
                "note": "Private note with name=csrf_token",
            },
        )
        self.assertEqual(status, 200)
        expected_csrf = f'<input type="hidden" name="csrf_token" value="{self.server.csrf_token}">'
        self.assertIn(expected_csrf, review_html)
        _, guide_with_tricky, _ = self.request(f"{item_path}/recover")
        self.assertIn(expected_csrf, guide_with_tricky)

        # Extract confirm_token A from rendered review form and confirm Text A.
        m_a = _re.search(r'name="confirm_token" value="([^"]+)"', review_html)
        self.assertIsNotNone(m_a)
        token_a = m_a.group(1)
        confirm_a = {
            "confirm_token": token_a,
            "target_url": "",
            "title": "CSRF name=csrf_token Doc",
            "attribution": "Author name=csrf_token",
            "coverage": "full",
            "source_text": tricky_text,
            "note": "Private note with name=csrf_token",
        }
        status, after_a, _ = self.request(f"{item_path}/recover/confirm", data=confirm_a)
        self.assertEqual(status, 200)
        self.assertIn("CSRF name=csrf_token Doc", after_a)

        # Late autosave after same-source completion also fenced out (cannot resurrect draft).
        stale_post_confirm, _, _ = self._post_json(
            f"{item_path}/recover/draft",
            {
                "draft_revision": str(rev_b + 1),
                "client_token": "tab-2",
                "client_seq": "1",
                "source_text": "Stale autosave after confirmation.",
                "coverage": "excerpt",
            },
        )
        self.assertEqual(stale_post_confirm, 409)

        # 3. Confirm corrected Text B, then replay original confirmation A (with token_a):
        #    MUST NOT create a 3rd version or restore obsolete Text A!
        status, review_b, _ = self.request(
            f"{item_path}/recover/review",
            data={
                "target_url": "",
                "title": "Corrected Version B",
                "attribution": "Author B",
                "coverage": "full",
                "source_text": "Corrected text B supersedes version A and must remain the latest version.",
                "note": "Updated note B",
            },
        )
        self.assertEqual(status, 200)
        m_b = _re.search(r'name="confirm_token" value="([^"]+)"', review_b)
        self.assertIsNotNone(m_b)
        token_b = m_b.group(1)
        self.assertNotEqual(token_b, token_a)
        self.assertEqual(self.request(f"{item_path}/recover/confirm", data={"confirm_token": token_b})[0], 200)

        with app.connect(self.database) as conn:
            versions_before_replay = conn.execute("SELECT COUNT(*) FROM source_versions WHERE item_id = 1").fetchone()[0]
        self.assertEqual(versions_before_replay, 2)

        # Replay Confirmation A -> must be a no-op returning item #1, leaving Version B current!
        status, after_replay, replay_loc = self.request(f"{item_path}/recover/confirm", data=confirm_a)
        self.assertEqual(status, 200)
        self.assertEqual(replay_loc.removeprefix(self.base), item_path)
        self.assertIn("Corrected Version B", after_replay)
        with app.connect(self.database) as conn:
            versions_after_replay = conn.execute("SELECT COUNT(*) FROM source_versions WHERE item_id = 1").fetchone()[0]
            latest_title = conn.execute(
                "SELECT title FROM source_versions WHERE item_id = 1 ORDER BY id DESC LIMIT 1"
            ).fetchone()[0]
        self.assertEqual(versions_after_replay, 2)
        self.assertEqual(latest_title, "Corrected Version B")

        # 3b. Open review for active draft C, edit active draft to D and open review D BEFORE confirming either,
        #     then confirm C followed by D: distinct reviewed payloads must have distinct tokens so D is retained!
        status, review_c, _ = self.request(
            f"{item_path}/recover/review",
            data={
                "target_url": "",
                "title": "Pre-confirm Version C",
                "attribution": "Author C",
                "coverage": "full",
                "source_text": "Active draft C opened for review before editing to D.",
                "note": "Note C",
            },
        )
        self.assertEqual(status, 200)
        token_c = _re.search(r'name="confirm_token" value="([^"]+)"', review_c).group(1)
        status, review_d, _ = self.request(
            f"{item_path}/recover/review",
            data={
                "target_url": "",
                "title": "Pre-confirm Version D",
                "attribution": "Author D",
                "coverage": "full",
                "source_text": "Edited active draft D opened for review before confirming C or D.",
                "note": "Note D",
            },
        )
        self.assertEqual(status, 200)
        token_d = _re.search(r'name="confirm_token" value="([^"]+)"', review_d).group(1)
        self.assertNotEqual(token_c, token_d)
        self.assertEqual(
            self.request(
                f"{item_path}/recover/confirm",
                data={
                    "confirm_token": token_c,
                    "target_url": "",
                    "title": "Pre-confirm Version C",
                    "attribution": "Author C",
                    "coverage": "full",
                    "source_text": "Active draft C opened for review before editing to D.",
                    "note": "Note C",
                },
            )[0],
            200,
        )
        status, after_d, _ = self.request(
            f"{item_path}/recover/confirm",
            data={
                "confirm_token": token_d,
                "target_url": "",
                "title": "Pre-confirm Version D",
                "attribution": "Author D",
                "coverage": "full",
                "source_text": "Edited active draft D opened for review before confirming C or D.",
                "note": "Note D",
            },
        )
        self.assertEqual(status, 200)
        self.assertIn("Pre-confirm Version D", after_d)
        with app.connect(self.database) as conn:
            self.assertEqual(
                conn.execute("SELECT title FROM source_versions WHERE item_id = 1 ORDER BY id DESC LIMIT 1").fetchone()[0],
                "Pre-confirm Version D",
            )

        # 4. Storage failures during draft, review, confirm, and discard return actionable HTTP 500 HTML (no disconnect),
        #    mark unsaved inputs truthfully (not "saved"), and preserve submitted inputs + revision even if DB reads also fail.
        _, _, saved_raw_4 = self._post_json(
            f"{item_path}/recover/draft",
            {
                "source_text": "Saved draft that must survive simulated storage failure during submit.",
                "coverage": "excerpt",
            },
        )
        rev_4 = json.loads(saved_raw_4)["revision"]
        self.assertGreater(rev_4, 0)
        with mock.patch("holocron.recovery.commit_recovery", side_effect=sqlite3.OperationalError("database is locked")):
            status, html_500, _ = self.request(f"{item_path}/recover/confirm", data={})
            self.assertEqual(status, 500)
            self.assertIn('role="alert"', html_500)
            self.assertIn("local storage error", html_500)
        with mock.patch("holocron.recovery.save_validated_review_draft", side_effect=sqlite3.OperationalError("disk full")):
            stale_rev = rev_4 - 1
            status, html_500, _ = self.request(
                f"{item_path}/recover/review",
                data={
                    "draft_revision": str(stale_rev),
                    "source_text": "Input kept in form on 500 storage error.",
                    "coverage": "excerpt",
                },
            )
            self.assertEqual(status, 500)
            self.assertIn('role="alert"', html_500)
            self.assertIn("Input kept in form on 500 storage error.", html_500)
            self.assertIn('data-draft-state="error"', html_500)
            self.assertIn('data-draft-dirty="1"', html_500)
            self.assertIn(f'data-draft-revision="{stale_rev}"', html_500)
            self.assertNotIn('data-draft-state="saved"', html_500)
        # Even when DB reads ALSO fail during a storage outage, the static fallback preserves submitted inputs AND draft_revision.
        with (
            mock.patch("holocron.recovery.save_draft", side_effect=OSError("io error")),
            mock.patch("holocron.recovery_ui.render_guide", side_effect=sqlite3.OperationalError("db unavailable")),
        ):
            status, html_500, _ = self.request(
                f"{item_path}/recover/draft",
                data={
                    "draft_revision": str(rev_4),
                    "source_text": "Fallback preserves submitted text during total DB outage.",
                    "coverage": "excerpt",
                },
            )
            self.assertEqual(status, 500)
            self.assertIn('role="alert"', html_500)
            self.assertIn("Fallback preserves submitted text during total DB outage.", html_500)
            self.assertIn('data-draft-dirty="1"', html_500)
            self.assertIn(f'data-draft-revision="{rev_4}"', html_500)
            self.assertIn(f'name="draft_revision" value="{rev_4}"', html_500)
        with mock.patch("holocron.recovery.discard_draft", side_effect=sqlite3.OperationalError("locked")):
            status, html_500, _ = self.request(f"{item_path}/recover/discard", data={})
            self.assertEqual(status, 500)
            self.assertIn('role="alert"', html_500)
        # Previously saved draft is still intact after all simulated storage failures!
        _, intact_guide, _ = self.request(f"{item_path}/recover")
        self.assertIn("Saved draft that must survive simulated storage failure", intact_guide)

    def test_invalid_submission_then_concurrent_save_then_resubmit_conflicts_409(self):
        import re as _re

        _, _, loc = self.request("/capture", data={"url": "https://x.com/race/status/45", "note": "Keep origin"})
        item_path = loc.removeprefix(self.base)
        item_id = int(item_path.rsplit("/", 1)[1])

        # Seed initial draft so guide starts at revision R >= 1.
        s0, _, r0 = self._post_json(
            f"{item_path}/recover/draft",
            {
                "draft_revision": "0",
                "target_url": "https://example.com/initial",
                "title": "Initial Title",
                "attribution": "Initial Author",
                "coverage": "excerpt",
                "source_text": "Initial draft text saved before tab conflict.",
                "note": "Initial note",
            },
        )
        self.assertEqual(s0, 200)
        rev_r = json.loads(r0)["revision"]
        self.assertGreaterEqual(rev_r, 1)

        # Load guide page at revision R and verify form carries R.
        status, guide_html, _ = self.request(f"{item_path}/recover")
        self.assertEqual(status, 200)
        rev_match = _re.search(r'<input type="hidden" name="draft_revision" value="(\d+)">', guide_html)
        self.assertIsNotNone(rev_match)
        self.assertEqual(int(rev_match.group(1)), rev_r)

        # Invalid submission carrying draft_revision=R -> 400 preserves submitted values AND draft_revision=R.
        bad_payload = {
            "draft_revision": str(rev_r),
            "target_url": "http://127.0.0.1/private-bad",
            "title": "Edited In Tab 1",
            "attribution": "Tab 1 Author",
            "coverage": "excerpt",
            "source_text": "Tab 1 edited text preserved across validation error.",
            "note": "Tab 1 private note",
        }
        err_status, err_html, _ = self.request(f"{item_path}/recover/review", data=bad_payload)
        self.assertEqual(err_status, 400)
        self.assertIn('role="alert"', err_html)
        for expected in (
            "http://127.0.0.1/private-bad",
            "Edited In Tab 1",
            "Tab 1 Author",
            "Tab 1 edited text preserved across validation error.",
            "Tab 1 private note",
            f'data-draft-revision="{rev_r}"',
            f'<input type="hidden" name="draft_revision" value="{rev_r}">',
        ):
            self.assertIn(expected, err_html)

        # Extract the carried revision from the 400 error page (simulating user editing directly on that page).
        err_rev_match = _re.search(r'<input type="hidden" name="draft_revision" value="(\d+)">', err_html)
        self.assertIsNotNone(err_rev_match)
        carried_rev = err_rev_match.group(1)
        self.assertEqual(carried_rev, str(rev_r))

        # Another tab saves a newer valid draft (advancing revision to R+1).
        tab2_text = "Newer valid draft saved in tab 2 that must not be overwritten."
        s2, _, r2 = self._post_json(
            f"{item_path}/recover/draft",
            {
                "draft_revision": str(rev_r),
                "client_token": "tab-2",
                "client_seq": "1",
                "target_url": "https://example.com/tab-2-winner",
                "title": "Tab 2 Winner",
                "attribution": "Tab 2 Author",
                "coverage": "full",
                "source_text": tab2_text,
                "note": "Tab 2 note",
            },
        )
        self.assertEqual(s2, 200)
        rev_next = json.loads(r2)["revision"]
        self.assertEqual(rev_next, rev_r + 1)

        # Resubmit corrected form from the original 400 error page carrying draft_revision=R -> 409 stale conflict.
        corrected_payload = dict(bad_payload)
        corrected_payload["draft_revision"] = carried_rev
        corrected_payload["target_url"] = "https://example.com/tab-1-corrected"
        conflict_status, conflict_html, _ = self.request(f"{item_path}/recover/review", data=corrected_payload)
        self.assertEqual(conflict_status, 409)
        self.assertIn('data-draft-state="error"', conflict_html)
        self.assertIn("out of date", conflict_html.lower())
        self.assertIn(f'name="draft_revision" value="{rev_r}"', conflict_html)

        # Database retains tab 2's newer saved draft (R+1), not overwritten by tab 1.
        from holocron import recovery as recovery_mod
        with app.connect(self.database) as conn:
            saved_draft = recovery_mod.get_draft(conn, item_id)
        self.assertIsNotNone(saved_draft)
        self.assertEqual(saved_draft["revision"], rev_next)
        self.assertEqual(saved_draft["target_url"], "https://example.com/tab-2-winner")
        self.assertEqual(saved_draft["title"], "Tab 2 Winner")
        self.assertEqual(saved_draft["source_text"], tab2_text)

        # Repeated confirmation stays idempotent and discard removes draft safely without deleting original capture.
        review_status, review_html, _ = self.request(
            f"{item_path}/recover/review",
            data={
                "draft_revision": str(rev_next),
                "target_url": saved_draft["target_url"],
                "title": saved_draft["title"],
                "attribution": saved_draft["attribution"],
                "coverage": saved_draft["coverage"],
                "source_text": saved_draft["source_text"],
                "note": saved_draft["note"],
            },
        )
        self.assertEqual(review_status, 200)
        token = _re.search(r'name="confirm_token" value="([^"]+)"', review_html).group(1)
        c1_status, _, c1_loc = self.request(f"{item_path}/recover/confirm", data={"confirm_token": token})
        c2_status, _, c2_loc = self.request(f"{item_path}/recover/confirm", data={"confirm_token": token})
        self.assertEqual(c1_status, 200)
        self.assertEqual(c2_status, 200)
        self.assertEqual(c1_loc, c2_loc)
        target_id = int(c1_loc.rsplit("/", 1)[1])
        with app.connect(self.database) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_versions WHERE item_id = ?", (target_id,)).fetchone()[0], 1)

        # Discard on a fresh draft leaves original capture intact.
        _, _, d_loc = self.request("/capture", data={"url": "https://x.com/race/status/46", "note": "Keep discard origin"})
        d_path = d_loc.removeprefix(self.base)
        self.assertEqual(self._post_json(f"{d_path}/recover/draft", {"source_text": "Temp draft to discard."})[0], 200)
        discard_status, discard_html, discard_loc = self.request(f"{d_path}/recover/discard", data={})
        self.assertEqual(discard_status, 200)
        self.assertEqual(discard_loc.removeprefix(self.base), d_path)
        self.assertIn("Keep discard origin", discard_html)
        with app.connect(self.database) as conn:
            d_id = int(d_path.rsplit("/", 1)[1])
            self.assertIsNone(recovery_mod.get_draft(conn, d_id))

    def test_recovery_body_errors_preserve_status_and_content_type(self):
        import base64

        _, _, loc = self.request("/capture", data={"url": "https://x.com/body/status/45"})
        item_path = loc.removeprefix(self.base)
        auth = "Basic " + base64.b64encode(b"owner:test-secret").decode("ascii")

        def raw_send(path, body_bytes, *, accept=None):
            conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
            headers = {
                "Authorization": auth,
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": self.base,
                "Sec-Fetch-Site": "same-origin",
            }
            if accept:
                headers["Accept"] = accept
            try:
                conn.request("POST", path, body=body_bytes, headers=headers)
                resp = conn.getresponse()
                return resp.status, dict(resp.getheaders()), resp.read().decode("utf-8", errors="replace")
            finally:
                conn.close()

        # Invalid UTF-8 on draft JSON -> 400 JSON with saved=false
        st, hdrs, raw = raw_send(f"{item_path}/recover/draft", b"\xff\xfe", accept="application/json")
        self.assertEqual(st, 400)
        self.assertEqual(hdrs.get("Content-Security-Policy"), "default-src 'none'")
        self.assertFalse(json.loads(raw)["saved"])

        # Malformed query string on smart JSON -> 400 JSON with ok=false
        st, hdrs, raw = raw_send(f"{item_path}/recover/smart", b"badpair_no_equals", accept="application/json")
        self.assertEqual(st, 400)
        self.assertEqual(hdrs.get("Content-Security-Policy"), "default-src 'none'")
        self.assertFalse(json.loads(raw)["ok"])

        # Malformed query string on review HTML -> 400 guide HTML with alert
        st, _, html_doc = raw_send(f"{item_path}/recover/review", b"badpair_no_equals")
        self.assertEqual(st, 400)
        self.assertIn('role="alert"', html_doc)

        # Oversized discard body -> 400 Invalid capture HTML (discard uses 65536 limit)
        st, _, html_doc = raw_send(f"{item_path}/recover/discard", b"a=" + b"x" * 70000)
        self.assertEqual(st, 400)
        self.assertIn("Invalid capture", html_doc)
        self.assertIn("Form is too large.", html_doc)

        # Oversized-beyond-64KB but valid-sized draft body still succeeds (uses large text limit)
        big_text = "x" * 70000  # rejected by draft validation (>40k chars), NOT by 64KB body cap
        st, _, raw = raw_send(
            f"{item_path}/recover/draft",
            urlencode({"csrf_token": self.server.csrf_token, "source_text": big_text}).encode("utf-8"),
            accept="application/json",
        )
        self.assertEqual(st, 400)
        self.assertNotIn("Form is too large.", json.loads(raw)["error"])


class GuidedRecoveryRetentionCharacterizationTest(unittest.TestCase):
    """Isolated SQLite characterization tests for guided recovery retention policy (#46)."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from holocron import db
        self._tmp = tempfile.TemporaryDirectory()
        self.database = Path(self._tmp.name) / "holocron.sqlite3"
        db.initialize(self.database)

    def tearDown(self):
        self._tmp.cleanup()

    def _seed_item_with_version(
        self,
        *,
        url="https://publisher.example/article",
        text="Fetched article body text for guided recovery reuse checks.",
        title="Fetched Title",
        publisher="Example Press",
        coverage="full",
        provenance="fetched",
        with_completed_analysis=False,
        failure_count=0,
    ):
        import hashlib
        from datetime import datetime, timezone
        from holocron import db, source_versions

        now = datetime.now(timezone.utc).isoformat()
        passages = [p.strip() for p in text.split("\n") if p.strip()]
        fp = hashlib.sha256("\n".join(passages).encode()).hexdigest()
        with db.connect(self.database) as conn:
            conn.execute("BEGIN IMMEDIATE")
            item_id = conn.execute(
                "INSERT INTO source_items (canonical_url, original_url, status, created_at) VALUES (?, ?, 'needs_owner_action', ?)",
                (url, url, now),
            ).lastrowid
            job_id = conn.execute(
                "INSERT INTO jobs (item_id, status, created_at, acquisition_scope, last_error, retry_at) "
                "VALUES (?, 'needs_owner_action', ?, 'personal', 'blocked error', '2099-01-01T00:00:00+00:00')",
                (item_id, now),
            ).lastrowid
            version_id = source_versions.append_version(
                conn,
                item_id,
                previous_version_id=None,
                content_fingerprint=fp,
                title=title,
                publisher=publisher,
                published_at=None,
                observed_at=now,
                extraction_version="fetched-v1" if provenance == "fetched" else "owner-supplied-v1",
                coverage=coverage,
                provenance=provenance,
                passages=passages,
            )
            if with_completed_analysis:
                analysis_id = conn.execute(
                    "INSERT INTO analyses (version_id, brief_summary, detailed_summary, model, prompt_version, created_at) "
                    "VALUES (?, 'Brief', 'Detailed', 'fixture-model', 'v1', ?)",
                    (version_id, now),
                ).lastrowid
                conn.execute(
                    "INSERT INTO proposals (analysis_id, topic, body, claims, findings, status) "
                    "VALUES (?, 'Topic', 'Contribution', '[]', '[]', 'pending')",
                    (analysis_id,),
                )
            if failure_count:
                conn.execute(
                    "INSERT INTO automatic_failures (job_id, failures) VALUES (?, ?)",
                    (job_id, failure_count),
                )
        return item_id, version_id, job_id

    def _versions(self, item_id):
        from holocron import db
        with db.connect(self.database) as conn:
            return conn.execute(
                "SELECT id, fingerprint, content_fingerprint, title, publisher, coverage, provenance "
                "FROM source_versions WHERE item_id = ? ORDER BY id",
                (item_id,),
            ).fetchall()

    def test_compatible_fetched_preview_is_write_free_and_reuses_fetched_version(self):
        from holocron import db, recovery
        text = "Fetched article body text for guided recovery reuse checks."
        item_id, fetched_vid, job_id = self._seed_item_with_version(
            text=text,
            title="Fetched Title",
            publisher="Example Press",
            coverage="full",
            provenance="fetched",
            with_completed_analysis=True,
            failure_count=2,
        )

        # Preview with omitted attribution must be write-free and plan reuse of fetched version.
        with db.connect(self.database) as conn:
            plan = recovery.plan_recovery(conn, item_id, source_text=text, coverage="full")
            self.assertEqual(plan["version_plan"]["reused_version_id"], fetched_vid)
            self.assertTrue(plan["version_plan"]["reused_analysis"])
            self.assertEqual(plan["version_plan"]["resolved_title"], "Fetched Title")
            self.assertEqual(plan["version_plan"]["resolved_publisher"], "Example Press")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_versions").fetchone()[0], 1)

        # Commit reuses fetched version preserving provenance, marks proposed, clears failures.
        result_id = recovery.commit_recovery(
            self.database,
            item_id,
            source_text=text,
            coverage="full",
            note="PRIVATE-RECOVERY-NOTE",
            confirm_token="tok-reuse-fetched",
        )
        self.assertEqual(result_id, item_id)
        versions = self._versions(item_id)
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0][0], fetched_vid)
        self.assertEqual(versions[0][3], "Fetched Title")
        self.assertEqual(versions[0][4], "Example Press")
        self.assertEqual(versions[0][6], "fetched")

        with db.connect(self.database) as conn:
            item_status = conn.execute("SELECT status FROM source_items WHERE id = ?", (item_id,)).fetchone()[0]
            job = conn.execute("SELECT status, last_error, retry_at FROM jobs WHERE id = ?", (job_id,)).fetchone()
            failures = conn.execute("SELECT failures FROM automatic_failures WHERE job_id = ?", (job_id,)).fetchone()
            passages = [r[0] for r in conn.execute("SELECT text FROM passages WHERE version_id = ?", (fetched_vid,))]
            notes = [r[0] for r in conn.execute("SELECT note FROM captures WHERE item_id = ?", (item_id,))]
        self.assertEqual(item_status, "proposed")
        self.assertEqual(job, ("proposed", None, None))
        self.assertIsNone(failures)
        self.assertEqual(notes, ["PRIVATE-RECOVERY-NOTE"])
        for p in passages:
            self.assertNotIn("PRIVATE-RECOVERY-NOTE", p)

        # Matching explicit fetched publisher also reuses fetched version.
        with db.connect(self.database) as conn:
            plan_match = recovery.plan_recovery(
                conn, item_id, source_text=text, coverage="full", attribution="Example Press"
            )
            self.assertEqual(plan_match["version_plan"]["reused_version_id"], fetched_vid)

        # Incompatible explicit attribution appends a new owner-supplied version.
        recovery.commit_recovery(
            self.database,
            item_id,
            source_text=text,
            coverage="full",
            attribution="Different Attribution",
            confirm_token="tok-diff-attr",
        )
        versions = self._versions(item_id)
        self.assertEqual(len(versions), 2)
        self.assertEqual(versions[1][4], "Owner-supplied (Different Attribution)")
        self.assertEqual(versions[1][6], "owner-supplied")

    def test_compatible_policy_reuses_owner_supplied_when_attribution_omitted_and_handles_changes(self):
        from holocron import db, recovery
        text = "Owner supplied text retained with Alice attribution."
        item_id, orig_vid, _ = self._seed_item_with_version(
            text=text,
            title="Alice Title",
            publisher="Owner-supplied (Alice)",
            coverage="full",
            provenance="owner-supplied",
        )

        # Unlike direct paste, guided recovery reuses compatible owner-supplied version when attribution omitted.
        with db.connect(self.database) as conn:
            plan = recovery.plan_recovery(conn, item_id, source_text=text, coverage="full")
            self.assertEqual(plan["version_plan"]["reused_version_id"], orig_vid)
            self.assertEqual(plan["version_plan"]["resolved_publisher"], "Owner-supplied (Alice)")

        # Explicit title change appends a new version and queues waiting work.
        recovery.commit_recovery(
            self.database,
            item_id,
            source_text=text,
            coverage="full",
            title="New Explicit Title",
            confirm_token="tok-new-title",
        )
        # Changing coverage appends a new version.
        recovery.commit_recovery(
            self.database,
            item_id,
            source_text=text,
            coverage="excerpt",
            title="New Explicit Title",
            confirm_token="tok-new-cov",
        )
        # Returning to earlier text A -> B -> A appends a new historical version with new revision fingerprint.
        text_b = "Intermediate replacement text for revision history test."
        recovery.commit_recovery(
            self.database,
            item_id,
            source_text=text_b,
            coverage="full",
            title="Version B",
            confirm_token="tok-b",
        )
        recovery.commit_recovery(
            self.database,
            item_id,
            source_text=text,
            coverage="full",
            title="Alice Title",
            attribution="Alice",
            confirm_token="tok-a-again",
        )
        versions = self._versions(item_id)
        self.assertEqual(len(versions), 5)
        self.assertEqual(versions[0][2], versions[4][2])
        self.assertNotEqual(versions[0][1], versions[4][1])
        self.assertEqual(versions[4][6], "owner-supplied")
        with db.connect(self.database) as conn:
            job_status = conn.execute("SELECT status FROM jobs WHERE item_id = ?", (item_id,)).fetchone()[0]
            item_status = conn.execute("SELECT status FROM source_items WHERE id = ?", (item_id,)).fetchone()[0]
        self.assertEqual(job_status, "waiting")
        self.assertEqual(item_status, "waiting_for_inference")

        # Replay of earlier confirmation token returns original item without creating new version.
        replayed = recovery.commit_recovery(
            self.database, item_id, confirm_token="tok-b"
        )
        self.assertEqual(replayed, item_id)
        self.assertEqual(len(self._versions(item_id)), 5)

    def test_active_lease_on_target_rejects_commit_and_rolls_back(self):
        from holocron import db, recovery
        origin_id, _, _ = self._seed_item_with_version(
            url="https://x.example/origin",
            text="Origin placeholder text before linking.",
            provenance="owner-supplied",
        )
        target_id, target_vid, _ = self._seed_item_with_version(
            url="https://publisher.example/target",
            text="Target text locked by active worker lease.",
            provenance="fetched",
        )
        recovery.save_draft(
            self.database,
            origin_id,
            target_url="https://publisher.example/target",
            source_text="Supplied text targeting a leased source item.",
            coverage="full",
            note="Must stay in draft",
        )
        with db.connect(self.database) as conn:
            conn.execute(
                "UPDATE jobs SET status = 'running', lease_until = '2099-01-01T00:00:00+00:00', claim_token = 'tok' "
                "WHERE item_id = ?",
                (target_id,),
            )
        with self.assertRaisesRegex(ValueError, "Target source is currently processing"):
            recovery.commit_recovery(self.database, origin_id)
        self.assertEqual(len(self._versions(target_id)), 1)
        self.assertEqual(self._versions(target_id)[0][0], target_vid)
        with db.connect(self.database) as conn:
            self.assertIsNotNone(recovery.get_draft(conn, origin_id))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_associations").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()

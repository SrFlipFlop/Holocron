"""Unit and HTTP tests for Issue #100 (S2: 3-column Wikipedia Reader)."""
import base64
import hashlib
import json
import re
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import test_capture
from holocron import db, review

CLOCK = "2026-12-30T10:00:00+00:00"


class WikiReaderTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def _raw_post(self, path, data, *, accept="application/json", live=True, csrf=True, password="test-secret", origin=None):
        fields = dict(data)
        if csrf:
            fields["csrf_token"] = self.server.csrf_token
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": accept,
            "Origin": origin or self.base,
        }
        if live:
            headers["X-Holocron-Live"] = "1"
        if password is not None:
            cred = base64.b64encode(f"owner:{password}".encode()).decode()
            headers["Authorization"] = f"Basic {cred}"
        req = Request(self.base + path, data=urlencode(fields).encode("utf-8"), headers=headers, method="POST")
        try:
            with urlopen(req) as resp:
                return resp.status, dict(resp.headers), resp.read().decode("utf-8")
        except HTTPError as err:
            return err.code, dict(err.headers), err.read().decode("utf-8")

    def _seed_rich_item(
        self,
        slug="wiki-main",
        title="Wiki Prism Architecture",
        *,
        coverage="truncated",
        topic="Knowledge Systems",
        note="Initial <private> note",
        with_claims=True,
    ):
        url = f"https://example.org/{slug}"
        p1 = "Deterministic local ratings preserve owner corrections separately from generated scores."
        p2 = "Citation links connect claims directly back to retained source passages."
        content = hashlib.sha256(f"{slug}:{p1}\n{p2}".encode()).hexdigest()
        with db.connect(self.database) as conn:
            item_id = conn.execute(
                "INSERT INTO source_items(canonical_url, original_url, status, created_at) VALUES (?,?,?,?)",
                (url, url, "proposed", CLOCK),
            ).lastrowid
            conn.execute(
                "INSERT INTO captures(item_id, original_url, note, provenance, captured_at) VALUES (?,?,?,?,?)",
                (item_id, url, note, "manual capture", CLOCK),
            )
            vid = conn.execute(
                "INSERT INTO source_versions(item_id, title, publisher, published_at, observed_at, "
                "fingerprint, extraction_version, content_fingerprint, coverage) VALUES (?,?,?,?,?,?,?,?,?)",
                (item_id, title, "Example Lab", "2026-12-01", CLOCK, f"{content}:{item_id}", "v1", content, coverage),
            ).lastrowid
            conn.execute("INSERT INTO passages(version_id, ordinal, text) VALUES (?,?,?)", (vid, 1, p1))
            conn.execute("INSERT INTO passages(version_id, ordinal, text) VALUES (?,?,?)", (vid, 2, p2))
            aid = conn.execute(
                "INSERT INTO analyses(version_id, brief_summary, detailed_summary, model, prompt_version, created_at, explanation_depth) "
                "VALUES (?,?,?,?,?,?,?)",
                (vid, f"Brief summary for {title}.", f"Detailed explanation for {title}.", "fixture", "v1", CLOCK, "fuller"),
            ).lastrowid
            conn.execute(
                "INSERT INTO takeaways(analysis_id, ordinal, kind, text) VALUES (?,?,?,?)",
                (aid, 1, "claim", "Owner corrections are stored independently."),
            )
            conn.execute(
                "INSERT INTO takeaways(analysis_id, ordinal, kind, text) VALUES (?,?,?,?)",
                (aid, 2, "interpretation", "Calm reading beats cramped cards."),
            )
            conn.execute(
                "INSERT INTO takeaways(analysis_id, ordinal, kind, text) VALUES (?,?,?,?)",
                (aid, 3, "application", "Use inline citation jumps for verification."),
            )
            if with_claims:
                conn.execute(
                    "INSERT INTO claims(analysis_id, text, passage_ordinal, supported) VALUES (?,?,?,?)",
                    (aid, "Ratings separate owner edits from generated scores.", 1, 1),
                )
                conn.execute(
                    "INSERT INTO claims(analysis_id, text, passage_ordinal, supported) VALUES (?,?,?,?)",
                    (aid, "Citations link straight to retained passages.", 2, 1),
                )
                conn.execute(
                    "INSERT INTO claims(analysis_id, text, passage_ordinal, supported) VALUES (?,?,?,?)",
                    (aid, "Unverified claim with no retained passage.", 99, 0),
                )
            pid = conn.execute(
                "INSERT INTO proposals(analysis_id, topic, body, claims, findings, status) "
                "VALUES (?,?,?,?,?,?)",
                (aid, topic, "Proposed body", "[]", "[]", "pending"),
            ).lastrowid
        return item_id, vid, aid, pid

    def test_three_column_reader_structure_citations_coverage_and_see_also(self):
        main_id, vid, _aid, _pid = self._seed_rich_item()
        peer_id, _pvid, _paid, ppid = self._seed_rich_item(
            slug="wiki-peer",
            title="Peer Knowledge Paper",
            coverage="full",
            topic="Knowledge Systems",
            note="Peer private note",
        )
        # Accept peer proposal to create a reviewed page, and link main item via topic membership
        with db.connect(self.database) as conn:
            conn.execute(
                "INSERT INTO social_post_contexts(item_id, platform, author, title, commentary, "
                "commentary_coverage, observed_at, resolution_state, context_kind) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (main_id, "Intermediary Digest", "", "Digest Entry", "Digest excerpt text.", "full", CLOCK, "resolved", "intermediary"),
            )
            origin_id = conn.execute(
                "INSERT INTO source_items(canonical_url, original_url, status, created_at) VALUES (?,?,?,?)",
                ("https://digest.example/post/1", "https://digest.example/post/1", "resolved", CLOCK),
            ).lastrowid
            conn.execute(
                "INSERT INTO social_post_contexts(item_id, platform, author, title, commentary, "
                "commentary_coverage, observed_at, resolution_state, context_kind) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (origin_id, "Digest Blog", "", "Summary of Wiki Prism", "INTERMEDIARY-EXCERPT-TEXT", "full", CLOCK, "resolved", "intermediary"),
            )
            conn.execute(
                "INSERT INTO source_associations(origin_item_id, target_item_id, relation, note, created_at) "
                "VALUES (?,?,?,?,?)",
                (origin_id, main_id, "intermediary_source_resolution", "", CLOCK),
            )
            # Duplicate convergence origin
            dup_id = conn.execute(
                "INSERT INTO source_items(canonical_url, original_url, status, created_at) VALUES (?,?,?,?)",
                ("https://example.org/dup-copy", "https://example.org/dup-copy", "resolved", CLOCK),
            ).lastrowid
            conn.execute(
                "INSERT INTO source_associations(origin_item_id, target_item_id, relation, note, created_at) "
                "VALUES (?,?,?,?,?)",
                (dup_id, main_id, "duplicate_convergence", "Matched canonical URL", CLOCK),
            )
            conn.execute(
                "INSERT INTO duplicate_convergences(secondary_item_id, primary_item_id, mode, confidence, reason, prior_item_status, converged_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (dup_id, main_id, "manual", "deterministic", "Matched canonical URL", "proposed", CLOCK),
            )
            # Reviewed page citing main item
            kp_id = conn.execute("INSERT INTO knowledge_pages(topic) VALUES (?)", ("Knowledge Systems",)).lastrowid
            conn.execute(
                "INSERT INTO page_versions(page_id, proposal_id, body, citations, human_edited, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (kp_id, ppid, "Reviewed synthesis.", json.dumps([{"version": vid, "passage": 1, "text": "Supported link claim."}]), 0, CLOCK),
            )

        status, body, _ = self.request(f"/items/{main_id}")
        self.assertEqual(status, 200)
        # 3-column Wiki Prism landmarks
        self.assertIn('class="wr-toc"', body)
        self.assertIn('class="wr-mob-toc"', body)
        self.assertIn('class="hr-paper wr-article"', body)
        self.assertIn('class="hr-side wr-infobox"', body)
        for anchor in ("#overview", "#takeaways", "#detailed-explanation", "#claims-citations", "#original-source", "#see-also", "#personal-note", "#ratings"):
            self.assertIn(f'href="{anchor}"', body)

        # Typed takeaways
        self.assertIn('wr-takeaway-kind is-claim', body)
        self.assertIn('wr-takeaway-kind is-interpretation', body)
        self.assertIn('wr-takeaway-kind is-application', body)

        # Coverage boundary warning
        self.assertIn('wr-coverage-warning', body)
        self.assertIn('40,000-character extraction limit', body)

        # Inline [N] citations + Return to claim + Unsupported badge
        self.assertIn('id="claim-1"', body)
        self.assertIn('data-cite-return="claim-1"', body)
        self.assertIn('[1]', body)
        self.assertIn('data-return-claim="claim-1"', body)
        self.assertIn('↩ Return to claim', body)
        self.assertIn('class="wr-unsupported-badge"', body)
        self.assertIn('Unsupported: passage missing', body)

        # Discovery context (#107) & undo + duplicate convergence (#108) & split
        self.assertIn('INTERMEDIARY-EXCERPT-TEXT', body)
        self.assertIn(f'/items/{origin_id}/undo-intermediary', body)
        self.assertIn(f'/items/{dup_id}/split', body)

        # See Also with Suggested and Source-supported badges
        self.assertIn('id="see-also"', body)
        self.assertIn('wr-rel-badge is-suggested', body)
        self.assertIn('Suggested', body)
        self.assertIn('Peer Knowledge Paper', body)
        self.assertIn('wr-rel-badge is-supported', body)
        self.assertIn('Source-supported', body)

        # Personal note form is OUTSIDE data-live-region="item-notes"
        notes_part = body.split('data-live-region="item-notes"', 1)[1].split('<form class="wr-note-form"', 1)[0]
        self.assertTrue(notes_part.rstrip().endswith('</div>'))
        self.assertIn('Initial &lt;private&gt; note', notes_part)
        self.assertIn(f'action="/items/{main_id}/notes"', body)
        self.assertNotIn('personal-note-input', notes_part)

        # Infobox rating sliders
        self.assertIn('data-wr-infobox-ratings', body)
        for dim in ("quality", "novelty", "alignment", "usefulness"):
            self.assertIn(f'data-rating-slider-form="{dim}"', body)
            self.assertIn(f'data-rating-clear-form="{dim}"', body)

        # Loads workspace-reader.js with zero inline scripts
        self.assertIn('<script src="/assets/workspace-reader.js" defer></script>', body)
        self.assertNotRegex(body, r"<script\b(?![^>]*\bsrc=)[^>]*>")

        # Zero innerHTML in workspace_reader.js
        _, js_body, _ = self.request("/assets/workspace-reader.js")
        self.assertNotIn("innerHTML", js_body)

    def test_rating_slider_json_save_clear_auth_csrf_and_html_fallback(self):
        item_id, _vid, _aid, _pid = self._seed_rich_item()
        self._seed_rich_item(slug="second-item", title="Second Reference")

        # Unauthenticated JSON request returns 401
        st, _, _ = self._raw_post(f"/items/{item_id}/ratings/quality", {"score": "2"}, password=None)
        self.assertEqual(st, 401)
        # Missing CSRF returns 403
        st, _, _ = self._raw_post(f"/items/{item_id}/ratings/quality", {"score": "2"}, csrf=False)
        self.assertEqual(st, 403)
        # Cross-origin returns 403
        st, _, _ = self._raw_post(f"/items/{item_id}/ratings/quality", {"score": "2"}, origin="https://evil.example")
        self.assertEqual(st, 403)

        # Save override via JSON
        st, hdrs, raw = self._raw_post(f"/items/{item_id}/ratings/quality", {"score": "2"})
        self.assertEqual(st, 200)
        self.assertIn("application/json", hdrs.get("Content-Type", ""))
        self.assertEqual(hdrs.get("Content-Security-Policy"), "default-src 'none'")
        data = json.loads(raw)
        self.assertTrue(data["ok"])
        self.assertEqual(data["dimensions"]["quality"]["effective"], 2)
        self.assertTrue(data["dimensions"]["quality"]["is_corrected"])
        self.assertEqual(data["dimensions"]["quality"]["source"], "owner")

        # Invalid score returns 400 JSON
        st, _, raw = self._raw_post(f"/items/{item_id}/ratings/quality", {"score": "9"})
        self.assertEqual(st, 400)
        self.assertIn("error", json.loads(raw))

        # Clear correction via JSON reverts to generated
        st, _, raw = self._raw_post(f"/items/{item_id}/ratings/quality/clear", {})
        self.assertEqual(st, 200)
        cleared = json.loads(raw)
        self.assertTrue(cleared["ok"])
        self.assertFalse(cleared["dimensions"]["quality"]["is_corrected"])
        self.assertEqual(cleared["dimensions"]["quality"]["source"], "generated")
        self.assertEqual(cleared["dimensions"]["quality"]["effective"], cleared["dimensions"]["quality"]["generated"])

        # Non-JS HTML POST fallback still works cleanly
        st, body, url = self.request(f"/items/{item_id}/ratings/quality", data={"score": "5"})
        self.assertEqual(st, 200)
        self.assertTrue(url.endswith(f"/items/{item_id}#rating-quality"))
        self.assertIn("Override", body)
        st, body, _ = self.request(f"/items/{item_id}/ratings/quality/clear", data={})
        self.assertEqual(st, 200)

    def test_personal_note_endpoint_is_local_only_csrf_protected_and_excluded_from_search(self):
        item_id, _vid, _aid, _pid = self._seed_rich_item()
        secret = "ULTRA_SECRET_PERSONAL_TOKEN_98765"

        # Auth & CSRF enforcement
        self.assertEqual(self._raw_post(f"/items/{item_id}/notes", {"note": secret}, password=None)[0], 401)
        self.assertEqual(self._raw_post(f"/items/{item_id}/notes", {"note": secret}, csrf=False)[0], 403)
        self.assertEqual(self._raw_post(f"/items/{item_id}/notes", {"note": "   "})[0], 400)
        self.assertEqual(self._raw_post(f"/items/{item_id}/notes", {"note": "x" * 4097})[0], 400)

        # HTML POST saves and redirects to #personal-note
        st, body, url = self.request(f"/items/{item_id}/notes", data={"note": f"Thought: {secret}"})
        self.assertEqual(st, 200)
        self.assertTrue(url.endswith(f"/items/{item_id}#personal-note"))
        self.assertIn(secret, body)

        # Excluded from /search.json and schedules zero worker jobs
        st, raw_search, _ = self.request(f"/search.json?q={secret}")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw_search)["items"], [])
        with db.connect(self.database) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)

        # Persists across restart
        self.stop_server()
        self.start_server()
        st, reloaded, _ = self.request(f"/items/{item_id}")
        self.assertEqual(st, 200)
        self.assertIn(secret, reloaded)

    def test_unsupported_claim_alignment_with_ratings(self):
        item_id, vid, aid, _pid = self._seed_rich_item(slug="claim-edge", title="Claim Edge Cases", with_claims=False)
        with db.connect(self.database) as conn:
            ws_pid = conn.execute(
                "INSERT INTO passages(version_id, ordinal, text) VALUES (?,?,?)",
                (vid, 3, "   \t\n  "),
            ).lastrowid
            # 1) supported=1 with real passage -> normal claim
            conn.execute(
                "INSERT INTO claims(analysis_id, text, passage_ordinal, supported) VALUES (?,?,?,?)",
                (aid, "Supported claim text.", 1, 1),
            )
            # 2) supported=0 with real non-empty passage -> badged Unsupported, passage still jumpable
            conn.execute(
                "INSERT INTO claims(analysis_id, text, passage_ordinal, supported) VALUES (?,?,?,?)",
                (aid, "Flagged unsupported with passage.", 2, 0),
            )
            # 3) supported=1 with whitespace-only passage -> badged Unsupported: passage missing, no passage card
            conn.execute(
                "INSERT INTO claims(analysis_id, text, passage_ordinal, supported) VALUES (?,?,?,?)",
                (aid, "Whitespace passage claim.", 3, 1),
            )
        st, body, _ = self.request(f"/items/{item_id}")
        self.assertEqual(st, 200)
        c1 = body.split('id="claim-1"', 1)[1].split("</li>", 1)[0]
        c2 = body.split('id="claim-2"', 1)[1].split("</li>", 1)[0]
        c3 = body.split('id="claim-3"', 1)[1].split("</li>", 1)[0]
        self.assertNotIn("wr-unsupported-badge", c1)
        self.assertIn("wr-unsupported-badge", c2)
        self.assertIn("Unsupported: marked unsupported", c2)
        self.assertIn('data-cite-return="claim-2"', c2)
        self.assertIn("wr-unsupported-badge", c3)
        self.assertIn("Unsupported: passage missing", c3)
        self.assertNotIn(f'id="passage-{ws_pid}"', body)

    def test_full_coverage_shows_calm_note_and_live_regions_preserved(self):
        item_id, _vid, _aid, _pid = self._seed_rich_item(coverage="full")
        st, body, _ = self.request(f"/items/{item_id}")
        self.assertEqual(st, 200)
        main_html = body.split("<main", 1)[1]
        self.assertNotIn('class="wr-coverage-warning"', main_html)
        self.assertIn('class="wr-coverage-full"', main_html)
        for region in (
            "item-header",
            "item-content",
            "item-recovery",
            "item-notes",
            "item-relationships",
            "item-ratings",
            "item-side",
        ):
            self.assertEqual(body.count(f'data-live-region="{region}"'), 1, f"Region {region} must appear once")


if __name__ == "__main__":
    unittest.main()

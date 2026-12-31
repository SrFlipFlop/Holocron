"""Tests for Issue #33 inline 5-second smart unblock."""

import base64
import http.client
import json
import re
import unittest
from unittest import mock
from urllib.parse import urlencode

from holocron import acquisition_policy, app, recovery
from holocron.db import connect
import test_capture


class SmartUnblockTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def _raw_get(self, path, *, password="test-secret"):
        headers = {}
        if password is not None:
            token = base64.b64encode(f"owner:{password}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.request("GET", path, headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, dict(resp.getheaders()), raw
        finally:
            conn.close()

    def _raw_post(self, path, data=None, *, headers=None, password="test-secret", csrf=True, accept=None):
        payload = dict(data or {})
        if csrf:
            payload.setdefault("csrf_token", self.server.csrf_token)
        body = urlencode(payload).encode("utf-8")
        req_headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": self.base,
            "Sec-Fetch-Site": "same-origin",
        }
        if accept:
            req_headers["Accept"] = accept
        if password is not None:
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

    def _seed_blocked_item(
        self,
        url,
        *,
        error="Article fetch: HTTP 403 Forbidden",
        status="needs_owner_action",
        blocked_host=None,
        blocked_host_reason=None,
        blocked_host_approvable=False,
        acquisition_scope="personal",
        retry_at=None,
        attempt=None,
        with_version=False,
    ):
        item_id = app.capture(self.database, url, "")
        with connect(self.database) as connection:
            connection.execute(
                "UPDATE source_items SET status = ? WHERE id = ?",
                (status, item_id),
            )
            connection.execute(
                "UPDATE jobs SET status = ?, last_error = ?, retry_at = ?, "
                "blocked_host = ?, blocked_host_reason = ?, blocked_host_approvable = ?, "
                "acquisition_scope = ? WHERE item_id = ?",
                (
                    status,
                    error,
                    retry_at,
                    blocked_host,
                    blocked_host_reason,
                    1 if blocked_host_approvable else 0,
                    acquisition_scope,
                    item_id,
                ),
            )
            if with_version:
                from holocron import source_versions

                source_versions.append_version(
                    connection,
                    item_id,
                    previous_version_id=None,
                    content_fingerprint="fp-" + str(item_id),
                    title="Retained Article",
                    publisher="example.com",
                    published_at=None,
                    observed_at="2026-12-19T10:00:00+00:00",
                    extraction_version="v1",
                    coverage="full",
                    provenance="fetched",
                    passages=["A retained source passage long enough to exist in storage."],
                )
            if attempt is not None:
                task_type, stage, att_status, outcome = attempt
                connection.execute(
                    "INSERT INTO processing_attempts "
                    "(item_id, job_id, task_type, stage, status, outcome, started_at, ended_at) "
                    "VALUES (?, (SELECT id FROM jobs WHERE item_id = ?), ?, ?, ?, ?, "
                    "'2026-12-19T10:00:00+00:00', '2026-12-19T10:00:01+00:00')",
                    (item_id, item_id, task_type, stage, att_status, outcome),
                )
        return item_id

    def test_parse_and_compose_smart_input_all_modes_and_round_trip(self):
        cases = [
            ("", "empty", "", ""),
            ("   \r\n\t\n  ", "empty", "", ""),
            (
                "https://publisher.example/article",
                "url",
                "https://publisher.example/article",
                "",
            ),
            (
                "\n  https://publisher.example/article?x=1  \r\n\n",
                "url",
                "https://publisher.example/article?x=1",
                "",
            ),
            (
                "https://publisher.example/article\nFirst paragraph.\n\nSecond paragraph.",
                "url_and_text",
                "https://publisher.example/article",
                "First paragraph.\n\nSecond paragraph.",
            ),
            (
                "\r\nhttps://publisher.example/paper\r\nLine one\r\nLine two\r\n",
                "url_and_text",
                "https://publisher.example/paper",
                "Line one\nLine two",
            ),
            (
                "Standalone post text without any URL at all.",
                "text",
                "",
                "Standalone post text without any URL at all.",
            ),
            (
                "See https://publisher.example/a for context and details.",
                "text",
                "",
                "See https://publisher.example/a for context and details.",
            ),
        ]
        for raw, expected_kind, expected_url, expected_text in cases:
            with self.subTest(raw=raw):
                parsed = recovery.parse_smart_input(raw)
                self.assertEqual(parsed["kind"], expected_kind)
                self.assertEqual(parsed["target_url"], expected_url)
                self.assertEqual(parsed["source_text"], expected_text)
                composed = recovery.compose_smart_input(parsed["target_url"], parsed["source_text"])
                reparsed = recovery.parse_smart_input(composed)
                self.assertEqual(reparsed, parsed)

    def test_plain_failure_summary_covers_every_class_without_jargon(self):
        jargon_tokens = (
            "Publisher robots.txt:",
            "Article fetch:",
            "Source access policy",
            "URLERROR",
            "OSError",
            "IncompleteRead",
        )
        cases = [
            (
                "linkedin-auth",
                "https://www.linkedin.com/posts/alice-123",
                dict(error="Article fetch: HTTP 403 Forbidden"),
                "LinkedIn",
                "sign-in",
            ),
            (
                "x-auth",
                "https://x.com/alice/status/456",
                dict(error="Article fetch: HTTP 401 Unauthorized"),
                "X",
                "sign-in",
            ),
            (
                "generic-auth",
                "https://members.example/post",
                dict(error="Article fetch: HTTP 403 Forbidden"),
                "members.example",
                "sign-in",
            ),
            (
                "robots-disallow",
                "https://robots.example/article",
                dict(error="Publisher robots.txt: robots rules disallow automated fetching"),
                "robots.example",
                "robots.txt",
            ),
            (
                "plain-http",
                "http://legacy.example/doc",
                dict(
                    error="Host approval required for legacy.example",
                    blocked_host="legacy.example",
                    blocked_host_reason="plain_http",
                    blocked_host_approvable=True,
                ),
                "legacy.example",
                "HTTP",
            ),
            (
                "public-ip",
                "https://93.184.216.34/doc",
                dict(
                    error="Host approval required for 93.184.216.34",
                    blocked_host="93.184.216.34",
                    blocked_host_reason="public_ip_literal",
                    blocked_host_approvable=True,
                ),
                "93.184.216.34",
                "IP",
            ),
            (
                "idn-host",
                "https://xn--mnchen-3ya.example/doc",
                dict(
                    error="Host approval required",
                    blocked_host="xn--mnchen-3ya.example",
                    blocked_host_reason="internationalized_host",
                    blocked_host_approvable=True,
                ),
                "xn--mnchen-3ya.example",
                "internationalized",
            ),
            (
                "non-standard-port",
                "https://alt.example:8444/doc",
                dict(
                    error="Host approval required",
                    blocked_host="alt.example",
                    blocked_host_reason="non_standard_port",
                    blocked_host_approvable=True,
                ),
                "alt.example",
                "port",
            ),
            (
                "uncertain-host",
                "https://weird.example/doc",
                dict(
                    error="Host approval required",
                    blocked_host="weird.example",
                    blocked_host_reason="uncertain_host",
                    blocked_host_approvable=True,
                ),
                "weird.example",
                "approval",
            ),
            (
                "auto-approve-off",
                "https://normal.example/doc",
                dict(
                    error="Host approval required",
                    blocked_host="normal.example",
                    blocked_host_reason="auto_approve_disabled",
                    blocked_host_approvable=True,
                ),
                "normal.example",
                "auto-approval",
            ),
            (
                "discovery-unapproved",
                "https://feed.example/doc",
                dict(
                    error="Approve this publisher host in Settings",
                    blocked_host="feed.example",
                    blocked_host_reason="discovery_host_not_approved",
                    blocked_host_approvable=False,
                    acquisition_scope="discovery",
                ),
                "feed.example",
                "Settings",
            ),
            (
                "restricted-unapproved",
                "https://old.example/doc",
                dict(
                    error="Approve this publisher host in Settings",
                    blocked_host="old.example",
                    blocked_host_reason="restricted_host_not_approved",
                    blocked_host_approvable=False,
                    acquisition_scope="restricted",
                ),
                "old.example",
                "Settings",
            ),
            (
                "hard-safety-private",
                "https://redirect.example/doc",
                dict(error="Blocked redirect to private address 127.0.0.1"),
                "safety",
                "private",
            ),
            (
                "hard-safety-port",
                "https://port.example:8443/doc",
                dict(error="This port is not allowed for automated fetching."),
                "port",
                "allowed",
            ),
            (
                "hard-safety-downgrade",
                "https://downgrade.example/doc",
                dict(error="Refused downgrade from HTTPS to HTTP redirect."),
                "HTTPS",
                "HTTP",
            ),
            (
                "transport-5xx",
                "https://down.example/article",
                dict(error="Article fetch: HTTP 503 Service Unavailable"),
                "down.example",
                "503",
            ),
            (
                "transport-429",
                "https://busy.example/article",
                dict(error="Article fetch: HTTP 429 Too Many Requests"),
                "busy.example",
                "rate-limit",
            ),
            (
                "transport-404",
                "https://missing.example/gone",
                dict(error="Article fetch: HTTP 404 Not Found"),
                "missing.example",
                "404",
            ),
            (
                "transport-timeout",
                "https://slow.example/article",
                dict(error="Article fetch: time budget exceeded (timeout)"),
                "slow.example",
                "timed out",
            ),
            (
                "transport-dns",
                "https://dnsfail.example/article",
                dict(error="Article fetch: hostname could not be resolved"),
                "dnsfail.example",
                "find",
            ),
            (
                "transport-tls",
                "https://tlsfail.example/article",
                dict(error="Article fetch: SSL certificate verify failed"),
                "tlsfail.example",
                "secure connection",
            ),
            (
                "oversized",
                "https://huge.example/big",
                dict(error="Article fetch: Source exceeds the configured size limit."),
                "huge.example",
                "large",
            ),
            (
                "unsupported-pdf",
                "https://pdf.example/report.pdf",
                dict(error="Article fetch: Source must be an HTML page."),
                "pdf.example",
                "HTML",
            ),
            (
                "too-little-text",
                "https://empty.example/spa",
                dict(error="Article fetch: Too little extractable text found."),
                "empty.example",
                "text",
            ),
        ]

        for label, url, kwargs, must_contain_1, must_contain_2 in cases:
            with self.subTest(case=label):
                item_id = self._seed_blocked_item(url, **kwargs)
                with connect(self.database) as connection:
                    failure = recovery.explain_acquisition_failure(connection, item_id)
                summary = failure["plain_summary"]
                self.assertTrue(summary.endswith("."), f"{label}: {summary!r}")
                self.assertEqual(summary.count(". ") , 0, f"{label}: must be one sentence: {summary!r}")
                self.assertIn(must_contain_1.lower(), summary.lower(), f"{label}: {summary!r}")
                self.assertIn(must_contain_2.lower(), summary.lower(), f"{label}: {summary!r}")
                for jargon in jargon_tokens:
                    self.assertNotIn(jargon, summary, f"{label}: leaked jargon {jargon!r} in {summary!r}")

    def test_guided_text_starting_with_url_keeps_separate_fields(self):
        item_id = self._seed_blocked_item("https://blocked.example/post")
        guide = f"/items/{item_id}/recover"
        text = "https://quoted.example/reference\nThis quoted URL is part of the retained source text."
        self.assertEqual(self._raw_post(guide + "/draft", {"source_text": text})[0], 303)
        for path in ("/", "/library", f"/items/{item_id}"):
            with self.subTest(path=path):
                page = self._raw_get(path)[2]
                self.assertNotIn(f'action="{guide}/smart"', page)
                self.assertIn(f'href="{guide}"', page)
        page = self._raw_get(guide)[2]
        self.assertIn(text, page)
        self.assertNotIn('value="https://quoted.example/reference"', page)

    def test_batched_drafts_and_draft_states_and_confirm_token_on_save(self):
        id1 = self._seed_blocked_item("https://x.com/u/status/1")
        id2 = self._seed_blocked_item("https://x.com/u/status/2")
        id3 = self._seed_blocked_item("https://x.com/u/status/3")

        saved1 = recovery.save_draft(
            self.database,
            id1,
            target_url="https://example.com/one",
            source_text="Saved passage one.",
            note="Private one",
            client_revision=0,
            client_token="tab-1",
            client_seq=1,
        )
        self.assertTrue(saved1["saved"])
        self.assertTrue(saved1["confirm_token"])
        self.assertEqual(saved1["revision"], 1)

        recovery.save_draft(self.database, id2, source_text="Draft two text.")
        recovery.discard_draft(self.database, id2)

        with connect(self.database) as connection:
            drafts = recovery.drafts_for_items(connection, [id1, id2, id3])
            states = recovery.draft_states_for_items(connection, [id1, id2, id3])

        self.assertEqual(list(drafts.keys()), [id1])
        self.assertEqual(drafts[id1]["target_url"], "https://example.com/one")
        self.assertEqual(drafts[id1]["confirm_token"], saved1["confirm_token"])
        self.assertEqual(states[id1]["revision"], 1)
        self.assertTrue(states[id1]["active"])
        self.assertEqual(states[id1]["client_token"], "tab-1")
        self.assertEqual(states[id1]["client_seq"], 1)
        self.assertFalse(states[id2]["active"])
        self.assertEqual(states[id2]["revision"], 2)
        self.assertNotIn(id3, states)

    def test_smart_post_all_three_modes_convergence_reuse_and_note_exclusion(self):
        # 1. Single URL mode converges onto an existing source item and preserves origin note.
        existing_id = app.capture(self.database, "https://publisher.example/shared", "Existing note")
        with connect(self.database) as connection:
            from holocron import source_versions
            vid = source_versions.append_version(
                connection,
                existing_id,
                previous_version_id=None,
                content_fingerprint="existing-fp",
                title="Shared Published Article",
                publisher="publisher.example",
                published_at=None,
                observed_at="2026-12-19T10:00:00+00:00",
                extraction_version="v1",
                coverage="full",
                provenance="fetched",
                passages=["Existing retained article content long enough for testing."],
            )
            aid = connection.execute(
                "INSERT INTO analyses (version_id, brief_summary, detailed_summary, model, prompt_version, created_at) "
                "VALUES (?, 'Brief', 'Detailed', 'fixture-model', 'v1', '2026-12-19T10:01:00+00:00')",
                (vid,),
            ).lastrowid
            connection.execute(
                "INSERT INTO proposals (analysis_id, topic, body, base_version, claims, findings, status) "
                "VALUES (?, 'Testing', 'Body', NULL, '[]', '[]', 'pending')",
                (aid,),
            )
            connection.execute("UPDATE source_items SET status = 'proposed' WHERE id = ?", (existing_id,))
            connection.execute("UPDATE jobs SET status = 'proposed' WHERE item_id = ?", (existing_id,))

        origin_url_id = self._seed_blocked_item("https://x.com/bob/status/111")
        st, hdrs, _ = self._raw_post(
            f"/items/{origin_url_id}/recover/smart",
            {
                "smart_input": "https://PUBLISHER.EXAMPLE/shared#top",
                "note": "SECRET-ORIGIN-URL-NOTE",
            },
        )
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), f"/items/{existing_id}")
        with connect(self.database) as connection:
            notes = [
                r[0]
                for r in connection.execute(
                    "SELECT note FROM captures WHERE item_id = ? AND note <> ''",
                    (existing_id,),
                )
            ]
        self.assertIn("SECRET-ORIGIN-URL-NOTE", notes)

        # 2. URL + pasted text mode links, retains owner-supplied text, skips refetch, excludes note.
        origin_combo_id = self._seed_blocked_item("https://blocked-publisher.example/posts/carol-222")
        saved_combo = recovery.save_draft(
            self.database,
            origin_combo_id,
            target_url="https://publisher.example/combo",
            source_text="Initial draft text that gets submitted.",
        )
        combo_text = (
            "https://publisher.example/combo\n"
            "First sentence of owner-supplied article text.\n"
            "Second sentence with enough substance for analysis."
        )
        st, _, raw = self._raw_post(
            f"/items/{origin_combo_id}/recover/smart",
            {
                "smart_input": combo_text,
                "title": "Combo Article",
                "attribution": "Carol",
                "coverage": "excerpt",
                "note": "SECRET-COMBO-PRIVATE-NOTE",
                "confirm_token": saved_combo["confirm_token"],
            },
            accept="application/json",
        )
        self.assertEqual(st, 200)
        payload = json.loads(raw)
        self.assertTrue(payload["ok"])
        combo_target_id = payload["target_item_id"]
        self.assertEqual(payload["location"], f"/items/{combo_target_id}")

        # Replay idempotency with same confirm_token returns same target without duplicating versions.
        st_replay, _, raw_replay = self._raw_post(
            f"/items/{origin_combo_id}/recover/smart",
            {
                "smart_input": combo_text,
                "title": "Combo Article",
                "attribution": "Carol",
                "coverage": "excerpt",
                "note": "SECRET-COMBO-PRIVATE-NOTE",
                "confirm_token": saved_combo["confirm_token"],
            },
            accept="application/json",
        )
        self.assertEqual(st_replay, 200)
        self.assertEqual(json.loads(raw_replay)["target_item_id"], combo_target_id)
        with connect(self.database) as connection:
            v_count = connection.execute(
                "SELECT COUNT(*) FROM source_versions WHERE item_id = ?",
                (combo_target_id,),
            ).fetchone()[0]
        self.assertEqual(v_count, 1)

        # 3. Text-only mode retains on same item and excludes private note from analyzer payload.
        origin_text_id = self._seed_blocked_item("https://x.com/dave/status/333")
        st, hdrs, _ = self._raw_post(
            f"/items/{origin_text_id}/recover/smart",
            {
                "smart_input": "Standalone X post text with sufficient length for durable retention.",
                "title": "Dave Thread",
                "attribution": "Dave on X",
                "coverage": "full",
                "note": "SECRET-TEXT-PRIVATE-NOTE",
            },
        )
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), f"/items/{origin_text_id}")

        seen_prompts = []

        def fake_analyzer(prompt_payload):
            seen_prompts.append(json.dumps(prompt_payload))
            return {
                "brief_summary": "Summary of supplied text.",
                "detailed_summary": "Detailed summary of supplied text.",
                "takeaways": [{"kind": "claim", "text": "Key claim."}],
                "topic": "Recovery",
                "claims": [{"text": "Key claim.", "passage_id": 1}],
            }

        from holocron.worker import process_next

        while process_next(
            self.database,
            fetcher=lambda _u: self.fail("owner-supplied text must not trigger refetch"),
            analyzer=fake_analyzer,
        ) != "idle":
            pass
        combined_prompts = "\n".join(seen_prompts)
        self.assertIn("First sentence of owner-supplied article text.", combined_prompts)
        self.assertIn("Standalone X post text with sufficient length", combined_prompts)
        self.assertNotIn("SECRET-COMBO-PRIVATE-NOTE", combined_prompts)
        self.assertNotIn("SECRET-TEXT-PRIVATE-NOTE", combined_prompts)
        self.assertNotIn("SECRET-ORIGIN-URL-NOTE", combined_prompts)

    def test_smart_post_validation_lease_protection_and_security_gates(self):
        item_id = self._seed_blocked_item("https://x.com/eve/status/444")
        recovery.save_draft(
            self.database,
            item_id,
            target_url="https://publisher.example/keep-me",
            source_text="Existing draft that must remain after invalid submit.",
        )

        # Auth, CSRF, Origin, Sec-Fetch-Site, Content-Type
        endpoint = f"/items/{item_id}/recover/smart"
        self.assertEqual(self._raw_post(endpoint, {"smart_input": "https://publisher.example/a"}, password=None)[0], 401)
        self.assertEqual(self._raw_post(endpoint, {"smart_input": "https://publisher.example/a"}, csrf=False)[0], 403)
        self.assertEqual(
            self._raw_post(endpoint, {"smart_input": "https://publisher.example/a"}, headers={"Origin": "https://evil.example"})[0],
            403,
        )
        self.assertEqual(
            self._raw_post(endpoint, {"smart_input": "https://publisher.example/a"}, headers={"Sec-Fetch-Site": "cross-site"})[0],
            403,
        )
        self.assertEqual(
            self._raw_post(endpoint, {"smart_input": "https://publisher.example/a"}, headers={"Content-Type": "application/json"})[0],
            415,
        )

        # Empty input, too-short text, same URL, private URL all return 400 and keep draft intact.
        for bad_input in (
            "",
            "Too short",
            "https://x.com/eve/status/444",
            "http://127.0.0.1/secret",
        ):
            with self.subTest(bad_input=bad_input):
                st, _, raw = self._raw_post(endpoint, {"smart_input": bad_input}, accept="application/json")
                self.assertEqual(st, 400)
                data = json.loads(raw)
                self.assertFalse(data["ok"])
                self.assertTrue(data["error"])

        # Unknown field rejected with 400
        self.assertEqual(self._raw_post(endpoint, {"smart_input": "https://publisher.example/ok", "bogus": "1"})[0], 400)

        # Draft is still intact after all rejected submits.
        with connect(self.database) as connection:
            draft = recovery.get_draft(connection, item_id)
        self.assertIsNotNone(draft)
        self.assertEqual(draft["target_url"], "https://publisher.example/keep-me")

        # Active worker lease blocks commit with 400 and keeps draft intact.
        from datetime import datetime, timedelta, timezone
        future_lease = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        with connect(self.database) as connection:
            connection.execute(
                "UPDATE jobs SET status = 'running', lease_until = ? WHERE item_id = ?",
                (future_lease, item_id),
            )
        st, _, raw = self._raw_post(
            endpoint,
            {"smart_input": "Valid pasted text that must wait for the active lease to finish."},
            accept="application/json",
        )
        self.assertEqual(st, 400)
        self.assertIn("currently processing", json.loads(raw)["error"].lower())
        with connect(self.database) as connection:
            self.assertIsNotNone(recovery.get_draft(connection, item_id))

    def test_home_unblock_strip_and_csp_and_batched_host_summaries(self):
        # Empty Home has no strip and no smart-unblock.js; it uses live interactive CSP.
        st, hdrs, body = self._raw_get("/")
        self.assertEqual(st, 200)
        self.assertNotIn('class="inline-unblock-strip"', body)
        self.assertNotIn("/assets/smart-unblock.js", body)
        self.assertIn("connect-src 'self'", hdrs.get("Content-Security-Policy", ""))

        # Seed multiple blocked acquisition items + one inference-only failure with version.
        social_id = self._seed_blocked_item(
            "https://www.linkedin.com/posts/alice-smart",
            error="Article fetch: HTTP 403 Forbidden",
        )
        http_id = self._seed_blocked_item(
            "http://legacy.example/doc",
            error="Host approval required for legacy.example",
            blocked_host="legacy.example",
            blocked_host_reason="plain_http",
            blocked_host_approvable=True,
        )
        inf_id = self._seed_blocked_item(
            "https://retained.example/article",
            error="Provider HTTP 503",
            with_version=True,
            attempt=("source_analysis", "inference", "needs_owner_action", "Provider HTTP 503"),
        )
        # Save a draft on social_id so Draft saved badge renders.
        recovery.save_draft(
            self.database,
            social_id,
            target_url="https://publisher.example/real-article",
            source_text="Draft passage saved earlier.",
            note="PRIVATE-DRAFT-NOTE",
        )

        # Verify blocked_host_summaries is called in batched mode (once) for Home strip.
        with mock.patch.object(
            acquisition_policy,
            "blocked_host_summaries",
            wraps=acquisition_policy.blocked_host_summaries,
        ) as batch_spy:
            st, hdrs, home = self._raw_get("/")
            self.assertEqual(st, 200)
            self.assertEqual(batch_spy.call_count, 1)

        csp = hdrs.get("Content-Security-Policy", "")
        self.assertIn("script-src 'self'", csp)
        self.assertIn("connect-src 'self'", csp)
        self.assertNotIn("script-src 'unsafe-inline'", csp)
        self.assertIn('src="/assets/smart-unblock.js"', home)
        self.assertIn("inline-unblock-strip", home)
        self.assertIn(f'action="/items/{social_id}/recover/smart"', home)
        self.assertIn(f'action="/items/{http_id}/recover/smart"', home)
        # Inference-only failure is excluded from the acquisition unblock strip.
        self.assertNotIn(f'id="smart-unblock-{inf_id}"', home)
        # Plain-English summaries appear.
        self.assertIn("LinkedIn requires sign-in", home)
        self.assertIn("legacy.example uses plain HTTP", home)
        # 1. Open link opens in new tab safely.
        self.assertIn('target="_blank" rel="noopener noreferrer">1. Open ↗</a>', home)
        # Draft saved badge & restored content.
        self.assertIn("Draft saved", home)
        self.assertIn("https://publisher.example/real-article", home)
        self.assertIn("PRIVATE-DRAFT-NOTE", home)
        # More details collapsed by default (no open attribute on su-more-details).
        self.assertIn('<details class="su-more-details">', home)
        self.assertNotIn('<details class="su-more-details" open', home)
        self.assertIn(f'form="su-discard-form-{social_id}"', home)
        self.assertIn(f'<form id="su-discard-form-{social_id}" class="su-discard-form" method="post" action="/items/{social_id}/recover/discard" data-su-discard="{social_id}">', home)
        # One-click approve button renders ONLY for approvable legacy.example.
        self.assertIn('action="/hosts/approve"', home)
        self.assertIn('Approve legacy.example', home)
        # Ensure approve form sends only whitelisted fields (no return_to).
        approval_form = home.split('action="/hosts/approve"', 1)[1].split('</form>', 1)[0]
        self.assertCountEqual(
            re.findall(r'name="([^"]+)"', approval_form),
            ["csrf_token", "host", "item_id", "reason"],
        )
        # No nested <form> tags.
        self.assertNotRegex(home, r"<form\b[^>]*>(?:(?!</form>).)*<form\b")

    def test_host_approval_strictly_gated_on_approvable_true(self):
        approvable_id = self._seed_blocked_item(
            "http://ok-http.example/post",
            error="Host approval required for ok-http.example",
            blocked_host="ok-http.example",
            blocked_host_reason="plain_http",
            blocked_host_approvable=True,
            acquisition_scope="personal",
        )
        discovery_id = self._seed_blocked_item(
            "https://disc.example/post",
            error="Approve this publisher host in Settings",
            blocked_host="disc.example",
            blocked_host_reason="discovery_host_not_approved",
            blocked_host_approvable=False,
            acquisition_scope="discovery",
        )
        restricted_id = self._seed_blocked_item(
            "https://old.example/post",
            error="Approve this publisher host in Settings",
            blocked_host="old.example",
            blocked_host_reason="restricted_host_not_approved",
            blocked_host_approvable=False,
            acquisition_scope="restricted",
        )
        safety_id = self._seed_blocked_item(
            "https://priv.example/post",
            error="Blocked redirect to private address 127.0.0.1",
            blocked_host=None,
            blocked_host_reason=None,
            blocked_host_approvable=False,
            acquisition_scope="personal",
        )

        # Approvable item shows Approve button and clicking it approves the host.
        _, _, ok_doc = self._raw_get(f"/items/{approvable_id}")
        self.assertIn('action="/hosts/approve"', ok_doc)
        self.assertIn("Approve ok-http.example", ok_doc)
        st, hdrs, _ = self._raw_post(
            "/hosts/approve",
            {"host": "ok-http.example", "item_id": str(approvable_id), "reason": "plain_http"},
        )
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), f"/items/{approvable_id}")

        # Discovery, restricted, and hard safety blocks NEVER render an approve button.
        for blocked_id in (discovery_id, restricted_id, safety_id):
            with self.subTest(blocked_id=blocked_id):
                _, _, doc = self._raw_get(f"/items/{blocked_id}")
                self.assertNotIn('action="/hosts/approve"', doc)
                self.assertNotIn("Approve ", doc.split('id="smart-unblock"', 1)[1].split("</section>", 1)[0])

        # Home strip also has zero approve buttons now that ok-http.example is approved/resumed.
        _, _, home = self._raw_get("/")
        self.assertNotIn('action="/hosts/approve"', home)

    def test_item_reader_consolidates_triple_forms_and_keeps_legacy_routes_and_xss_safety(self):
        xss = '<script>alert("xss")</script>'
        item_id = self._seed_blocked_item(
            "https://x.com/xss/status/1",
            error="Article fetch: HTTP 403 Forbidden",
        )
        recovery.save_draft(
            self.database,
            item_id,
            target_url="https://example.com/safe",
            title=xss,
            attribution=xss,
            coverage="excerpt",
            source_text=f"Source text with {xss} inside it cleanly.",
            note=f"Note with {xss}",
        )
        st, hdrs, doc = self._raw_get(f"/items/{item_id}")
        self.assertEqual(st, 200)
        self.assertIn("connect-src 'self'", hdrs.get("Content-Security-Policy", ""))
        self.assertIn('id="smart-unblock"', doc)
        self.assertIn(f'action="/items/{item_id}/recover/smart"', doc)
        # Duplicated triple forms removed from /items/<id>.
        self.assertNotIn('id="guided-recovery"', doc)
        self.assertNotIn('id="recover-link"', doc)
        self.assertNotIn('id="recover-text"', doc)
        # XSS escaped in both /items/<id> and Home.
        self.assertNotIn(xss, doc)
        self.assertIn("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;", doc)
        _, _, home = self._raw_get("/")
        self.assertNotIn(xss, home)
        self.assertIn("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;", home)
        # Legacy /items/<id>/recover stays working and displays plain summary.
        st_guide, _, guide_doc = self._raw_get(f"/items/{item_id}/recover")
        self.assertEqual(st_guide, 200)
        self.assertIn("X requires sign-in", guide_doc)
        # Single unified stylesheet on item and guide.
        self.assertEqual(doc.count("<style>"), 1)
        self.assertEqual(guide_doc.count("<style>"), 1)

    def test_smart_unblock_js_asset_and_live_behavior(self):
        self.assertEqual(self._raw_get("/assets/smart-unblock.js", password=None)[0], 401)
        st, hdrs, js = self._raw_get("/assets/smart-unblock.js")
        self.assertEqual(st, 200)
        self.assertIn("application/javascript", hdrs.get("Content-Type", ""))
        self.assertEqual(hdrs.get("Content-Security-Policy"), "default-src 'none'")
        self.assertNotIn("innerHTML", js)

        import shutil, subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node runtime unavailable")

        id1 = self._seed_blocked_item("https://x.com/js1/status/1")
        id2 = self._seed_blocked_item("https://x.com/js2/status/2")
        auth_header = "Basic " + base64.b64encode(b"owner:test-secret").decode("ascii")
        harness = r"""
const assert = require("assert");
const vm = require("vm");
const base = process.env.TEST_BASE;
const csrf = process.env.TEST_CSRF;
const auth = process.env.TEST_AUTH;
const scriptSource = process.env.TEST_SCRIPT;
const id1 = process.env.TEST_ID1;
const id2 = process.env.TEST_ID2;

function makeEmitter() {
  const listeners = new Map();
  return {
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    emit(type, ev) {
      for (const fn of listeners.get(type) || []) fn(Object.assign({ type, preventDefault() {} }, ev || {}));
    },
  };
}
function makeEl(name, value = "") {
  const attrs = new Map();
  const classes = new Set();
  return Object.assign(makeEmitter(), {
    name, value, textContent: "", className: "",
    classList: {
      add(c) { classes.add(c); },
      remove(c) { classes.delete(c); },
      toggle(c, on) { if (on === undefined) { if (classes.has(c)) classes.delete(c); else classes.add(c); } else if (on) classes.add(c); else classes.delete(c); },
      contains(c) { return classes.has(c); },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
  });
}
function makeForm(itemId) {
  const fields = {
    smart_input: makeEl("smart_input", ""),
    title: makeEl("title", ""),
    attribution: makeEl("attribution", ""),
    coverage: makeEl("coverage", "excerpt"),
    note: makeEl("note", ""),
  };
  const csrfInput = { value: csrf };
  const revInput = { value: "0" };
  const tokenInput = { value: "" };
  const statusEl = makeEl("status", "");
  const detectEl = makeEl("detect", "");
  const attrs = new Map([
    ["data-draft-url", `/items/${itemId}/recover/draft`],
    ["data-item-id", String(itemId)],
    ["data-draft-revision", "0"],
    ["data-draft-client-token", ""],
    ["data-draft-client-seq", "0"],
  ]);
  const card = {
    querySelector(sel) {
      if (sel === "[data-su-status]") return statusEl;
      if (sel === "[data-su-detect]") return detectEl;
      return null;
    },
  };
  const form = Object.assign(makeEmitter(), {
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    closest(sel) { return sel === "[data-su-card]" ? card : null; },
    querySelector(sel) {
      if (sel === 'input[name="csrf_token"]') return csrfInput;
      if (sel === 'input[name="draft_revision"]') return revInput;
      if (sel === 'input[name="confirm_token"]') return tokenInput;
      if (sel === "[data-su-input]") return fields.smart_input;
      if (sel === "[data-su-detect]") return detectEl;
      if (sel === "[data-su-status]") return statusEl;
      return null;
    },
    elements: { namedItem(name) { return fields[name] || null; } },
    fields, statusEl, detectEl, revInput, tokenInput,
  });
  return form;
}

const form1 = makeForm(id1);
const form2 = makeForm(id2);
const discard1 = makeEmitter();
const storageMap = new Map();
const localStorageMock = {
  getItem(k) { return storageMap.has(k) ? storageMap.get(k) : null; },
  setItem(k, v) { storageMap.set(k, String(v)); },
  removeItem(k) { storageMap.delete(k); },
};
const doc = Object.assign(makeEmitter(), {
  visibilityState: "visible",
  querySelectorAll(sel) {
    if (sel === "[data-su-form]") return [form1, form2];
    return [];
  },
  querySelector(sel) {
    if (sel === `[data-su-discard="${id1}"]`) return discard1;
    return null;
  },
});
const win = Object.assign(makeEmitter(), { setTimeout, clearTimeout, localStorage: localStorageMock });

let failMode = null;
let saves = 0;
let rejectPending;
async function liveFetch(url, opts) {
  if (url === `/items/${id1}/recover/draft`) {
    saves++;
    if (failMode === "pending") return new Promise((_, reject) => { rejectPending = reject; });
  }
  if (failMode === "offline") throw new Error("Simulated offline");
  if (failMode === "stale") {
    return {
      ok: false, status: 409,
      text: async () => JSON.stringify({ saved: false, stale: true, revision: 99, error: "Stale draft conflict" }),
    };
  }
  const headers = Object.assign({}, opts.headers || {}, {
    Authorization: auth, Origin: base, "Sec-Fetch-Site": "same-origin",
  });
  return globalThis.fetch(base + url, { method: opts.method, headers, body: opts.body, keepalive: Boolean(opts.keepalive) });
}

vm.runInNewContext(scriptSource, {
  window: win, document: doc, fetch: liveFetch,
  URLSearchParams, Date, Math, JSON, Error, console,
  setTimeout, clearTimeout,
});

async function waitFor(pred, label, timeoutMs = 4000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (pred()) return;
    await new Promise(r => setTimeout(r, 25));
  }
  assert.fail("Timed out waiting for: " + label);
}

(async () => {
  // 1. Live mode detection on form1 without affecting form2.
  assert.strictEqual(form1.getAttribute("data-detected-mode"), "empty");
  form1.fields.smart_input.value = "https://publisher.example/article";
  form1.fields.smart_input.emit("input");
  assert.strictEqual(form1.getAttribute("data-detected-mode"), "url");
  assert.match(form1.detectEl.textContent, /URL/i);
  assert.strictEqual(form2.getAttribute("data-detected-mode"), "empty");

  form1.fields.smart_input.value = "https://publisher.example/article\nSome pasted paragraph text here.";
  form1.fields.smart_input.emit("input");
  assert.strictEqual(form1.getAttribute("data-detected-mode"), "url_and_text");

  form1.fields.smart_input.value = "Standalone copied post text without URL.";
  form1.fields.smart_input.emit("input");
  assert.strictEqual(form1.getAttribute("data-detected-mode"), "text");

  // 2. Debounced autosave persists on live server & updates revision + confirm_token.
  await waitFor(() => form1.statusEl.getAttribute("data-draft-state") === "saved", "form1 saved");
  assert.match(form1.statusEl.textContent, /Draft saved/);
  assert.ok(Number(form1.revInput.value) >= 1);
  assert.ok(form1.tokenInput.value.length >= 8);

  // 3. Offline failure shows truthful error and keeps localStorage backup.
  failMode = "offline";
  form1.fields.note.value = "Private note offline";
  form1.fields.note.emit("input");
  await waitFor(() => form1.statusEl.getAttribute("data-draft-state") === "error", "form1 offline error");
  assert.match(form1.statusEl.textContent, /not saved/i);
  assert.ok(storageMap.has(`holocron:recovery-draft:${id1}`));

  // 4. 409 stale conflict shows truthful error and clears stale backup.
  failMode = "stale";
  form2.fields.smart_input.value = "https://publisher.example/conflict";
  form2.fields.smart_input.emit("input");
  await waitFor(() => form2.statusEl.getAttribute("data-draft-state") === "error", "form2 stale error");
  assert.match(form2.statusEl.textContent, /Stale draft conflict/);
  assert.ok(!storageMap.has(`holocron:recovery-draft:${id2}`));

  // 5. visibilitychange flushes dirty form1 when back online.
  failMode = null;
  doc.visibilityState = "hidden";
  doc.emit("visibilitychange");
  await waitFor(() => form1.statusEl.getAttribute("data-draft-state") === "saved", "form1 flushed on hidden");

  // 6. A pending save, a newer unsaved edit and pagehide cannot revive a discarded note.
  failMode = "pending";
  form1.fields.note.value = "Discard this";
  form1.fields.note.emit("change");
  form1.fields.note.value = "And this";
  form1.fields.note.emit("input");
  const beforeDiscard = saves;
  discard1.emit("submit");
  win.emit("pagehide");
  assert.strictEqual(saves, beforeDiscard);
  rejectPending(new Error("Late failure"));
  await new Promise(resolve => setTimeout(resolve, 600));
  win.emit("pagehide");
  assert.strictEqual(saves, beforeDiscard);
  assert.ok(!storageMap.has(`holocron:recovery-draft:${id1}`));
})().catch(err => { console.error(err); process.exit(1); });
"""
        proc = subprocess.run(
            [node, "-e", harness],
            env={
                "TEST_BASE": self.base,
                "TEST_CSRF": self.server.csrf_token,
                "TEST_AUTH": auth_header,
                "TEST_SCRIPT": js,
                "TEST_ID1": str(id1),
                "TEST_ID2": str(id2),
            },
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")


    def test_smart_revision(self):
        item = self._seed_blocked_item("https://old.example/")
        saved = recovery.save_draft(self.database, item, source_text="A newer draft.")
        path = f"/items/{item}/recover/smart"
        fields = {"draft_revision": "0", "smart_input": "https://new.example/", "confirm_token": "first"}
        status, _, body = self._raw_post(path, fields, accept="application/json")
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body)["revision"], saved["revision"])
        with connect(self.database) as connection:
            self.assertEqual(recovery.get_draft(connection, item)["source_text"], "A newer draft.")
        fields["draft_revision"] = str(saved["revision"])
        for _ in range(2):
            self.assertEqual(self._raw_post(path, fields)[0], 303)

    def test_strip_bounded_and_paged(self):
        def query_count():
            statements = []
            with connect(self.database) as connection:
                connection.set_trace_callback(statements.append)
                app.recovery_ui.render_home_unblock_strip(connection)
            return len(statements)

        first = self._seed_blocked_item("https://first.example/")
        baseline = query_count()
        with connect(self.database) as connection:
            for i in range(50):
                url = f"https://more.example/{i}"
                last = connection.execute(
                    "INSERT INTO source_items(canonical_url, original_url, status, created_at) "
                    "VALUES (?, ?, 'needs_owner_action', CURRENT_TIMESTAMP)", (url, url),
                ).lastrowid
        self.assertEqual(query_count(), baseline)
        self.assertIn("View all 51 blocked", self._raw_get("/")[2])
        page = self._raw_get("/?status=blocked&page=2")[2]
        self.assertIn(f'id="smart-unblock-{first}"', page)
        self.assertNotIn(f'id="smart-unblock-{last}"', page)

    def test_scope_change(self):
        item = self._seed_blocked_item("http://legacy.example/", blocked_host="legacy.example",
                                       blocked_host_reason="plain_http", blocked_host_approvable=True)
        for scope in ("discovery", "restricted"):
            with connect(self.database) as connection:
                connection.execute("UPDATE jobs SET acquisition_scope=? WHERE item_id=?", (scope, item))
                for summary in (acquisition_policy.blocked_host_summary(connection, item),
                                acquisition_policy.blocked_host_summaries(connection, [item])[item]):
                    self.assertFalse(summary["approvable"])
                    self.assertEqual(summary["reason_code"], f"{scope}_host_not_approved")
            for path in ("/", "/library", f"/items/{item}", f"/items/{item}/reader"):
                body = self._raw_get(path)[2]
                self.assertNotIn('action="/hosts/approve"', body)
                self.assertNotIn("legacy.example needs your approval", body)
            self.assertIsNone(json.loads(body)["approvable_host"])

    def test_csp_note(self):
        app.capture(self.database, "https://safe.example/", "/assets/smart-unblock.js")
        with app.connect(self.database) as connection:
            connection.execute(
                "INSERT INTO discovery_sources (name, url, terms_url, interval, keywords, approved_at, next_poll) "
                "VALUES (?, ?, ?, 3600, '', ?, ?)",
                ("/assets/smart-unblock.js", "https://feed.example/rss", "https://feed.example/terms",
                 "2026-12-20T00:00:00+00:00", "2026-12-20T00:00:00+00:00"),
            )
        _, headers, body = self._raw_get("/sources")
        self.assertIn("/assets/smart-unblock.js", body)
        self.assertNotIn("connect-src", headers["Content-Security-Policy"])
        self.assertEqual(self._raw_get("/assets/smart-unblock.js", password=None)[1]["Content-Security-Policy"],
                         "default-src 'none'")

    def test_smart_item_range(self):
        self.assertEqual(self._raw_post(f"/items/{2**63}/recover/smart", {"smart_input": "Hello"})[0], 404)


if __name__ == "__main__":
    unittest.main()

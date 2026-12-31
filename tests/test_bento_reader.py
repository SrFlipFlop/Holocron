"""TDD tests for the full-width Bento source grid and Slide-Over Reader (#32)."""
import base64
import http.client
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError

from holocron import app, reader_ui, recovery, review, workspace, workspace_queries
from holocron.worker import process_next


class BentoQueriesTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "bento-queries.sqlite3"
        app.initialize(self.database)

    def _seed_analyzed(
        self,
        url,
        title,
        *,
        topic="Agent Architecture",
        brief="Brief summary text.",
        detailed="Detailed explanation text.",
        takeaways=None,
        claims=None,
        text=None,
        coverage="full",
        note="",
    ):
        item_id = app.capture(self.database, url, note)
        body_text = text or ("Evidence sentence for " + title + ". ") * 20
        process_next(
            self.database,
            fetcher=lambda _: {
                "title": title,
                "publisher": "Example Lab",
                "coverage": coverage,
                "text": body_text,
            },
            analyzer=lambda _: {
                "brief_summary": brief,
                "detailed_summary": detailed,
                "takeaways": takeaways if takeaways is not None else [
                    {"kind": "claim", "text": "Primary claim from " + title},
                    {"kind": "application", "text": "Practical step from " + title},
                ],
                "claims": claims if claims is not None else [
                    {"text": "Primary claim from " + title, "passage_id": 1},
                ],
                "topic": topic,
            },
        )
        return item_id

    def test_batched_card_metadata_includes_brief_topic_host_read_time_and_takeaway_counts(self):
        item_id = self._seed_analyzed(
            "https://www.arxiv.org/html/2601.04812v1",
            "Bounded Context Compaction",
            topic="Initial Topic",
            brief="Cuts token drift without losing provenance.",
            text=("Span-verified state checkpoints preserve auditability. " * 45),
            coverage="full",
        )
        with app.connect(self.database) as conn:
            review.decide(
                conn,
                1,
                {
                    "decision": "correct",
                    "topic": "Agent Systems",
                    "body": "",
                    "acknowledge": "yes",
                },
            )
        blocked_id = app.capture(self.database, "https://lnkd.in/p/blocked-1", "")
        with app.connect(self.database) as conn:
            conn.execute(
                "UPDATE source_items SET status='needs_owner_action' WHERE id=?",
                (blocked_id,),
            )
            conn.execute(
                "UPDATE jobs SET status='needs_owner_action', last_error='Article fetch: HTTP 403', "
                "blocked_host='lnkd.in', blocked_host_reason='login_wall', blocked_host_approvable=0 "
                "WHERE item_id=?",
                (blocked_id,),
            )
            items = workspace_queries.source_items(
                conn,
                include_card_metadata=True,
                include_takeaway_counts=True,
            )

        by_id = {item["id"]: item for item in items}
        ready = by_id[item_id]
        self.assertEqual(ready["host"], "arxiv.org")
        self.assertEqual(ready["brief_summary"], "Cuts token drift without losing provenance.")
        self.assertEqual(ready["coverage"], "full")
        self.assertEqual(ready["topic"], "Agent Systems")
        self.assertEqual(ready["takeaway_count"], 2)
        self.assertTrue(ready["read_time"].endswith(" min"))
        self.assertTrue(ready["created_at"])

        blocked = by_id[blocked_id]
        self.assertEqual(blocked["host"], "lnkd.in")
        self.assertEqual(blocked["blocked_host"], "lnkd.in")
        self.assertEqual(blocked["blocked_host_reason"], "login_wall")
        self.assertIsNone(blocked["takeaway_count"])

    def test_batched_card_metadata_falls_back_to_published_page_topic_and_owner_text_host(self):
        item_id = self._seed_analyzed(
            "https://example.org/notes/1",
            "Published Page Item",
            topic="",
            brief="Page fallback brief.",
            text="Substantive text for published page fallback topic.",
        )
        with app.connect(self.database) as conn:
            conn.execute("UPDATE proposals SET topic='' WHERE id=1")
            conn.execute(
                "INSERT INTO knowledge_pages (topic) VALUES ('Fallback Wiki Topic')"
            )
            conn.execute(
                "INSERT INTO page_versions (page_id, proposal_id, body, citations, human_edited, created_at) "
                "VALUES (1, 1, 'Synthesis body.', '[{\"version\": 1, \"passage\": 1, \"text\": \"Primary claim\"}]', 0, '2026-12-19T12:00:00+00:00')"
            )
            conn.execute(
                "UPDATE source_items SET original_url='owner-text://1' WHERE id=?",
                (item_id,),
            )
            items = workspace_queries.source_items(
                conn,
                include_card_metadata=True,
                include_takeaway_counts=False,
            )

        ready = items[0]
        self.assertEqual(ready["host"], "Owner text")
        self.assertEqual(ready["topic"], "Fallback Wiki Topic")
        self.assertIsNone(ready["takeaway_count"])

    def test_batched_card_metadata_uses_constant_sql_query_count_and_skips_takeaways_when_disabled(self):
        for idx in range(1, 3):
            self._seed_analyzed(f"https://example.com/item-{idx}", f"Item {idx}")

        with app.connect(self.database) as conn:
            queries_two = []
            conn.set_trace_callback(queries_two.append)
            try:
                workspace_queries.source_items(
                    conn,
                    include_card_metadata=True,
                    include_takeaway_counts=True,
                )
            finally:
                conn.set_trace_callback(None)

        for idx in range(3, 16):
            self._seed_analyzed(f"https://example.com/item-{idx}", f"Item {idx}")

        with app.connect(self.database) as conn:
            queries_fifteen = []
            conn.set_trace_callback(queries_fifteen.append)
            try:
                items = workspace_queries.source_items(
                    conn,
                    include_card_metadata=True,
                    include_takeaway_counts=True,
                )
            finally:
                conn.set_trace_callback(None)

            self.assertEqual(len(items), 15)
            self.assertEqual(len(queries_two), len(queries_fifteen))

            queries_no_takeaways = []
            conn.set_trace_callback(queries_no_takeaways.append)
            try:
                items_no_tk = workspace_queries.source_items(
                    conn,
                    include_card_metadata=True,
                    include_takeaway_counts=False,
                )
            finally:
                conn.set_trace_callback(None)

        joined = "\n".join(queries_no_takeaways).lower()
        self.assertNotIn("from takeaways", joined)
        self.assertNotIn("from claims", joined)
        self.assertNotIn("detailed_summary", joined)
        self.assertTrue(all(item["takeaway_count"] is None for item in items_no_tk))


class BentoGridRenderTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "bento-grid.sqlite3"
        app.initialize(self.database)

    def _seed_ready(self, url, title, *, topic="AI Systems", brief="Short useful brief.", takeaways=2, note=""):
        item_id = app.capture(self.database, url, note)
        tk_list = [
            {"kind": "claim" if idx == 0 else "application", "text": f"Takeaway {idx + 1} for {title}"}
            for idx in range(takeaways)
        ]
        process_next(
            self.database,
            fetcher=lambda _: {
                "title": title,
                "publisher": "Example Press",
                "coverage": "full",
                "text": (f"Evidence passage for {title}. " * 40),
            },
            analyzer=lambda _: {
                "brief_summary": brief,
                "detailed_summary": f"UNIQUE_DETAILED_TERM_{item_id} for {title}",
                "takeaways": tk_list,
                "claims": [{"text": f"Evidence passage for {title}.", "passage_id": 1}],
                "topic": topic,
            },
        )
        return item_id

    def test_provider_retry_is_not_a_publisher_block(self):
        item_id = app.capture(self.database, "https://example.com/provider", "")

        def unavailable(_):
            raise HTTPError("https://provider.example", 429, "Busy", {"Retry-After": "600"}, None)

        with self.assertRaises(HTTPError):
            process_next(self.database, fetcher=lambda _: {
                "publisher": "Publisher", "coverage": "full",
                "title": "Already retained", "text": "Evidence from the publisher. " * 20,
            }, analyzer=unavailable)
        with app.connect(self.database) as conn:
            self.assertEqual(workspace_queries.shell_summary(conn)["blocked_count"], 0)
            self.assertNotIn("Already retained", workspace.render(conn, "/?status=blocked")[1])
            for path in ("/", "/library"):
                body = workspace.render(conn, path)[1]
                self.assertIn("Analysis will retry", body)
                self.assertNotIn("publisher asked", body)
                self.assertNotIn("data-su-card", body)
            payload = reader_ui.reader_payload(conn, item_id)
            self.assertIn("Analysis will retry", payload["working_summary"])
            self.assertEqual(payload["blocker_summary"], "")
            self.assertNotIn("data-su-card", reader_ui.render(conn, f"/items/{item_id}")[1])

    def test_publisher_retry_and_analysis_auth_failure_have_distinct_actions(self):
        publisher = app.capture(self.database, "https://example.com/busy", "")

        def busy(url):
            raise HTTPError(url, 429, "Busy", {"Retry-After": "600"}, None)

        with self.assertRaises(HTTPError):
            process_next(self.database, fetcher=busy, analyzer=lambda _: self.fail("unexpected analysis"))

        provider = app.capture(self.database, "https://example.com/auth", "")

        def unauthorized(_):
            raise HTTPError("https://provider.example", 401, "Unauthorized", {}, None)

        with self.assertRaises(HTTPError):
            process_next(self.database, fetcher=lambda _: {
                "publisher": "Publisher", "coverage": "full",
                "title": "Already retained", "text": "Evidence from the publisher. " * 20,
            }, analyzer=unauthorized)

        with app.connect(self.database) as conn:
            self.assertEqual(workspace_queries.shell_summary(conn)["blocked_count"], 1)
            blocked = workspace.render(conn, "/?status=blocked")[1]
            self.assertIn(f'data-su-card="{publisher}"', blocked)
            self.assertNotIn(f'data-item-id="{provider}"', blocked)
            self.assertIn("publisher asked", reader_ui.reader_payload(conn, publisher)["blocker_summary"])
            payload = reader_ui.reader_payload(conn, provider)
            self.assertEqual(payload["status_label"], "Analysis paused")
            self.assertIn("retry the job", payload["working_summary"])
            self.assertNotIn("data-su-card", reader_ui.render(conn, f"/items/{provider}")[1])

    def test_unpromoted_discovery_is_not_waiting_for_analysis(self):
        with app.connect(self.database) as conn:
            item_id = conn.execute(
                "INSERT INTO source_items (canonical_url,original_url,status,created_at) "
                "VALUES ('https://example.com/new','https://example.com/new','discovered','2026-01-01')"
            ).lastrowid
            self.assertEqual(workspace_queries.shell_summary(conn)["working_count"], 0)
            for path in ("/", "/library"):
                body = workspace.render(conn, path)[1]
                self.assertIn("Promote for analysis", body)
                self.assertNotIn("Waiting for analysis", body)
            payload = reader_ui.reader_payload(conn, item_id)
            self.assertEqual(payload["status_label"], "Discovered")
            self.assertIn("Promote for analysis", payload["working_summary"])

    def test_home_and_library_render_bento_cards_without_backend_jargon_while_inbox_keeps_list(self):
        ready_id = self._seed_ready(
            "https://arxiv.org/html/2601.00001v1",
            "Ready Research Paper",
            topic="Agent Architecture",
            brief="Replaces raw logs with verified checkpoints.",
            takeaways=2,
            note="Private note kept separate.",
        )
        working_id = app.capture(self.database, "https://example.com/retained-only", "")
        blocked_id = app.capture(self.database, "https://lnkd.in/p/epDnMxJS", "")
        with app.connect(self.database) as conn:
            conn.execute("UPDATE source_items SET status='needs_owner_action' WHERE id=?", (blocked_id,))
            conn.execute(
                "UPDATE jobs SET status='needs_owner_action', last_error='Article fetch: HTTP 403 SECRET_TOKEN_123', "
                "blocked_host='lnkd.in', blocked_host_reason='login_wall', blocked_host_approvable=0 "
                "WHERE item_id=?",
                (blocked_id,),
            )
            home_title, home_body = workspace.render(conn, "/")
            lib_title, lib_body = workspace.render(conn, "/library")
            lib_q_title, lib_q_body = workspace.render(conn, "/library?q=checkpoints")
            inbox_title, inbox_body = workspace.render(conn, "/inbox")

        self.assertEqual(home_title, "Home")
        self.assertEqual(lib_title, "Knowledge library")
        self.assertEqual(lib_q_title, "Knowledge library")
        self.assertEqual(inbox_title, "Source inbox")

        # Home renders Bento grid with Ready, Working, and 5s fix cards.
        self.assertIn('class="bento-grid"', home_body)
        self.assertNotIn('class="source-list"', home_body)
        self.assertIn("<h2>Source items</h2>", home_body)
        self.assertNotIn("Background analysis is paused.", home_body)
        self.assertIn(f'data-item-id="{ready_id}"', home_body)
        self.assertIn(f'href="/items/{ready_id}"', home_body)
        self.assertNotIn('data-open-reader=', home_body)
        self.assertIn("Ready</span>", home_body)
        self.assertIn("Agent Architecture", home_body)
        self.assertIn("arxiv.org", home_body)
        self.assertIn("Replaces raw logs with verified checkpoints.", home_body)
        self.assertIn("2 takeaways", home_body)

        self.assertIn(f'data-item-id="{working_id}"', home_body)
        self.assertIn("Working</span>", home_body)
        self.assertIn("Waiting for analysis", home_body)
        # Critical pitfall check: un-fetched URL used as fallback title appears ONCE.
        self.assertEqual(home_body.count("https://example.com/retained-only"), 1)

        self.assertIn(f'data-item-id="{blocked_id}"', home_body)
        self.assertIn("5s fix</span>", home_body)
        self.assertIn("LinkedIn", home_body)
        self.assertNotIn("Worker issue:", home_body)
        self.assertNotIn("needs_owner_action", home_body)
        self.assertNotIn("retry_at", home_body)
        self.assertNotIn("SECRET_TOKEN_123", home_body)

        # Library renders Bento grid; search query includes takeaway counts.
        self.assertIn('class="bento-grid"', lib_body)
        self.assertNotIn('class="source-list"', lib_body)
        self.assertIn('class="bento-grid"', lib_q_body)
        self.assertIn("2 takeaways", lib_q_body)

        for body in (home_body, lib_body):
            self.assertEqual(body.count(f'data-su-card="{blocked_id}"'), 1)
            self.assertEqual(body.count('src="/assets/smart-unblock.js"'), 1)

        # Inbox keeps legacy _source_list markup.
        self.assertIn('class="source-list"', inbox_body)
        self.assertNotIn('class="bento-grid"', inbox_body)

    def test_empty_library_query_renders_bento_cards_without_takeaway_text_claims_or_detailed_summary_sql(self):
        self._seed_ready(
            "https://example.com/sql-check",
            "SQL Scalability Paper",
            topic="Scalability",
            brief="Fast bounded rendering.",
            takeaways=1,
        )
        with app.connect(self.database) as conn:
            queries = []
            conn.set_trace_callback(queries.append)
            try:
                _, body = workspace.render(conn, "/library")
            finally:
                conn.set_trace_callback(None)

        joined = "\n".join(queries).lower()
        self.assertIn('class="bento-grid"', body)
        self.assertIn("SQL Scalability Paper", body)
        self.assertIn("1 takeaway", body)
        self.assertEqual(joined.count("from takeaways"), 1)
        self.assertIn("select analysis_id, count(*) from takeaways where analysis_id in (", joined)
        self.assertNotIn("from claims", joined)
        self.assertNotIn("detailed_summary", joined)

    def test_bento_card_escapes_untrusted_title_topic_and_summary(self):
        self._seed_ready(
            "https://example.com/xss",
            "Paper <script>alert(1)</script>",
            topic="Topic <b>bold</b>",
            brief="Brief <img src=x onerror=alert(2)>",
            takeaways=1,
        )
        with app.connect(self.database) as conn:
            _, body = workspace.render(conn, "/")
        self.assertNotIn("<script>", body)
        self.assertNotIn("<img ", body)
        self.assertNotIn("<b>bold</b>", body)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", body)
        self.assertIn("Topic &lt;b&gt;bold&lt;/b&gt;", body)
        self.assertIn("&lt;img src=x onerror=alert(2)&gt;", body)


class SlideOverReaderEndpointTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "reader-http.sqlite3"
        self.start_server()
        self.addCleanup(self.stop_server)

    def start_server(self):
        self.server = app.create_server("127.0.0.1", 0, self.database, "reader-secret")
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()

    def stop_server(self):
        if getattr(self, "server", None) is None:
            return
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()
        self.server = None

    def _raw_get(self, path, *, password="reader-secret"):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            headers = {}
            if password is not None:
                token = base64.b64encode(f"owner:{password}".encode("utf-8")).decode("ascii")
                headers["Authorization"] = f"Basic {token}"
            conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            body = response.read().decode("utf-8", errors="replace")
            return response.status, dict(response.getheaders()), body
        finally:
            conn.close()

    def _seed_analyzed(self, url, title, *, note="My private reflection <tag>"):
        item_id = app.capture(self.database, url, note)
        process_next(
            self.database,
            fetcher=lambda _: {
                "title": title,
                "publisher": "Example Lab",
                "published_at": "2026-12-10",
                "coverage": "full",
                "text": (
                    "First retained passage about checkpoints.\n"
                    "Second retained passage about auditability."
                ),
            },
            analyzer=lambda _: {
                "brief_summary": "Concise brief for " + title,
                "detailed_summary": "Detailed explanation for " + title,
                "takeaways": [
                    {"kind": "claim", "text": "Checkpoints cut drift by 61%."},
                    {"kind": "interpretation", "text": "State separation matters more than window size."},
                    {"kind": "application", "text": "Snapshot tool outputs after each turn."},
                ],
                "claims": [
                    {"text": "Checkpoints cut drift by 61%.", "passage_id": 1},
                    {"text": "Unsupported claim check.", "passage_id": 99},
                ],
                "topic": "Agent Architecture",
            },
        )
        return item_id

    def test_linked_reader_notes_loaded_in_batch(self):
        target = self._seed_analyzed("https://example.com/direct", "Direct")
        origins = [app.capture(self.database, f"https://example.com/{n}", f"Note {n}") for n in range(4)]
        with app.connect(self.database) as conn:
            conn.executemany(
                "INSERT INTO source_associations (origin_item_id, target_item_id, relation, note, created_at) "
                "VALUES (?, ?, 'direct_source_recovery', '', '2026-12-19T12:00:00+00:00')",
                [(origin, target) for origin in origins],
            )
            queries = []
            conn.set_trace_callback(queries.append)
            payload = app.reader_ui.reader_payload(conn, target)
            conn.set_trace_callback(None)
        self.assertEqual([note["origin_id"] for note in payload["personal_notes"]], [None, *origins])
        self.assertLessEqual(sum("from captures" in q.lower() for q in queries), 2)

    def test_reader_out_of_range_returns_json_not_found(self):
        for value in ("9223372036854775808", "9" * 5000):
            status, _, body = self._raw_get(f"/items/{value}/reader")
            self.assertEqual(status, 404)
            self.assertEqual(json.loads(body), {"error": "Not found"})

    def test_reader_json_endpoint_auth_not_found_and_security_headers(self):
        item_id = self._seed_analyzed("https://arxiv.org/html/2601.04812v1", "Slide-Over Paper")
        st_unauth, _, body_unauth = self._raw_get(f"/items/{item_id}/reader", password=None)
        self.assertEqual(st_unauth, 401)
        self.assertNotIn("Slide-Over Paper", body_unauth)

        st_404, hdrs_404, body_404 = self._raw_get("/items/999/reader")
        self.assertEqual(st_404, 404)
        self.assertIn("application/json", hdrs_404.get("Content-Type", ""))
        self.assertEqual(hdrs_404.get("Content-Security-Policy"), "default-src 'none'")
        self.assertEqual(json.loads(body_404)["error"], "Not found")

        st_200, hdrs_200, body_200 = self._raw_get(f"/items/{item_id}/reader")
        self.assertEqual(st_200, 200)
        self.assertEqual(hdrs_200.get("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(hdrs_200.get("Content-Security-Policy"), "default-src 'none'")
        self.assertEqual(hdrs_200.get("Cache-Control"), "no-store")
        self.assertEqual(hdrs_200.get("X-Content-Type-Options"), "nosniff")

        data = json.loads(body_200)
        self.assertEqual(data["id"], item_id)
        self.assertEqual(data["status"], "ready")
        self.assertEqual(data["status_label"], "Ready")
        self.assertEqual(data["title"], "Slide-Over Paper")
        self.assertEqual(data["host"], "arxiv.org")
        self.assertEqual(data["coverage"], "full")
        self.assertEqual(data["coverage_label"], "Full")
        self.assertEqual(data["topic"], "Agent Architecture")
        self.assertEqual(data["topic_url"], "/topics?name=Agent+Architecture")
        self.assertEqual(data["brief_summary"], "Concise brief for Slide-Over Paper")
        self.assertEqual(data["detailed_summary"], "Detailed explanation for Slide-Over Paper")
        self.assertEqual(len(data["takeaways"]), 3)
        self.assertEqual([t["kind"] for t in data["takeaways"]], ["claim", "interpretation", "application"])
        self.assertEqual(data["takeaways"][0]["passage_text"], "First retained passage about checkpoints.")
        self.assertEqual(data["takeaways"][1]["passage_text"], "")
        self.assertEqual(len(data["claims"]), 2)
        self.assertTrue(data["claims"][0]["passage_url"].startswith(f"/sources/{data['version_id']}#passage-"))
        self.assertIsNone(data["claims"][1]["passage_id"])
        self.assertEqual(len(data["passages"]), 2)
        self.assertEqual(data["personal_notes"][0]["text"], "My private reflection <tag>")
        self.assertEqual(data["proposal_url"], "/proposals/1")

        # Standalone /items/<id> renders complete HTML and loads the Wikipedia Reader enhancement script.
        st_html, hdrs_html, html_body = self._raw_get(f"/items/{item_id}")
        self.assertEqual(st_html, 200)
        self.assertIn('/assets/workspace-reader.js', html_body)
        self.assertIn("connect-src 'self'", hdrs_html.get("Content-Security-Policy", ""))
        for expected in (
            "Slide-Over Paper",
            "Concise brief for Slide-Over Paper",
            "Detailed explanation for Slide-Over Paper",
            "Checkpoints cut drift by 61%.",
            "First retained passage about checkpoints.",
            "Capture history",
            "My private reflection &lt;tag&gt;",
        ):
            self.assertIn(expected, html_body)

    def test_reader_json_endpoint_blocked_working_and_resolved_states(self):
        target_id = self._seed_analyzed("https://example.com/direct-target", "Direct Target Paper", note="Target note")
        working_id = app.capture(self.database, "https://example.com/working-item", "Working note")
        blocked_id = app.capture(self.database, "https://lnkd.in/p/blocked-reader", "Blocked note")
        resolved_id = app.capture(self.database, "https://x.com/user/status/999", "Origin note")
        with app.connect(self.database) as conn:
            conn.execute("UPDATE source_items SET status='needs_owner_action' WHERE id=?", (blocked_id,))
            conn.execute(
                "UPDATE jobs SET status='needs_owner_action', last_error='Article fetch: HTTP 403 sk-secret1234567890' "
                "WHERE item_id=?",
                (blocked_id,),
            )
            conn.execute("UPDATE source_items SET status='resolved' WHERE id=?", (resolved_id,))
            conn.execute("UPDATE jobs SET status='resolved' WHERE item_id=?", (resolved_id,))
            conn.execute(
                "INSERT INTO source_associations (origin_item_id, target_item_id, relation, note, created_at) "
                "VALUES (?, ?, 'direct_source_recovery', '', '2026-12-19T12:00:00+00:00')",
                (resolved_id, target_id),
            )

        w_data = json.loads(self._raw_get(f"/items/{working_id}/reader")[2])
        self.assertEqual(w_data["status"], "working")
        self.assertEqual(w_data["status_label"], "Working")
        self.assertIn("Waiting for analysis", w_data["working_summary"])
        self.assertEqual(w_data["personal_notes"][0]["text"], "Working note")

        b_data = json.loads(self._raw_get(f"/items/{blocked_id}/reader")[2])
        self.assertEqual(b_data["status"], "blocked")
        self.assertEqual(b_data["status_label"], "5s fix")
        self.assertIn("LinkedIn requires sign-in", b_data["blocker_summary"])
        self.assertNotIn("sk-secret1234567890", json.dumps(b_data))
        self.assertEqual(b_data["recover_url"], f"/items/{blocked_id}/recover")
        self.assertEqual(b_data["personal_notes"][0]["text"], "Blocked note")

        r_data = json.loads(self._raw_get(f"/items/{resolved_id}/reader")[2])
        self.assertEqual(r_data["status"], "resolved")
        self.assertEqual(r_data["resolved_target"]["id"], target_id)
        self.assertEqual(r_data["resolved_target"]["title"], "Direct Target Paper")
        self.assertEqual(r_data["personal_notes"][0]["text"], "Origin note")

    def test_reader_js_asset_auth_csp_and_shell_boundaries(self):
        for name in ("workspace-reader", "workspace-shell", "recovery-draft"):
            status, headers, _ = self._raw_get(f"/assets/{name}.js", password=None)
            self.assertEqual(status, 401)
            self.assertEqual(headers["Content-Security-Policy"], "default-src 'none'")
        st, hdrs, js = self._raw_get("/assets/workspace-reader.js")
        self.assertEqual(st, 200)
        self.assertIn("application/javascript", hdrs.get("Content-Type", ""))
        self.assertEqual(hdrs.get("Content-Security-Policy"), "default-src 'none'")
        self.assertIn("data-wr-reader", js)
        self.assertNotIn("innerHTML", js)

        item_id = self._seed_analyzed("https://example.com/csp-reader", "CSP Reader Paper", note="/assets/workspace-reader.js")
        reader_csp = (
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; "
            "connect-src 'self'; form-action 'self'; base-uri 'none'"
        )
        shell_csp = (
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; "
            "form-action 'self'; base-uri 'none'"
        )
        for route in ("/", "/library", "/search"):
            with self.subTest(route=route):
                r_st, r_hdrs, r_body = self._raw_get(route)
                self.assertEqual(r_st, 200)
                self.assertEqual(r_hdrs.get("Content-Security-Policy"), reader_csp)
                self.assertNotIn('id="reader-overlay"', r_body)
                self.assertNotIn('id="reader-sheet"', r_body)
                self.assertNotIn('src="/assets/workspace-reader.js"', r_body)
                self.assertNotRegex(r_body, r"\bon(?:click|submit|input|change|keydown|keyup|load)\s*=")
                self.assertEqual(len(re.findall(r"<style\b", r_body, flags=re.IGNORECASE)), 1)

        for route in ("/inbox", "/backlog", "/engine", "/settings"):
            with self.subTest(route=route):
                s_st, s_hdrs, s_body = self._raw_get(route)
                self.assertEqual(s_st, 200)
                self.assertEqual(s_hdrs.get("Content-Security-Policy"), reader_csp)
                self.assertNotIn('src="/assets/workspace-reader.js"', s_body)

        r_st, r_hdrs, r_body = self._raw_get(f"/items/{item_id}")
        self.assertEqual(r_st, 200)
        self.assertEqual(r_hdrs.get("Content-Security-Policy"), reader_csp)
        self.assertIn('src="/assets/workspace-reader.js"', r_body)

        for route in ("/sources",):
            with self.subTest(route=route):
                s_st, s_hdrs, s_body = self._raw_get(route)
                self.assertEqual(s_st, 200)
                self.assertEqual(s_hdrs.get("Content-Security-Policy"), shell_csp)
                self.assertNotIn('src="/assets/workspace-reader.js"', s_body)
                self.assertNotIn("connect-src", s_hdrs.get("Content-Security-Policy", ""))


if __name__ == "__main__":
    unittest.main()

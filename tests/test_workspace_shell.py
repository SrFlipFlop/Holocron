"""TDD tests for the responsive workspace shell (#31)."""
import base64
import http.client
import re
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

from holocron import app, recovery, review, runtime, workspace, workspace_queries
from holocron.worker import process_next


class WorkspaceShellQueriesTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "shell.sqlite3"
        app.initialize(self.database)

    def _capture(self, url, note=""):
        return app.capture(self.database, url, note)

    def _propose(self, url, title, topic="Security", passage_id=1):
        item_id = self._capture(url, f"Note for {title}")
        text = f"{title} retained evidence."
        process_next(
            self.database,
            lambda _: {"title": title, "publisher": "Example", "text": text},
            lambda _: {
                "brief_summary": f"Brief: {title}",
                "detailed_summary": text,
                "takeaways": [{"kind": "claim", "text": text}],
                "claims": [{"text": text, "passage_id": passage_id}],
                "topic": topic,
            },
        )
        return item_id

    def test_status_counts_and_filtering_exclude_resolved_and_classify_cleanly(self):
        # 1. Ready item proposed FIRST so process_next consumes it cleanly.
        ready_id = self._propose("https://example.com/ready", "Ready report", topic="AI Security")

        # 2. Working item (captured, waiting job)
        working_id = self._capture("https://example.com/working")

        # 3. Blocked via needs_owner_action
        blocked_err_id = self._capture("https://example.com/blocked-err")
        with app.connect(self.database) as conn:
            conn.execute("UPDATE source_items SET status='needs_owner_action' WHERE id=?", (blocked_err_id,))
            conn.execute(
                "UPDATE jobs SET status='needs_owner_action', last_error='HTTP 403' WHERE item_id=?",
                (blocked_err_id,),
            )

        # 4. Blocked via active recovery draft
        blocked_draft_id = self._capture("https://example.com/blocked-draft")
        recovery.save_draft(
            self.database,
            blocked_draft_id,
            target_url="https://publisher.example/recovered",
            title="",
            attribution="",
            coverage="excerpt",
            source_text="",
            note="",
        )

        # 5. Blocked via social needs_selection
        blocked_social_id = self._capture("https://x.com/alice/status/123")
        with app.connect(self.database) as conn:
            conn.execute(
                "INSERT INTO social_post_contexts (item_id, platform, observed_at, resolution_state, candidates_json) "
                "VALUES (?, 'x', ?, 'needs_selection', '[{\"url\":\"https://example.com/a\"}]')",
                (blocked_social_id, datetime.now(timezone.utc).isoformat()),
            )

        # 6. Resolved origin item linked to ready item (must be excluded from blocked/ready/working)
        resolved_origin_id = self._capture("https://lnkd.in/p/resolved")
        with app.connect(self.database) as conn:
            conn.execute("UPDATE source_items SET status='resolved' WHERE id=?", (resolved_origin_id,))
            conn.execute("UPDATE jobs SET status='resolved' WHERE item_id=?", (resolved_origin_id,))
            conn.execute(
                "INSERT INTO source_associations (origin_item_id, target_item_id, relation, note, created_at) "
                "VALUES (?, ?, 'direct_source_recovery', '', ?)",
                (resolved_origin_id, ready_id, datetime.now(timezone.utc).isoformat()),
            )

        with app.connect(self.database) as conn:
            summary = workspace_queries.shell_summary(conn)
            self.assertEqual(summary["total_items"], 6)
            self.assertEqual(summary["blocked_count"], 3)
            self.assertEqual(summary["ready_count"], 1)
            self.assertEqual(summary["working_count"], 1)
            self.assertEqual(summary["waiting_count"], 3)  # working, draft, social
            self.assertEqual(summary["running_count"], 0)

            blocked_ids = {i["id"] for i in workspace_queries.source_items(conn, status_filter="blocked")}
            ready_ids = {i["id"] for i in workspace_queries.source_items(conn, status_filter="ready")}
            working_ids = {i["id"] for i in workspace_queries.source_items(conn, status_filter="working")}

        self.assertEqual(blocked_ids, {blocked_err_id, blocked_draft_id, blocked_social_id})
        self.assertEqual(ready_ids, {ready_id})
        self.assertEqual(working_ids, {working_id})
        self.assertNotIn(resolved_origin_id, blocked_ids | ready_ids | working_ids)

    def test_topic_filtering_uses_reviewed_topics_and_published_citations(self):
        self._propose("https://example.com/one", "First report", topic="Old Topic")
        with app.connect(self.database) as conn:
            review.decide(
                conn,
                1,
                {
                    "decision": "correct",
                    "topic": "Defence & <script>",
                    "body": "",
                    "acknowledge": "yes",
                },
            )
        self._propose("https://example.com/two", "Second report", topic="Other Topic")
        self._propose("https://example.com/three", "Third report", topic="Defence & <script>")

        with app.connect(self.database) as conn:
            summary = workspace_queries.shell_summary(conn)
            topics = dict(summary["topics"])
            self.assertIn("Defence & <script>", topics)
            self.assertEqual(topics["Defence & <script>"], 2)
            self.assertEqual(topics["Other Topic"], 1)
            self.assertNotIn("Old Topic", topics)

            filtered = workspace_queries.source_items(conn, topic_filter="Defence & <script>")
            self.assertEqual({i["id"] for i in filtered}, {1, 3})

            _, body = workspace.render(conn, "/?topic=Defence+%26+%3Cscript%3E")
            self.assertNotIn("<script>", body)
            self.assertIn("Defence &amp; &lt;script&gt;", body)
            self.assertIn("First report", body)
            self.assertIn("Third report", body)
            self.assertNotIn("Second report", body)

    def test_shell_summary_reports_engine_policy_admissions_and_pauses(self):
        credentials = Path(self.directory.name) / "auth.json"
        credentials.write_text("{}")
        now_iso = datetime.now(timezone.utc).isoformat()
        with app.connect(self.database) as conn:
            runtime.save(
                conn,
                {
                    "analysis_enabled": "yes",
                    "plan_consent": "yes",
                    "hosts_consent": "yes",
                    "allowed_hosts": "example.com",
                    "workload_cap": "10",
                },
                credentials,
            )
            conn.execute(
                "INSERT INTO source_items (canonical_url, original_url, created_at) VALUES (?, ?, ?)",
                ("https://example.com/adm", "https://example.com/adm", now_iso),
            )
            conn.execute("INSERT INTO jobs (item_id, status, created_at) VALUES (1, 'running', ?)", (now_iso,))
            conn.execute("INSERT INTO analysis_admissions (job_id, admitted_at) VALUES (1, ?)", (now_iso,))
            conn.execute("INSERT INTO provider_pause (id, reason, retry_at) VALUES (1, 'HTTP 429', NULL)")
            conn.execute(
                "INSERT INTO discovery_sources (name, url, terms_url, interval, keywords, approved_at, next_poll) "
                "VALUES ('Feed A', 'https://example.com/feed', 'https://example.com/terms', 3600, '', ?, ?)",
                (now_iso, now_iso),
            )
            summary = workspace_queries.shell_summary(conn)

        self.assertTrue(summary["analysis_enabled"])
        self.assertEqual(summary["workload_cap"], 10)
        self.assertEqual(summary["admitted_24h"], 1)
        self.assertEqual(summary["running_count"], 1)
        self.assertEqual(summary["sources_count"], 1)
        self.assertTrue(summary["has_pause"])


class WorkspaceShellHTTPTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "shell-http.sqlite3"
        self.start_server()
        self.addCleanup(self.stop_server)

    def start_server(self):
        self.server = app.create_server("127.0.0.1", 0, self.database, "shell-secret")
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def stop_server(self):
        if getattr(self, "server", None) is None:
            return
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()
        self.server = None

    def _raw_get(self, path, *, password="shell-secret"):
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

    def _raw_post(self, path, fields, *, password="shell-secret", origin=None, csrf=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            payload = dict(fields)
            if csrf and "csrf_token" not in payload:
                payload["csrf_token"] = self.server.csrf_token
            headers = {
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": origin if origin is not None else self.base,
            }
            if password is not None:
                token = base64.b64encode(f"owner:{password}".encode("utf-8")).decode("ascii")
                headers["Authorization"] = f"Basic {token}"
            conn.request("POST", path, body=urlencode(payload).encode("utf-8"), headers=headers)
            response = conn.getresponse()
            body = response.read().decode("utf-8", errors="replace")
            return response.status, dict(response.getheaders()), body
        finally:
            conn.close()

    def _seed_analyzed(self, url, title, topic="Agent Architecture"):
        item_id = app.capture(self.database, url, f"Private note for {title}")
        process_next(
            self.database,
            fetcher=lambda _: {"title": title, "publisher": "Example", "text": f"{title} retained text."},
            analyzer=lambda _: {
                "brief_summary": f"Summary of {title}.",
                "detailed_summary": f"Detailed summary of {title}.",
                "takeaways": [{"kind": "claim", "text": f"Takeaway from {title}."}],
                "claims": [{"text": f"{title} retained text.", "passage_id": 1}],
                "topic": topic,
            },
        )
        return item_id

    def test_home_renders_desktop_and_mobile_shell_markup_with_csrf_protection(self):
        self._seed_analyzed("https://example.com/one", "Shell Test Paper", topic="AI Systems")
        status, headers, body = self._raw_get("/")
        self.assertEqual(status, 200)
        self.assertIn("<title>Home · Holocron</title>", body)
        self.assertIn("Your archive", body)
        self.assertIn('id="app-layout"', body)
        self.assertNotIn('id="sidebar-toggle"', body)
        self.assertNotIn('class="sidebar', body)
        self.assertNotIn('id="reader-overlay"', body)
        for href in ("/", "/library", "/map", "/engine", "/inbox", "/backlog", "/review", "/sources", "/priorities"):
            self.assertIn(f'href="{href}"', body)
        self.assertIn("AI Systems", body)

        # Sticky top capture/search bar (CSRF on POST only, never on GET search).
        token = self.server.csrf_token
        csrf_input = f'<input type="hidden" name="csrf_token" value="{token}">'
        self.assertIn('class="wp-top"', body)
        self.assertIn('id="drop-url"', body)
        self.assertIn('id="wp-cap-submit"', body)
        self.assertIn('id="wp-cap-advanced"', body)
        self.assertIn(f'<form class="wp-cap-bar" id="wp-cap-form" method="post" action="/capture">{csrf_input}', body)

        # Mobile shell markup: compact header chip, fixed bottom nav with More menu, capture sheet modal.
        self.assertIn('id="mob-engine-pill"', body)
        self.assertIn('class="wp-mob-nav"', body)
        self.assertIn('id="wp-mob-more-toggle"', body)
        self.assertIn('id="wp-mob-more-sheet"', body)
        self.assertIn('id="capture-sheet"', body)
        self.assertIn('id="mobile-capture-url"', body)
        self.assertIn('id="mobile-capture-note"', body)
        for label in ("Today", "Library", "Map", "Engine", "More"):
            self.assertIn(label, body)

        # No inline JS event handlers in rendered HTML.
        self.assertNotRegex(body, r"\bon(?:click|submit|input|change|keydown|keyup|load)\s*=")
        self.assertIn('src="/assets/workspace-shell.js"', body)
        self.assertNotIn('src="/assets/workspace-reader.js"', body)
        self.assertEqual(
            headers.get("Content-Security-Policy"),
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'",
        )

    def test_shell_script_asset_and_csp_boundaries(self):
        self.assertEqual(self._raw_get("/assets/workspace-shell.js", password=None)[0], 401)
        status, headers, js = self._raw_get("/assets/workspace-shell.js")
        self.assertEqual(status, 200)
        self.assertIn("application/javascript", headers.get("Content-Type", ""))
        self.assertEqual(headers.get("Content-Security-Policy"), "default-src 'none'")
        self.assertIn("wp-more-toggle", js)
        self.assertNotIn("innerHTML", js)

        item_id = self._seed_analyzed("https://example.com/csp", "CSP Check Paper")
        expected_workspace_csp = (
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; form-action 'self'; base-uri 'none'"
        )
        expected_reader_csp = (
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'"
        )
        for route in ("/", "/library", "/inbox", "/backlog", f"/items/{item_id}", "/settings", "/engine"):
            with self.subTest(route=route):
                st, hdrs, _ = self._raw_get(route)
                self.assertEqual(st, 200)
                self.assertEqual(hdrs.get("Content-Security-Policy"), expected_reader_csp)
        for route in ("/sources",):
            with self.subTest(route=route):
                st, hdrs, _ = self._raw_get(route)
                self.assertEqual(st, 200)
                self.assertEqual(hdrs.get("Content-Security-Policy"), expected_workspace_csp)
                self.assertNotIn("connect-src", hdrs.get("Content-Security-Policy", ""))

        rec_status, rec_headers, _ = self._raw_get(f"/items/{item_id}/recover")
        self.assertEqual(rec_status, 200)
        self.assertIn("script-src 'self'", rec_headers.get("Content-Security-Policy", ""))
        self.assertIn("connect-src 'self'", rec_headers.get("Content-Security-Policy", ""))

        # Unauthenticated 401 leaks zero private data and omits shell script.
        unauth_status, unauth_headers, unauth_body = self._raw_get("/", password=None)
        self.assertEqual(unauth_status, 401)
        self.assertNotIn("CSP Check Paper", unauth_body)
        self.assertNotIn("/assets/workspace-shell.js", unauth_body)
        self.assertNotIn("script-src", unauth_headers.get("Content-Security-Policy", ""))
        self.assertIn("Sign in as owner", unauth_body)

    def test_capture_single_and_batch_and_csrf_and_legacy_routes(self):
        # Single capture via POST /capture
        st, hdrs, _ = self._raw_post("/capture", {"url": "https://example.com/drop-single"})
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), "/items/1")
        self.assertEqual(
            hdrs.get("Content-Security-Policy"),
            "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'",
        )

        # Multiline batch capture via POST /capture
        st, hdrs, _ = self._raw_post(
            "/capture",
            {"url": "https://example.com/batch-1\nhttps://example.com/batch-2\nnot-a-url"},
        )
        self.assertEqual(st, 303)
        self.assertRegex(hdrs.get("Location", ""), r"^/inbox\?batch=\d+$")
        _, _, batch_html = self._raw_get(hdrs["Location"])
        self.assertIn("Batch capture summary", batch_html)
        self.assertIn("2 saved", batch_html)
        self.assertIn("1 invalid", batch_html)

        # Invalid CSRF and cross-origin rejected
        self.assertEqual(self._raw_post("/capture", {"url": "https://example.com/bad"}, csrf=False)[0], 403)
        self.assertEqual(
            self._raw_post("/capture", {"url": "https://example.com/bad"}, origin="https://evil.example")[0],
            403,
        )

        # Legacy routes remain reachable
        for route in ("/inbox", "/backlog", "/processing", "/review", "/settings", "/items/1", "/topics"):
            with self.subTest(route=route):
                self.assertEqual(self._raw_get(route)[0], 200)

    def test_all_routes_use_single_unified_obsidian_stylesheet(self):
        item_id = self._seed_analyzed("https://example.com/unified", "Unified Theme Article", topic="Design")
        status, _, _ = self._raw_post("/proposals/1/review", {"decision": "accept", "acknowledge": "yes"})
        self.assertEqual(status, 303)
        routes = (
            "/",
            "/inbox",
            "/library",
            "/sources",
            "/backlog",
            "/processing",
            "/review",
            "/settings",
            f"/items/{item_id}",
            f"/items/{item_id}/recover",
            "/proposals/1",
            "/pages/1",
        )
        for route in routes:
            with self.subTest(route=route):
                st, _, body = self._raw_get(route)
                self.assertEqual(st, 200, route)
                self.assertEqual(
                    len(re.findall(r"<style\b", body, flags=re.IGNORECASE)),
                    1,
                    f"{route} must contain exactly one <style> tag",
                )
                main_part = body.split("<main", 1)[1] if "<main" in body else body
                self.assertNotIn("<style", main_part.lower(), f"{route} has inline <style> in <main>")
                for token in ("#070911", "#5ad2f4", "#e6c068"):
                    self.assertIn(token, body, f"{route} missing Wiki Prism token {token}")
        self.assertIn("hr-paper", self._raw_get(f"/items/{item_id}")[2])
        self.assertIn("hr-paper", self._raw_get("/pages/1")[2])
        self.assertIn("rt-form", self._raw_get("/settings")[2])


if __name__ == "__main__":
    unittest.main()

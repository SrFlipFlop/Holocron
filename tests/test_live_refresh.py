"""Tests for live status fingerprinting, authenticated live checks, and live-region HTML."""
import base64
import http.client
import json
import re
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path

from holocron import app, recovery, runtime
from holocron.worker import process_next


class LiveRefreshHTTPTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "live-refresh.sqlite3"
        self.credentials = Path(self.directory.name) / "chatgpt-auth.json"
        self.start_server()
        self.addCleanup(self.stop_server)

    def start_server(self):
        self.server = app.create_server(
            "127.0.0.1", 0, self.database, "live-secret", credentials=self.credentials
        )
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def stop_server(self):
        if getattr(self, "server", None) is None:
            return
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()
        self.server = None

    def _get(self, path, *, password="live-secret", headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            req_headers = {}
            if password is not None:
                tok = base64.b64encode(f"owner:{password}".encode("utf-8")).decode("ascii")
                req_headers["Authorization"] = f"Basic {tok}"
            if headers:
                req_headers.update(headers)
            conn.request("GET", path, headers=req_headers)
            resp = conn.getresponse()
            body = resp.read().decode("utf-8", errors="replace")
            return resp.status, dict(resp.getheaders()), body
        finally:
            conn.close()

    def _status(self, query="", *, headers=None):
        status, hdrs, raw = self._get(f"/engine/status{query}", headers=headers)
        self.assertEqual(status, 200, raw)
        return hdrs, json.loads(raw), raw

    def _enable_analysis(self):
        self.credentials.write_text(
            json.dumps(
                {
                    "client_id": "fixture-client",
                    "scopes": ["chatgpt.tokens.use.direct"],
                    "access_token": "SUPER_SECRET_LIVE_TOKEN",
                    "expires_at": 4102444800,
                }
            )
        )
        with app.connect(self.database) as conn:
            runtime.save(
                conn,
                {
                    "analysis_enabled": "yes",
                    "plan_consent": "yes",
                    "hosts_consent": "yes",
                    "allowed_hosts": "example.com",
                    "model": "gpt-live-fixture",
                    "explanation_depth": "fuller",
                },
                self.credentials,
            )

    def test_engine_status_live_fields_and_redaction(self):
        self._enable_analysis()
        hdrs, payload, raw = self._status()
        self.assertEqual(hdrs.get("Content-Security-Policy"), "default-src 'none'")
        self.assertEqual(hdrs.get("Cache-Control"), "no-store")
        for key in (
            "total_items",
            "waiting",
            "running",
            "sources",
            "priorities",
            "waiting_label",
            "spinning",
            "mob_spinning",
            "active_work",
            "state_version",
        ):
            self.assertIn(key, payload)
        self.assertEqual(payload["total_items"], 0)
        self.assertEqual(payload["waiting"], 0)
        self.assertEqual(payload["running"], 0)
        self.assertEqual(payload["waiting_label"], "0 waiting jobs")
        self.assertFalse(payload["active_work"])
        self.assertFalse(payload["spinning"])
        self.assertFalse(payload["mob_spinning"])
        self.assertRegex(payload["state_version"], r"^[0-9a-f]{24}$")

        # Invalid/huge item query parameters are ignored safely.
        for bad in ("?item=abc", "?item=0", "?item=-5", f"?item={2**63}"):
            with self.subTest(query=bad):
                _, bad_payload, _ = self._status(bad)
                self.assertRegex(bad_payload["state_version"], r"^[0-9a-f]{24}$")

        # Never leaks secrets, hostnames, URLs, or titles.
        app.capture(self.database, "https://secret-publisher.example/private-path", "PRIVATE-NOTE-BODY")
        _, _, raw_with_item = self._status("?item=1")
        for forbidden in (
            "SUPER_SECRET_LIVE_TOKEN",
            "secret-publisher.example",
            "private-path",
            "PRIVATE-NOTE-BODY",
            "example.com",
        ):
            self.assertNotIn(forbidden, raw_with_item)

    def test_state_version_changes_across_source_lifecycle_and_drafts(self):
        self._enable_analysis()
        seen = []

        def record(label, item_query=""):
            _, data, _ = self._status(item_query)
            if seen:
                self.assertNotEqual(
                    data["state_version"],
                    seen[-1][1],
                    f"{label} did not change state_version (still {data['state_version']})",
                )
            seen.append((label, data["state_version"]))
            return data

        record("initial")
        item_id = app.capture(self.database, "https://example.com/lifecycle", "Note")
        q = f"?item={item_id}"
        d_queued = record("captured/queued", q)
        self.assertEqual(d_queued["total_items"], 1)
        self.assertEqual(d_queued["waiting"], 1)
        self.assertEqual(d_queued["waiting_label"], "1 waiting job")
        self.assertTrue(d_queued["active_work"])
        self.assertTrue(d_queued["spinning"])
        self.assertFalse(d_queued["mob_spinning"])

        # preparing (acquiring)
        with app.connect(self.database) as conn:
            conn.execute("UPDATE source_items SET status='preparing' WHERE id=?", (item_id,))
            conn.execute("UPDATE jobs SET status='running' WHERE item_id=?", (item_id,))
        d_acq = record("preparing/acquiring", q)
        self.assertEqual(d_acq["running"], 1)
        self.assertTrue(d_acq["mob_spinning"])

        # analyzing
        with app.connect(self.database) as conn:
            conn.execute("UPDATE source_items SET status='analyzing' WHERE id=?", (item_id,))
        record("analyzing", q)

        # acquisition failure (needs-fix)
        now_iso = datetime.now(timezone.utc).isoformat()
        with app.connect(self.database) as conn:
            conn.execute("UPDATE source_items SET status='needs_owner_action' WHERE id=?", (item_id,))
            conn.execute(
                "UPDATE jobs SET status='needs_owner_action', last_error='HTTP 403 Forbidden', attempts=1 WHERE item_id=?",
                (item_id,),
            )
            conn.execute(
                "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
                "billing_mode, started_at, ended_at, usage_origin) "
                "VALUES (1, ?, 'source_acquisition', 'fetch', 'needs_owner_action', NULL, NULL, "
                "'local_no_inference', ?, ?, 'not_applicable')",
                (item_id, now_iso, now_iso),
            )
        d_blocked = record("needs_owner_action", q)
        self.assertEqual(d_blocked["blocked"], 1)
        self.assertFalse(d_blocked["active_work"])

        # recovery draft save & discard
        recovery.save_draft(
            self.database, item_id, target_url="https://example.com/direct", source_text="Draft body."
        )
        record("draft saved", q)
        recovery.discard_draft(self.database, item_id)
        record("draft discarded", q)

        # priority change
        with app.connect(self.database) as conn:
            conn.execute("UPDATE jobs SET priority=7 WHERE item_id=?", (item_id,))
        record("priority changed", q)

        # #85 larger-download size limit block and one-time override
        with app.connect(self.database) as conn:
            conn.execute(
                "UPDATE jobs SET blocked_size_limit=524288, blocked_size_declared=1048576 WHERE item_id=?",
                (item_id,),
            )
        record("size limit recorded", q)
        with app.connect(self.database) as conn:
            conn.execute(
                "UPDATE jobs SET next_max_bytes=4194304 WHERE item_id=?",
                (item_id,),
            )
        record("larger download override set", q)

        # retry -> queued
        with app.connect(self.database) as conn:
            conn.execute("UPDATE source_items SET status='captured' WHERE id=?", (item_id,))
            conn.execute(
                "UPDATE jobs SET status='waiting', last_error=NULL, retry_at=NULL WHERE item_id=?",
                (item_id,),
            )
        record("retried/queued", q)

        # complete -> ready
        outcome = process_next(
            self.database,
            fetcher=lambda _: {"title": "Lifecycle Paper", "publisher": "Example", "text": "Evidence sentence."},
            analyzer=lambda _: {
                "brief_summary": "Brief lifecycle summary.",
                "detailed_summary": "Detailed lifecycle summary.",
                "takeaways": [{"kind": "claim", "text": "Evidence sentence."}],
                "claims": [{"text": "Evidence sentence.", "passage_id": 1}],
                "topic": "Systems",
                "page_change": "Evidence sentence.",
            },
        )
        self.assertEqual(outcome, "proposed")
        d_ready = record("ready", q)
        self.assertEqual(d_ready["ready"], 1)
        self.assertEqual(d_ready["waiting"], 0)
        self.assertFalse(d_ready["active_work"])

    def test_live_unauthenticated_request_returns_json_401_without_www_authenticate(self):
        app.capture(self.database, "https://example.com/private-item", "Secret note")

        # Live fetch gets 401 JSON with NO WWW-Authenticate header.
        st_live, hdrs_live, raw_live = self._get(
            "/engine/status", password=None, headers={"X-Holocron-Live": "1"}
        )
        self.assertEqual(st_live, 401)
        self.assertIn("application/json", hdrs_live.get("Content-Type", ""))
        self.assertEqual(hdrs_live.get("Cache-Control"), "no-store")
        self.assertEqual(hdrs_live.get("Content-Security-Policy"), "default-src 'none'")
        self.assertNotIn("WWW-Authenticate", hdrs_live)
        self.assertEqual(json.loads(raw_live), {"error": "Authentication required"})
        self.assertNotIn("private-item", raw_live)
        self.assertNotIn("Secret note", raw_live)

        # Wrong password with X-Holocron-Live: 1 also returns JSON 401 without WWW-Authenticate.
        st_wrong, hdrs_wrong, _ = self._get(
            "/engine/status", password="wrong", headers={"X-Holocron-Live": "1"}
        )
        self.assertEqual(st_wrong, 401)
        self.assertNotIn("WWW-Authenticate", hdrs_wrong)

        # Normal navigation without X-Holocron-Live preserves WWW-Authenticate.
        st_norm, hdrs_norm, _ = self._get("/engine/status", password=None)
        self.assertEqual(st_norm, 401)
        self.assertIn("WWW-Authenticate", hdrs_norm)

    def test_live_route_markers_csp_and_no_refresh_header(self):
        expected_interactive_csp = (
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; "
            "connect-src 'self'; form-action 'self'; base-uri 'none'"
        )
        expected_workspace_csp = (
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; "
            "form-action 'self'; base-uri 'none'"
        )

        # Empty Home omits smart-unblock.js and slide-over reader drawer while mounting live sync markers.
        st_empty, hdrs_empty, empty_home = self._get("/")
        self.assertEqual(st_empty, 200)
        self.assertEqual(hdrs_empty.get("Content-Security-Policy"), expected_interactive_csp)
        self.assertNotIn("/assets/smart-unblock.js", empty_home)
        self.assertNotIn('id="reader-overlay"', empty_home)
        self.assertNotIn('src="/assets/workspace-reader.js"', empty_home)
        self.assertIn('data-live-route="home"', empty_home)
        self.assertRegex(empty_home, r'data-live-version="[0-9a-f]{24}"')
        self.assertIn('id="workspace-live-stale"', empty_home)
        self.assertIn('data-live-count="total_items"', empty_home)
        self.assertIn('data-live-count="ready_count"', empty_home)
        self.assertIn('data-live-count="blocked_count"', empty_home)
        self.assertIn('data-live-count="working_count"', empty_home)
        self.assertIn('data-live-blocked-badge', empty_home)
        self.assertIn('data-live-region="home-items"', empty_home)
        self.assertIn('data-live-region="home-unblock"', empty_home)
        self.assertIn('data-live-filter-count="total_items"', empty_home)

        self._enable_analysis()
        item_id = app.capture(self.database, "https://example.com/active-item", "Note")

        # Active/waiting and running item pages do NOT emit HTTP Refresh header.
        for job_status in ("waiting", "running"):
            with self.subTest(job_status=job_status):
                with app.connect(self.database) as conn:
                    conn.execute("UPDATE jobs SET status=? WHERE item_id=?", (job_status, item_id))
                st, hdrs, body = self._get(f"/items/{item_id}")
                self.assertEqual(st, 200)
                self.assertNotIn("Refresh", hdrs)
                self.assertEqual(hdrs.get("Content-Security-Policy"), expected_interactive_csp)
                self.assertIn('data-live-route="item"', body)
                self.assertIn(f'data-live-item="{item_id}"', body)
                self.assertIn('data-live-region="item-header"', body)
                self.assertIn('data-live-region="item-content"', body)
                self.assertIn('data-live-region="item-recovery"', body)
                self.assertIn('data-live-region="item-side"', body)

        # Inbox and Backlog/Processing emit live markers and connect-src.
        st_in, hdrs_in, inbox = self._get("/inbox")
        self.assertEqual(st_in, 200)
        self.assertEqual(hdrs_in.get("Content-Security-Policy"), expected_interactive_csp)
        self.assertIn('data-live-route="inbox"', inbox)
        self.assertIn('data-live-region="inbox-items"', inbox)
        self.assertIn(f'<article class="source-row" data-item-id="{item_id}">', inbox)

        for route in ("/backlog", "/processing"):
            with self.subTest(route=route):
                st_b, hdrs_b, backlog = self._get(route)
                self.assertEqual(st_b, 200)
                self.assertEqual(hdrs_b.get("Content-Security-Policy"), expected_interactive_csp)
                self.assertIn('data-live-route="backlog"', backlog)
                self.assertIn('data-live-region="backlog-summary"', backlog)
                self.assertIn('data-live-region="backlog-jobs"', backlog)
                self.assertIn('data-job-id="1"', backlog)
                self.assertIn('class="pu-job-meta"', backlog)
                self.assertIn('data-backlog-counts', backlog)

        # Backlog displays live Stage: Acquiring and Stage: Analyzing alongside State: running.
        for item_status, expected_stage in (("preparing", "Stage: Acquiring"), ("analyzing", "Stage: Analyzing")):
            with self.subTest(item_status=item_status):
                with app.connect(self.database) as conn:
                    conn.execute("UPDATE source_items SET status=? WHERE id=?", (item_status, item_id))
                    conn.execute("UPDATE jobs SET status='running' WHERE item_id=?", (item_id,))
                _, _, backlog = self._get("/backlog")
                self.assertIn("State: running", backlog)
                self.assertIn(expected_stage, backlog)

        # Engine routes (#86/#101) allow same-origin live status and ledger/cap region polling without reader JS.
        for route in ("/engine", "/settings"):
            with self.subTest(engine_route=route):
                st_e, hdrs_e, body_e = self._get(route)
                self.assertEqual(st_e, 200)
                self.assertEqual(hdrs_e.get("Content-Security-Policy"), expected_interactive_csp)
                self.assertIn('id="engine-summary"', body_e)
                self.assertIn('data-live-route="engine"', body_e)
                self.assertIn("data-live-version=", body_e)
                self.assertIn('data-live-region="engine-ledger"', body_e)
                self.assertIn('data-live-region="engine-cap"', body_e)
                self.assertNotIn('src="/assets/workspace-reader.js"', body_e)

        # Non-live /sources route keeps workspace CSP without connect-src.
        for route in ("/sources",):
            with self.subTest(non_live=route):
                st_n, hdrs_n, body_n = self._get(route)
                self.assertEqual(st_n, 200)
                self.assertEqual(hdrs_n.get("Content-Security-Policy"), expected_workspace_csp)
                self.assertNotIn("connect-src", hdrs_n.get("Content-Security-Policy", ""))
                self.assertNotIn("data-live-route=", body_n)

        # /topics allows same-origin header Capture/Search JSON without live polling route markers.
        st_t, hdrs_t, body_t = self._get("/topics")
        self.assertEqual(st_t, 200)
        self.assertEqual(hdrs_t.get("Content-Security-Policy"), expected_interactive_csp)
        self.assertNotIn("data-live-route=", body_t)

    def test_paused_waiting_queue_is_not_active_work(self):
        app.capture(self.database, "https://example.com/paused-item", "Note")
        st, _, raw = self._get("/engine/status", headers={"X-Holocron-Live": "1"})
        self.assertEqual(st, 200)
        data = json.loads(raw)
        self.assertEqual(data["waiting"], 1)
        self.assertEqual(data["running"], 0)
        self.assertFalse(data["active_work"])
        self.assertFalse(data["spinning"])


if __name__ == "__main__":
    unittest.main()

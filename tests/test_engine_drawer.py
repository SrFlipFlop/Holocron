"""Engine setup, queue status and account models through private HTTP."""
import base64
from datetime import datetime, timedelta, timezone
import http.client
from html.parser import HTMLParser
import json
from io import BytesIO
from unittest.mock import patch
from pathlib import Path
import re
import tempfile
import threading
import unittest
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler

from holocron import app, runtime, workspace_queries
from holocron.worker import process_next


class _FormExtractor(HTMLParser):
    """Extract <form> actions and their input/select field values."""

    def __init__(self):
        super().__init__()
        self.forms = []
        self._current = None
        self._select_name = None
        self._select_value = None

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "form":
            self._current = {"attrs": attr, "fields": []}
        elif self._current is not None and tag == "input":
            itype = (attr.get("type") or "text").lower()
            name = attr.get("name")
            if not name:
                return
            if itype == "checkbox":
                if "checked" in attr:
                    self._current["fields"].append((name, attr.get("value", "on")))
            else:
                self._current["fields"].append((name, attr.get("value", "")))
        elif self._current is not None and tag == "select":
            self._select_name = attr.get("name")
            self._select_value = None
        elif self._current is not None and tag == "option" and self._select_name:
            if self._select_value is None or "selected" in attr:
                self._select_value = attr.get("value", "")

    def handle_endtag(self, tag):
        if tag == "select" and self._current is not None and self._select_name:
            if self._select_value is not None:
                self._current["fields"].append((self._select_name, self._select_value))
            self._select_name = None
            self._select_value = None
        elif tag == "form" and self._current is not None:
            self.forms.append(self._current)
            self._current = None


def _extract_forms(fragment):
    parser = _FormExtractor()
    parser.feed(fragment)
    return parser.forms


class EnginePageHTTPTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "engine-drawer.sqlite3"
        self.credentials = Path(self.directory.name) / "chatgpt-auth.json"
        self.start_server()
        self.addCleanup(self.stop_server)

    def start_server(self):
        self.server = app.create_server(
            "127.0.0.1", 0, self.database, "drawer-secret", credentials=self.credentials
        )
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

    def _write_credentials(self, token="SUPER_SECRET_ACCESS_TOKEN_123"):
        self.credentials.write_text(
            json.dumps(
                {
                    "client_id": "fixture-client",
                    "scopes": ["chatgpt.tokens.use.direct"],
                    "access_token": token,
                    "expires_at": 4102444800,
                }
            )
        )
        self.credentials.chmod(0o600)

    def _get(self, path, *, password="drawer-secret"):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            headers = {}
            if password is not None:
                tok = base64.b64encode(f"owner:{password}".encode("utf-8")).decode("ascii")
                headers["Authorization"] = f"Basic {tok}"
            conn.request("GET", path, headers=headers)
            resp = conn.getresponse()
            body = resp.read().decode("utf-8", errors="replace")
            return resp.status, dict(resp.getheaders()), body
        finally:
            conn.close()

    def _post(self, path, fields, *, password="drawer-secret", origin=None, csrf=True, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            payload = dict(fields)
            if csrf and "csrf_token" not in payload:
                payload["csrf_token"] = self.server.csrf_token
            req_headers = {
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": origin if origin is not None else self.base,
            }
            if password is not None:
                tok = base64.b64encode(f"owner:{password}".encode("utf-8")).decode("ascii")
                req_headers["Authorization"] = f"Basic {tok}"
            if headers:
                req_headers.update(headers)
            conn.request("POST", path, body=urlencode(payload).encode("utf-8"), headers=req_headers)
            resp = conn.getresponse()
            body = resp.read().decode("utf-8", errors="replace")
            return resp.status, dict(resp.getheaders()), body
        finally:
            conn.close()

    def _enable_all(self, *, workload_cap=None, allowed_hosts="example.com"):
        self._write_credentials()
        fields = {
            "analysis_enabled": "yes",
            "discovery_enabled": "yes",
            "plan_consent": "yes",
            "hosts_consent": "yes",
            "allowed_hosts": allowed_hosts,
            "model": "gpt-test-model",
            "explanation_depth": "fuller",
        }
        if workload_cap is not None:
            fields["workload_cap"] = str(workload_cap)
        with app.connect(self.database) as conn:
            runtime.save(conn, fields, self.credentials)

    def test_entry_points_progressive_enhancement_and_unauthenticated_isolation(self):
        status, headers, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertEqual(
            headers.get("Content-Security-Policy"),
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'",
        )
        s_status, s_headers, _ = self._get("/settings")
        self.assertEqual(s_status, 200)
        self.assertEqual(
            s_headers.get("Content-Security-Policy"),
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'",
        )
        src_status, src_headers, _ = self._get("/sources")
        self.assertEqual(src_status, 200)
        self.assertNotIn("connect-src", src_headers.get("Content-Security-Policy", ""))
        self.assertNotRegex(body, r"\bon(?:click|submit|input|change|keydown|keyup|load)\s*=")

        # Desktop expanded/collapsed trigger, mobile header pill, and mobile bottom tab.
        for trigger_id in ("sidebar-engine-trigger", "mob-engine-pill", "mob-engine-tab"):
            self.assertIn(f'id="{trigger_id}"', body)
            self.assertRegex(body, rf'id="{trigger_id}"[^>]*href="/engine"')
        self.assertIn("engine-rail-icon", body)
        self.assertNotIn('id="engine-drawer"', body)
        for route in ("/engine", "/settings"):
            self.assertEqual(self._get(route, password=None)[0], 401)
            status, _, page = self._get(route)
            self.assertEqual(status, 200)
            self.assertIn("<h1>Engine</h1>", page)
            self.assertIn('href="/processing"', page)
            self.assertIn("chatgpt_auth sign-in", page)
            self.assertNotIn('id="engine-drawer"', page)

        # Unauthenticated 401 leaks zero drawer, settings, or host data.
        with app.connect(self.database) as conn:
            conn.execute(
                "INSERT INTO personal_approved_hosts (host, approved_at, reason) VALUES (?, ?, ?)",
                ("secret-host.example", "2026-12-19T00:00:00+00:00", "plain_http"),
            )
        st401, _, body401 = self._get("/", password=None)
        self.assertEqual(st401, 401)
        self.assertNotIn('id="engine-drawer"', body401)
        self.assertNotIn("secret-host.example", body401)

    def test_account_model_refresh_and_save(self):
        self._write_credentials()
        catalog = {"models": [
            {"slug": "fixture-fast", "visibility": "list"},
            {"slug": "fixture-careful", "visibility": "list"},
            {"slug": "not-listed", "visibility": "hide"},
            {"slug": "<script>", "visibility": "list"},
        ]}
        path = "/engine/models"
        self.assertEqual(self._post(path, {}, password=None)[0], 401)
        self.assertEqual(self._post(path, {}, csrf=False)[0], 403)
        self.assertEqual(self._post(path, {}, origin="https://evil.example")[0], 403)
        with patch("holocron.chatgpt_auth.urlopen", return_value=BytesIO(json.dumps(catalog).encode())):
            status, _, page = self._post(path, {})
        self.assertEqual(status, 200)
        self.assertIn('<select id="rt-model" name="model"', page)
        self.assertIn('<option value="fixture-fast"', page)
        self.assertIn('<option value="fixture-careful"', page)
        self.assertNotIn("not-listed", page)
        self.assertNotIn("&lt;script&gt;", page)
        self.assertNotIn("SUPER_SECRET_ACCESS_TOKEN_123", page)
        self.assertIn("unavailable", page.lower())
        form = next(dict(f["fields"]) for f in _extract_forms(page) if "model" in dict(f["fields"]))
        form["model"] = "fixture-careful"
        self.assertEqual(self._post("/settings", form)[0], 303)
        self.assertIn("fixture-careful", self._get("/engine")[2])

    def test_catalog_failure_does_not_change_settings_or_expose_provider_response(self):
        self._enable_all()
        with patch("holocron.chatgpt_auth.urlopen", side_effect=TimeoutError("secret-token")):
            status, _, page = self._post("/engine/models", {})
        self.assertEqual(status, 200)
        self.assertIn("Could not refresh", page)
        self.assertNotIn("secret-token", page)
        self.assertIn("gpt-test-model", page)
        self.stop_server()
        self.start_server()
        self.assertIn("gpt-test-model", self._get("/settings")[2])

    def test_empty_model_catalog_explains_reconnection(self):
        self._write_credentials()
        with patch("holocron.chatgpt_auth.urlopen", return_value=BytesIO(b'{"models": []}')):
            status, _, page = self._post("/engine/models", {})
        self.assertEqual(status, 200)
        self.assertIn("No models", page)
        self.assertIn("eligibility", page)
        self.assertIn("disabled>Enable analysis", page)

    def test_missing_credentials_do_not_prevent_restricting_acquisition(self):
        self._enable_all()
        self.credentials.unlink()
        fields = {"engine_setting": "respect_personal_robots", "respect_personal_robots": "yes"}
        self.assertEqual(self._post("/settings", fields)[0], 303)
        page = self._get("/engine")[2]
        self.assertIn(">Strict</button>", page)
        self.assertIn("Pause background analysis", page)

    def test_model_refresh_never_forwards_plan_token_on_redirect(self):
        self._write_credentials()
        with patch("holocron.chatgpt_auth.urlopen", return_value=BytesIO(b'{"models": []}')) as transport:
            self._post("/engine/models", {})
        request = transport.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.openai.com/v1/models")
        self.assertEqual(request.get_header("Authorization"), "Bearer SUPER_SECRET_ACCESS_TOKEN_123")
        redirected = HTTPRedirectHandler().redirect_request(
            request, None, 302, "Found", {}, "https://other.example/models")
        self.assertFalse(redirected.has_header("Authorization"))

    def test_setup_and_unrelated_save_survive_restart_and_reach_queued_work(self):
        self.assertEqual(self._post("/capture/text", {
            "source_text": "The project launched in June. A second phase starts in July.",
            "coverage": "excerpt", "note": "PRIVATE_NOTE",
        })[0], 303)
        self._write_credentials()

        def form(page, field):
            return next(dict(f["fields"]) for f in _extract_forms(page)
                        if field in dict(f["fields"]))

        catalog = {"models": [{"visibility": "list", "slug": "fixture-fast"}]}
        with patch("holocron.chatgpt_auth.urlopen", return_value=BytesIO(json.dumps(catalog).encode())):
            page = self._post("/engine/models", {})[2]
        model = form(page, "model")
        model["model"] = "fixture-fast"
        self.assertEqual(self._post("/settings", model)[0], 303)
        page = self._get("/engine")[2]
        enable = form(page, "analysis_enabled")
        self.assertEqual(self._post("/settings", enable)[0], 400)
        self.assertEqual(self._post("/settings", dict(enable, plan_consent="yes"))[0], 303)
        # A stale form loaded before enabling analysis must not revert it.
        self.assertEqual(self._post("/settings", dict(form(page, "timezone"), timezone="Europe/Madrid"))[0], 303)
        self.stop_server()
        self.start_server()
        self.assertIn("Europe/Madrid", self._get("/engine")[2])
        result = {
            "brief_summary": "June launch.", "detailed_summary": "The project launched in June.",
            "takeaways": [{"kind": "claim", "text": "The project launched in June."}],
            "claims": [{"text": "The project launched in June.", "passage_id": 1}],
            "topic": "Projects", "page_change": "The project launched in June.",
        }
        events = "".join("data: " + json.dumps(event) + "\n\n" for event in [
            {"type": "response.output_text.delta", "delta": json.dumps(result)},
            {"type": "response.completed"},
        ])
        with patch("urllib.request.urlopen", return_value=BytesIO(events.encode())) as provider:
            self.assertEqual(process_next(self.database, app_managed=True,
                                          runtime_credentials=self.credentials), "proposed")
        payload = json.loads(provider.call_args.args[0].data)
        self.assertEqual(payload["model"], "fixture-fast")
        self.assertNotIn("PRIVATE_NOTE", str(payload))
        self.assertIn("June launch.", self._get("/analyses/1")[2])

    def test_truthful_live_statuses_and_pause_redaction(self):
        # 1. Fresh DB -> Paused
        _, _, body = self._get("/engine")
        self.assertIn("Engine paused", body)
        self.assertIn("Paused", body)
        self.assertIn("0 / uncapped", body)

        # 2. Enabled + idle -> Running
        self._enable_all(workload_cap=12)
        _, _, body = self._get("/engine")
        self.assertIn("Engine running", body)
        self.assertIn("Running", body)
        self.assertIn("0 / 12", body)

        # 3. Enabled + blocked items (no running jobs) -> X need 5s fix
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        with app.connect(self.database) as conn:
            for idx in (1, 2):
                conn.execute(
                    "INSERT INTO source_items (canonical_url, original_url, status, created_at) "
                    "VALUES (?, ?, 'needs_owner_action', ?)",
                    (f"https://example.com/b{idx}", f"https://example.com/b{idx}", now_iso),
                )
                conn.execute(
                    "INSERT INTO jobs (item_id, status, created_at, last_error) VALUES (?, 'needs_owner_action', ?, 'HTTP 403')",
                    (idx, now_iso),
                )
        _, _, body = self._get("/engine")
        self.assertIn("2 need 5s fix", body)

        # 4. Enabled + waiting/running job -> Working
        with app.connect(self.database) as conn:
            conn.execute(
                "INSERT INTO source_items (canonical_url, original_url, status, created_at) "
                "VALUES ('https://example.com/w1', 'https://example.com/w1', 'analyzing', ?)",
                (now_iso,),
            )
            conn.execute(
                "INSERT INTO jobs (item_id, status, created_at) VALUES (3, 'running', ?)",
                (now_iso,),
            )
            conn.execute(
                "INSERT INTO analysis_admissions (job_id, admitted_at) VALUES (3, ?)",
                (now_iso,),
            )
        _, _, body = self._get("/engine")
        self.assertIn("Engine working", body)
        self.assertIn("Working", body)
        self.assertIn("1 / 12", body)

        # 5. Provider auth pause / provider pause overrides live status & redacts tokens
        retry_at = (now + timedelta(hours=1)).isoformat()
        with app.connect(self.database) as conn:
            conn.execute(
                "INSERT INTO provider_auth_pause (id, reason) VALUES (1, ?)",
                ("Auth rejected Bearer eyJhbGciOiJIUzI1NiJ9.secretpayload.sig <x>",),
            )
            conn.execute(
                "INSERT INTO provider_pause (id, reason, retry_at) VALUES (1, ?, ?)",
                ("Rate limit sk-secret-token-xyz", retry_at),
            )
            conn.execute(
                "UPDATE runtime_settings SET last_analysis_error = ? WHERE id = 1",
                ("Error access_token=SECRET_VALUE_999",),
            )
        _, _, body = self._get("/engine")
        self.assertIn("Engine paused · alert", body)
        self.assertIn("Alert", body)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", body)
        self.assertNotIn("sk-secret-token-xyz", body)
        self.assertNotIn("SECRET_VALUE_999", body)
        self.assertIn("&lt;x&gt;", body)
        self.assertIn(retry_at, body)

        self.assertEqual(self._get("/engine/status", password=None)[0], 401)
        status, headers, raw = self._get("/engine/status")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Security-Policy"], "default-src 'none'")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(json.loads(raw)["admissions_text"], "1 / 12")
        for secret in ("eyJhbGciOiJIUzI1NiJ9", "sk-secret-token-xyz", "SECRET_VALUE_999",
                       "personal_approved_hosts", "SUPER_SECRET_ACCESS_TOKEN_123", "example.com"):
            self.assertNotIn(secret, raw)

    def test_honest_usage_summary_and_no_credential_leakage(self):
        secret_tok = "UNIQUE_CREDENTIAL_SECRET_NEVER_RENDER"
        self._write_credentials(token=secret_tok)
        self._enable_all(workload_cap=5)
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        expired_iso = (now_dt - timedelta(hours=1)).isoformat()

        with app.connect(self.database) as conn:
            conn.execute(
                "INSERT INTO source_items (canonical_url, original_url, status, created_at) "
                "VALUES ('https://example.com/u', 'https://example.com/u', 'proposed', ?)",
                (now_iso,),
            )
            conn.execute(
                "INSERT INTO jobs (item_id, status, lease_until, created_at) VALUES (1, 'running', ?, ?)",
                (expired_iso, now_iso),
            )
            # Measured provider-reported attempt
            conn.execute(
                "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
                "billing_mode, started_at, ended_at, usage_origin, usage_unit, input_quantity, output_quantity, total_quantity) "
                "VALUES (1, 1, 'source_analysis', 'analyze', 'succeeded', 'chatgpt', 'gpt-test-model', 'chatgpt_plan', ?, ?, "
                "'provider_reported', 'tokens', 1200, 300, 1500)",
                (now_iso, now_iso),
            )
            # Local estimate attempt
            conn.execute(
                "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
                "billing_mode, started_at, ended_at, usage_origin, estimate_unit, estimate_input_quantity, estimate_output_quantity) "
                "VALUES (1, 1, 'source_analysis', 'analyze', 'succeeded', 'chatgpt', 'gpt-test-model', 'chatgpt_plan', ?, ?, "
                "'local_estimate', 'est. tokens', 400, 100)",
                (now_iso, now_iso),
            )
            # Interrupted running attempt with expired lease -> unavailable/unknown
            conn.execute(
                "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
                "billing_mode, started_at, usage_origin) "
                "VALUES (1, 1, 'source_analysis', 'analyze', 'running', 'chatgpt', 'gpt-test-model', 'chatgpt_plan', ?, 'unavailable')",
                (now_iso,),
            )

        _, _, body = self._get("/engine")
        self.assertIn("gpt-test-model", body)
        self.assertIn("Connected", body)
        self.assertNotIn(secret_tok, body)
        self.assertNotIn(str(self.credentials), body)
        # Separate honest buckets: measured (1,200/300/1,500), estimated (~400/~100), unavailable (1)
        self.assertIn("1,200", body)
        self.assertIn("300", body)
        self.assertIn("1,500", body)
        self.assertIn("~400", body)
        self.assertIn("~100", body)
        self.assertIn("1 attempt", body)
        self.assertIn("Measured", body)
        self.assertIn("Local estimate", body)
        self.assertIn("Unavailable", body)
        self.assertNotIn("1,600", body)  # Never merge measured + estimated!

    def test_stale_depth_form_preserves_current_policy(self):
        self._enable_all(workload_cap=10)
        _, _, body = self._get("/engine")
        forms = _extract_forms(body)
        stale = next(dict(f["fields"]) for f in forms if f["attrs"].get("data-form") == "depth")
        self.assertEqual(self._post("/settings", {
            "respect_personal_robots": "yes", "auto_approve_personal_links": "no",
        })[0], 303)
        stale["explanation_depth"] = "deep"
        self.assertEqual(self._post("/settings", stale)[0], 303)
        with app.connect(self.database) as conn:
            current = runtime.settings(conn)
        self.assertEqual(current["explanation_depth"], "deep")
        self.assertTrue(current["respect_personal_robots"])
        self.assertFalse(current["auto_approve_personal_links"])
        self.assertFalse(current["analysis_enabled"])
        self.assertFalse(current["discovery_enabled"])
        self.assertEqual(self._post("/settings", {**stale, "analysis_enabled": "no"})[0], 400)

    def test_error_page_does_not_offer_default_engine_settings(self):
        status, _, body = self._post("/capture", {"url": "invalid"})
        self.assertEqual(status, 400)
        self.assertNotIn('id="engine-drawer"', body)

    def test_smart_error_links_to_engine(self):
        self._write_credentials()
        self.assertEqual(self._post("/capture", {"url": "https://example.com/post"})[0], 303)
        status, _, body = self._post("/items/1/recover/smart", {"smart_input": ""})
        self.assertEqual(status, 400)
        self.assertIn('href="/engine"', body)
        self.assertNotIn('name="plan_consent"', body)

    def test_mobile_pill_includes_admissions(self):
        self._enable_all(workload_cap=10)
        _, _, body = self._get("/engine")
        self.assertIn("0 / 10", body.split('id="mob-engine-pill"')[1].split("</a>")[0])

    def test_partial_updates_preserve_background_work_and_persist_across_restart(self):
        self._enable_all(workload_cap=10)
        # Seed a blocked job to verify changing settings never replays it.
        now_iso = datetime.now(timezone.utc).isoformat()
        with app.connect(self.database) as conn:
            conn.execute(
                "INSERT INTO source_items (canonical_url, original_url, status, created_at) "
                "VALUES ('http://blocked.example/a', 'http://blocked.example/a', 'needs_owner_action', ?)",
                (now_iso,),
            )
            conn.execute(
                "INSERT INTO jobs (item_id, status, acquisition_scope, blocked_host, blocked_host_approvable, created_at) "
                "VALUES (1, 'needs_owner_action', 'personal', 'blocked.example', 1, ?)",
                (now_iso,),
            )

        _, _, body = self._get("/engine")
        forms = [f for f in _extract_forms(body) if f["attrs"].get("action") == "/settings"]

        # Helper to find the Engine form matching a target field value.
        def find_form(key, val):
            for form in forms:
                if dict(form["fields"]).get(key) == val:
                    return dict(form["fields"])
            self.fail(f"No Engine /settings form found with {key}={val!r}")

        # 1. Toggle auto_approve_personal_links off
        auto_off = find_form("auto_approve_personal_links", "no")
        st, hdrs, _ = self._post("/settings", auto_off)
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), "/engine#acquisition")
        with app.connect(self.database) as conn:
            s = runtime.settings(conn)
        self.assertTrue(s["analysis_enabled"])
        self.assertTrue(s["discovery_enabled"])
        self.assertFalse(s["auto_approve_personal_links"])
        self.assertFalse(s["respect_personal_robots"])

        # 2. Toggle respect_personal_robots on
        _, _, body = self._get("/engine")
        forms = [f for f in _extract_forms(body) if f["attrs"].get("action") == "/settings"]
        robots_on = find_form("respect_personal_robots", "yes")
        st, hdrs, _ = self._post("/settings", robots_on)
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), "/engine#acquisition")
        with app.connect(self.database) as conn:
            s = runtime.settings(conn)
        self.assertTrue(s["analysis_enabled"])
        self.assertTrue(s["discovery_enabled"])
        self.assertFalse(s["auto_approve_personal_links"])
        self.assertTrue(s["respect_personal_robots"])

        # 3. Change explanation depth to deep
        _, _, body = self._get("/engine")
        forms = [f for f in _extract_forms(body) if f["attrs"].get("action") == "/settings"]
        depth_form = next(dict(f["fields"]) for f in forms if f["attrs"].get("data-form") == "depth")
        depth_form["explanation_depth"] = "deep"
        st, hdrs, _ = self._post("/settings", depth_form)
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), "/engine#setup")

        # Restart server and verify everything persisted without replaying blocked job.
        self.stop_server()
        self.start_server()
        with app.connect(self.database) as conn:
            s = runtime.settings(conn)
            job_status = conn.execute("SELECT status FROM jobs WHERE id = 1").fetchone()[0]
        self.assertTrue(s["analysis_enabled"])
        self.assertTrue(s["discovery_enabled"])
        self.assertFalse(s["auto_approve_personal_links"])
        self.assertTrue(s["respect_personal_robots"])
        self.assertEqual(s["explanation_depth"], "deep")
        self.assertEqual(job_status, "needs_owner_action")

        # 4. Pause analysis from Engine while preserving discovery and personal policies.
        _, _, body = self._get("/engine")
        forms = [f for f in _extract_forms(body) if f["attrs"].get("action") == "/settings"]
        pause_form = find_form("analysis_enabled", "no")
        st, hdrs, _ = self._post("/settings", pause_form)
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), "/engine#setup")
        with app.connect(self.database) as conn:
            s = runtime.settings(conn)
        self.assertFalse(s["analysis_enabled"])
        self.assertTrue(s["discovery_enabled"])
        self.assertFalse(s["auto_approve_personal_links"])
        self.assertTrue(s["respect_personal_robots"])
        self.assertEqual(s["explanation_depth"], "deep")

        # 5. Resume form requires explicit unchecked plan_consent checkbox.
        _, _, body = self._get("/engine")
        forms = [f for f in _extract_forms(body) if f["attrs"].get("action") == "/settings"]
        resume_form = find_form("analysis_enabled", "yes")
        self.assertNotIn("plan_consent", resume_form)
        st400, _, err_body = self._post("/settings", resume_form)
        self.assertEqual(st400, 400)
        self.assertIn("consent", err_body.lower())

        resume_form["plan_consent"] = "yes"
        st, hdrs, _ = self._post("/settings", resume_form)
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), "/engine#setup")
        self.stop_server()
        self.start_server()
        with app.connect(self.database) as conn:
            s = runtime.settings(conn)
        self.assertTrue(s["analysis_enabled"])
        self.assertTrue(s["discovery_enabled"])

    def test_open_redirect_protection_and_csrf_and_host_revoke(self):
        self._enable_all()
        for bad in ("/漢", "/\t/path", "https://evil.example", "//evil.example/path", "/\\evil.example", "/ok\r\nSet-Cookie: a=b"):
            with self.subTest(return_to=bad):
                st, hdrs, _ = self._post(
                    "/settings",
                    {
                        "analysis_enabled": "yes",
                        "discovery_enabled": "yes",
                        "return_to": bad,
                    },
                )
                self.assertEqual(st, 303)
                self.assertEqual(hdrs.get("Location"), "/settings")

        # Seed a personal approved host and verify Engine renders strict /hosts/revoke form (host only).
        with app.connect(self.database) as conn:
            conn.execute(
                "INSERT INTO personal_approved_hosts (host, approved_at, reason) VALUES (?, ?, ?)",
                ("legacy.example", "2026-12-19T00:00:00+00:00", "plain_http"),
            )
        _, _, body = self._get("/engine")
        self.assertIn("legacy.example", body)
        revoke_forms = [f for f in _extract_forms(body) if f["attrs"].get("action") == "/hosts/revoke"]
        self.assertEqual(len(revoke_forms), 1)
        revoke_fields = dict(revoke_forms[0]["fields"])
        self.assertEqual(set(revoke_fields), {"csrf_token", "host"})
        self.assertEqual(revoke_fields["host"], "legacy.example")

        # CSRF & Origin checks reject forged requests.
        self.assertEqual(self._post("/settings", {"analysis_enabled": "no"}, csrf=False)[0], 403)
        self.assertEqual(
            self._post("/settings", {"analysis_enabled": "no"}, origin="https://evil.example")[0], 403
        )
        self.assertEqual(
            self._post(
                "/hosts/revoke",
                {"host": "legacy.example"},
                headers={"Sec-Fetch-Site": "cross-site"},
            )[0],
            403,
        )

        # Valid revoke persists across restart.
        st, hdrs, _ = self._post("/hosts/revoke", {"host": "legacy.example"})
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), "/settings")
        self.stop_server()
        self.start_server()
        with app.connect(self.database) as conn:
            self.assertEqual(runtime.settings(conn)["personal_approved_hosts"], [])

    def test_calm_first_run_setup_card_lifecycle(self):
        # 1. Fresh DB without credentials -> 2-step card shown on /, hidden on /library & filtered /.
        _, _, home = self._get("/")
        self.assertIn('id="first-run-setup-card"', home)
        self.assertIn("chatgpt_auth sign-in", home)
        self.assertIn("data-dismiss-setup", home)
        self.assertIn('href="/engine">Open Engine', home)
        self.assertNotIn("Background analysis is paused", home.split("<main", 1)[1].split("</main>", 1)[0])

        _, _, library = self._get("/library")
        self.assertNotIn('id="first-run-setup-card"', library)
        _, _, filtered = self._get("/?status=ready")
        self.assertNotIn('id="first-run-setup-card"', filtered)

        # 2. Credentials exist, analysis not yet consented -> Step 1 complete, Step 2 actionable.
        self._write_credentials()
        _, _, home_cred = self._get("/")
        self.assertIn('id="first-run-setup-card"', home_cred)
        self.assertIn("setup-step done", home_cred)

        # 3. Once consented and enabled -> card disappears.
        self._enable_all()
        _, _, home_live = self._get("/")
        self.assertNotIn('id="first-run-setup-card"', home_live)

        # 4. If owner later pauses analysis (plan_consented_at already set) -> card stays hidden.
        self._post(
            "/settings",
            {"analysis_enabled": "no", "discovery_enabled": "yes"},
        )
        _, _, home_paused = self._get("/")
        self.assertNotIn('id="first-run-setup-card"', home_paused)

    def test_shell_summary_keeps_existing_keys_and_adds_usage_rollup(self):
        with app.connect(self.database) as conn:
            summary = workspace_queries.shell_summary(conn)
        for key in (
            "total_items",
            "blocked_count",
            "ready_count",
            "working_count",
            "waiting_count",
            "running_count",
            "sources_count",
            "topics",
            "analysis_enabled",
            "workload_cap",
            "admitted_24h",
            "has_pause",
            "discovery_enabled",
            "auto_approve_personal_links",
            "respect_personal_robots",
            "explanation_depth",
            "model",
            "plan_consented_at",
            "personal_approved_hosts",
            "auth_pause",
            "provider_pause",
            "last_analysis_status",
            "last_analysis_at",
            "last_analysis_error",
            "usage",
        ):
            self.assertIn(key, summary)


if __name__ == "__main__":
    unittest.main()

"""TDD tests for the clickable Engine status drawer and first-run setup card (#34)."""
import base64
from datetime import datetime, timedelta, timezone
import http.client
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest
from urllib.parse import urlencode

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


def _extract_drawer_html(body):
    start = body.index('id="engine-drawer"')
    # Extract the outer div block cleanly.
    tag_start = body.rfind("<div", 0, start)
    end = body.find("<script ", start)
    return body[tag_start:end if end != -1 else len(body)]


def _extract_forms(fragment):
    parser = _FormExtractor()
    parser.feed(fragment)
    return parser.forms


class EngineDrawerHTTPTest(unittest.TestCase):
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
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; form-action 'self'; base-uri 'none'",
        )
        self.assertNotIn("connect-src", s_headers.get("Content-Security-Policy", ""))
        self.assertNotRegex(body, r"\bon(?:click|submit|input|change|keydown|keyup|load)\s*=")

        # Desktop expanded/collapsed trigger, mobile header pill, and mobile bottom tab.
        for trigger_id in ("sidebar-engine-trigger", "mob-engine-pill", "mob-engine-tab"):
            self.assertIn(f'id="{trigger_id}"', body)
            self.assertRegex(body, rf'id="{trigger_id}"[^>]*data-open-engine')
            self.assertRegex(body, rf'id="{trigger_id}"[^>]*href="/backlog"')
            self.assertRegex(body, rf'id="{trigger_id}"[^>]*aria-controls="engine-drawer"')
        self.assertIn("engine-rail-icon", body)
        self.assertIn('id="engine-drawer"', body)
        self.assertIn('href="/processing"', body)
        self.assertIn('href="/settings"', body)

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

    def test_truthful_live_statuses_and_pause_redaction(self):
        # 1. Fresh DB -> Paused
        _, _, body = self._get("/")
        drawer = _extract_drawer_html(body)
        self.assertIn("Engine paused", body)
        self.assertIn("Paused", drawer)
        self.assertIn("0 / uncapped", drawer)

        # 2. Enabled + idle -> Running
        self._enable_all(workload_cap=12)
        _, _, body = self._get("/")
        drawer = _extract_drawer_html(body)
        self.assertIn("Engine running", body)
        self.assertIn("Running", drawer)
        self.assertIn("0 / 12", drawer)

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
        _, _, body = self._get("/")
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
        _, _, body = self._get("/")
        drawer = _extract_drawer_html(body)
        self.assertIn("Engine working", body)
        self.assertIn("Working", drawer)
        self.assertIn("1 / 12", drawer)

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
        _, _, body = self._get("/")
        drawer = _extract_drawer_html(body)
        self.assertIn("Engine paused · alert", body)
        self.assertIn("Alert", body)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", drawer)
        self.assertNotIn("sk-secret-token-xyz", drawer)
        self.assertNotIn("SECRET_VALUE_999", drawer)
        self.assertIn("&lt;x&gt;", drawer)
        self.assertIn(retry_at, drawer)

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

        _, _, body = self._get("/")
        drawer = _extract_drawer_html(body)
        self.assertIn("gpt-test-model", drawer)
        self.assertIn("Connected", drawer)
        self.assertNotIn(secret_tok, body)
        self.assertNotIn(str(self.credentials), body)
        # Separate honest buckets: measured (1,200/300/1,500), estimated (~400/~100), unavailable (1)
        self.assertIn("1,200", drawer)
        self.assertIn("300", drawer)
        self.assertIn("1,500", drawer)
        self.assertIn("~400", drawer)
        self.assertIn("~100", drawer)
        self.assertIn("1 attempt", drawer)
        self.assertIn("Measured", drawer)
        self.assertIn("Local estimate", drawer)
        self.assertIn("Unavailable", drawer)
        self.assertNotIn("1,600", drawer)  # Never merge measured + estimated!

    def test_stale_depth_form_preserves_current_policy(self):
        self._enable_all(workload_cap=10)
        _, _, body = self._get("/")
        forms = _extract_forms(_extract_drawer_html(body))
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

    def test_smart_error_drawer_uses_credentials_and_returns_to_item(self):
        self._write_credentials()
        self.assertEqual(self._post("/capture", {"url": "https://example.com/post"})[0], 303)
        status, _, body = self._post("/items/1/recover/smart", {"smart_input": ""})
        self.assertEqual(status, 400)
        drawer = _extract_drawer_html(body)
        self.assertIn("Resume analysis", drawer)
        self.assertIn('name="return_to" value="/items/1?engine=1"', drawer)

    def test_mobile_pill_includes_admissions(self):
        self._enable_all(workload_cap=10)
        _, _, body = self._get("/")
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

        _, _, body = self._get("/")
        drawer = _extract_drawer_html(body)
        forms = [f for f in _extract_forms(drawer) if f["attrs"].get("action") == "/settings"]

        # Helper to find the drawer form matching a target field value.
        def find_form(key, val):
            for form in forms:
                if dict(form["fields"]).get(key) == val:
                    return dict(form["fields"])
            self.fail(f"No drawer /settings form found with {key}={val!r}")

        # 1. Toggle auto_approve_personal_links off
        auto_off = find_form("auto_approve_personal_links", "no")
        st, hdrs, _ = self._post("/settings", auto_off)
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), "/?engine=1")
        with app.connect(self.database) as conn:
            s = runtime.settings(conn)
        self.assertTrue(s["analysis_enabled"])
        self.assertTrue(s["discovery_enabled"])
        self.assertFalse(s["auto_approve_personal_links"])
        self.assertFalse(s["respect_personal_robots"])

        # 2. Toggle respect_personal_robots on
        _, _, body = self._get("/")
        forms = [f for f in _extract_forms(_extract_drawer_html(body)) if f["attrs"].get("action") == "/settings"]
        robots_on = find_form("respect_personal_robots", "yes")
        st, hdrs, _ = self._post("/settings", robots_on)
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), "/?engine=1")
        with app.connect(self.database) as conn:
            s = runtime.settings(conn)
        self.assertTrue(s["analysis_enabled"])
        self.assertTrue(s["discovery_enabled"])
        self.assertFalse(s["auto_approve_personal_links"])
        self.assertTrue(s["respect_personal_robots"])

        # 3. Change explanation depth to deep
        _, _, body = self._get("/")
        forms = [f for f in _extract_forms(_extract_drawer_html(body)) if f["attrs"].get("action") == "/settings"]
        depth_form = next(dict(f["fields"]) for f in forms if f["attrs"].get("data-form") == "depth")
        depth_form["explanation_depth"] = "deep"
        st, hdrs, _ = self._post("/settings", depth_form)
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), "/?engine=1")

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

        # 4. Pause analysis from drawer while preserving discovery and personal policies.
        _, _, body = self._get("/")
        forms = [f for f in _extract_forms(_extract_drawer_html(body)) if f["attrs"].get("action") == "/settings"]
        pause_form = find_form("analysis_enabled", "no")
        st, hdrs, _ = self._post("/settings", pause_form)
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), "/?engine=1")
        with app.connect(self.database) as conn:
            s = runtime.settings(conn)
        self.assertFalse(s["analysis_enabled"])
        self.assertTrue(s["discovery_enabled"])
        self.assertFalse(s["auto_approve_personal_links"])
        self.assertTrue(s["respect_personal_robots"])
        self.assertEqual(s["explanation_depth"], "deep")

        # 5. Resume form requires explicit unchecked plan_consent checkbox.
        _, _, body = self._get("/")
        forms = [f for f in _extract_forms(_extract_drawer_html(body)) if f["attrs"].get("action") == "/settings"]
        resume_form = find_form("analysis_enabled", "yes")
        self.assertNotIn("plan_consent", resume_form)
        st400, _, err_body = self._post("/settings", resume_form)
        self.assertEqual(st400, 400)
        self.assertIn("consent", err_body.lower())

        resume_form["plan_consent"] = "yes"
        st, hdrs, _ = self._post("/settings", resume_form)
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), "/?engine=1")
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

        # Seed a personal approved host and verify drawer renders strict /hosts/revoke form (host only).
        with app.connect(self.database) as conn:
            conn.execute(
                "INSERT INTO personal_approved_hosts (host, approved_at, reason) VALUES (?, ?, ?)",
                ("legacy.example", "2026-12-19T00:00:00+00:00", "plain_http"),
            )
        _, _, body = self._get("/")
        drawer = _extract_drawer_html(body)
        self.assertIn("legacy.example", drawer)
        revoke_forms = [f for f in _extract_forms(drawer) if f["attrs"].get("action") == "/hosts/revoke"]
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
        self.assertIn("data-open-engine", home)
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

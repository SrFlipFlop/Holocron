"""Tests for the R3-A Wiki Prism Engine page (#101)."""
import base64
from datetime import datetime, timedelta, timezone
import http.client
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from holocron import app, runtime
from holocron.agy_provider import AgyConfig
from holocron.worker import process_next


class _FormExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms = []
        self._cur = None
        self._select = None
        self._selected = None

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "form":
            self._cur = {"attrs": attr, "fields": []}
        elif self._cur is not None and tag == "input":
            name = attr.get("name")
            if not name:
                return
            itype = (attr.get("type") or "text").lower()
            if itype == "checkbox":
                if "checked" in attr:
                    self._cur["fields"].append((name, attr.get("value", "on")))
            else:
                self._cur["fields"].append((name, attr.get("value", "")))
        elif self._cur is not None and tag == "select":
            self._select = attr.get("name")
            self._selected = None
        elif self._cur is not None and tag == "option" and self._select:
            if self._selected is None or "selected" in attr:
                self._selected = attr.get("value", "")

    def handle_endtag(self, tag):
        if tag == "select" and self._cur is not None and self._select:
            if self._selected is not None:
                self._cur["fields"].append((self._select, self._selected))
            self._select = None
            self._selected = None
        elif tag == "form" and self._cur is not None:
            self.forms.append(self._cur)
            self._cur = None


def _extract_forms(fragment):
    parser = _FormExtractor()
    parser.feed(fragment)
    return parser.forms


def _make_fake_exec(path: Path, content: str):
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class WikiPrismEngineTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.database = root / "wiki_engine.sqlite3"
        self.credentials = root / "chatgpt-auth.json"
        self.agy_home = root / "agy-home"
        self.missing_agy = root / "no-such-agy"
        self.missing_bwrap = root / "no-such-bwrap"
        self.agy_config = AgyConfig(
            agy_home=self.agy_home,
            agy_binary=self.missing_agy,
            bwrap_binary=self.missing_bwrap,
        )
        self.password = "pw-wiki-101"
        self._start_server()
        self.addCleanup(self._stop_server)

    def _start_server(self):
        self.server = app.create_server(
            "127.0.0.1", 0, self.database, self.password,
            credentials=self.credentials, agy_config=self.agy_config,
        )
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()

    def _stop_server(self):
        if getattr(self, "server", None) is None:
            return
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()
        self.server = None

    def _write_chatgpt_creds(self):
        self.credentials.write_text(
            json.dumps({
                "client_id": "fixture",
                "scopes": ["chatgpt.tokens.use.direct"],
                "access_token": "SECRET_CHATGPT_TOKEN_XYZ",
                "expires_at": 4102444800,
            }),
            encoding="utf-8",
        )
        self.credentials.chmod(0o600)

    def _write_fake_ready_agy(self):
        root = Path(self.directory.name)
        agy_bin = _make_fake_exec(root / "fake-agy", "#!/bin/sh\necho '1.0.0-test'\n")
        bwrap_bin = _make_fake_exec(root / "fake-bwrap", "#!/bin/sh\nexit 0\n")
        tok_dir = self.agy_home / ".gemini" / "antigravity-cli"
        tok_dir.mkdir(parents=True, exist_ok=True)
        tok = tok_dir / "antigravity-oauth-token"
        tok.write_text(json.dumps({"access_token": "SECRET_AGY_TOKEN_999", "email": "owner@private.test"}), encoding="utf-8")
        tok.chmod(0o600)
        self.agy_config = AgyConfig(agy_home=self.agy_home, agy_binary=agy_bin, bwrap_binary=bwrap_bin)
        self.server.agy_config = self.agy_config

    def _headers(self, extra=None):
        token = base64.b64encode(f"owner:{self.password}".encode("utf-8")).decode("ascii")
        hdrs = {"Authorization": f"Basic {token}"}
        if extra:
            hdrs.update(extra)
        return hdrs

    def _get(self, path, *, auth=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", path, headers=self._headers() if auth else {})
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read().decode("utf-8", errors="replace")
        finally:
            conn.close()

    def _post(self, path, fields, *, csrf=True, origin=None):
        payload = dict(fields)
        if csrf and "csrf_token" not in payload:
            payload["csrf_token"] = self.server.csrf_token
        hdrs = self._headers({
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": origin if origin is not None else f"http://127.0.0.1:{self.port}",
        })
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("POST", path, body=urlencode(payload).encode("utf-8"), headers=hdrs)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read().decode("utf-8", errors="replace")
        finally:
            conn.close()

    def test_side_by_side_provider_cards_on_engine_and_settings(self):
        self._write_chatgpt_creds()
        for route in ("/engine", "/settings"):
            status, headers, body = self._get(route)
            self.assertEqual(status, 200)
            self.assertEqual(
                headers.get("Content-Security-Policy"),
                "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'",
            )
            self.assertIn('data-provider-card="chatgpt"', body)
            self.assertIn('data-provider-card="agy"', body)
            self.assertIn("we-provider-grid", body)
            self.assertIn("Active provider", body)
            self.assertIn("chatgpt_auth", body)
            self.assertIn("bwrap-isolated CLI", body)
            self.assertIn("useG1Credits: false", body)
            self.assertIn("data-agy-unavailable", body)
            # Zero inline scripts or event handlers in page markup.
            self.assertNotRegex(body, r"<script(?![^>]*\bsrc=)[^>]*>")
            self.assertNotRegex(body, r"\bon(?:click|submit|input|change|keydown|keyup|load)\s*=")
            # Zero credential contents leaked.
            self.assertNotIn("SECRET_CHATGPT_TOKEN_XYZ", body)

    def test_unavailable_agy_cannot_enable_or_queue_inference_and_never_falls_back(self):
        self._write_chatgpt_creds()
        # Capture a real item first.
        st_cap, _, _ = self._post("/capture/text", {
            "source_text": "Synthetic technical text about memory safety in kernels.",
            "coverage": "excerpt",
        })
        self.assertEqual(st_cap, 303)

        # Switch to agy while agy CLI and bwrap are unavailable.
        st_sw, _, _ = self._post("/settings", {
            "engine_setting": "provider",
            "provider": "agy",
            "return_to": "/engine#setup",
        })
        self.assertEqual(st_sw, 303)

        # Confirm unavailable banner is shown and Enable button is disabled.
        st_pg, _, body = self._get("/engine")
        self.assertEqual(st_pg, 200)
        self.assertIn("data-agy-unavailable", body)
        self.assertIn("never falls back to ChatGPT", body)
        self.assertIn("disabled>Enable analysis", body)
        with app.connect(self.database) as conn:
            self.assertFalse(runtime.settings(conn)["analysis_enabled"])
            self.assertEqual(runtime.settings(conn)["provider"], "agy")

        # Direct POST trying to enable agy with consent while unavailable MUST fail with 400.
        st_en, _, err_body = self._post("/settings", {
            "engine_setting": "analysis_enabled",
            "analysis_enabled": "yes",
            "agy_consent": "yes",
        })
        self.assertEqual(st_en, 400)
        self.assertIn("not installed", err_body.lower())

        # Worker MUST NOT run inference or silently fall back to ChatGPT!
        with patch("holocron.chatgpt_auth.urlopen") as chatgpt_http, \
             patch("holocron.agy_provider.subprocess.run") as agy_sub:
            result = process_next(
                self.database,
                app_managed=True,
                runtime_credentials=self.credentials,
                agy_config=self.agy_config,
            )
            chatgpt_http.assert_not_called()
            agy_sub.assert_not_called()
        self.assertNotEqual(result, "proposed")
        with app.connect(self.database) as conn:
            attempts = conn.execute("SELECT COUNT(*) FROM processing_attempts WHERE provider = 'chatgpt'").fetchone()[0]
            self.assertEqual(attempts, 0)
            self.assertFalse(runtime.settings(conn)["analysis_enabled"])

    def test_agy_ready_state_and_no_secret_leakage(self):
        self._write_fake_ready_agy()
        with app.connect(self.database) as conn:
            conn.execute("UPDATE runtime_settings SET provider='agy', agy_model='gemini-test' WHERE id=1")
        st, _, body = self._get("/engine")
        self.assertEqual(st, 200)
        self.assertIn("Available (bwrap)", body)
        self.assertIn("Signed in (isolated profile)", body)
        self.assertIn("gemini-test", body)
        self.assertIn('name="agy_consent"', body)
        self.assertIn("data-agy-disclosure", body)
        self.assertIn("useG1Credits: false", body)
        self.assertNotIn("data-agy-unavailable", body)
        self.assertNotIn("SECRET_AGY_TOKEN_999", body)
        self.assertNotIn("owner@private.test", body)

        # Persistent disclosure stays visible even after analysis is enabled!
        with app.connect(self.database) as conn:
            conn.execute(
                "UPDATE runtime_settings SET analysis_enabled=1, agy_consented_at=? WHERE id=1",
                (datetime.now(timezone.utc).isoformat(),),
            )
        st_en, _, body_en = self._get("/engine")
        self.assertEqual(st_en, 200)
        self.assertIn("data-agy-disclosure", body_en)
        self.assertIn("retained source text, metadata, coverage and task prompts", body_en)
        self.assertIn("private notes, repository files, host hooks and ChatGPT credentials", body_en)
        self.assertIn("useG1Credits: false", body_en)

    def test_standby_agy_skips_network_auth_status_probe(self):
        self._write_chatgpt_creds()
        self._write_fake_ready_agy()
        from holocron import agy_provider
        calls = []
        orig_run = agy_provider._run_bounded

        def spy_run(argv, **kwargs):
            calls.append(list(argv))
            return orig_run(argv, **kwargs)

        with patch("holocron.agy_provider._run_bounded", side_effect=spy_run):
            st, _, body = self._get("/engine")
        self.assertEqual(st, 200)
        self.assertIn("Profile present (not verified)", body)
        self.assertIn("Standby (unverified)", body)
        self.assertNotIn("data-agy-unavailable", body)
        for argv in calls:
            self.assertFalse(
                "login" in argv and "--status" in argv,
                f"Standby agy unexpectedly ran network auth probe: {argv}",
            )

    def test_partial_usage_display_and_sql_status_counts(self):
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        expired_iso = (now_dt - timedelta(hours=2)).isoformat()
        with app.connect(self.database) as conn:
            conn.execute(
                "INSERT INTO source_items (canonical_url, original_url, status, created_at) "
                "VALUES ('https://example.com/partial', 'https://example.com/partial', 'proposed', ?)",
                (now_iso,),
            )
            conn.execute(
                "INSERT INTO jobs (item_id, status, lease_until, created_at) VALUES (1, 'running', ?, ?)",
                (expired_iso, now_iso),
            )
            # Measured attempt 1: full counts
            conn.execute(
                "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
                "billing_mode, started_at, ended_at, usage_origin, usage_unit, input_quantity, output_quantity, total_quantity) "
                "VALUES (1, 1, 'source_analysis', 'analyze', 'succeeded', 'chatgpt', 'gpt-6.2-sol', 'chatgpt_plan', ?, ?, "
                "'provider_reported', 'tokens', 1000, 200, 1200)",
                (now_iso, now_iso),
            )
            # Measured attempt 2: partial counts (output_quantity & total_quantity missing)
            conn.execute(
                "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
                "billing_mode, started_at, ended_at, usage_origin, usage_unit, input_quantity, output_quantity, total_quantity) "
                "VALUES (1, 1, 'source_analysis', 'analyze', 'succeeded', 'chatgpt', 'gpt-6.2-sol', 'chatgpt_plan', ?, ?, "
                "'provider_reported', 'tokens', 500, NULL, NULL)",
                (now_iso, now_iso),
            )
            # Running attempt on expired lease -> interrupted via SQL aggregate
            conn.execute(
                "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
                "billing_mode, started_at, usage_origin) "
                "VALUES (1, 1, 'source_analysis', 'analyze', 'running', 'chatgpt', 'gpt-6.2-sol', 'chatgpt_plan', ?, 'unavailable')",
                (now_iso,),
            )
            # Explicit failed attempt
            conn.execute(
                "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
                "billing_mode, started_at, ended_at, usage_origin, outcome) "
                "VALUES (1, 1, 'source_analysis', 'analyze', 'failed', 'agy', 'gemini-test', 'antigravity_cli', ?, ?, "
                "'unavailable', 'Upstream failure')",
                (now_iso, now_iso),
            )
            # Explicit interrupted attempt
            conn.execute(
                "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
                "billing_mode, started_at, ended_at, usage_origin) "
                "VALUES (1, 1, 'source_analysis', 'analyze', 'interrupted', 'agy', 'gemini-test', 'antigravity_cli', ?, ?, 'unavailable')",
                (now_iso, now_iso),
            )
            self.assertEqual(runtime._problem_status_counts(conn, now_iso), (2, 1))

        st, _, body = self._get("/engine")
        self.assertEqual(st, 200)
        self.assertIn("1,500 in / 200 out (1/2 known) / 1,200 total (1/2 known)", body)
        self.assertIn("2 measured; 1 partial", body)
        self.assertIn("2 provider-reported attempts (1 partial)", body)
        self.assertIn("2 interrupted · 1 failed", body)

    def test_local_operational_brake_label_and_cap_gauge(self):
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        with app.connect(self.database) as conn:
            conn.execute("UPDATE runtime_settings SET workload_cap=10 WHERE id=1")
            for idx in range(1, 5):
                conn.execute(
                    "INSERT INTO source_items (canonical_url, original_url, status, created_at) VALUES (?, ?, 'proposed', ?)",
                    (f"https://example.com/c{idx}", f"https://example.com/c{idx}", now_iso),
                )
                conn.execute("INSERT INTO jobs (item_id, status, created_at) VALUES (?, 'proposed', ?)", (idx, now_iso))
                conn.execute("INSERT INTO analysis_admissions (job_id, admitted_at) VALUES (?, ?)", (idx, now_iso))

        st, _, body = self._get("/engine")
        self.assertEqual(st, 200)
        self.assertIn("Local operational brake", body)
        self.assertIn("not a provider balance or quota", body.lower())
        self.assertIn("4 / 10 admissions (rolling 24h)", body)
        self.assertIn('aria-valuenow="4"', body)
        self.assertIn('aria-valuemax="10"', body)
        self.assertIn("style=\"width:40%\"", body)

        st_p, _, proc_body = self._get("/processing")
        self.assertEqual(st_p, 200)
        self.assertIn("local operational brake, not a provider balance or quota", proc_body.lower())

        # Header status chip must use rolling 24h wording, not "today".
        st_s, _, raw_status = self._get("/engine/status")
        self.assertEqual(st_s, 200)
        status_json = json.loads(raw_status)
        self.assertEqual(status_json["usage_line"], "4 / 10 in 24h")
        self.assertNotIn("today", status_json["usage_line"])

    def test_honest_ledger_separates_measured_estimated_unavailable_and_redacts_errors(self):
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        expired_iso = (now_dt - timedelta(hours=2)).isoformat()
        with app.connect(self.database) as conn:
            conn.execute(
                "INSERT INTO source_items (canonical_url, original_url, status, created_at) "
                "VALUES ('https://example.com/ledger', 'https://example.com/ledger', 'proposed', ?)",
                (now_iso,),
            )
            conn.execute(
                "INSERT INTO jobs (item_id, status, lease_until, created_at) VALUES (1, 'running', ?, ?)",
                (expired_iso, now_iso),
            )
            # 1. Measured ChatGPT attempt
            conn.execute(
                "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
                "billing_mode, started_at, ended_at, usage_origin, usage_unit, input_quantity, output_quantity, total_quantity, outcome) "
                "VALUES (1, 1, 'source_analysis', 'analyze', 'succeeded', 'chatgpt', 'gpt-6.2-sol', 'chatgpt_plan', ?, ?, "
                "'provider_reported', 'tokens', 1250, 350, 1600, 'Completed analysis')",
                (now_iso, now_iso),
            )
            # 2. Estimated agy attempt (unmeasured)
            conn.execute(
                "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
                "billing_mode, started_at, ended_at, usage_origin, estimate_unit, estimate_input_quantity, estimate_output_quantity, outcome) "
                "VALUES (1, 1, 'source_analysis', 'analyze', 'succeeded', 'agy', 'gemini-test', 'antigravity_cli', ?, ?, "
                "'local_estimate', 'est. tokens', 420, 130, 'Completed via isolated agy')",
                (now_iso, now_iso),
            )
            # 3. Interrupted running attempt (expired lease)
            conn.execute(
                "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
                "billing_mode, started_at, usage_origin) "
                "VALUES (1, 1, 'source_analysis', 'analyze', 'running', 'chatgpt', 'gpt-6.2-sol', 'chatgpt_plan', ?, 'unavailable')",
                (now_iso,),
            )
            # 4. Failed attempt with secret in error outcome
            conn.execute(
                "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
                "billing_mode, started_at, ended_at, usage_origin, outcome) "
                "VALUES (1, 1, 'source_analysis', 'analyze', 'failed', 'agy', 'gemini-test', 'antigravity_cli', ?, ?, "
                "'unavailable', 'Upstream error Bearer sk-LEAKED-SECRET-777')",
                (now_iso, now_iso),
            )

        st, _, body = self._get("/engine")
        self.assertEqual(st, 200)
        self.assertIn('id="engine-ledger"', body)
        self.assertIn("1,250 in / 350 out / 1,600 total", body)
        self.assertIn("1 estimated · 2 unavailable", body)
        self.assertIn("1 interrupted · 1 failed", body)
        self.assertIn("~420", body)
        self.assertIn("~130", body)
        self.assertIn('class="is-problem"', body)
        # Never merge measured (1,600) + estimated (550) into 2,150!
        self.assertNotIn("2,150", body)
        # Secret must be redacted!
        self.assertNotIn("sk-LEAKED-SECRET-777", body)
        self.assertIn("Upstream error", body)

        # Processing page also keeps redaction & pills.
        st_p, _, proc_body = self._get("/processing")
        self.assertEqual(st_p, 200)
        self.assertNotIn("sk-LEAKED-SECRET-777", proc_body)
        self.assertIn("we-status-pill is-interrupted", proc_body)
        self.assertIn("we-status-pill is-failed", proc_body)

    def test_grouped_controls_live_refresh_ids_and_auth_isolation(self):
        with app.connect(self.database) as conn:
            conn.execute(
                "INSERT INTO personal_approved_hosts (host, approved_at, reason) VALUES (?, ?, ?)",
                ("docs.secret.example", "2026-12-30T00:00:00+00:00", "manual"),
            )
        # Unauthenticated requests leak nothing.
        for route in ("/engine", "/settings", "/processing", "/engine/status"):
            st, _, raw = self._get(route, auth=False)
            self.assertEqual(st, 401)
            self.assertNotIn("docs.secret.example", raw)

        st, _, body = self._get("/engine")
        self.assertEqual(st, 200)
        # Live refresh #84 contracts.
        for marker in (
            'id="engine-summary"',
            'data-engine-value="status_label"',
            'data-engine-value="ready"',
            'data-engine-value="working"',
            'data-engine-value="blocked"',
            'data-engine-value="admissions_text"',
            'data-engine-value="measured"',
            'data-engine-value="estimated"',
            'data-engine-value="unavailable"',
            'data-engine-alert="paused"',
            'data-engine-alert="auth"',
            'data-engine-alert="provider_pause"',
            'data-engine-value="provider_label"',
            'data-engine-offline',
            'data-live-count="blocked_count"',
            'data-live-count="ready_count"',
            'data-live-region="engine-ledger"',
            'data-live-region="engine-cap"',
            'data-live-region="engine-chatgpt-accounting"',
            'data-live-region="engine-agy-accounting"',
            'data-live-route="engine"',
            'data-live-version=',
        ):
            self.assertIn(marker, body)

        # Grouped control panels & saved host approval revoke form.
        for label in ("Explanation depth", "Daily reading budget", "Allowed hours, timezone",
                      "Personal capture &amp; safety policy", "Saved host approvals", "docs.secret.example"):
            self.assertIn(label, body)
        forms = _extract_forms(body)
        revoke = next(f for f in forms if f["attrs"].get("action") == "/hosts/revoke")
        self.assertEqual(set(dict(revoke["fields"])), {"csrf_token", "host"})
        self.assertEqual(self._post("/hosts/revoke", {"host": "docs.secret.example"}, csrf=False)[0], 403)
        self.assertEqual(self._post("/hosts/revoke", {"host": "docs.secret.example"})[0], 303)

    def test_responsive_mobile_css_stacking(self):
        css = Path(__file__).resolve().parent.parent.joinpath("holocron", "wiki_engine.css").read_text(encoding="utf-8")
        self.assertIn("@media (max-width: 960px)", css)
        self.assertIn("@media (max-width: 820px)", css)
        self.assertIn(".we-provider-grid", css)
        self.assertIn("grid-template-columns: 1fr;", css)
        self.assertIn("var(--kyber)", css)
        self.assertIn("var(--gold)", css)
        self.assertIn("var(--surface)", css)


if __name__ == "__main__":
    unittest.main()

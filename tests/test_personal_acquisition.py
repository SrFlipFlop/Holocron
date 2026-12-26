"""Issue #38 acceptance tests: personal-link auto-approval, host approval/revocation, and isolation."""

import base64
from datetime import datetime, timedelta, timezone
from email.message import Message
import http.client
import json
from pathlib import Path
import socket
import sqlite3
import ssl
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.robotparser import RobotFileParser

from holocron import acquisition_policy, app, discovery, public_fetch as pf, recovery, runtime, worker
import test_capture


def _http_headers(**values):
    headers = Message()
    for key, value in values.items():
        headers[key] = value
    return headers


def _article_html(title, text):
    return f"<html><head><title>{title}</title></head><body><p>{text}</p></body></html>"


class PersonalAcquisitionTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request
    def _auth_header(self, password="test-secret"):
        token = base64.b64encode(f"owner:{password}".encode("utf-8")).decode("ascii")
        return f"Basic {token}"

    def _raw_post(self, path, fields, *, headers=None, password="test-secret", include_csrf=True, origin=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            payload = dict(fields)
            if include_csrf and "csrf_token" not in payload:
                payload["csrf_token"] = self.server.csrf_token
            body = urlencode(payload).encode("utf-8")
            req_headers = {
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": self.base if origin is None else origin,
            }
            if password is not None:
                req_headers["Authorization"] = self._auth_header(password)
            if headers:
                req_headers.update(headers)
            conn.request("POST", path, body=body, headers=req_headers)
            response = conn.getresponse()
            content = response.read().decode("utf-8", errors="replace")
            return response.status, dict(response.getheaders()), content
        finally:
            conn.close()

    def _json_post(self, path, fields):
        status, headers, body = self._raw_post(path, fields, headers={"Accept": "application/json"})
        return status, headers, json.loads(body)

    def _supervisor(self, *, credentials_exists=False):
        creds = Path(self.directory.name) / "missing-chatgpt-auth.json"
        if credentials_exists:
            creds.write_text("{}")
            self.server.credentials = creds
        return runtime.Supervisor(self.database, creds)

    def test_discovery_promotion_rejects_running_personal_capture(self):
        url = "https://shared.example/story"
        self.request("/sources/register", data={
            "name": "Shared", "url": "https://shared.example/feed",
            "terms_url": "https://shared.example/terms", "interval": "3600",
            "keywords": "", "approved": "yes",
        })
        rss = f"<rss><channel><item><guid>s1</guid><link>{url}</link><title>Shared</title></item></channel></rss>"
        self.assertEqual(discovery.poll_next(self.database, fetcher=lambda *_: (200, {}, rss.encode())), "polled")
        self.request("/capture", data={"url": url})
        promotions = []

        def read_during_promotion(url, _limit, *, html_only=True):
            promotions.append(self._raw_post("/items/1/promote", {})[0])
            return _article_html("Shared", "The active lease still finishes normally. " * 6)

        with patch("holocron.worker._read_public", side_effect=read_during_promotion):
            self.assertEqual(self._supervisor().tick_analysis(), "disabled")
        self.assertEqual(promotions, [400])
        self.assertEqual(self._raw_post("/items/1/promote", {})[0], 303)

    def test_social_resolution_preserves_strictest_target_policy(self):
        for index, (origin, target, expected) in enumerate((
            ("discovery", "personal", "discovery"),
            ("restricted", "personal", "restricted"),
            ("personal", "discovery", "discovery"),
            ("discovery", "restricted", "discovery"),
        )):
            with self.subTest(origin=origin, target=target):
                target_url = f"http://publisher.example/{index}"
                target_id = app.capture(self.database, target_url, "")
                origin_id = app.capture(self.database, f"https://x.com/author/status/{index}", "")
                with app.connect(self.database) as connection:
                    connection.execute(
                        "UPDATE jobs SET status='needs_owner_action', blocked_host='publisher.example', "
                        "blocked_host_reason='plain_http', blocked_host_approvable=?, acquisition_scope=? WHERE item_id=?",
                        (target == "personal", target, target_id),
                    )
                    connection.execute("UPDATE jobs SET acquisition_scope=? WHERE item_id=?", (origin, origin_id))
                source = {"resolution": "resolved_link", "target_url": target_url, "platform": "X"}
                self.assertEqual(worker.process_next(self.database, fetcher=lambda _: source, acquire_only=True), "resolved")
                with app.connect(self.database) as connection:
                    approval = acquisition_policy.blocked_host_summary(connection, target_id)
                self.assertEqual(approval["scope"], expected)
                self.assertFalse(approval["approvable"])

    def test_owner_selected_social_link_inherits_discovery_restrictions(self):
        origin_id = app.capture(self.database, "https://x.com/author/status/42", "")
        with app.connect(self.database) as connection:
            connection.execute("UPDATE jobs SET acquisition_scope='discovery' WHERE item_id=?", (origin_id,))
        url = "https://publisher.example/selected"
        source = {
            "resolution": "needs_selection", "platform": "X",
            "candidates": [{"url": url}, {"url": "https://other.example/alternative"}],
        }
        self.assertEqual(worker.process_next(self.database, fetcher=lambda _: source, acquire_only=True), "needs_owner_action")
        status, headers, _ = self._raw_post(f"/items/{origin_id}/select-source", {"url": url})
        self.assertEqual(status, 303)
        with patch("holocron.worker._read_public") as read:
            self._supervisor().tick_analysis()
            read.assert_not_called()
        with app.connect(self.database) as connection:
            approval = acquisition_policy.blocked_host_summary(connection, int(headers["Location"].split("/")[-1]))
        self.assertEqual(approval["scope"], "discovery")

    def test_fresh_db_auto_approves_https_with_empty_hosts_and_paused_analysis(self):
        with app.connect(self.database) as connection:
            current = runtime.settings(connection)
        self.assertTrue(current["auto_approve_personal_links"])
        self.assertFalse(current["respect_personal_robots"])
        self.assertEqual(current["allowed_hosts"], "")
        self.assertEqual(current["personal_approved_hosts"], [])
        self.assertFalse(current["analysis_enabled"])

        self.request("/capture", data={"url": "https://ordinary.example/article", "note": "PRIVATE-NOTE"})
        requested = []

        def fake_read(url, _limit, *, html_only=True):
            requested.append(url)
            return _article_html("Fresh HTTPS Article", "Readable automatically without model calls. " * 6)

        supervisor = self._supervisor(credentials_exists=False)
        with patch("holocron.worker._read_public", side_effect=fake_read), patch(
            "holocron.worker.chatgpt_analysis", side_effect=AssertionError("Zero model calls allowed")
        ):
            self.assertEqual(supervisor.tick_analysis(), "disabled")

        self.assertEqual(requested, ["https://ordinary.example/article"])
        item_page = self.request("/items/1")[1]
        self.assertIn("Fresh HTTPS Article", item_page)
        self.assertIn("Readable automatically without model calls.", item_page)
        with app.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM analysis_admissions").fetchone()[0], 0)
            self.assertEqual(runtime.settings(connection)["personal_approved_hosts"], [])

        # Auto-approval applied to that request only: turning it off later prompts for the same host.
        status, _, saved = self._json_post("/settings", {"auto_approve_personal_links": "no"})
        self.assertEqual(status, 200)
        self.assertFalse(saved["auto_approve_personal_links"])
        self.assertFalse(saved["respect_personal_robots"])

        self.request("/capture", data={"url": "https://ordinary.example/second"})
        requested.clear()
        with patch("holocron.worker._read_public", side_effect=fake_read):
            self.assertEqual(supervisor.tick_analysis(), "error")
        self.assertEqual(requested, [])
        with app.connect(self.database) as connection:
            failure = recovery.explain_acquisition_failure(connection, 2)
        self.assertEqual(failure["host_approval"]["host"], "ordinary.example")
        self.assertEqual(failure["host_approval"]["reason_code"], "auto_approve_disabled")
        self.assertTrue(failure["host_approval"]["approvable"])

    def test_unfamiliar_http_ip_idn_and_uncertain_hosts_prompt_before_any_request(self):
        cases = [
            ("http://legacy.example/doc", "legacy.example", "plain_http"),
            ("https://93.184.216.34/doc", "93.184.216.34", "public_ip_literal"),
            ("https://[2606:2800:220:1:248:1893:25c8:1946]/doc", "2606:2800:220:1:248:1893:25c8:1946", "public_ip_literal"),
            ("https://bücher.example/doc", "xn--bcher-kva.example", "internationalized_host"),
            ("https://xn--bcher-kva.example/doc", "xn--bcher-kva.example", "internationalized_host"),
            ("https://example.com:80/doc", "example.com", "non_standard_port"),
            ("https://my_host.example/doc", "my_host.example", "uncertain_host"),
            ("https://service.internal/doc", "service.internal", "uncertain_host"),
            ("https://ab--cd.example/doc", "ab--cd.example", "uncertain_host"),
        ]
        supervisor = self._supervisor(credentials_exists=False)
        for item_id, (url, expected_host, expected_reason) in enumerate(cases, 1):
            with self.subTest(url=url):
                status, _, _ = self.request("/capture", data={"url": url})
                self.assertEqual(status, 200)
                with patch(
                    "holocron.worker._read_public",
                    side_effect=AssertionError("Must not issue HTTP or robots request before approval"),
                ):
                    self.assertEqual(supervisor.tick_analysis(), "error")
                with app.connect(self.database) as connection:
                    failure = recovery.explain_acquisition_failure(connection, item_id)
                info = failure["host_approval"]
                self.assertIsNotNone(info)
                self.assertEqual(info["host"], expected_host)
                self.assertEqual(info["reason_code"], expected_reason)
                self.assertTrue(info["approvable"])
                self.assertEqual(info["approve_action"], "/hosts/approve")
                self.assertIn("retention", info["retention_notice"].lower())
                item_page = self.request(f"/items/{item_id}")[1]
                self.assertIn('action="/hosts/approve"', item_page)
                self.assertIn(expected_host, item_page)

    def test_host_approval_rejects_ids_outside_sqlite_range(self):
        for key in ("job_id", "item_id"):
            with self.subTest(key=key):
                status, _, error = self._json_post(
                    "/hosts/approve", {"host": "legacy.example", key: str(2**63)}
                )
                self.assertEqual(status, 400)
                self.assertIn(key, error["error"])

    def test_host_approve_csrf_exact_scope_restart_backoff_and_revoke(self):
        supervisor = self._supervisor(credentials_exists=False)
        self.request("/capture", data={"url": "http://legacy.example/one"})
        with patch("holocron.worker._read_public", side_effect=AssertionError("No request before approval")):
            self.assertEqual(supervisor.tick_analysis(), "error")

        # Auth and CSRF enforcement on /hosts/approve and /hosts/revoke.
        for endpoint in ("/hosts/approve", "/hosts/revoke"):
            with self.subTest(endpoint=endpoint):
                status, _, _ = self._raw_post(endpoint, {"host": "legacy.example"}, password=None)
                self.assertEqual(status, 401)
                status, _, _ = self._raw_post(endpoint, {"host": "legacy.example"}, origin="https://evil.example")
                self.assertEqual(status, 403)
                status, _, _ = self._raw_post(endpoint, {"host": "legacy.example"}, include_csrf=False)
                self.assertEqual(status, 403)
                status, _, _ = self._raw_post(
                    endpoint, {"host": "legacy.example"}, headers={"Sec-Fetch-Site": "cross-site"}
                )
                self.assertEqual(status, 403)

        # Reject unsafe/invalid host approvals.
        for bad_host in (
            "127.0.0.1", "localhost", "*.legacy.example", "https://legacy.example", "legacy.example:80",
            "a.com,b.com", "127.1", "0177.0.0.1", "0x7f.0.0.1", "10.1", "2001:4860:4860::8888%eth0",
            "bad$host.example", "-bad-.example", "foo'bar.example", "a;b.example", "[example.com]",
        ):
            with self.subTest(bad_host=bad_host):
                status, _, payload = self._json_post("/hosts/approve", {"host": bad_host})
                self.assertEqual(status, 400)
                self.assertIn("error", payload)

        # Valid one-click approval resumes blocked job and persists across restart.
        status, _, approved = self._json_post("/hosts/approve", {"host": "LEGACY.EXAMPLE.", "item_id": "1", "reason": "plain_http"})
        self.assertEqual(status, 200)
        self.assertTrue(approved["approved"])
        self.assertEqual(approved["host"], "legacy.example")
        self.assertEqual(approved["resumed_job_ids"], [1])
        self.assertEqual(approved["deferred_job_ids"], [])

        self.stop_server()
        self.start_server()

        seen = []

        def read_legacy(url, _limit, *, html_only=True):
            seen.append(url)
            return _article_html("Legacy HTTP Article", "Approved exact host fetched cleanly. " * 6)

        with patch("holocron.worker._read_public", side_effect=read_legacy):
            self.assertEqual(supervisor.tick_analysis(), "disabled")
        self.assertEqual(seen, ["http://legacy.example/one"])
        self.assertIn("Approved exact host fetched cleanly.", self.request("/items/1")[1])

        # Exact host only: subdomain, www, and sibling host are NOT granted.
        for unapproved in (
            "http://sub.legacy.example/doc",
            "http://www.legacy.example/doc",
            "http://other-legacy.example/doc",
        ):
            self.request("/capture", data={"url": unapproved})
        seen.clear()
        with patch("holocron.worker._read_public", side_effect=read_legacy):
            for _ in range(3):
                self.assertEqual(supervisor.tick_analysis(), "error")
        self.assertEqual(seen, [])

        # Backoff respect: approving a host does NOT clear an active observed Retry-After wait.
        self.request("/capture", data={"url": "http://backoff.example/limited"})
        with patch("holocron.worker._read_public", side_effect=AssertionError("Blocked first")):
            self.assertEqual(supervisor.tick_analysis(), "error")
        with app.connect(self.database) as connection:
            job_id = connection.execute("SELECT id FROM jobs WHERE item_id = 5").fetchone()[0]
            future = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
            connection.execute(
                "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, outcome, "
                "billing_mode, started_at, ended_at, usage_origin, retry_at, observed_retry_at) "
                "VALUES (?, 5, 'source_acquisition', 'prepare', 'retry_at', '429', 'local_no_inference', ?, ?, "
                "'not_applicable', ?, ?)",
                (job_id, datetime.now(timezone.utc).isoformat(), datetime.now(timezone.utc).isoformat(), future, future),
            )
        status, _, res = self._json_post("/hosts/approve", {"host": "backoff.example"})
        self.assertEqual(status, 200)
        self.assertEqual(res["resumed_job_ids"], [])
        self.assertEqual(res["deferred_job_ids"], [job_id])
        with patch("holocron.worker._read_public", side_effect=AssertionError("Must respect backoff")):
            self.assertEqual(supervisor.tick_analysis(), "disabled")

        # Revocation persists across restart and blocks subsequent personal captures.
        status, _, revoked = self._json_post("/hosts/revoke", {"host": "legacy.example"})
        self.assertEqual(status, 200)
        self.assertTrue(revoked["revoked"])
        self.stop_server()
        self.start_server()
        self.request("/capture", data={"url": "http://legacy.example/after-revoke"})
        with patch("holocron.worker._read_public", side_effect=AssertionError("Revoked host must not fetch")):
            self.assertEqual(supervisor.tick_analysis(), "error")

    def test_redirects_apply_policy_per_hop_and_reject_private_address_before_connect(self):
        supervisor = self._supervisor(credentials_exists=False)

        # Public HTTPS -> another public HTTPS host is auto-approved per hop.
        self.request("/capture", data={"url": "https://origin.example/redir"})

        def read_public_redir(url, _limit, *, html_only=True):
            if url == "https://origin.example/redir":
                raise pf.HopRedirect("https://dest.example/final", status=302)
            return _article_html("Redirected HTTPS", "Reached final destination safely. " * 6)

        with patch("holocron.worker._read_public", side_effect=read_public_redir):
            self.assertEqual(supervisor.tick_analysis(), "disabled")
        # Redirect converged to item 2; acquire item 2.
        with patch("holocron.worker._read_public", side_effect=read_public_redir):
            self.assertEqual(supervisor.tick_analysis(), "disabled")
        self.assertIn("Reached final destination safely.", self.request("/items/2")[1])

        # Public HTTPS -> private destination is rejected before connecting, with NO override offered.
        self.request("/capture", data={"url": "https://evil.example/to-private"})

        def read_private_redir(url, _limit, *, html_only=True):
            if url == "https://evil.example/to-private":
                raise pf.HopRedirect("https://127.0.0.1/secret", status=302)
            raise AssertionError("Must never connect to private redirect target")

        with patch("holocron.worker._read_public", side_effect=read_private_redir), patch.object(
            pf, "_connect_pinned", side_effect=AssertionError("Must reject before socket connect")
        ):
            self.assertEqual(supervisor.tick_analysis(), "error")
        with app.connect(self.database) as connection:
            failure = recovery.explain_acquisition_failure(connection, 3)
        self.assertIsNone(failure["host_approval"])
        self.assertNotIn('action="/hosts/approve"', self.request("/items/3")[1])

        # DNS resolving to private address is rejected before connecting even for approved hosts.
        self._json_post("/hosts/approve", {"host": "rebind.example"})
        self.request("/capture", data={"url": "https://rebind.example/doc"})
        with patch.object(
            pf, "_resolve_dns",
            return_value=[[socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ["10.0.0.5", 443]]],
        ), patch.object(pf, "_connect_pinned", side_effect=AssertionError("Must never connect to private IP")):
            self.assertEqual(supervisor.tick_analysis(), "error")
        with app.connect(self.database) as connection:
            failure = recovery.explain_acquisition_failure(connection, 4)
        self.assertIsNone(failure["host_approval"])

        # Redirect to an unapproved public IP literal triggers HostApprovalRequiredError before connecting.
        self.request("/capture", data={"url": "https://origin.example/to-ip"})

        def read_ip_redir(url, _limit, *, html_only=True):
            if url == "https://origin.example/to-ip":
                raise pf.HopRedirect("https://93.184.216.34/doc", status=302)
            raise AssertionError("Must not connect to unapproved public IP literal redirect target")

        with patch("holocron.worker._read_public", side_effect=read_ip_redir), patch.object(
            pf, "_connect_pinned", side_effect=AssertionError("Must reject before socket connect")
        ):
            self.assertEqual(supervisor.tick_analysis(), "error")
        with app.connect(self.database) as connection:
            ip_failure = recovery.explain_acquisition_failure(connection, 5)
        self.assertIsNotNone(ip_failure["host_approval"])
        self.assertEqual(ip_failure["host_approval"]["host"], "93.184.216.34")
        self.assertEqual(ip_failure["host_approval"]["reason_code"], "public_ip_literal")
        self.assertTrue(ip_failure["host_approval"]["approvable"])

        # Hard safety checks cannot be overridden by approval: disallowed port, downgrade, TLS failure.
        self._json_post("/hosts/approve", {"host": "strict.example"})
        for bad_url in ("https://strict.example:8443/doc",):
            with self.assertRaisesRegex(ValueError, "port"):
                pf.fetch_public_document(
                    bad_url,
                    allowed_hosts={"strict.example"},
                    auto_approve=True,
                    respect_robots=False,
                    acquisition_scope="personal",
                )
        with self.assertRaisesRegex(ValueError, "downgrade"):
            pf.fetch_public_document(
                "https://strict.example/down",
                allowed_hosts={"strict.example"},
                auto_approve=True,
                respect_robots=False,
                acquisition_scope="personal",
                read_hop=lambda *_a, **_k: (_ for _ in ()).throw(pf.HopRedirect("http://strict.example/down")),
            )
        with self.assertRaises(ssl.SSLCertVerificationError):
            pf.fetch_public_document(
                "https://strict.example/tls",
                allowed_hosts={"strict.example"},
                auto_approve=True,
                respect_robots=False,
                acquisition_scope="personal",
                read_hop=lambda *_a, **_k: (_ for _ in ()).throw(ssl.SSLCertVerificationError("bad cert")),
            )

    def test_only_personal_scope_can_disable_robots(self):
        def deny(url, *_args, **_kwargs):
            self.assertTrue(url.endswith("/robots.txt"), "article requested despite robots policy")
            return "User-agent: *\nDisallow: /"

        for scope in ("discovery", "restricted"):
            with self.subTest(scope=scope), self.assertRaisesRegex(ValueError, "robots rules disallow"):
                pf.fetch_public_document(
                    "https://strict.example/doc", allowed_hosts={"strict.example"},
                    acquisition_scope=scope, auto_approve=True, respect_robots=False, read_hop=deny,
                )

    def test_robots_off_skips_requests_and_cached_denials_while_strict_mode_preserves_23(self):
        supervisor = self._supervisor(credentials_exists=False)
        deny_parser = RobotFileParser()
        deny_parser.parse(["User-agent: *", "Disallow: /"])
        cache_key = ("https", "skip-robots.example", frozenset(), (80, 443), True, True)
        pf._remember_robots(cache_key, deny_parser)
        self.addCleanup(lambda: pf._ROBOTS_CACHE.pop(cache_key, None))

        self.request("/capture", data={"url": "https://skip-robots.example/article"})
        seen = []

        def read_no_robots(url, _limit, *, html_only=True):
            seen.append(url)
            if url.endswith("/robots.txt"):
                raise AssertionError("Personal robots-off must never request robots.txt")
            return _article_html("Robots Skipped", "Article acquired without robots lookup. " * 6)

        with patch("holocron.worker._read_public", side_effect=read_no_robots):
            self.assertEqual(supervisor.tick_analysis(), "disabled")
        self.assertEqual(seen, ["https://skip-robots.example/article"])

        # Article 404 still fails when robots enforcement is off.
        self.request("/capture", data={"url": "https://skip-robots.example/missing"})

        def read_404(url, _limit, *, html_only=True):
            raise HTTPError(url, 404, "Not Found", _http_headers(), None)

        with patch("holocron.worker._read_public", side_effect=read_404):
            self.assertEqual(supervisor.tick_analysis(), "error")
        with app.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT status FROM jobs WHERE item_id = 2").fetchone()[0], "needs_owner_action")

        # Article HTTP 429 with Retry-After preserves publisher rate-limit backoff when robots enforcement is off.
        self.request("/capture", data={"url": "https://skip-robots.example/limited"})
        limited_started = datetime.now(timezone.utc)

        def read_429(url, _limit, *, html_only=True):
            raise HTTPError(url, 429, "Too Many Requests", _http_headers(**{"Retry-After": "3600"}), None)

        with patch("holocron.worker._read_public", side_effect=read_429):
            self.assertEqual(supervisor.tick_analysis(), "error")
        with app.connect(self.database) as connection:
            limited_status, limited_retry = connection.execute(
                "SELECT status, retry_at FROM jobs WHERE item_id = 3"
            ).fetchone()
            obs_retry = connection.execute(
                "SELECT observed_retry_at FROM processing_attempts WHERE item_id = 3 ORDER BY id DESC LIMIT 1"
            ).fetchone()[0]
        self.assertEqual(limited_status, "retry_at")
        self.assertIsNotNone(obs_retry)
        self.assertGreaterEqual(datetime.fromisoformat(limited_retry), limited_started + timedelta(seconds=3595))

        # Turn strict personal robots ON: explicit disallow blocks, missing robots 404 allows.
        status, _, saved = self._json_post("/settings", {"respect_personal_robots": "yes"})
        self.assertEqual(status, 200)
        self.assertTrue(saved["respect_personal_robots"])
        self.assertTrue(saved["auto_approve_personal_links"])

        self.request("/capture", data={"url": "https://strict-deny.example/post"})
        seen.clear()

        def read_deny(url, _limit, *, html_only=True):
            seen.append(url)
            if url.endswith("/robots.txt"):
                return "User-agent: *\nDisallow: /\n"
            raise AssertionError("Article must not be fetched when robots disallows")

        with patch("holocron.worker._read_public", side_effect=read_deny):
            self.assertEqual(supervisor.tick_analysis(), "error")
        self.assertEqual(seen, ["https://strict-deny.example/robots.txt"])

        self.request("/capture", data={"url": "https://missing-robots.example/post"})
        seen.clear()

        def read_missing_robots(url, _limit, *, html_only=True):
            seen.append(url)
            if url.endswith("/robots.txt"):
                raise HTTPError(url, 404, "Not Found", _http_headers(), None)
            return _article_html("Allowed Without Robots", "Validated missing robots 404 allows fetch. " * 6)

        with patch("holocron.worker._read_public", side_effect=read_missing_robots):
            self.assertEqual(supervisor.tick_analysis(), "disabled")
        self.assertEqual(seen, ["https://missing-robots.example/robots.txt", "https://missing-robots.example/post"])

    def test_batch_recovery_social_and_discovery_isolation(self):
        supervisor = self._supervisor(credentials_exists=False)

        # Batch submission creates personal jobs.
        self.request(
            "/capture",
            data={"url": "https://batch-a.example/one\nhttps://batch-b.example/two"},
        )
        # Recovery draft save never fetches or queues work.
        status, _, _ = self._raw_post(
            "/items/1/recover/draft",
            {"target_url": "https://draft-never-fetch.example/doc", "coverage": "excerpt", "source_text": "", "note": ""},
        )
        self.assertEqual(status, 303)
        with app.connect(self.database) as connection:
            self.assertIsNone(
                connection.execute(
                    "SELECT 1 FROM source_items WHERE canonical_url = 'https://draft-never-fetch.example/doc'"
                ).fetchone()
            )

        # One clear underlying social link inherits personal policy while preserving discovery context.
        self.request("/capture", data={"url": "https://x.com/alice/status/42", "note": "SOCIAL-NOTE"})
        social_html = (
            "<html><head><title>Alice post</title><meta name='author' content='Alice'></head>"
            "<body><article><p>Short commentary.</p>"
            "<a href='https://paper.example/study'>The study</a></article></body></html>"
        )
        study_html = _article_html("Study", "Underlying study content retained under personal policy. " * 6)
        seen = []

        def read_social_and_study(url, _limit, *, html_only=True):
            seen.append(url)
            if url == "https://x.com/alice/status/42":
                return social_html
            if url == "https://paper.example/study":
                return study_html
            return _article_html("Batch Item", "Batch personal article content. " * 6)

        with patch("holocron.worker._read_public", side_effect=read_social_and_study):
            for _ in range(4):
                supervisor.tick_analysis()
        self.assertIn("https://paper.example/study", seen)
        with app.connect(self.database) as connection:
            target_id = connection.execute(
                "SELECT id FROM source_items WHERE canonical_url = 'https://paper.example/study'"
            ).fetchone()[0]
        target_page = self.request(f"/items/{target_id}")[1]
        self.assertIn("Underlying study content retained under personal policy.", target_page)
        self.assertIn("Alice", target_page)

        # Multiple candidates in social post ask instead of fetching any target.
        self.request("/capture", data={"url": "https://x.com/bob/status/99"})
        ambig_html = (
            "<html><head><title>Bob post</title></head><body><article>"
            "<p>Compare these two papers.</p>"
            "<a href='https://cand-a.example/1'>One</a>"
            "<a href='https://cand-b.example/2'>Two</a></article></body></html>"
        )
        seen.clear()
        with patch("holocron.worker._read_public", side_effect=lambda url, *_a, **_k: seen.append(url) or ambig_html):
            self.assertEqual(supervisor.tick_analysis(), "disabled")
        self.assertEqual(seen, ["https://x.com/bob/status/99"])
        with app.connect(self.database) as connection:
            ambig_status = connection.execute("SELECT status FROM jobs WHERE item_id = 5").fetchone()[0]
            res_state = connection.execute(
                "SELECT resolution_state FROM social_post_contexts WHERE item_id = 5"
            ).fetchone()[0]
        self.assertEqual(ambig_status, "needs_owner_action")
        self.assertEqual(res_state, "needs_selection")

        # Confirmed recovery URL uses personal policy (unlike draft save).
        status, _, _ = self._raw_post(
            "/items/5/recover/link",
            {"url": "https://recovered-personal.example/article", "note": "REC-NOTE"},
        )
        self.assertEqual(status, 303)
        rec_seen = []

        def read_rec(url, _limit, *, html_only=True):
            rec_seen.append(url)
            return _article_html("Recovered Personal", "Acquired via confirmed recovery URL. " * 6)

        with patch("holocron.worker._read_public", side_effect=read_rec):
            self.assertEqual(supervisor.tick_analysis(), "disabled")
        self.assertEqual(rec_seen, ["https://recovered-personal.example/article"])

        # Discovery isolation: even when host is approved for personal captures and auto-approve is on
        # with personal robots off, a promoted discovery STILL requires allowed_hosts and strict robots.
        self._json_post("/hosts/approve", {"host": "shared.example"})
        self.request(
            "/sources/register",
            data={
                "name": "Shared Pub",
                "url": "https://shared.example/feed",
                "terms_url": "https://shared.example/terms",
                "interval": "3600",
                "keywords": "",
                "approved": "yes",
            },
        )
        rss = (
            b"<rss version='2.0'><channel><title>Shared</title><item>"
            b"<guid>s1</guid><link>https://shared.example/story</link>"
            b"<title>Shared story</title></item></channel></rss>"
        )
        self.assertEqual(discovery.poll_next(self.database, fetcher=lambda *_: (200, {}, rss)), "polled")
        with app.connect(self.database) as connection:
            disc_item_id = connection.execute(
                "SELECT id FROM source_items WHERE canonical_url = 'https://shared.example/story'"
            ).fetchone()[0]
        self.assertEqual(self.request(f"/items/{disc_item_id}/promote", data={})[0], 200)
        with patch("holocron.worker._read_public", side_effect=AssertionError("Discovery must not use personal approval")):
            self.assertEqual(supervisor.tick_analysis(), "error")
        with app.connect(self.database) as connection:
            failure = recovery.explain_acquisition_failure(connection, disc_item_id)
        self.assertEqual(failure["host_approval"]["reason_code"], "discovery_host_not_approved")
        self.assertFalse(failure["host_approval"]["approvable"])

        # Overlapping item: personal capture followed by discovery promotion keeps discovery restrictions.
        self.request("/capture", data={"url": "https://shared.example/story"})
        self.assertEqual(self.request(f"/items/{disc_item_id}/promote", data={})[0], 200)
        with app.connect(self.database) as connection:
            scope = connection.execute(
                "SELECT acquisition_scope FROM jobs WHERE item_id = ?", (disc_item_id,)
            ).fetchone()[0]
        self.assertEqual(scope, "discovery")

        # Approving in allowed_hosts for discovery still enforces strict robots.txt.
        self.request("/settings", data={"allowed_hosts": "shared.example", "hosts_consent": "yes"})
        with app.connect(self.database) as connection:
            disc_job_id = connection.execute(
                "SELECT id FROM jobs WHERE item_id = ?", (disc_item_id,)
            ).fetchone()[0]
        self.request(f"/jobs/{disc_job_id}/retry", data={})
        disc_seen = []

        def read_disc(url, _limit, *, html_only=True):
            disc_seen.append(url)
            if url.endswith("/robots.txt"):
                return "User-agent: *\nDisallow: /\n"
            raise AssertionError("Discovery must obey strict robots.txt")

        # Robots cache isolation: a decision cached with auto_approve=True (personal) must NOT
        # be reused when auto_approve=False (discovery/strict).
        personal_key = ("https", "iso-cache.example", frozenset({"iso-cache.example"}), (80, 443), True, True)
        strict_key = ("https", "iso-cache.example", frozenset({"iso-cache.example"}), (80, 443), True, False)
        allow_parser = RobotFileParser()
        allow_parser.parse(["User-agent: *", "Allow: /"])
        pf._remember_robots(personal_key, allow_parser)
        self.addCleanup(lambda: pf._ROBOTS_CACHE.pop(personal_key, None))
        self.addCleanup(lambda: pf._ROBOTS_CACHE.pop(strict_key, None))
        iso_seen = []

        def fake_read_hop(url, _limit, *, html_only=True, allowed_ports=pf.DEFAULT_ALLOWED_PORTS):
            iso_seen.append(url)
            if url.endswith("/robots.txt"):
                return "User-agent: *\nDisallow: /\n"
            raise AssertionError("Strict fetch must not reuse personal cached allow decision")

        with patch.object(pf, "read_public_hop", side_effect=fake_read_hop):
            with self.assertRaisesRegex(ValueError, "robots rules disallow"):
                pf.fetch_public_document(
                    "https://iso-cache.example/article",
                    allowed_hosts={"iso-cache.example"},
                    auto_approve=False,
                    respect_robots=True,
                    acquisition_scope="discovery",
                )
        self.assertEqual(iso_seen, ["https://iso-cache.example/robots.txt"])

        with patch("holocron.worker._read_public", side_effect=read_disc):
            self.assertEqual(supervisor.tick_analysis(), "error")
        self.assertEqual(disc_seen, ["https://shared.example/robots.txt"])

    def test_pre_upgrade_queued_job_stays_restricted_until_explicit_retry(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            legacy_db = Path(tmpdir) / "legacy.sqlite3"
            with sqlite3.connect(legacy_db) as conn:
                conn.executescript(
                    """
                    CREATE TABLE source_items (
                        id INTEGER PRIMARY KEY,
                        canonical_url TEXT NOT NULL UNIQUE,
                        original_url TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'captured',
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE captures (
                        id INTEGER PRIMARY KEY,
                        item_id INTEGER NOT NULL REFERENCES source_items(id),
                        original_url TEXT NOT NULL,
                        note TEXT NOT NULL,
                        provenance TEXT NOT NULL DEFAULT 'manual capture',
                        captured_at TEXT NOT NULL
                    );
                    CREATE TABLE jobs (
                        id INTEGER PRIMARY KEY,
                        item_id INTEGER NOT NULL UNIQUE REFERENCES source_items(id),
                        status TEXT NOT NULL DEFAULT 'waiting',
                        created_at TEXT NOT NULL,
                        lease_until TEXT,
                        last_error TEXT
                    );
                    CREATE TABLE runtime_settings (
                        id INTEGER PRIMARY KEY CHECK(id = 1),
                        analysis_enabled INTEGER NOT NULL DEFAULT 0,
                        discovery_enabled INTEGER NOT NULL DEFAULT 0,
                        model TEXT NOT NULL DEFAULT 'gpt-6.2-sol',
                        allowed_hosts TEXT NOT NULL DEFAULT 'legacy-approved.example',
                        plan_consented_at TEXT,
                        hosts_approved_at TEXT,
                        updated_at TEXT,
                        last_analysis_at TEXT,
                        last_analysis_status TEXT,
                        last_analysis_error TEXT,
                        last_discovery_at TEXT,
                        last_discovery_status TEXT,
                        last_discovery_error TEXT
                    );
                    INSERT INTO runtime_settings (id) VALUES (1);
                    INSERT INTO source_items (id, canonical_url, original_url, created_at)
                    VALUES (1, 'https://preupgrade.example/doc', 'https://preupgrade.example/doc', '2026-12-01T00:00:00+00:00');
                    INSERT INTO captures (id, item_id, original_url, note, provenance, captured_at)
                    VALUES (1, 1, 'https://preupgrade.example/doc', '', 'manual capture', '2026-12-01T00:00:00+00:00');
                    INSERT INTO jobs (id, item_id, status, created_at)
                    VALUES (1, 1, 'waiting', '2026-12-01T00:00:00+00:00');
                    """
                )
            app.initialize(legacy_db)
            with app.connect(legacy_db) as conn:
                current = runtime.settings(conn)
                scope = conn.execute("SELECT acquisition_scope FROM jobs WHERE id = 1").fetchone()[0]
            self.assertEqual(current["allowed_hosts"], "legacy-approved.example")
            self.assertTrue(current["auto_approve_personal_links"])
            self.assertFalse(current["respect_personal_robots"])
            self.assertEqual(scope, "restricted")

            # Pre-upgrade job stays restricted on first claim despite auto-approve defaulting on.
            supervisor = runtime.Supervisor(legacy_db, Path(tmpdir) / "unused.json")
            with patch("holocron.worker._read_public", side_effect=AssertionError("Restricted pre-upgrade job must block")):
                self.assertEqual(supervisor.tick_analysis(), "error")
            with app.connect(legacy_db) as conn:
                failure = recovery.explain_acquisition_failure(conn, 1)
            self.assertEqual(failure["host_approval"]["reason_code"], "restricted_host_not_approved")
            self.assertFalse(failure["host_approval"]["approvable"])

            # Explicit owner retry upgrades manual capture to 'personal' and succeeds without pre-listing host.
            legacy_server = app.create_server("127.0.0.1", 0, legacy_db, "test-secret")
            thread = threading.Thread(target=legacy_server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            thread.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", legacy_server.server_port, timeout=5)
                try:
                    origin = f"http://127.0.0.1:{legacy_server.server_port}"
                    conn.request(
                        "POST",
                        "/jobs/1/retry",
                        body=urlencode({"csrf_token": legacy_server.csrf_token}).encode("utf-8"),
                        headers={
                            "Authorization": self._auth_header(),
                            "Content-Type": "application/x-www-form-urlencoded",
                            "Origin": origin,
                        },
                    )
                    self.assertEqual(conn.getresponse().status, 303)
                finally:
                    conn.close()
            finally:
                legacy_server.shutdown()
                legacy_server.server_close()
                thread.join(2)

            with app.connect(legacy_db) as conn:
                new_scope = conn.execute("SELECT acquisition_scope FROM jobs WHERE id = 1").fetchone()[0]
            self.assertEqual(new_scope, "personal")

            seen = []

            def read_after_retry(url, _limit, *, html_only=True):
                seen.append(url)
                return _article_html("Upgraded Capture", "Retried under new personal policy. " * 6)

            with patch("holocron.worker._read_public", side_effect=read_after_retry):
                self.assertEqual(supervisor.tick_analysis(), "disabled")
            self.assertEqual(seen, ["https://preupgrade.example/doc"])

    def test_settings_changes_alone_do_not_replay_blocked_jobs_and_claim_snapshots_policy(self):
        supervisor = self._supervisor(credentials_exists=False)
        self._json_post("/settings", {"auto_approve_personal_links": "no"})
        self.request("/capture", data={"url": "https://blocked-by-setting.example/doc"})
        with patch("holocron.worker._read_public", side_effect=AssertionError("Must block when off")):
            self.assertEqual(supervisor.tick_analysis(), "error")

        # Re-enabling auto-approve does NOT replay the already-blocked job.
        self._json_post("/settings", {"auto_approve_personal_links": "yes"})
        with patch("holocron.worker._read_public", side_effect=AssertionError("Settings change must not replay blocked job")):
            self.assertEqual(supervisor.tick_analysis(), "disabled")
        with app.connect(self.database) as connection:
            self.assertEqual(
                connection.execute("SELECT status FROM jobs WHERE item_id = 1").fetchone()[0],
                "needs_owner_action",
            )

        # Both switches persist independently across server restart.
        status, _, saved = self._json_post("/settings", {"respect_personal_robots": "yes"})
        self.assertEqual(status, 200)
        self.assertTrue(saved["auto_approve_personal_links"])
        self.assertTrue(saved["respect_personal_robots"])
        self.stop_server()
        self.start_server()
        with app.connect(self.database) as connection:
            reloaded = runtime.settings(connection)
        self.assertTrue(reloaded["auto_approve_personal_links"])
        self.assertTrue(reloaded["respect_personal_robots"])

        # Claim-time snapshot: changing a switch after supervisor reads snapshot is observed at claim.
        self.request("/capture", data={"url": "https://snapshot-check.example/doc"})
        changed = False

        def clock_now(_tz):
            nonlocal changed
            if not changed:
                changed = True
                self._json_post("/settings", {"auto_approve_personal_links": "no"})
            return datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)

        with patch("holocron.worker.datetime") as clock, patch(
            "holocron.worker._read_public",
            side_effect=AssertionError("Claim-time snapshot must observe auto_approve_personal_links=False"),
        ):
            clock.now.side_effect = clock_now
            self.assertEqual(supervisor.tick_analysis(), "error")
        with app.connect(self.database) as connection:
            failure = recovery.explain_acquisition_failure(connection, 2)
        self.assertEqual(failure["host_approval"]["reason_code"], "auto_approve_disabled")


if __name__ == "__main__":
    unittest.main()

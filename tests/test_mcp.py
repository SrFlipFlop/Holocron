"""Acceptance tests for opt-in read-only local MCP interface (#68)."""

import base64
import hashlib
import http.client
import json
import os
import re
import socket
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from holocron import app, runtime, settings_store
from holocron.worker import process_next
import test_capture


def _extract_csrf(html_body):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html_body)
    return match.group(1) if match else None


class LocalMcpTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.database = Path(self.directory.name) / "inbox.sqlite3"
        self.credentials = Path(self.directory.name) / "chatgpt-auth.json"
        self.start_server()

    def tearDown(self):
        self.stop_server()
        self.directory.cleanup()

    def start_server(self):
        self.server = app.create_server(
            "127.0.0.1",
            0,
            self.database,
            "test-secret",
            credentials=self.credentials,
        )
        import threading
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def stop_server(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    request = test_capture.CaptureFlowTest.request

    def _raw_request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            payload = body
            if isinstance(payload, (dict, list)):
                payload = json.dumps(payload).encode("utf-8")
            elif isinstance(payload, str):
                payload = payload.encode("utf-8")
            req_headers = dict(headers or {})
            if "Host" not in req_headers:
                req_headers["Host"] = f"127.0.0.1:{self.server.server_port}"
            conn.request(method, path, body=payload, headers=req_headers)
            response = conn.getresponse()
            raw = response.read().decode("utf-8", errors="replace")
            return response.status, {k.lower(): v for k, v in response.getheaders()}, raw
        finally:
            conn.close()

    def _post_form(self, path, fields, *, password="test-secret", csrf=True, accept=None, origin=None):
        data = dict(fields)
        if csrf:
            data["csrf_token"] = self.server.csrf_token
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": origin if origin is not None else self.base,
        }
        if password is not None:
            encoded = base64.b64encode(f"owner:{password}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {encoded}"
        if accept:
            headers["Accept"] = accept
        return self._raw_request("POST", path, urlencode(data), headers)

    def _rpc(self, method, params=None, *, token=None, req_id=1, headers=None, path="/mcp", raw_body=None):
        req_headers = {"Content-Type": "application/json"}
        if token is not None:
            req_headers["Authorization"] = f"Bearer {token}"
        if headers:
            req_headers.update(headers)
        if raw_body is None:
            payload = {"jsonrpc": "2.0", "method": method}
            if req_id is not None:
                payload["id"] = req_id
            if params is not None:
                payload["params"] = params
        else:
            payload = raw_body
        status, resp_headers, body = self._raw_request("POST", path, payload, req_headers)
        parsed = json.loads(body) if body else None
        return status, resp_headers, parsed

    def _generate_token(self, *, enable=True):
        status, headers, body = self._post_form(
            "/settings/mcp-token",
            {"action": "generate"},
            accept="application/json",
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(headers.get("cache-control"), "no-store")
        token = json.loads(body)["token"]
        self.assertTrue(len(token) >= 32)
        if enable:
            status, _, err_body = self._post_form(
                "/settings",
                {
                    "model": "gpt-6.2-sol",
                    "allowed_hosts": "",
                    "mcp_policy_submitted": "yes",
                    "mcp_enabled": "yes",
                },
            )
            self.assertEqual(status, 303, err_body)
        return token

    def _analyze_item(self, url, title, text, topic="Security", note="", refresh=False, item_id=1):
        if refresh:
            self.request(f"/items/{item_id}/refresh", data={})
        else:
            self.request("/capture", data={"url": url, "note": note})
        outcome = process_next(
            self.database,
            lambda _: {"title": title, "publisher": "Lab", "text": text},
            lambda _: {
                "brief_summary": f"Brief about {title}",
                "detailed_summary": f"Detailed about {title}",
                "takeaways": [],
                "claims": [{"text": text, "passage_id": 1}],
                "topic": topic,
            },
        )
        self.assertEqual(outcome, "proposed")

    def _db_snapshot(self):
        with sqlite3.connect(self.database) as conn:
            tables = [
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                )
            ]
            return {t: conn.execute(f"SELECT * FROM {t}").fetchall() for t in tables}

    def test_disabled_by_default_and_settings_controls(self):
        status, body, _ = self.request("/settings")
        self.assertEqual(status, 200)
        self.assertIn("Local read-only MCP", body)
        self.assertIn('name="mcp_enabled"', body)
        self.assertIn('action="/settings/mcp-token"', body)
        self.assertIn("Disabled", body)
        self.assertIn("Not configured", body)

        for method in ("POST", "GET", "PUT", "PATCH", "DELETE"):
            with self.subTest(method=method):
                status, _, raw = self._raw_request(method, "/mcp", "{}" if method == "POST" else None)
                self.assertEqual(status, 403, raw)
                self.assertIn("disabled", raw.lower())

        with app.connect(self.database) as conn:
            s = settings_store.settings(conn)
        self.assertFalse(s["mcp_enabled"])
        self.assertFalse(s["mcp_token_configured"])
        self.assertNotIn("mcp_token_hash", s)

    def test_token_management_auth_csrf_one_time_display_and_no_hash_leak(self):
        # Unauthenticated -> 401
        status, _, _ = self._post_form("/settings/mcp-token", {"action": "generate"}, password=None)
        self.assertEqual(status, 401)
        # Missing CSRF -> 403
        status, _, _ = self._post_form("/settings/mcp-token", {"action": "generate"}, csrf=False)
        self.assertEqual(status, 403)
        # Bad Origin -> 403
        status, _, _ = self._post_form(
            "/settings/mcp-token", {"action": "generate"}, origin="http://evil.test"
        )
        self.assertEqual(status, 403)
        # Invalid action -> 400
        status, _, _ = self._post_form("/settings/mcp-token", {"action": "drop"})
        self.assertEqual(status, 400)

        # Generate via HTML response displays plaintext token once with no-store
        status, headers, html_resp = self._post_form("/settings/mcp-token", {"action": "generate"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("cache-control"), "no-store")
        match = re.search(r"<code[^>]*data-mcp-token[^>]*>([^<]+)</code>", html_resp)
        self.assertIsNotNone(match, "Expected one-time token element in HTML response")
        token = match.group(1)
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        self.assertNotIn(digest, html_resp)

        # DB stores only SHA-256 digest, never plaintext
        with app.connect(self.database) as conn:
            raw_hash = conn.execute("SELECT mcp_token_hash FROM runtime_settings WHERE id = 1").fetchone()[0]
            self.assertEqual(raw_hash, digest)
            self.assertNotEqual(raw_hash, token)
            self.assertTrue(settings_store.settings(conn)["mcp_token_configured"])
            self.assertNotIn("mcp_token_hash", settings_store.settings(conn))

        # Subsequent GET /settings never leaks token or hash
        _, settings_html, _ = self.request("/settings")
        self.assertNotIn(token, settings_html)
        self.assertNotIn(digest, settings_html)
        self.assertIn("Configured", settings_html)

    def test_enabled_without_token_and_unauthorized_requests_fail_closed(self):
        # Enable MCP without configuring a token -> 401
        status, _, _ = self._post_form(
            "/settings",
            {"model": "gpt-6.2-sol", "allowed_hosts": "", "mcp_policy_submitted": "yes", "mcp_enabled": "yes"},
        )
        self.assertEqual(status, 303)
        status, headers, parsed = self._rpc("ping", token="anything")
        self.assertEqual(status, 401)
        self.assertIn("Bearer", headers.get("www-authenticate", ""))

        # Configure real token
        token = self._generate_token(enable=True)
        basic = base64.b64encode(b"owner:test-secret").decode("ascii")
        cases = [
            ("missing", {}),
            ("wrong_bearer", {"Authorization": "Bearer wrong-token"}),
            ("basic_auth", {"Authorization": f"Basic {basic}"}),
            ("empty_bearer", {"Authorization": "Bearer "}),
            ("malformed", {"Authorization": token}),
        ]
        for label, extra in cases:
            with self.subTest(case=label):
                status, headers, _ = self._rpc("ping", headers=extra)
                self.assertEqual(status, 401)
                self.assertIn("Bearer", headers.get("www-authenticate", ""))

    def test_loopback_host_and_client_ip_enforcement(self):
        token = self._generate_token(enable=True)
        for bad_host in ("evil.test", "evil.test:8765", "192.168.1.5:8765", "127.0.0.1.evil.test", "localhost@evil.test"):
            with self.subTest(host=bad_host):
                status, _, _ = self._rpc("ping", token=token, headers={"Host": bad_host})
                self.assertEqual(status, 403)

        # Duplicate Host header rejected
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.putrequest("POST", "/mcp", skip_host=True)
            conn.putheader("Host", f"127.0.0.1:{self.server.server_port}")
            conn.putheader("Host", "evil.test")
            conn.putheader("Authorization", f"Bearer {token}")
            conn.putheader("Content-Type", "application/json")
            body = b'{"jsonrpc":"2.0","id":1,"method":"ping"}'
            conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body)
            resp = conn.getresponse()
            resp.read()
            self.assertEqual(resp.status, 403)
        finally:
            conn.close()

        # Valid loopback Host variants succeed
        for good_host in (
            f"127.0.0.1:{self.server.server_port}",
            f"localhost:{self.server.server_port}",
            f"[::1]:{self.server.server_port}",
        ):
            with self.subTest(host=good_host):
                status, _, parsed = self._rpc("ping", token=token, headers={"Host": good_host})
                self.assertEqual(status, 200)
                self.assertEqual(parsed["result"], {})

        # Non-loopback client IP rejected even with valid Host and token
        from holocron import mcp
        responses = []

        class FakeHandler:
            client_address = ("203.0.113.7", 54321)
            command = "POST"
            path = "/mcp"
            headers = {
                "Host": f"127.0.0.1:{self.server.server_port}",
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            }
            server = self.server

            def send_response(self, status):
                responses.append(status)

            def send_header(self, k, v):
                pass

            def end_headers(self):
                pass

            wfile = type("W", (), {"write": lambda self, b: None})()

        mcp.handle_request(FakeHandler())
        self.assertEqual(responses, [403])

    def _raw_socket_post(self, body, headers):
        lines = ["POST /mcp HTTP/1.1", f"Host: 127.0.0.1:{self.server.server_port}",
                 f"Content-Length: {len(body)}"]
        lines += [f"{key}: {value}" for key, value in headers.items()]
        head = ("\r\n".join(lines) + "\r\n\r\n").encode()
        with socket.create_connection(("127.0.0.1", self.server.server_port), timeout=10) as client:
            client.sendall(head + body)
            response = b""
            while chunk := client.recv(65536):
                response += chunk
        return response

    def test_refusals_before_reading_the_body_are_answered_instead_of_reset(self):
        token = self._generate_token(enable=True)
        body = b"x" * 200_000  # above MAX_BODY_BYTES, within the pre-auth drain cap
        cases = (
            ({"Content-Type": "application/json"}, b" 401 ", b"Unauthorized."),
            ({"Content-Type": "text/plain", "Authorization": f"Bearer {token}"}, b" 415 ", b"Content-Type"),
            ({"Content-Type": "application/json", "Authorization": f"Bearer {token}"}, b" 413 ", b"byte limit"),
            ({"Content-Type": "application/json", "X-Forwarded-For": "203.0.113.7"}, b" 403 ", b"loopback"),
        )
        for headers, status, message in cases:
            with self.subTest(status=status):
                response = self._raw_socket_post(body, headers)
                self.assertTrue(response.startswith(b"HTTP/1.0" + status), response[:80])
                self.assertIn(message, response)
        status, _, parsed = self._rpc("ping", token=token)
        self.assertEqual(status, 200)

    def test_http_method_content_type_body_limit_and_jsonrpc_errors(self):
        token = self._generate_token(enable=True)
        before = self._db_snapshot()

        for method in ("GET", "PUT", "PATCH", "DELETE"):
            with self.subTest(method=method):
                status, headers, _ = self._raw_request(
                    method,
                    "/mcp",
                    headers={"Authorization": f"Bearer {token}"},
                )
                self.assertEqual(status, 405)
                self.assertEqual(headers.get("allow"), "POST")

        # Wrong Content-Type -> 415
        status, _, _ = self._rpc("ping", token=token, headers={"Content-Type": "text/plain"})
        self.assertEqual(status, 415)

        # Oversized body (>16 KiB) -> 413
        status, _, _ = self._rpc("ping", token=token, raw_body="x" * 16385)
        self.assertEqual(status, 413)

        # Malformed JSON -> -32700
        status, _, parsed = self._rpc("ping", token=token, raw_body="{not json")
        self.assertEqual(status, 400)
        self.assertEqual(parsed["error"]["code"], -32700)

        # Invalid JSON-RPC envelope -> -32600
        for bad_envelope in (
            [{"jsonrpc": "2.0", "id": 1, "method": "ping"}],
            {"jsonrpc": "1.0", "id": 1, "method": "ping"},
            {"jsonrpc": "2.0", "id": True, "method": "ping"},
            {"jsonrpc": "2.0", "id": 1},
        ):
            with self.subTest(envelope=bad_envelope):
                status, _, parsed = self._rpc("ping", token=token, raw_body=json.dumps(bad_envelope))
                self.assertEqual(status, 400)
                self.assertEqual(parsed["error"]["code"], -32600)

        # Non-dict params -> -32602
        status, _, parsed = self._rpc("ping", token=token, raw_body='{"jsonrpc":"2.0","id":1,"method":"ping","params":[]}')
        self.assertEqual(parsed["error"]["code"], -32602)

        # Unknown method -> -32601
        status, _, parsed = self._rpc("resources/write", {}, token=token)
        self.assertEqual(parsed["error"]["code"], -32601)

        self.assertEqual(self._db_snapshot(), before)

    def test_deeply_nested_json_returns_parse_error(self):
        token = self._generate_token(enable=True)
        nested = "[" * 8000 + "]" * 8000
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {token}"}
        # Python versions before 3.12 raise RecursionError from the C decoder.
        with patch("holocron.mcp.json.loads", side_effect=RecursionError):
            status, _, raw = self._raw_request("POST", "/mcp", nested, headers)
        self.assertEqual(status, 400, raw)
        self.assertEqual(json.loads(raw)["error"]["code"], -32700)
        status, _, raw = self._raw_request("POST", "/mcp", nested, headers)
        self.assertEqual(status, 400, raw)

    def test_proxied_requests_are_not_treated_as_loopback(self):
        token = self._generate_token(enable=True)
        for header, value in (
            ("X-Forwarded-For", "203.0.113.7"),
            ("X-Real-IP", "203.0.113.7"),
            ("Forwarded", "for=203.0.113.7"),
            ("X-Forwarded-Host", "holocron.example"),
            ("X-Forwarded-Proto", "https"),
        ):
            with self.subTest(header=header):
                status, _, parsed = self._rpc("ping", token=token, headers={header: value})
                self.assertEqual(status, 403, parsed)

    def test_invalid_token_form_action_rerenders_settings(self):
        status, _, body = self._post_form("/settings/mcp-token", {"action": "drop"})
        self.assertEqual(status, 400)
        self.assertIn("Local read-only MCP", body)
        self.assertIn("Choose generate or revoke", body)
        self.assertNotIn("Invalid capture", body)

    def test_protocol_handshake_and_tools_list(self):
        token = self._generate_token(enable=True)
        status, _, init = self._rpc("initialize", {"protocolVersion": "2024-11-05"}, token=token)
        self.assertEqual(status, 200)
        self.assertEqual(init["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(init["result"]["serverInfo"]["name"], "holocron-local-mcp")
        self.assertIn("tools", init["result"]["capabilities"])

        status, _, notif = self._rpc("notifications/initialized", req_id=None, token=token)
        self.assertEqual(status, 202)
        self.assertIsNone(notif)

        status, _, listed = self._rpc("tools/list", token=token)
        self.assertEqual(status, 200)
        tools = listed["result"]["tools"]
        self.assertEqual(
            [t["name"] for t in tools],
            ["search_library", "lookup_relationships", "get_evidence"],
        )
        for tool in tools:
            self.assertEqual(tool["inputSchema"]["additionalProperties"], False)
            self.assertEqual(
                tool["annotations"],
                {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
            )

    def test_browser_parity_stable_ids_relationships_and_evidence(self):
        self._analyze_item("https://example.com/alpha", "AlphaDoc", "Alpha unique passage evidence.")
        review_status, _, _ = self.request("/proposals/1/review", data={"decision": "accept"})
        self.assertEqual(review_status, 200)
        self._analyze_item("https://example.com/beta", "BetaDoc", "Beta shared topic passage.")
        self._analyze_item(
            "https://example.com/alpha",
            "AlphaRevised",
            "Alpha revised passage evidence.",
            refresh=True,
            item_id=1,
        )
        token = self._generate_token(enable=True)

        # Search parity against /library
        _, browser_lib, _ = self.request("/library?q=Alpha")
        status, _, mcp_search = self._rpc(
            "tools/call",
            {"name": "search_library", "arguments": {"query": "Alpha", "scope": "all"}},
            token=token,
        )
        self.assertEqual(status, 200)
        self.assertFalse(mcp_search["result"]["isError"])
        data = mcp_search["result"]["structuredContent"]
        self.assertEqual(json.loads(mcp_search["result"]["content"][0]["text"]), data)
        self.assertEqual([s["id"] for s in data["sources"]], ["source:1"])
        self.assertEqual([s["href"] for s in data["sources"]], ["/items/1"])
        self.assertIn('href="/items/1"', browser_lib)
        self.assertEqual([p["id"] for p in data["pages"]], ["page:1"])
        self.assertEqual([p["href"] for p in data["pages"]], ["/pages/1/versions/1"])
        self.assertIn('href="/pages/1"', browser_lib)
        self.assertEqual([p["id"] for p in data["passages"]], ["passage:3", "passage:1"])
        for passage in data["passages"]:
            self.assertRegex(passage["href"], r"^/sources/\d+#passage-\d+$")

        # Relationships parity for item_id and topic
        _, browser_item, _ = self.request("/items/1")
        _, _, rel_item = self._rpc(
            "tools/call",
            {"name": "lookup_relationships", "arguments": {"item_id": 1}},
            token=token,
        )
        rel_data = rel_item["result"]["structuredContent"]
        self.assertFalse(rel_item["result"]["isError"])
        self.assertTrue(any(e["type"] == "membership" and e["direction"] == "item:1 -> topic:Security" for e in rel_data["memberships"]))
        self.assertTrue(any(e["type"] == "supported" and e["evidence_id"] == "passage:1" and e["page_evidence_id"] == "page:1" for e in rel_data["reviewed_links"]))
        self.assertTrue(any(e["type"] == "suggestion" and e["direction"] == "item:1 -> item:2" for e in rel_data["suggestions"]))
        self.assertIn('href="/sources/1#passage-1"', browser_item)
        self.assertIn('href="/pages/1/versions/1"', browser_item)
        self.assertIn('href="/items/2"', browser_item)

        _, browser_topic, _ = self.request("/topics?name=Security")
        _, _, rel_topic = self._rpc(
            "tools/call",
            {"name": "lookup_relationships", "arguments": {"topic": "Security"}},
            token=token,
        )
        topic_data = rel_topic["result"]["structuredContent"]
        self.assertEqual(topic_data["suggestions"], [])
        self.assertEqual([m["item_id"] for m in topic_data["memberships"]], [1, 2])
        self.assertIn('href="/items/1"', browser_topic)
        self.assertIn('href="/items/2"', browser_topic)

        # Evidence retrieval matches older and current retained versions
        for evidence_id, expected_href, expected_snippet in (
            ("passage:1", "/sources/1#passage-1", "Alpha unique passage evidence."),
            ("passage:3", "/sources/3#passage-3", "Alpha revised passage evidence."),
            ("page:1", "/pages/1/versions/1", "Alpha unique passage evidence."),
        ):
            with self.subTest(evidence_id=evidence_id):
                _, _, ev = self._rpc(
                    "tools/call",
                    {"name": "get_evidence", "arguments": {"evidence_id": evidence_id}},
                    token=token,
                )
                self.assertFalse(ev["result"]["isError"])
                rec = ev["result"]["structuredContent"]
                self.assertEqual(rec["id"], evidence_id)
                self.assertEqual(rec["href"], expected_href)
                self.assertIn(expected_snippet, rec["text"])

    def test_invalid_ids_bad_args_mutation_refusal_and_query_only_db(self):
        self._analyze_item("https://example.com/one", "OneDoc", "Public passage.")
        token = self._generate_token(enable=True)
        before = self._db_snapshot()

        for bad_ev in ("page:0", "source:1", "draft:1", "note:1", "passage:1; DROP TABLE source_items", ""):
            with self.subTest(evidence_id=bad_ev):
                _, _, resp = self._rpc(
                    "tools/call",
                    {"name": "get_evidence", "arguments": {"evidence_id": bad_ev}},
                    token=token,
                )
                self.assertEqual(resp["error"]["code"], -32602)

        # Well-formed but nonexistent evidence ID returns isError: true
        _, _, missing = self._rpc(
            "tools/call",
            {"name": "get_evidence", "arguments": {"evidence_id": "passage:999"}},
            token=token,
        )
        self.assertTrue(missing["result"]["isError"])

        bad_calls = [
            ("delete_item", {"item_id": 1}),
            ("update_page", {"page_id": 1, "body": "hack"}),
            ("create_capture", {"url": "https://example.com/x"}),
            ("search_library", {"query": "x", "scope": "notes"}),
            ("search_library", {"query": "x", "limit": True}),
            ("search_library", {"query": "x", "limit": 0}),
            ("search_library", {"query": "x", "limit": 52}),
            ("search_library", {"query": "x", "offset": -1}),
            ("search_library", {"query": "x" * 513}),
            ("search_library", {"query": "x", "extra": 1}),
            ("lookup_relationships", {}),
            ("lookup_relationships", {"item_id": 1, "topic": "Security"}),
            ("lookup_relationships", {"topic": "   "}),
            ("lookup_relationships", {"item_id": True}),
            ("lookup_relationships", {"item_id": 0}),
            ("lookup_relationships", {"topic": "Security", "limit": 31}),
            ("lookup_relationships", {"item_id": 1, "extra": "no"}),
        ]
        for name, args in bad_calls:
            with self.subTest(name=name, args=args):
                _, _, resp = self._rpc("tools/call", {"name": name, "arguments": args}, token=token)
                self.assertIn("error", resp)
                self.assertIn(resp["error"]["code"], (-32601, -32602))

        # Verify read-only SQLite connection refuses mutations structurally
        from holocron import mcp
        with mcp._connect_readonly(self.database) as ro_conn:
            with self.assertRaises(sqlite3.OperationalError):
                ro_conn.execute("DELETE FROM source_items WHERE id = 1")

        self.assertEqual(self._db_snapshot(), before)

    def test_privacy_and_secret_exclusion(self):
        note_canary = "PRIVATE_NOTE_CANARY_98412"
        draft_canary = "UNPUBLISHED_DRAFT_CANARY_77321"
        proposal_canary = "UNREVIEWED_PROPOSAL_CANARY_55109"
        cred_canary = "CHATGPT_CRED_CANARY_33199"
        self.credentials.write_text(json.dumps({"access_token": cred_canary}))

        self._analyze_item("https://example.com/priv", "PublicTitle", "Public safe text.", note=note_canary)
        with app.connect(self.database) as conn:
            conn.execute(
                "UPDATE proposals SET body = ? WHERE id = 1",
                (proposal_canary,),
            )
            conn.execute(
                "INSERT INTO topic_drafts (topic, inputs, claims, created_at) VALUES (?, ?, ?, ?)",
                ("Security", "[1]", json.dumps([{"text": draft_canary}]), "2026-01-01T00:00:00+00:00"),
            )
            conn.commit()

        token = self._generate_token(enable=True)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        csrf_hex = self.server.csrf_secret.hex()
        secrets = [
            note_canary,
            draft_canary,
            proposal_canary,
            cred_canary,
            "test-secret",
            self.server.csrf_token,
            csrf_hex,
            token,
            token_hash,
        ]

        blobs = []
        for q in ("", note_canary, draft_canary, proposal_canary, "Public"):
            _, _, resp = self._rpc("tools/call", {"name": "search_library", "arguments": {"query": q}}, token=token)
            if q in (note_canary, draft_canary, proposal_canary):
                sc = resp["result"]["structuredContent"]
                self.assertEqual((sc["sources"], sc["pages"], sc["passages"]), ([], [], []))
            blobs.append(json.dumps(resp))
        for args in ({"item_id": 1}, {"topic": "Security"}):
            _, _, resp = self._rpc("tools/call", {"name": "lookup_relationships", "arguments": args}, token=token)
            blobs.append(json.dumps(resp))
        _, _, ev = self._rpc("tools/call", {"name": "get_evidence", "arguments": {"evidence_id": "passage:1"}}, token=token)
        blobs.append(json.dumps(ev))

        combined = "\n".join(blobs)
        for secret in secrets:
            with self.subTest(secret=secret[:20]):
                self.assertNotIn(secret, combined)

        # /settings HTML never leaks token, hash, password, CSRF secret, or credentials
        _, settings_html, _ = self.request("/settings")
        for secret in (cred_canary, "test-secret", csrf_hex, token, token_hash):
            self.assertNotIn(secret, settings_html)

    def test_rotation_partial_save_restart_persistence_and_revocation(self):
        token1 = self._generate_token(enable=True)
        status, _, _ = self._rpc("ping", token=token1)
        self.assertEqual(status, 200)

        # Partial engine drawer save preserves mcp_enabled
        status, _, _ = self._post_form(
            "/settings",
            {"engine_setting": "respect_personal_robots", "respect_personal_robots": "yes"},
        )
        self.assertEqual(status, 303)
        with app.connect(self.database) as conn:
            self.assertTrue(settings_store.settings(conn)["mcp_enabled"])

        # Rotate token -> old token rejected, new token accepted
        token2 = self._generate_token(enable=False)
        self.assertNotEqual(token1, token2)
        self.assertEqual(self._rpc("ping", token=token1)[0], 401)
        self.assertEqual(self._rpc("ping", token=token2)[0], 200)

        # Restart server -> state and token persist
        self.stop_server()
        self.start_server()
        self.assertEqual(self._rpc("ping", token=token2)[0], 200)

        # Revoke token -> clears hash, disables MCP, blocks access
        status, _, body = self._post_form("/settings/mcp-token", {"action": "revoke"})
        self.assertEqual(status, 200)
        self.assertEqual(self._rpc("ping", token=token2)[0], 403)
        with app.connect(self.database) as conn:
            s = settings_store.settings(conn)
            self.assertFalse(s["mcp_enabled"])
            self.assertFalse(s["mcp_token_configured"])
            self.assertEqual(settings_store.mcp_token_hash(conn), "")

    def test_legacy_0da683c_upgrade_adds_mcp_columns_safely(self):
        old_schema = subprocess.check_output(
            ["git", "show", "0da683c:holocron/schema.py"],
            text=True,
        )
        namespace = {}
        exec(compile(old_schema, "legacy_schema.py", "exec"), namespace)
        with tempfile.TemporaryDirectory() as tmp:
            legacy_db = Path(tmp) / "legacy.sqlite3"
            with sqlite3.connect(legacy_db) as conn:
                namespace["initialize_connection"](conn)
                conn.execute(
                    "INSERT INTO source_items (canonical_url, original_url, status, created_at) VALUES (?, ?, ?, ?)",
                    ("https://example.com/legacy", "https://example.com/legacy", "captured", "2025-01-01T00:00:00+00:00"),
                )
                conn.execute("UPDATE runtime_settings SET model = 'gpt-legacy' WHERE id = 1")
                conn.commit()

            app.initialize(legacy_db)
            with app.connect(legacy_db) as conn:
                s = settings_store.settings(conn)
                self.assertFalse(s["mcp_enabled"])
                self.assertFalse(s["mcp_token_configured"])
                self.assertEqual(s["model"], "gpt-legacy")
                self.assertEqual(settings_store.mcp_token_hash(conn), "")
                rows = conn.execute("SELECT canonical_url FROM source_items").fetchall()
                self.assertEqual(rows, [("https://example.com/legacy",)])

"""Tests for the R3-A Wiki Prism shell (#99)."""
import base64
import http.client
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import urlencode

from holocron import app
from holocron.worker import process_next


class WikiPrismShellTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "wiki_shell.sqlite3"
        self.password = "pw-wiki-99"
        self.server = app.create_server("127.0.0.1", 0, self.database, self.password)
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _headers(self, extra=None):
        token = base64.b64encode(f"owner:{self.password}".encode()).decode()
        hdrs = {"Authorization": f"Basic {token}"}
        if extra:
            hdrs.update(extra)
        return hdrs

    def _get(self, path, *, auth=True, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            req_hdrs = self._headers(headers) if auth else (headers or {})
            conn.request("GET", path, headers=req_hdrs)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read().decode("utf-8")
        finally:
            conn.close()

    def _post(self, path, fields, *, headers=None, csrf=True):
        data = dict(fields)
        if csrf:
            data["csrf_token"] = self.server.csrf_token
        encoded = urlencode(data)
        req_hdrs = self._headers({
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": f"http://127.0.0.1:{self.port}",
        })
        if headers:
            req_hdrs.update(headers)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("POST", path, body=encoded, headers=req_hdrs)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read().decode("utf-8")
        finally:
            conn.close()

    def _seed_analyzed(self, url, title, note="SECRET_PRIVATE_NOTE_TOKEN"):
        app.capture(self.database, url, note)
        text = f"{title} retained technical evidence."
        process_next(
            self.database,
            lambda _: {"title": title, "publisher": "Example", "text": text},
            lambda _: {
                "brief_summary": f"Brief summary of {title}",
                "detailed_summary": text,
                "takeaways": [{"kind": "claim", "text": text}],
                "claims": [{"text": text, "passage_id": 1}],
                "topic": "Systems Security",
            },
        )

    def test_shell_has_no_sidebar_or_drawer_and_exposes_primary_and_more_nav(self):
        self._seed_analyzed("https://example.com/a", "Alpha Study")
        status, _, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertNotIn('class="sidebar', body)
        self.assertNotIn('id="sidebar-toggle"', body)
        self.assertNotIn('id="reader-overlay"', body)
        self.assertNotIn('id="reader-sheet"', body)
        self.assertNotIn("data-open-reader=", body)
        for href, label in (("/", "Today"), ("/library", "Library"), ("/map", "Map"), ("/engine", "Engine")):
            self.assertRegex(body, rf'<a class="wp-nav-link[^"]*" href="{re.escape(href)}"[^>]*>{label}(?:<span class="wp-nav-count[^"]*"[^>]*>\d+</span>)?</a>')
        self.assertIn('id="wp-more-toggle"', body)
        self.assertIn('id="wp-more-menu"', body)
        for href in ("/inbox", "/backlog", "/review", "/sources", "/priorities"):
            self.assertIn(f'href="{href}"', body)
        self.assertIn('id="wp-mob-more-toggle"', body)
        self.assertIn('id="wp-mob-more-sheet"', body)
        self.assertIn('id="wp-cap-submit"', body)
        self.assertIn('id="wp-cap-advanced"', body)
        self.assertIn('id="sidebar-engine-trigger"', body)
        self.assertIn("data-live-version=", body)

    def test_all_primary_and_secondary_routes_resolve(self):
        for route in ("/", "/map", "/library", "/engine", "/settings", "/inbox", "/backlog", "/review", "/sources", "/priorities", "/reading", "/topics"):
            status, _, body = self._get(route)
            self.assertEqual(status, 200, f"Route {route} returned {status}")
            self.assertNotIn('class="sidebar', body, f"Route {route} still rendered sidebar")
            self.assertNotIn('id="reader-overlay"', body, f"Route {route} still rendered reader drawer")
            if route == "/sources":
                self.assertNotIn('data-allow-connect="1"', body)
            elif route in ("/", "/map", "/engine"):
                self.assertIn('data-allow-connect="1"', body)

    def test_search_json_excludes_private_notes_and_requires_auth(self):
        self._seed_analyzed("https://example.com/secret-note-test", "Kernel Isolation Paper", note="ULTRA_SECRET_XYZ")
        self.assertEqual(self._get("/search.json?q=Kernel", auth=False)[0], 401)
        st, hdrs, raw = self._get("/search.json?q=Kernel")
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("Content-Security-Policy"), "default-src 'none'")
        data = json.loads(raw)
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["items"][0]["title"], "Kernel Isolation Paper")
        self.assertNotIn("ULTRA_SECRET_XYZ", raw)
        st2, _, raw2 = self._get("/search.json?q=ULTRA_SECRET_XYZ")
        self.assertEqual(st2, 200)
        self.assertEqual(json.loads(raw2)["items"], [])

    def test_json_capture_reports_saved_and_duplicate_preserving_csrf(self):
        no_csrf_st, _, _ = self._post(
            "/capture",
            {"intent": "review", "url": "https://example.com/one"},
            headers={"Accept": "application/json", "X-Holocron-Live": "1"},
            csrf=False,
        )
        self.assertEqual(no_csrf_st, 403)
        st1, _, raw1 = self._post(
            "/capture",
            {"intent": "review", "url": "https://example.com/one"},
            headers={"Accept": "application/json", "X-Holocron-Live": "1"},
        )
        self.assertEqual(st1, 200)
        d1 = json.loads(raw1)
        self.assertEqual(d1["outcome"], "saved")
        self.assertEqual(d1["url"], f"/items/{d1['item_id']}")

        st2, _, raw2 = self._post(
            "/capture",
            {"intent": "review", "url": "https://example.com/one?utm_source=test"},
            headers={"Accept": "application/json", "X-Holocron-Live": "1"},
        )
        self.assertEqual(st2, 200)
        d2 = json.loads(raw2)
        self.assertEqual(d2["outcome"], "duplicate")
        self.assertEqual(d2["item_id"], d1["item_id"])


if __name__ == "__main__":
    unittest.main()

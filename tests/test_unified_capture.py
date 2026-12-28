"""TDD tests for unified capture preview and entry points (#88)."""

import base64
import http.client
import json
import unittest
from urllib.parse import urlencode

from holocron import app
import test_capture


class UnifiedCaptureTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def _post(self, path, data, *, accept="text/html", password="test-secret", csrf=True, origin=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            payload = dict(data)
            if csrf and "csrf_token" not in payload:
                payload["csrf_token"] = self.server.csrf_token
            headers = {
                "Origin": origin if origin is not None else self.base,
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": accept,
            }
            if password is not None:
                token = base64.b64encode(f"owner:{password}".encode()).decode("ascii")
                headers["Authorization"] = f"Basic {token}"
            conn.request("POST", path, body=urlencode(payload).encode("utf-8"), headers=headers)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read().decode("utf-8", errors="replace")
        finally:
            conn.close()

    def _get(self, path, *, password="test-secret"):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            headers = {}
            if password is not None:
                token = base64.b64encode(f"owner:{password}".encode()).decode("ascii")
                headers["Authorization"] = f"Basic {token}"
            conn.request("GET", path, headers=headers)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read().decode("utf-8", errors="replace")
        finally:
            conn.close()

    def _counts(self):
        with app.connect(self.database) as conn:
            return {
                "items": conn.execute("SELECT COUNT(*) FROM source_items").fetchone()[0],
                "jobs": conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],
                "batches": conn.execute("SELECT COUNT(*) FROM capture_batches").fetchone()[0],
                "captures": conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0],
            }

    def test_capture_ui_asset_is_private_csp_safe_and_has_no_innerhtml(self):
        st_unauth, hdrs_unauth, _ = self._get("/assets/capture-ui.js", password=None)
        self.assertEqual(st_unauth, 401)
        self.assertEqual(hdrs_unauth.get("Content-Security-Policy"), "default-src 'none'")

        st, hdrs, js = self._get("/assets/capture-ui.js")
        self.assertEqual(st, 200)
        self.assertIn("application/javascript", hdrs.get("Content-Type", ""))
        self.assertEqual(hdrs.get("Content-Security-Policy"), "default-src 'none'")
        self.assertNotIn("innerHTML", js)

    def test_preview_enforces_auth_csrf_origin_and_never_mutates_database(self):
        # Auth, CSRF, Origin guards
        self.assertEqual(self._post("/capture/preview", {"url": "https://example.com/a"}, password=None)[0], 401)
        self.assertEqual(self._post("/capture/preview", {"url": "https://example.com/a"}, csrf=False)[0], 403)
        self.assertEqual(
            self._post("/capture/preview", {"url": "https://example.com/a"}, origin="https://evil.test")[0],
            403,
        )

        # Previewing batches, prose, and links writes ZERO rows.
        for sample in (
            "https://example.com/one\nhttps://example.com/two\nbad-url",
            "Plain prose with enough content to be reviewed before analysis.",
            "Post commentary https://publisher.example/report. Check https://lnkd.in/abc123.",
        ):
            st, hdrs, raw = self._post("/capture/preview", {"url": sample, "note": "Keep separate"}, accept="application/json")
            self.assertEqual(st, 200)
            self.assertEqual(hdrs.get("Content-Security-Policy"), "default-src 'none'")
            data = json.loads(raw)
            self.assertIn("kind", data)
        self.assertEqual(self._counts(), {"items": 0, "jobs": 0, "batches": 0, "captures": 0})

    def test_preview_reports_duplicates_invalids_prose_and_length_limits(self):
        # Seed one existing item
        _, _, loc = self.request("/capture", data={"url": "https://example.com/existing", "note": "Old"})
        existing_id = int(loc.rstrip("/").split("/")[-1])

        batch = "\n".join([
            "https://example.com/new-one",
            "https://example.com/new-one#dup-fragment",
            "https://EXAMPLE.com/existing",
            "http://localhost/private",
        ])
        # JSON preview
        st, _, raw = self._post("/capture/preview", {"url": batch, "note": "Batch note"}, accept="application/json")
        self.assertEqual(st, 200)
        data = json.loads(raw)
        self.assertEqual(data["kind"], "mixed_batch")
        self.assertEqual(data["counts"], {"new": 1, "duplicate": 2, "invalid": 1, "total": 4})
        self.assertEqual(data["lines"][0]["status"], "new")
        self.assertEqual(data["lines"][1]["status"], "duplicate_in_batch")
        self.assertEqual(data["lines"][2]["status"], "duplicate")
        self.assertEqual(data["lines"][2]["existing_item_id"], existing_id)
        self.assertEqual(data["lines"][3]["status"], "invalid")

        # HTML preview (non-connect-src fallback)
        st, _, html_body = self._post("/capture/preview", {"url": batch, "note": "Batch note"}, accept="text/html")
        self.assertEqual(st, 200)
        self.assertIn('id="capture-preview"', html_body)
        self.assertIn("1 new · 2 duplicate · 1 invalid", html_body)
        self.assertIn(f'href="/items/{existing_id}"', html_body)
        self.assertIn("Skip invalid lines", html_body)
        self.assertIn("Batch note", html_body)
        self.assertEqual(self._counts()["items"], 1)  # Still only the seeded item!

        # Prose with embedded URLs distinguishes permalink vs shortener vs existing link
        prose = (
            "Shared from https://www.linkedin.com/posts/alice-tech-123 — "
            "great write-up at (https://example.com/existing), also https://lnkd.in/xyz."
        )
        st, _, raw = self._post("/capture/preview", {"url": prose, "note": "Private"}, accept="application/json")
        self.assertEqual(st, 200)
        pdata = json.loads(raw)
        self.assertEqual(pdata["kind"], "prose_with_urls")
        by_url = {u["canonical"]: u for u in pdata["embedded_urls"]}
        self.assertTrue(by_url["https://www.linkedin.com/posts/alice-tech-123"]["is_social_permalink"])
        self.assertEqual(by_url["https://example.com/existing"]["existing_item_id"], existing_id)
        self.assertTrue(by_url["https://lnkd.in/xyz"]["is_shortener"])
        self.assertEqual(pdata["suggested_reference_url"], "https://www.linkedin.com/posts/alice-tech-123")
        self.assertEqual(pdata["suggested_platform"], "LinkedIn")

        # Plain prose preview
        st, _, raw = self._post(
            "/capture/preview",
            {"url": "First line heading\nBody of a plain standalone note with no links.", "note": "Keep"},
            accept="application/json",
        )
        self.assertEqual(st, 200)
        plain = json.loads(raw)
        self.assertEqual(plain["kind"], "prose_plain")
        self.assertEqual(plain["suggested_title"], "First line heading")
        self.assertEqual(plain["suggested_reference_url"], "")

        # Oversized preview reports limits without clipping
        big = "a" * 40_050
        st, _, raw = self._post("/capture/preview", {"url": big, "note": "n" * 4200}, accept="application/json")
        self.assertEqual(st, 200)
        over = json.loads(raw)
        self.assertEqual(over["kind"], "too_long")
        self.assertEqual(over["char_count"], 40_050)
        self.assertEqual(over["note_char_count"], 4200)
        self.assertTrue(over["note_too_long"])

    def test_all_entry_points_load_unified_capture_without_breaking_csp(self):
        expected_workspace_csp = (
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; form-action 'self'; base-uri 'none'"
        )
        for route in ("/", "/inbox"):
            st, hdrs, body = self._get(route)
            self.assertEqual(st, 200)
            self.assertIn('src="/assets/capture-ui.js"', body)
            self.assertIn('id="capture-sheet"', body)
            self.assertIn('id="drop-url"', body)
            self.assertIn('id="mobile-capture-url"', body)
            self.assertNotRegex(body, r"\bon(?:click|submit|input|change|keydown|keyup|load)\s*=")
            self.assertEqual(hdrs.get("Content-Security-Policy"), expected_workspace_csp)


if __name__ == "__main__":
    unittest.main()

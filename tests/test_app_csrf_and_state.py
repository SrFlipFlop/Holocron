"""Regression tests for app.py CSRF hardening, URL/IP checks, state sync, security headers, and indexes."""

import base64
import http.client
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from holocron import app
from holocron.worker import process_next
from test_capture import CaptureFlowTest

EXPECTED_INDEXES = {
    "idx_jobs_status_lease",
    "idx_jobs_claim_token",
    "idx_captures_item_provenance",
    "idx_source_associations_target_relation",
    "idx_capture_batch_entries_batch_ordinal",
    "idx_takeaways_analysis_ordinal",
    "idx_claims_analysis_id",
}

EXPECTED_SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
}


class AppCsrfAndStateTest(CaptureFlowTest):
    def _auth_header(self, password="test-secret"):
        token = base64.b64encode(f"owner:{password}".encode("utf-8")).decode("ascii")
        return f"Basic {token}"

    def _raw_post(self, path, fields, headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            body = urlencode(fields).encode("utf-8") if isinstance(fields, (dict, list)) else fields
            req_headers = {
                "Authorization": self._auth_header(),
                "Content-Type": "application/x-www-form-urlencoded",
            }
            req_headers.update(headers)
            conn.request("POST", path, body=body, headers=req_headers)
            response = conn.getresponse()
            content = response.read().decode("utf-8", errors="replace")
            return response.status, dict(response.getheaders()), content
        finally:
            conn.close()

    def test_csrf_origin_referer_fetch_metadata_and_token_enforcement(self):
        valid_fields = {"url": "https://example.com/csrf-ok", "csrf_token": self.server.csrf_token}

        # Missing both Origin and Referer -> 403 even with valid csrf_token
        status, _, _ = self._raw_post("/capture", valid_fields, {})
        self.assertEqual(status, 403)

        # Sec-Fetch-Site: same-site / cross-site / none -> 403
        for fetch_site in ("same-site", "cross-site", "none"):
            with self.subTest(sec_fetch_site=fetch_site):
                status, _, _ = self._raw_post(
                    "/capture",
                    valid_fields,
                    {"Origin": self.base, "Sec-Fetch-Site": fetch_site},
                )
                self.assertEqual(status, 403)

        # Origin: http://... when X-Forwarded-Proto: https -> 403
        status, _, _ = self._raw_post(
            "/capture",
            valid_fields,
            {"Origin": self.base, "X-Forwarded-Proto": "https"},
        )
        self.assertEqual(status, 403)

        # Matching https Origin with X-Forwarded-Proto: https -> 303
        https_origin = f"https://127.0.0.1:{self.server.server_port}"
        status, headers, _ = self._raw_post(
            "/capture",
            {"url": "https://example.com/forwarded-https", "csrf_token": self.server.csrf_token},
            {"Origin": https_origin, "X-Forwarded-Proto": "https", "Sec-Fetch-Site": "same-origin"},
        )
        self.assertEqual(status, 303)
        self.assertRegex(headers.get("Location", ""), r"^/items/\d+$")

        # Missing csrf_token with valid Origin -> 403
        status, _, body = self._raw_post(
            "/capture",
            {"url": "https://example.com/missing-token"},
            {"Origin": self.base},
        )
        self.assertEqual(status, 403)
        self.assertIn("CSRF", body)

        # Wrong csrf_token with valid Origin -> 403
        status, _, _ = self._raw_post(
            "/capture",
            {"url": "https://example.com/wrong-token", "csrf_token": "0" * 64},
            {"Origin": self.base},
        )
        self.assertEqual(status, 403)

        # Bad Referer without Origin -> 403
        status, _, _ = self._raw_post(
            "/capture",
            valid_fields,
            {"Referer": f"http://127.0.0.1:{self.server.server_port}.evil.test/page"},
        )
        self.assertEqual(status, 403)

        # Valid same-origin Referer fallback without Origin + valid csrf_token -> 303
        status, headers, _ = self._raw_post(
            "/capture",
            {"url": "https://example.com/referer-ok", "csrf_token": self.server.csrf_token},
            {"Referer": f"{self.base}/inbox", "Sec-Fetch-Site": "same-origin"},
        )
        self.assertEqual(status, 303)
        self.assertRegex(headers.get("Location", ""), r"^/items/\d+$")

    def test_rendered_html_injects_csrf_token_into_post_forms_only(self):
        expected_input = f'<input type="hidden" name="csrf_token" value="{self.server.csrf_token}">'
        status, home_html, _ = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(f'<form method="post" action="/capture">{expected_input}', home_html)
        self.assertNotIn(f'<form method="get" action="/library" role="search">{expected_input}', home_html)

        status, inbox_html, _ = self.request("/inbox")
        self.assertEqual(status, 200)
        self.assertIn(f'<form method="post" action="/capture">{expected_input}', inbox_html)
        self.assertIn(f'<form method="post" action="/capture/text">{expected_input}', inbox_html)

        status, settings_html, _ = self.request("/settings")
        self.assertEqual(status, 200)
        self.assertIn(f'<form class="rt-form" method="post" action="/settings">{expected_input}', settings_html)

    def test_non_ascii_basic_auth_password_returns_401_cleanly(self):
        non_ascii_header = self._auth_header(password="pässwörd-🔑")
        req = Request(self.base + "/", headers={"Authorization": non_ascii_header})
        with self.assertRaises(HTTPError) as err:
            urlopen(req)
        self.assertEqual(err.exception.code, 401)

    def test_303_redirects_include_full_security_headers(self):
        # 1. POST /capture -> 303
        status, headers, _ = self._raw_post(
            "/capture",
            {"url": "https://example.com/sec-headers", "csrf_token": self.server.csrf_token},
            {"Origin": self.base},
        )
        self.assertEqual(status, 303)
        for name, expected in EXPECTED_SECURITY_HEADERS.items():
            self.assertEqual(headers.get(name), expected, f"/capture 303 missing/mismatched {name}")

        # Process item to create proposal #1
        outcome = process_next(
            self.database,
            fetcher=lambda _: {
                "title": "Security Headers Article",
                "publisher": "Example",
                "text": "Security headers protect redirects as well as HTML responses.",
            },
            analyzer=lambda _: {
                "brief_summary": "Headers protect redirects.",
                "detailed_summary": "All 303 responses carry full security headers.",
                "takeaways": [{"kind": "claim", "text": "Protect 303 responses."}],
                "claims": [{"text": "Security headers protect redirects.", "passage_id": 1}],
                "topic": "Web Security",
            },
        )
        self.assertEqual(outcome, "proposed")

        # 2. POST /proposals/1/review -> 303
        status, headers, _ = self._raw_post(
            "/proposals/1/review",
            {"decision": "accept", "acknowledge": "yes", "csrf_token": self.server.csrf_token},
            {"Origin": self.base},
        )
        self.assertEqual(status, 303)
        for name, expected in EXPECTED_SECURITY_HEADERS.items():
            self.assertEqual(headers.get(name), expected, f"/proposals/1/review 303 missing/mismatched {name}")

        # 3. POST /items/1/refresh -> 303
        status, headers, _ = self._raw_post(
            "/items/1/refresh",
            {"csrf_token": self.server.csrf_token},
            {"Origin": self.base},
        )
        self.assertEqual(status, 303)
        for name, expected in EXPECTED_SECURITY_HEADERS.items():
            self.assertEqual(headers.get(name), expected, f"/items/1/refresh 303 missing/mismatched {name}")

    def test_retry_and_refresh_sync_source_item_status_and_clear_last_error(self):
        # Case A: item failed before acquiring any source_versions -> retry sets status='captured' and clears last_error
        self.request("/capture", data={"url": "https://example.com/fail-before-fetch"})
        with app.connect(self.database) as conn:
            conn.execute(
                "UPDATE jobs SET status='needs_owner_action', last_error='Fetch failed' WHERE item_id=1"
            )
            conn.execute("UPDATE source_items SET status='needs_owner_action' WHERE id=1")

        status, _, _ = self.request("/jobs/1/retry", data={})
        self.assertEqual(status, 200)
        with app.connect(self.database) as conn:
            job_row = conn.execute("SELECT status, retry_at, last_error FROM jobs WHERE id=1").fetchone()
            item_status = conn.execute("SELECT status FROM source_items WHERE id=1").fetchone()[0]
        self.assertEqual(job_row, ("waiting", None, None))
        self.assertEqual(item_status, "captured")

        # Case B: item has a retained unanalyzed source_version -> retry sets status='waiting_for_inference' and clears last_error
        self.request("/capture", data={"url": "https://example.com/fail-during-inference"})
        with app.connect(self.database) as conn:
            conn.execute(
                "INSERT INTO source_versions (item_id, title, publisher, observed_at, fingerprint, content_fingerprint, extraction_version, coverage, provenance) "
                "VALUES (2, 'Retained', 'Example', '2026-12-10T00:00:00+00:00', 'fp2', 'fp2', 'html-v1', 'full', 'fetched')"
            )
            conn.execute(
                "UPDATE jobs SET status='needs_owner_action', last_error='Inference error' WHERE item_id=2"
            )
            conn.execute("UPDATE source_items SET status='needs_owner_action' WHERE id=2")

        status, _, _ = self.request("/jobs/2/retry", data={})
        self.assertEqual(status, 200)
        with app.connect(self.database) as conn:
            job_row = conn.execute("SELECT status, retry_at, last_error FROM jobs WHERE id=2").fetchone()
            item_status = conn.execute("SELECT status FROM source_items WHERE id=2").fetchone()[0]
        self.assertEqual(job_row, ("waiting", None, None))
        self.assertEqual(item_status, "waiting_for_inference")

        # Case C: POST /items/<id>/refresh sets source_items.status='captured' and refresh_requested=1
        with app.connect(self.database) as conn:
            conn.execute("UPDATE jobs SET status='proposed', last_error=NULL WHERE item_id=2")
            conn.execute("UPDATE source_items SET status='proposed' WHERE id=2")
        status, _, _ = self.request("/items/2/refresh", data={})
        self.assertEqual(status, 200)
        with app.connect(self.database) as conn:
            job_row = conn.execute(
                "SELECT status, last_error, retry_at, refresh_requested FROM jobs WHERE item_id=2"
            ).fetchone()
            item_status = conn.execute("SELECT status FROM source_items WHERE id=2").fetchone()[0]
        self.assertEqual(job_row, ("waiting", None, None, 1))
        self.assertEqual(item_status, "captured")


class CanonicalUrlAndSchemaTest(unittest.TestCase):
    def test_canonical_url_rejects_port_zero_control_chars_and_non_public_ips(self):
        rejected = [
            "https://example.com:0/path",
            "http://93.184.216.34:0/",
            "http://224.0.0.1/multicast",
            "http://[64:ff9b::192.0.2.1]/nat64",
            "http://[::ffff:127.0.0.1]/mapped-loopback",
            "https://example.com/a\x00b",
            "https://example.com/a\x1fb",
            "https://example.com/a\x7fb",
        ]
        for bad_url in rejected:
            with self.subTest(url=bad_url):
                with self.assertRaises(ValueError):
                    app.canonical_url(bad_url)

        self.assertEqual(app.canonical_url("https://93.184.216.34/doc"), "https://93.184.216.34/doc")
        self.assertEqual(app.canonical_url("https://example.com:8443/doc"), "https://example.com:8443/doc")

    def test_no_circular_import_between_app_and_public_fetch(self):
        for stmt in (
            "import holocron.app, holocron.public_fetch; assert holocron.app.canonical_url('https://93.184.216.34/') == 'https://93.184.216.34/'",
            "import holocron.public_fetch, holocron.app; assert holocron.app.canonical_url('https://93.184.216.34/') == 'https://93.184.216.34/'",
        ):
            result = subprocess.run(
                [sys.executable, "-c", stmt],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_indexes_exist_on_fresh_and_legacy_migrated_databases(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fresh_db = Path(tmpdir) / "fresh.sqlite3"
            app.initialize(fresh_db)
            with sqlite3.connect(fresh_db) as conn:
                fresh_indexes = {
                    row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")
                }
            self.assertTrue(EXPECTED_INDEXES.issubset(fresh_indexes), EXPECTED_INDEXES - fresh_indexes)

            # Simulate a legacy database whose jobs and source_versions tables lack migrated columns.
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
                    CREATE TABLE jobs (
                        id INTEGER PRIMARY KEY,
                        item_id INTEGER NOT NULL UNIQUE REFERENCES source_items(id),
                        status TEXT NOT NULL DEFAULT 'waiting',
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE source_versions (
                        id INTEGER PRIMARY KEY,
                        item_id INTEGER NOT NULL REFERENCES source_items(id),
                        title TEXT NOT NULL,
                        publisher TEXT NOT NULL,
                        published_at TEXT,
                        observed_at TEXT NOT NULL,
                        fingerprint TEXT NOT NULL,
                        extraction_version TEXT NOT NULL,
                        UNIQUE(item_id, fingerprint)
                    );
                    INSERT INTO source_items (id, canonical_url, original_url, created_at)
                    VALUES (1, 'https://arxiv.org/abs/2612.00001', 'https://arxiv.org/abs/2612.00001', '2026-12-01T00:00:00Z');
                    INSERT INTO source_versions (id, item_id, title, publisher, observed_at, fingerprint, extraction_version)
                    VALUES (1, 1, 'Legacy Paper', 'arXiv', '2026-12-01T00:00:00Z', 'legacy-fp', 'arxiv-abstract-v1');
                    """
                )
            app.initialize(legacy_db)
            with sqlite3.connect(legacy_db) as conn:
                legacy_indexes = {
                    row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")
                }
                row = conn.execute(
                    "SELECT coverage, content_fingerprint, provenance FROM source_versions WHERE id=1"
                ).fetchone()
            self.assertTrue(EXPECTED_INDEXES.issubset(legacy_indexes), EXPECTED_INDEXES - legacy_indexes)
            self.assertEqual(row, ("abstract-only", "legacy-fp", "fetched"))

    def test_migration_backfill_rolls_back_atomically_on_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db = Path(tmpdir) / "atomic.sqlite3"
            with sqlite3.connect(db) as conn:
                conn.executescript(
                    """
                    CREATE TABLE source_items (
                        id INTEGER PRIMARY KEY,
                        canonical_url TEXT NOT NULL UNIQUE,
                        original_url TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'captured',
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE source_versions (
                        id INTEGER PRIMARY KEY,
                        item_id INTEGER NOT NULL REFERENCES source_items(id),
                        title TEXT NOT NULL,
                        publisher TEXT NOT NULL,
                        published_at TEXT,
                        observed_at TEXT NOT NULL,
                        fingerprint TEXT NOT NULL,
                        extraction_version TEXT NOT NULL,
                        UNIQUE(item_id, fingerprint)
                    );
                    INSERT INTO source_items (id, canonical_url, original_url, created_at)
                    VALUES (1, 'https://arxiv.org/abs/2612.00002', 'https://arxiv.org/abs/2612.00002', '2026-12-01T00:00:00Z');
                    INSERT INTO source_versions (id, item_id, title, publisher, observed_at, fingerprint, extraction_version)
                    VALUES (1, 1, 'Atomic Paper', 'arXiv', '2026-12-01T00:00:00Z', 'atomic-fp', 'arxiv-abstract-v1');
                    CREATE TRIGGER fail_backfill BEFORE UPDATE ON source_versions
                    BEGIN
                        SELECT RAISE(ABORT, 'simulated crash during backfill');
                    END;
                    """
                )
            with self.assertRaises(sqlite3.IntegrityError):
                app.initialize(db)
            with sqlite3.connect(db) as conn:
                cols = {row[1] for row in conn.execute("PRAGMA table_info(source_versions)")}
                self.assertNotIn("coverage", cols)
                self.assertNotIn("content_fingerprint", cols)
                conn.execute("DROP TRIGGER fail_backfill")
            # Subsequent initialize completes cleanly and backfills the row.
            app.initialize(db)
            with sqlite3.connect(db) as conn:
                row = conn.execute(
                    "SELECT coverage, content_fingerprint FROM source_versions WHERE id=1"
                ).fetchone()
            self.assertEqual(row, ("abstract-only", "atomic-fp"))


if __name__ == "__main__":
    unittest.main()

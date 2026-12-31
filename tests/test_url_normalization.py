"""Unit and integration tests for issue #106: canonical URL, arXiv, and DOI normalization."""

from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from holocron import (
    acquisition_policy,
    arxiv,
    capture,
    capture_ui,
    db,
    discovery_store,
    public_fetch,
    reader_ui,
    recovery,
    review,
    social,
    source_extraction,
    source_links,
    urls,
    worker,
)


class UrlNormalizationUnitTest(unittest.TestCase):
    def test_strips_tracking_query_params_and_sorts_meaningful_params(self):
        self.assertEqual(
            urls.canonical_url(
                "https://Example.COM/article?utm_source=x&fbclid=abc&b=2&UTM_ID=99&a=1&gclid=def"
            ),
            "https://example.com/article?a=1&b=2",
        )
        self.assertEqual(
            urls.canonical_url("https://example.com/article?a=1&b=2"),
            urls.canonical_url("https://example.com/article?b=2&a=1&utm_medium=social"),
        )
        for param in (
            "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
            "UTM_ID", "fbclid", "gclid", "gbraid", "wbraid", "dclid", "msclkid",
            "mc_cid", "mc_eid", "igshid", "igsh", "twclid", "yclid", "ttclid",
            "li_fat_id", "ref_src", "ref_url", "_hsenc", "_hsmi", "mkt_tok",
            "vero_id", "vero_conv", "oly_anon_id", "oly_enc_id", "wickedid",
            "rb_clickid", "s_cid",
        ):
            with self.subTest(param=param):
                self.assertEqual(
                    urls.canonical_url(f"https://example.com/post?{param}=track123"),
                    "https://example.com/post",
                )

    def test_preserves_meaningful_query_params_distinctly(self):
        for param in ("id", "v", "p", "article", "q", "ref", "s"):
            with self.subTest(param=param):
                a = urls.canonical_url(f"https://example.com/item?{param}=123&utm_source=feed")
                b = urls.canonical_url(f"https://example.com/item?{param}=456&fbclid=xyz")
                self.assertEqual(a, f"https://example.com/item?{param}=123")
                self.assertEqual(b, f"https://example.com/item?{param}=456")
                self.assertNotEqual(a, b)

    def test_normalizes_slashes_ports_fragments_and_case(self):
        self.assertEqual(
            urls.canonical_url("HTTPS://Example.COM:443/article/#top"),
            "https://example.com/article",
        )
        self.assertEqual(
            urls.canonical_url("http://example.com:80"),
            "http://example.com/",
        )
        self.assertEqual(
            urls.canonical_url("http://example.com/"),
            "http://example.com/",
        )
        self.assertEqual(
            urls.canonical_url("https://example.com//a///b/"),
            "https://example.com/a/b",
        )
        self.assertEqual(
            urls.canonical_url("https://example.com:8443/doc/"),
            "https://example.com:8443/doc",
        )

    def test_validate_public_url_preserves_exact_path_and_query_and_enforces_rules(self):
        self.assertEqual(
            urls.validate_public_url("HTTPS://Example.COM:443/article/?b=2&utm_source=x&a=1#frag"),
            "https://example.com/article/?b=2&utm_source=x&a=1",
        )
        self.assertEqual(
            urls.validate_public_url("https://example.com"),
            "https://example.com/",
        )
        for bad in (
            "",
            "file:///etc/passwd",
            "ftp://example.com/a",
            "http://user:pass@example.com/a",
            "http://localhost/private",
            "http://sub.localhost/a",
            "http://box.local/a",
            "https://example.com:0/path",
            "http://127.0.0.1/",
            "http://10.0.0.1/",
            "http://[::1]/",
            "http://[::ffff:127.0.0.1]/",
            "https://example.com/a\x00b",
            "https://example.com/a b",
            "https://example.com/" + "x" * 2048,
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    urls.validate_public_url(bad)
                with self.assertRaises(ValueError):
                    urls.canonical_url(bad)

    def test_parse_arxiv_url_and_id_modern_and_legacy(self):
        cases = [
            ("https://arxiv.org/abs/2501.12345", "2501.12345", None, "abs"),
            ("https://arxiv.org/html/2501.12345v2", "2501.12345", "v2", "html"),
            ("https://arxiv.org/pdf/2501.12345.pdf", "2501.12345", None, "pdf"),
            ("https://www.arxiv.org/pdf/2501.1234v1.pdf?utm_source=x", "2501.1234", "v1", "pdf"),
            ("https://arxiv.org/abs/2501.12345/", "2501.12345", None, "abs"),
            ("https://arxiv.org/html/hep-th/9901001", "hep-th/9901001", None, "html"),
            ("https://arxiv.org/pdf/hep-th/9901001v2.pdf", "hep-th/9901001", "v2", "pdf"),
            ("https://arxiv.org/abs/math.GT/0309136", "math.GT/0309136", None, "abs"),
            ("https://arxiv.org/pdf/cs/0112017v1.pdf", "cs/0112017", "v1", "pdf"),
        ]
        for raw, base_id, version, variant in cases:
            with self.subTest(raw=raw):
                ref = urls.parse_arxiv_url(raw)
                self.assertIsNotNone(ref)
                self.assertEqual(ref.base_id, base_id)
                self.assertEqual(ref.version, version)
                self.assertEqual(ref.variant, variant)
                expected_vid = f"{base_id}{version or ''}"
                self.assertEqual(ref.versioned_id, expected_vid)
                self.assertEqual(ref.html_url, f"https://arxiv.org/html/{expected_vid}")
                self.assertEqual(ref.abs_url, f"https://arxiv.org/abs/{expected_vid}")
                self.assertEqual(ref.canonical_abs_url, f"https://arxiv.org/abs/{base_id}")

        self.assertEqual(urls.parse_arxiv_id("2501.12345v3"), ("2501.12345", "v3"))
        self.assertEqual(urls.parse_arxiv_id("arXiv:hep-th/9901001"), ("hep-th/9901001", None))
        self.assertIsNone(urls.parse_arxiv_id("2501.12345v0"))

        rejected = [
            "https://export.arxiv.org/html/2501.12345v1",
            "https://arxiv.org.example/html/2501.12345v1",
            "https://arxiv.org:8443/abs/2501.12345",
            "https://arxiv.org/abs/2501.12345v0",
            "https://arxiv.org/html/",
            "https://arxiv.org/html/not-a-paper",
            "https://arxiv.org/html/2501.12345/extra",
            "https://arxiv.org/abs/2501.12345.pdf",
            "https://arxiv.org/html/2501.12345.pdf",
        ]
        for raw in rejected:
            with self.subTest(rejected=raw):
                self.assertIsNone(urls.parse_arxiv_url(raw))

    def test_doi_normalization_and_arxiv_doi_extraction(self):
        self.assertEqual(urls.normalize_doi("doi:10.1145/3544548.3581388"), "10.1145/3544548.3581388")
        self.assertEqual(urls.normalize_doi("10.1000/XYZ"), "10.1000/xyz")
        self.assertIsNone(urls.normalize_doi("not-a-doi"))

        self.assertEqual(
            urls.extract_doi_from_url("https://doi.org/10.1145/3544548.3581388"),
            "10.1145/3544548.3581388",
        )
        self.assertEqual(
            urls.extract_doi_from_url("https://dx.doi.org/10.48550/arXiv.2501.12345"),
            "10.48550/arxiv.2501.12345",
        )
        self.assertEqual(
            urls.extract_doi_from_url("https://www.doi.org/10.1000/foo%2Fbar"),
            "10.1000/foo/bar",
        )
        self.assertEqual(
            urls.arxiv_id_from_doi("10.48550/arXiv.2501.12345"),
            ("2501.12345", None),
        )
        self.assertEqual(
            urls.arxiv_id_from_doi("10.48550/arxiv.hep-th/9901001"),
            ("hep-th/9901001", None),
        )

    def test_work_identity_dedup_key_and_same_work_url(self):
        pdf = "https://arxiv.org/pdf/2501.12345.pdf?utm_source=x"
        html = "https://arxiv.org/html/2501.12345v1"
        abs_url = "https://arxiv.org/abs/2501.12345/"
        doi_url = "https://doi.org/10.48550/arXiv.2501.12345"
        keys = {urls.work_dedup_key(u) for u in (pdf, html, abs_url, doi_url)}
        self.assertEqual(keys, {"arxiv:2501.12345"})
        self.assertTrue(urls.same_work_url(pdf, html))
        self.assertTrue(urls.same_work_url(abs_url, doi_url))
        self.assertFalse(urls.same_work_url(abs_url, "https://arxiv.org/abs/2501.99999"))

        ident = urls.work_identity_for_url(doi_url)
        self.assertEqual(ident.arxiv_id, "2501.12345")
        self.assertEqual(ident.doi, "10.48550/arxiv.2501.12345")

        self.assertEqual(
            urls.work_dedup_key("https://doi.org/10.1145/3544548.3581388"),
            "doi:10.1145/3544548.3581388",
        )
        self.assertEqual(
            urls.work_dedup_key("https://example.com/post/?utm_source=a"),
            "https://example.com/post",
        )


class WorkConvergenceIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "holocron.sqlite3"
        db.initialize(self.database)

    def test_tracking_params_and_trailing_slash_converge_preserving_original_urls(self):
        u1 = "https://example.com/article/?utm_source=x&fbclid=abc"
        u2 = "https://example.com/article?gclid=xyz&utm_campaign=launch"
        id1 = capture.capture(self.database, u1, "First")
        id2 = capture.capture(self.database, u2, "Second")
        self.assertEqual(id1, id2)

        with db.connect(self.database) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_items").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)
            originals = [
                row[0]
                for row in conn.execute("SELECT original_url FROM captures WHERE item_id = ? ORDER BY id", (id1,))
            ]
            self.assertEqual(originals, [u1, u2])

    def test_meaningful_query_params_stay_distinct_items(self):
        id1 = capture.capture(self.database, "https://example.com/page?id=123", "")
        id2 = capture.capture(self.database, "https://example.com/page?id=456", "")
        id3 = capture.capture(self.database, "https://example.com/watch?v=abc", "")
        id4 = capture.capture(self.database, "https://example.com/watch?v=def", "")
        self.assertEqual(len({id1, id2, id3, id4}), 4)
        with db.connect(self.database) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_items").fetchone()[0], 4)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 4)

    def test_arxiv_pdf_html_abs_converge_in_single_and_batch_capture_and_preview(self):
        pdf = "https://arxiv.org/pdf/2501.12345.pdf"
        html = "https://arxiv.org/html/2501.12345v1"
        abs_url = "https://arxiv.org/abs/2501.12345"

        id1 = capture.capture(self.database, pdf, "from pdf")
        id2 = capture.capture(self.database, html, "from html")
        id3 = capture.capture(self.database, abs_url, "from abs")
        self.assertEqual((id1, id2, id3), (id1, id1, id1))

        with db.connect(self.database) as conn:
            row = conn.execute(
                "SELECT arxiv_id, arxiv_version FROM source_items WHERE id = ?", (id1,)
            ).fetchone()
            self.assertEqual(row, ("2501.12345", "v1"))
            originals = [
                r[0] for r in conn.execute("SELECT original_url FROM captures WHERE item_id = ? ORDER BY id", (id1,))
            ]
            self.assertEqual(originals, [pdf, html, abs_url])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)

            # Batch preview flags variants of an existing paper and in-batch duplicates.
            preview = capture_ui.render_review(
                conn,
                "\n".join([
                    "https://arxiv.org/abs/2501.12345v2",
                    "https://arxiv.org/pdf/2502.54321.pdf",
                    "https://arxiv.org/html/2502.54321v1",
                ]),
                "",
            )
            self.assertIn("1 new · 2 duplicate · 0 invalid", preview)

        # Batch capture converges both new variants onto one item.
        batch_id = capture.capture_batch(
            self.database,
            ["https://arxiv.org/pdf/2502.54321.pdf", "https://arxiv.org/html/2502.54321v1"],
            "batch",
        )
        with db.connect(self.database) as conn:
            outcomes = [
                (r[0], r[1])
                for r in conn.execute(
                    "SELECT outcome, item_id FROM capture_batch_entries WHERE batch_id = ? ORDER BY ordinal",
                    (batch_id,),
                )
            ]
            self.assertEqual(outcomes[0][0], "saved")
            self.assertEqual(outcomes[1][0], "duplicate")
            self.assertEqual(outcomes[0][1], outcomes[1][1])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_items").fetchone()[0], 2)

    def test_legacy_arxiv_and_doi_urls_converge(self):
        id1 = capture.capture(self.database, "https://arxiv.org/pdf/hep-th/9901001.pdf", "")
        id2 = capture.capture(self.database, "https://arxiv.org/html/hep-th/9901001v2", "")
        id3 = capture.capture(self.database, "https://doi.org/10.48550/arXiv.hep-th/9901001", "")
        self.assertEqual((id1, id2, id3), (id1, id1, id1))
        with db.connect(self.database) as conn:
            row = conn.execute(
                "SELECT arxiv_id, arxiv_version, doi FROM source_items WHERE id = ?", (id1,)
            ).fetchone()
            self.assertEqual(row, ("hep-th/9901001", "v2", "10.48550/arxiv.hep-th/9901001"))

    def test_detected_links_and_social_candidates_dedup_by_work_identity(self):
        from holocron import social_document

        text = (
            "Read https://arxiv.org/pdf/2501.12345.pdf and also "
            "https://arxiv.org/abs/2501.12345v1 and "
            "https://example.com/a/?utm_source=x plus https://example.com/a."
        )
        self.assertEqual(
            capture.detected_links(text),
            [
                "https://arxiv.org/pdf/2501.12345.pdf",
                "https://example.com/a/?utm_source=x",
            ],
        )
        html = (
            "<html><body><article><p>Comparing the same paper twice:</p>"
            '<a href="https://arxiv.org/pdf/2501.12345.pdf">PDF</a> '
            '<a href="https://arxiv.org/abs/2501.12345">ABS</a>'
            "</article></body></html>"
        )
        res = social_document.inspect_social_document(
            "https://x.com/alice/status/1", "https://x.com/alice/status/1", html
        )
        self.assertEqual(res["resolution"], "resolved_link")
        self.assertEqual(res["target_url"], "https://arxiv.org/pdf/2501.12345.pdf")

    def test_official_arxiv_discovery_keeps_immutable_versions_separate_from_personal_captures(self):
        from unittest.mock import patch
        now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
        with patch("holocron.arxiv.datetime") as clock, db.connect(self.database) as conn:
            clock.now.return_value = now
            arxiv.post(conn, {"subject": ["cs.AI"], "approved": ["yes"]})

        def feed(version):
            return (
                '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/elements/1.1/">'
                f'<entry><id>oai:arXiv.org:2612.01234v{version}</id><title>Paper v{version}</title>'
                '<link href="https://arxiv.org/abs/2612.01234" rel="alternate"/>'
                f'<summary>arXiv:2612.01234v{version} Abstract: Abstract v{version}.</summary>'
                '<dc:creator>Ada</dc:creator></entry></feed>'
            ).encode()

        self.assertEqual(arxiv.poll_next(self.database, lambda *_: (200, {}, feed(1)), now=now), "polled")
        from datetime import timedelta
        self.assertEqual(arxiv.poll_next(self.database, lambda *_: (200, {}, feed(2)), now=now + timedelta(days=1)), "polled")

        with db.connect(self.database) as conn:
            disc_items = conn.execute(
                "SELECT id, canonical_url, arxiv_id, arxiv_version FROM source_items ORDER BY id"
            ).fetchall()
        self.assertEqual(len(disc_items), 2)
        self.assertEqual(disc_items[0][1:], ("https://arxiv.org/abs/2612.01234v1", "2612.01234", "v1"))
        self.assertEqual(disc_items[1][1:], ("https://arxiv.org/abs/2612.01234v2", "2612.01234", "v2"))

        # Personal captures of the paper converge onto one personal item without hijacking discovery rows.
        p1 = capture.capture(self.database, "https://arxiv.org/pdf/2612.01234.pdf", "")
        p2 = capture.capture(self.database, "https://arxiv.org/html/2612.01234v1", "")
        p3 = capture.capture(self.database, "https://arxiv.org/abs/2612.01234", "")
        self.assertEqual((p1, p2, p3), (p1, p1, p1))
        self.assertNotIn(p1, {disc_items[0][0], disc_items[1][0]})

    def test_official_arxiv_discovery_with_doi_is_not_matched_by_doi_personal_capture(self):
        now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
        from unittest.mock import patch
        with patch("holocron.arxiv.datetime") as clock, db.connect(self.database) as conn:
            clock.now.return_value = now
            arxiv.post(conn, {"subject": ["cs.AI"], "approved": ["yes"]})

        feed = (
            '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/elements/1.1/">'
            '<entry><id>oai:arXiv.org:2612.01234v1</id><title>Paper v1</title>'
            '<link href="https://arxiv.org/abs/2612.01234" rel="alternate"/>'
            '<summary>arXiv:2612.01234v1 Abstract: Abstract v1.</summary>'
            '<dc:creator>Ada</dc:creator></entry></feed>'
        ).encode()
        self.assertEqual(arxiv.poll_next(self.database, lambda *_: (200, {}, feed), now=now), "polled")

        with db.connect(self.database) as conn:
            disc_id = conn.execute(
                "SELECT id FROM source_items WHERE canonical_url = ?",
                ("https://arxiv.org/abs/2612.01234v1",),
            ).fetchone()[0]
            source_links.record_source_identifiers(
                conn, disc_id, doi="10.48550/arxiv.2612.01234"
            )

        doi_item_id = capture.capture(self.database, "https://doi.org/10.48550/arXiv.2612.01234", "")
        self.assertNotEqual(doi_item_id, disc_id)

    def test_legacy_schema_migration_backfills_identifiers_without_unique_conflicts(self):
        legacy_db = Path(self.directory.name) / "legacy.sqlite3"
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
                INSERT INTO source_items (id, canonical_url, original_url, created_at) VALUES
                    (1, 'https://arxiv.org/abs/2501.12345', 'https://arxiv.org/abs/2501.12345', '2026-01-01T00:00:00Z'),
                    (2, 'https://arxiv.org/html/2501.12345v1', 'https://arxiv.org/html/2501.12345v1', '2026-01-02T00:00:00Z'),
                    (3, 'https://doi.org/10.1145/3544548.3581388', 'https://doi.org/10.1145/3544548.3581388', '2026-01-03T00:00:00Z');
                """
            )
            conn.commit()
        db.initialize(legacy_db)
        with db.connect(legacy_db) as conn:
            rows = conn.execute(
                "SELECT id, canonical_url, arxiv_id, arxiv_version, doi FROM source_items ORDER BY id"
            ).fetchall()
        self.assertEqual(rows, [
            (1, "https://arxiv.org/abs/2501.12345", "2501.12345", None, None),
            (2, "https://arxiv.org/html/2501.12345v1", "2501.12345", "v1", None),
            (3, "https://doi.org/10.1145/3544548.3581388", None, None, "10.1145/3544548.3581388"),
        ])
        # New capture of PDF converges to the earliest matching row (id=1).
        self.assertEqual(capture.capture(legacy_db, "https://arxiv.org/pdf/2501.12345.pdf", ""), 1)


class ArxivFetchPreferenceAndDoiTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "holocron.sqlite3"
        db.initialize(self.database)

    @staticmethod
    def _html_paper(text="Full paper HTML body with rich evidence. " * 6):
        return f"<html><head><title>Full Paper</title></head><body><p>{text}</p></body></html>"

    @staticmethod
    def _abs_paper():
        return (
            '<html><head><title>Abstract Paper</title>'
            '<meta name="citation_title" content="Test arXiv Paper">'
            '<meta name="citation_abstract" content="' + ("Abstract evidence sentence. " * 6) + '">'
            '<meta name="citation_arxiv_id" content="2501.12345">'
            "</head><body><p>Navigation footer should not be extracted.</p></body></html>"
        )

    @staticmethod
    def _analyzer(payload):
        return {
            "brief_summary": "Brief summary.",
            "detailed_summary": "Detailed summary.",
            "takeaways": [],
            "claims": [{"text": payload["passages"][0]["text"][:80], "passage_id": 1}],
            "topic": "Papers",
        }

    def test_arxiv_pdf_and_abs_personal_capture_prefer_html_without_redirect_resolution(self):
        for raw_url in (
            "https://arxiv.org/pdf/2501.12345.pdf",
            "https://arxiv.org/abs/2501.12345",
        ):
            with self.subTest(url=raw_url):
                subdir = Path(self.directory.name) / raw_url.rsplit("/", 2)[-2]
                subdir.mkdir(exist_ok=True)
                db_path = subdir / "test.sqlite3"
                db.initialize(db_path)
                item_id = capture.capture(db_path, raw_url, "")
                requested = []

                def reader(url, limit, *, html_only=True):
                    requested.append((url, limit))
                    if url.endswith("/robots.txt"):
                        return "User-agent: *\nAllow: /\n"
                    if url == "https://arxiv.org/html/2501.12345":
                        return self._html_paper()
                    raise AssertionError(f"Unexpected request: {url}")

                with db.connect(db_path) as conn:
                    conn.execute(
                        "UPDATE runtime_settings SET allowed_hosts = 'arxiv.org', analysis_enabled = 1 WHERE id = 1"
                    )
                with patch("holocron.worker._read_public", side_effect=reader):
                    status = worker.process_next(db_path, analyzer=self._analyzer, app_managed=True)
                self.assertEqual(status, "proposed")
                self.assertIn(("https://arxiv.org/html/2501.12345", acquisition_policy.ARXIV_HTML_MAX_BYTES), requested)
                with db.connect(db_path) as conn:
                    cov, prov = conn.execute(
                        "SELECT coverage, provenance FROM source_versions WHERE item_id = ?", (item_id,)
                    ).fetchone()
                    self.assertEqual(cov, "full")
                    self.assertEqual(prov, "fetched")
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_associations").fetchone()[0], 0)

    def test_arxiv_html_unavailable_falls_back_to_abs_with_explicit_provenance_and_ui_note(self):
        cases = [
            ("404", "HTTP 404", lambda: HTTPError("https://arxiv.org/html/2501.12345", 404, "Not Found", {}, None)),
            ("410", "HTTP 410", lambda: HTTPError("https://arxiv.org/html/2501.12345", 410, "Gone", {}, None)),
            ("non_html", "non-HTML response", lambda: public_fetch.NonHtmlSourceError("Source must be an HTML page.")),
            ("oversize", "size limit exceeded", lambda: public_fetch.SourceSizeLimitError(limit_bytes=acquisition_policy.ARXIV_HTML_MAX_BYTES, declared_bytes=9_000_000)),
            ("too_short", "insufficient extractable HTML", lambda: "<html><head><title>Stub</title></head><body><p>tiny</p></body></html>"),
        ]
        for label, expected_reason, failure in cases:
            with self.subTest(case=label):
                subdir = Path(self.directory.name) / f"fb-{label}"
                subdir.mkdir(exist_ok=True)
                db_path = subdir / "test.sqlite3"
                db.initialize(db_path)
                item_id = capture.capture(db_path, "https://arxiv.org/pdf/2501.12345.pdf", "")
                seen = []

                def reader(url, limit, *, html_only=True):
                    seen.append(url)
                    if url.endswith("/robots.txt"):
                        return "User-agent: *\nAllow: /\n"
                    if url == "https://arxiv.org/html/2501.12345":
                        result = failure()
                        if isinstance(result, Exception):
                            raise result
                        return result
                    if url == "https://arxiv.org/abs/2501.12345":
                        return self._abs_paper()
                    raise AssertionError(f"Unexpected URL: {url}")

                with db.connect(db_path) as conn:
                    conn.execute(
                        "UPDATE runtime_settings SET allowed_hosts = 'arxiv.org', analysis_enabled = 1 WHERE id = 1"
                    )
                with patch("holocron.worker._read_public", side_effect=reader):
                    outcome = worker.process_next(db_path, analyzer=self._analyzer, app_managed=True)
                self.assertEqual(outcome, "proposed")
                self.assertEqual(seen, ["https://arxiv.org/html/2501.12345", "https://arxiv.org/abs/2501.12345"])
                with db.connect(db_path) as conn:
                    vid, cov, prov, prov_note = conn.execute(
                        "SELECT id, coverage, provenance, provenance_note FROM source_versions WHERE item_id = ?", (item_id,)
                    ).fetchone()
                    self.assertEqual(cov, "abstract-only")
                    self.assertEqual(prov, "fetched-arxiv-abstract-fallback")
                    self.assertIn(expected_reason, prov_note)
                    self.assertIn("https://arxiv.org/abs/2501.12345", prov_note)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_associations").fetchone()[0], 0)
                    item_html = reader_ui.render(conn, f"/items/{item_id}")[1]
                    src_html = review.render(conn, f"/sources/{vid}")
                    payload = reader_ui.reader_payload(conn, item_id)
                self.assertIn(expected_reason, item_html)
                self.assertIn("https://arxiv.org/abs/2501.12345", item_html)
                self.assertIn(expected_reason, src_html)
                self.assertIn("https://arxiv.org/abs/2501.12345", src_html)
                self.assertIn(expected_reason, payload["coverage_note"])
                self.assertIn("https://arxiv.org/abs/2501.12345", payload["coverage_note"])

    def test_legacy_arxiv_pdf_tries_html_with_4mib_limit_then_falls_back_to_abs(self):
        item_id = capture.capture(self.database, "https://arxiv.org/pdf/hep-th/9901001.pdf", "")
        seen = []

        def reader(url, limit, *, html_only=True):
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /\n"
            seen.append((url, limit))
            if url == "https://arxiv.org/html/hep-th/9901001":
                raise HTTPError(url, 404, "Not Found", {}, None)
            if url == "https://arxiv.org/abs/hep-th/9901001":
                return self._abs_paper()
            raise AssertionError(f"Unexpected URL: {url}")

        with patch("holocron.worker._read_public", side_effect=reader):
            source = worker.fetch_public_source("https://arxiv.org/pdf/hep-th/9901001.pdf", allowed_hosts={"arxiv.org"})
        self.assertEqual(
            seen,
            [
                ("https://arxiv.org/html/hep-th/9901001", acquisition_policy.ARXIV_HTML_MAX_BYTES),
                ("https://arxiv.org/abs/hep-th/9901001", acquisition_policy.GENERIC_MAX_BYTES),
            ],
        )
        self.assertEqual(source["coverage"], "abstract-only")
        self.assertEqual(source["provenance"], "fetched-arxiv-abstract-fallback")
        self.assertIn("HTML unavailable", source["provenance_note"])

    def test_arxiv_fallback_never_bypasses_safety_guardrails(self):
        # Unapproved host must fail without attempting /abs/.
        with patch("holocron.worker._read_public", side_effect=AssertionError("must not fetch")):
            with self.assertRaises(acquisition_policy.HostApprovalRequiredError):
                worker.fetch_public_source(
                    "https://arxiv.org/pdf/2501.12345.pdf",
                    allowed_hosts=set(),
                    auto_approve=False,
                    acquisition_scope="personal",
                )

        # Robots disallow, private IP, downgrade, port, timeout, 429, 500 must propagate without /abs/ fallback.
        for label, exc_factory in (
            ("robots", lambda: "User-agent: *\nDisallow: /html/\n"),
            ("private_ip", lambda: ValueError("Source hostname resolves to a private address.")),
            ("downgrade", lambda: public_fetch.HopRedirect("http://arxiv.org/html/2501.12345", status=302)),
            ("bad_port", lambda: public_fetch.HopRedirect("https://arxiv.org:8443/html/2501.12345", status=302)),
            ("timeout", lambda: TimeoutError("Source fetch exceeded the configured time budget.")),
            ("http_429", lambda: HTTPError("https://arxiv.org/html/2501.12345", 429, "Rate Limited", {}, None)),
            ("http_500", lambda: HTTPError("https://arxiv.org/html/2501.12345", 500, "Server Error", {}, None)),
        ):
            with self.subTest(case=label):
                seen = []

                def reader(url, limit, *, html_only=True, f=exc_factory, lbl=label):
                    seen.append(url)
                    if url.endswith("/robots.txt"):
                        return f() if lbl == "robots" else "User-agent: *\nAllow: /\n"
                    if url == "https://arxiv.org/abs/2501.12345":
                        raise AssertionError(f"Must not fall back to /abs/ on {lbl}")
                    raise f()

                with patch("holocron.worker._read_public", side_effect=reader):
                    with self.assertRaises((ValueError, HTTPError, TimeoutError)):
                        worker.fetch_public_source(
                            "https://arxiv.org/pdf/2501.12345.pdf",
                            allowed_hosts={"arxiv.org"},
                            respect_robots=True,
                        )
                self.assertNotIn("https://arxiv.org/abs/2501.12345", seen)

    def test_arxiv_fallback_shares_single_elapsed_deadline(self):
        now = [100.0]

        def clock():
            return now[0]

        def reader(url, limit, *, html_only=True):
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /\n"
            if url == "https://arxiv.org/html/2501.12345":
                now[0] += 21.0
                raise HTTPError(url, 404, "Not Found", {}, None)
            raise AssertionError("Deadline expired during /html/; /abs/ must not start")

        with patch("holocron.public_fetch._monotonic", side_effect=clock), \
             patch("holocron.worker._read_public", side_effect=reader):
            with self.assertRaises(TimeoutError):
                worker.fetch_public_source("https://arxiv.org/pdf/2501.12345.pdf", allowed_hosts={"arxiv.org"})

    def test_trailing_slash_redirect_succeeds_without_loop_or_spurious_resolution(self):
        item_id = capture.capture(self.database, "https://blog.example/post", "")
        with db.connect(self.database) as conn:
            conn.execute(
                "UPDATE runtime_settings SET allowed_hosts = 'blog.example', analysis_enabled = 1 WHERE id = 1"
            )

        def reader(url, limit, *, html_only=True):
            if url == "https://blog.example/post":
                raise public_fetch.HopRedirect("https://blog.example/post/", status=301)
            if url == "https://blog.example/post/":
                return "<html><head><title>Post</title></head><body><p>" + ("Readable article content. " * 6) + "</p></body></html>"
            raise AssertionError(f"Unexpected URL: {url}")

        with patch("holocron.worker._read_public", side_effect=reader):
            outcome = worker.process_next(self.database, analyzer=self._analyzer, app_managed=True)
        self.assertEqual(outcome, "proposed")
        with db.connect(self.database) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_associations").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT status FROM source_items WHERE id = ?", (item_id,)).fetchone()[0], "proposed")

    def test_citation_doi_meta_extracted_persisted_and_converges_later_doi_capture(self):
        html = (
            '<html><head><title>DOI Paper</title>'
            '<meta name="CITATION_DOI" content="10.1145/3544548.3581388">'
            '</head><body><p>' + ("Substantive research findings about knowledge systems. " * 5) + "</p></body></html>"
        )
        extracted = source_extraction.extract_document("https://publisher.example/paper", html)
        self.assertEqual(extracted["doi"], "10.1145/3544548.3581388")

        item_id = capture.capture(self.database, "https://publisher.example/paper", "from publisher")
        with db.connect(self.database) as conn:
            conn.execute(
                "UPDATE runtime_settings SET allowed_hosts = 'publisher.example', analysis_enabled = 1 WHERE id = 1"
            )
        with patch("holocron.worker._read_public", return_value=html):
            outcome = worker.process_next(self.database, analyzer=self._analyzer, app_managed=True)
        self.assertEqual(outcome, "proposed")

        doi_item_id = capture.capture(self.database, "https://doi.org/10.1145/3544548.3581388", "from doi")
        self.assertEqual(doi_item_id, item_id)
        with db.connect(self.database) as conn:
            self.assertEqual(
                conn.execute("SELECT doi FROM source_items WHERE id = ?", (item_id,)).fetchone()[0],
                "10.1145/3544548.3581388",
            )


if __name__ == "__main__":
    unittest.main()

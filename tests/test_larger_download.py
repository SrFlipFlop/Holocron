"""Issue #85 tests: one-time larger HTML download from Needs fix and extraction-limit honesty."""

import base64
import contextlib
import http.client
import json
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from holocron import (
    acquisition_policy,
    app,
    db,
    processing_actions,
    public_fetch as pf,
    recovery,
    worker,
)
import test_capture


def _heavy_html(target_bytes=650_000, article_text="Synthetic short article body with clear evidence for testing. " * 3, title="Heavy Markup Article"):
    """Build a synthetic HTML document exceeding 512 KB via markup/scripts while keeping article text short."""
    head = (
        f"<!doctype html><html><head><title>{title}</title>"
        '<meta property="og:site_name" content="Synthetic Press">'
        "<script>/* "
    )
    body = f" */</script></head><body><main><p>{article_text}</p></main></body></html>"
    pad_len = max(0, target_bytes - len(head.encode("utf-8")) - len(body.encode("utf-8")))
    return (head + ("a" * pad_len) + body).encode("utf-8")


def _chunked_encode(data, chunk_size=32_768):
    parts = []
    for i in range(0, len(data), chunk_size):
        chunk = data[i:i + chunk_size]
        parts.append(f"{len(chunk):x}\r\n".encode("ascii") + chunk + b"\r\n")
    parts.append(b"0\r\n\r\n")
    return b"".join(parts)


class TransportSizeLimitTest(unittest.TestCase):
    def _read_wire(self, header_lines, body_bytes, max_bytes, *, timeout=5.0, stop_after_bytes=None, sent_holder=None):
        """Serve HTTP response bytes over a local socketpair with no TCP/IP."""
        client, server = socket.socketpair()
        sent = sent_holder if sent_holder is not None else {"bytes": 0}
        error_seen = []

        def feed():
            try:
                req = b""
                while b"\r\n\r\n" not in req:
                    chunk = server.recv(4096)
                    if not chunk:
                        return
                    req += chunk
                raw_head = (
                    b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
                    + header_lines
                    + b"Connection: close\r\n\r\n"
                )
                server.sendall(raw_head)
                for offset in range(0, len(body_bytes), 16_384):
                    chunk = body_bytes[offset:offset + 16_384]
                    server.sendall(chunk)
                    sent["bytes"] += len(chunk)
                    if stop_after_bytes is not None and sent["bytes"] >= stop_after_bytes:
                        break
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                error_seen.append(exc)
            finally:
                server.close()

        feeder = threading.Thread(target=feed)
        feeder.start()
        try:
            with patch.object(pf, "resolve_public_addresses", return_value=[]), \
                 patch.object(pf, "_connect_pinned", return_value=client):
                return pf.read_public_hop(
                    "http://publisher.example/heavy",
                    max_bytes,
                    html_only=True,
                    timeout=timeout,
                ), sent["bytes"]
        finally:
            client.close()
            feeder.join(2)
            self.assertFalse(feeder.is_alive(), "wire feeder thread leaked")

    def test_declared_length_over_512kb_raises_structured_size_limit_error(self):
        payload = _heavy_html(650_000)
        with self.assertRaises(pf.SourceSizeLimitError) as ctx:
            self._read_wire(
                f"Content-Length: {len(payload)}\r\n".encode("ascii"),
                payload,
                acquisition_policy.GENERIC_MAX_BYTES,
            )
        err = ctx.exception
        self.assertEqual(err.limit_bytes, 512_000)
        self.assertEqual(err.declared_bytes, len(payload))
        self.assertIn("exceeds the configured size limit", str(err))
        self.assertIn("512,000", str(err))
        self.assertIn(f"{len(payload):,}", str(err))

    def test_unknown_chunked_length_over_512kb_raises_with_none_declared_bytes(self):
        payload = _heavy_html(650_000)
        chunked = _chunked_encode(payload)
        with self.assertRaises(pf.SourceSizeLimitError) as ctx:
            self._read_wire(
                b"Transfer-Encoding: chunked\r\n",
                chunked,
                acquisition_policy.GENERIC_MAX_BYTES,
            )
        err = ctx.exception
        self.assertEqual(err.limit_bytes, 512_000)
        self.assertIsNone(err.declared_bytes)
        self.assertIn("exceeds the configured size limit", str(err))
        self.assertIn("unknown", str(err).lower())

    def test_heavy_html_650kb_succeeds_with_larger_limit_override(self):
        payload = _heavy_html(650_000)
        decoded, _ = self._read_wire(
            f"Content-Length: {len(payload)}\r\n".encode("ascii"),
            payload,
            acquisition_policy.LARGER_DOWNLOAD_MAX_BYTES,
        )
        self.assertIn("Heavy Markup Article", decoded)
        self.assertIn("Synthetic short article body", decoded)

    def test_streaming_stops_immediately_past_4mib_hard_bound_on_chunked_response(self):
        oversize = b"a" * (acquisition_policy.HARD_MAX_DOWNLOAD_BYTES + 2 * 1024 * 1024)
        chunked = _chunked_encode(oversize, chunk_size=65_536)
        sent_holder = {"bytes": 0}
        with self.assertRaises(pf.SourceSizeLimitError) as ctx:
            self._read_wire(
                b"Transfer-Encoding: chunked\r\n",
                chunked,
                acquisition_policy.HARD_MAX_DOWNLOAD_BYTES,
                sent_holder=sent_holder,
            )
        err = ctx.exception
        self.assertEqual(err.limit_bytes, acquisition_policy.HARD_MAX_DOWNLOAD_BYTES)
        self.assertIsNone(err.declared_bytes)
        self.assertIn("exceeds the configured size limit", str(err))
        self.assertLess(sent_holder["bytes"], len(chunked))

    def test_absurd_content_length_normalizes_to_none_and_custom_limit_clamps(self):
        huge_header = f"Content-Length: {10**30}\r\n".encode("ascii")
        with self.assertRaises(pf.SourceSizeLimitError) as ctx:
            self._read_wire(huge_header, b"", acquisition_policy.GENERIC_MAX_BYTES)
        self.assertIsNone(ctx.exception.declared_bytes)
        self.assertEqual(ctx.exception.limit_bytes, acquisition_policy.GENERIC_MAX_BYTES)
        self.assertIsNone(pf.SourceSizeLimitError(limit_bytes=512_000, declared_bytes=-5).declared_bytes)

        seen_limits = []

        def reader(url, limit, *, html_only=True):
            seen_limits.append((url, limit))
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /\n"
            return "<p>ok</p>"

        pf.fetch_public_document(
            "https://publisher.example/doc",
            allowed_hosts={"publisher.example"},
            max_bytes_for_url=lambda _url: acquisition_policy.HARD_MAX_DOWNLOAD_BYTES * 4,
            read_hop=reader,
        )
        self.assertEqual(
            seen_limits,
            [
                ("https://publisher.example/robots.txt", 128_000),
                ("https://publisher.example/doc", acquisition_policy.HARD_MAX_DOWNLOAD_BYTES),
            ],
        )

    def test_exact_download_and_extraction_boundaries(self):
        from holocron import source_extraction

        exact_512 = _heavy_html(512_000)
        self.assertEqual(len(exact_512), 512_000)
        decoded, _ = self._read_wire(
            f"Content-Length: {len(exact_512)}\r\n".encode("ascii"),
            exact_512,
            acquisition_policy.GENERIC_MAX_BYTES,
        )
        self.assertIn("Heavy Markup Article", decoded)

        over_512 = _heavy_html(512_001)
        with self.assertRaises(pf.SourceSizeLimitError):
            self._read_wire(
                f"Content-Length: {len(over_512)}\r\n".encode("ascii"),
                over_512,
                acquisition_policy.GENERIC_MAX_BYTES,
            )

        doc_40k = source_extraction.extract_document(
            "https://publisher.example/exact-40k",
            "<title>Exact</title><p>" + ("x" * 40_000) + "</p>",
        )
        self.assertEqual(doc_40k["coverage"], "full")
        self.assertEqual(len(doc_40k["text"]), 40_000)

        doc_40k_plus = source_extraction.extract_document(
            "https://publisher.example/over-40k",
            "<title>Over</title><p>" + ("x" * 40_001) + "</p>",
        )
        self.assertEqual(doc_40k_plus["coverage"], "truncated")
        self.assertEqual(len(doc_40k_plus["text"]), 40_000)

    def test_read_public_bytes_rejects_invalid_max_bytes(self):
        for bad in (0, -1, True, False, 512000.5, "512000"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pf.read_public_bytes("https://publisher.example/doc", bad)

    def test_fetch_public_document_validates_max_bytes_override_and_keeps_hard_bound(self):
        for bad in (0, -100, True, False, "1000000", acquisition_policy.HARD_MAX_DOWNLOAD_BYTES + 1):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pf.fetch_public_document(
                    "https://publisher.example/doc",
                    allowed_hosts={"publisher.example"},
                    max_bytes_override=bad,
                    read_hop=lambda *a, **kw: "<p>ok</p>",
                )

    def test_robots_limit_stays_128kb_even_with_larger_override(self):
        seen_limits = []

        def reader(url, limit, *, html_only=True):
            seen_limits.append((url, limit))
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /\n"
            return "<title>OK</title><p>Body text.</p>"

        pf.fetch_public_document(
            "https://publisher.example/heavy",
            allowed_hosts={"publisher.example"},
            max_bytes_override=acquisition_policy.HARD_MAX_DOWNLOAD_BYTES,
            read_hop=reader,
        )
        self.assertEqual(
            seen_limits,
            [
                ("https://publisher.example/robots.txt", 128_000),
                ("https://publisher.example/heavy", acquisition_policy.HARD_MAX_DOWNLOAD_BYTES),
            ],
        )

    def test_redirect_host_port_downgrade_and_timeout_protections_preserved_with_override(self):
        def redirect_to(location):
            def reader(url, limit, *, html_only=True):
                if url.endswith("/robots.txt"):
                    return "User-agent: *\nAllow: /\n"
                raise pf.HopRedirect(location, status=302)
            return reader

        with self.assertRaisesRegex(ValueError, "Approve this publisher host"):
            pf.fetch_public_document(
                "https://publisher.example/heavy",
                allowed_hosts={"publisher.example"},
                max_bytes_override=acquisition_policy.HARD_MAX_DOWNLOAD_BYTES,
                read_hop=redirect_to("https://evil.example/payload"),
            )
        with self.assertRaisesRegex(ValueError, "port"):
            pf.fetch_public_document(
                "https://publisher.example/heavy",
                allowed_hosts={"publisher.example"},
                max_bytes_override=acquisition_policy.HARD_MAX_DOWNLOAD_BYTES,
                read_hop=redirect_to("https://publisher.example:8443/payload"),
            )
        with self.assertRaisesRegex(ValueError, "downgrade from HTTPS to HTTP"):
            pf.fetch_public_document(
                "https://publisher.example/heavy",
                allowed_hosts={"publisher.example"},
                max_bytes_override=acquisition_policy.HARD_MAX_DOWNLOAD_BYTES,
                read_hop=redirect_to("http://publisher.example/payload"),
            )
        with self.assertRaises(TimeoutError):
            def slow_reader(url, limit, *, html_only=True):
                raise TimeoutError("Source fetch exceeded the configured time budget.")
            pf.fetch_public_document(
                "https://publisher.example/heavy",
                allowed_hosts={"publisher.example"},
                max_bytes_override=acquisition_policy.HARD_MAX_DOWNLOAD_BYTES,
                read_hop=slow_reader,
            )


class DurableLargerDownloadLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "holocron.sqlite3"
        db.initialize(self.database)

    def _analyzer(self, payload):
        return {
            "brief_summary": "Brief summary of synthetic source.",
            "detailed_summary": "Detailed summary covering only retained passages.",
            "takeaways": [{"kind": "claim", "text": "Synthetic short article body."}],
            "claims": [{"text": payload["passages"][0]["text"][:80], "passage_id": 1}],
            "topic": "Testing",
            "page_change": payload["passages"][0]["text"][:80],
        }

    def _size_error(self, *, limit_bytes=512_000, declared_bytes=650_000, stage=pf.FetchStage.ARTICLE):
        err = pf.SourceSizeLimitError(limit_bytes=limit_bytes, declared_bytes=declared_bytes)
        err.public_fetch_stage = stage
        return err

    def test_article_oversize_records_structured_limit_and_unknown_length(self):
        item_decl = app.capture(self.database, "https://publisher.example/declared-heavy", "")
        item_unk = app.capture(self.database, "https://publisher.example/chunked-heavy", "")

        def read_decl(url, limit, *, html_only=True):
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /\n"
            raise self._size_error(limit_bytes=limit, declared_bytes=650_000)

        def read_unk(url, limit, *, html_only=True):
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /\n"
            raise self._size_error(limit_bytes=limit, declared_bytes=None)

        with patch("holocron.worker._read_public", side_effect=read_decl):
            with self.assertRaises(pf.SourceSizeLimitError):
                worker.process_next(
                    self.database,
                    fetcher=lambda url, **kw: worker.fetch_public_source(url, allowed_hosts={"publisher.example"}, **kw),
                    analyzer=self._analyzer,
                )
        with patch("holocron.worker._read_public", side_effect=read_unk):
            with self.assertRaises(pf.SourceSizeLimitError):
                worker.process_next(
                    self.database,
                    fetcher=lambda url, **kw: worker.fetch_public_source(url, allowed_hosts={"publisher.example"}, **kw),
                    analyzer=self._analyzer,
                )

        with db.connect(self.database) as conn:
            s1 = acquisition_policy.larger_download_summary(conn, item_decl)
            s2 = acquisition_policy.larger_download_summary(conn, item_unk)
        self.assertEqual(s1["limit_bytes"], 512_000)
        self.assertEqual(s1["declared_bytes"], 650_000)
        self.assertEqual(s1["proposed_max_bytes"], acquisition_policy.LARGER_DOWNLOAD_MAX_BYTES)
        self.assertTrue(s1["eligible"])
        self.assertEqual(s2["limit_bytes"], 512_000)
        self.assertIsNone(s2["declared_bytes"])
        self.assertTrue(s2["eligible"])

    def test_robots_oversize_is_not_eligible_for_larger_download(self):
        item_id = app.capture(self.database, "https://robots-huge.example/article", "")

        def read_robots_huge(url, limit, *, html_only=True):
            if url.endswith("/robots.txt"):
                raise pf.SourceSizeLimitError(limit_bytes=limit, declared_bytes=200_000)
            return "<title>OK</title><p>Body.</p>"

        with patch("holocron.worker._read_public", side_effect=read_robots_huge):
            with self.assertRaises(pf.SourceSizeLimitError):
                worker.process_next(
                    self.database,
                    fetcher=lambda url, **kw: worker.fetch_public_source(url, allowed_hosts={"robots-huge.example"}, **kw),
                    analyzer=self._analyzer,
                )
        with db.connect(self.database) as conn:
            row = conn.execute(
                "SELECT status, blocked_size_limit, blocked_size_declared FROM jobs WHERE item_id = ?",
                (item_id,),
            ).fetchone()
            self.assertEqual(row, ("needs_owner_action", None, None))
            with self.assertRaises(ValueError):
                processing_actions.retry_with_larger_limit(conn, item_id)

    def test_one_time_approval_persists_across_reopen_prevents_double_submit_and_resets_after_claim(self):
        item_a = app.capture(self.database, "https://publisher.example/heavy-a", "")
        item_b = app.capture(self.database, "https://publisher.example/heavy-b", "")
        heavy = _heavy_html(650_000).decode("utf-8")
        seen = []

        def read_site(url, limit, *, html_only=True):
            seen.append((url, limit))
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /\n"
            if len(heavy.encode("utf-8")) > limit:
                raise pf.SourceSizeLimitError(limit_bytes=limit, declared_bytes=len(heavy.encode("utf-8")))
            return heavy

        with patch("holocron.worker._read_public", side_effect=read_site):
            for _ in range(2):
                with self.assertRaises(pf.SourceSizeLimitError):
                    worker.process_next(
                        self.database,
                        fetcher=lambda url, **kw: worker.fetch_public_source(url, allowed_hosts={"publisher.example"}, **kw),
                        analyzer=self._analyzer,
                    )

        # Approve item_a only.
        with db.connect(self.database) as conn:
            conn.execute("BEGIN IMMEDIATE")
            res1 = processing_actions.retry_with_larger_limit(conn, item_a, expected_attempts=1)
            self.assertTrue(res1.applied)
            self.assertFalse(res1.already_queued)
            self.assertEqual(res1.max_bytes, acquisition_policy.LARGER_DOWNLOAD_MAX_BYTES)
            # Duplicate submit with matching attempt count is idempotent.
            res2 = processing_actions.retry_with_larger_limit(conn, item_a, expected_attempts=1)
            self.assertFalse(res2.applied)
            self.assertTrue(res2.already_queued)
            # Stale attempt count raises conflict.
            with self.assertRaises(processing_actions.LargerDownloadConflictError):
                processing_actions.retry_with_larger_limit(conn, item_a, expected_attempts=0)

        # Simulate restart by re-opening DB and clearing initialization cache via fresh connect.
        with db.connect(self.database) as conn:
            row_a = conn.execute("SELECT status, next_max_bytes FROM jobs WHERE item_id = ?", (item_a,)).fetchone()
            row_b = conn.execute("SELECT status, next_max_bytes FROM jobs WHERE item_id = ?", (item_b,)).fetchone()
        self.assertEqual(row_a, ("waiting", acquisition_policy.LARGER_DOWNLOAD_MAX_BYTES))
        self.assertEqual(row_b, ("needs_owner_action", None))

        # Run worker using default fetch_public_source path (app_managed=True with policy enabled).
        with db.connect(self.database) as conn:
            conn.execute(
                "UPDATE runtime_settings SET allowed_hosts = 'publisher.example', analysis_enabled = 1 WHERE id = 1"
            )
        seen.clear()
        with patch("holocron.worker._read_public", side_effect=read_site):
            outcome = worker.process_next(
                self.database,
                analyzer=self._analyzer,
                app_managed=True,
            )
        self.assertEqual(outcome, "proposed")
        self.assertIn(("https://publisher.example/heavy-a", acquisition_policy.LARGER_DOWNLOAD_MAX_BYTES), seen)

        # next_max_bytes was atomically consumed; subsequent refresh reverts to 512,000 bytes.
        with db.connect(self.database) as conn:
            row_a_after = conn.execute(
                "SELECT status, next_max_bytes, blocked_size_limit FROM jobs WHERE item_id = ?",
                (item_a,),
            ).fetchone()
            self.assertEqual(row_a_after, ("proposed", None, None))
            conn.execute("BEGIN IMMEDIATE")
            processing_actions.request_refresh(conn, item_a)

        seen.clear()
        with patch("holocron.worker._read_public", side_effect=read_site):
            with self.assertRaises(pf.SourceSizeLimitError):
                worker.process_next(
                    self.database,
                    analyzer=self._analyzer,
                    app_managed=True,
                )
        self.assertIn(("https://publisher.example/heavy-a", 512_000), seen)

        # Other item (heavy-b) was never widened.
        with db.connect(self.database) as conn:
            job_b = conn.execute("SELECT id, status, next_max_bytes FROM jobs WHERE item_id = ?", (item_b,)).fetchone()
        self.assertEqual(job_b[1:], ("needs_owner_action", None))

    def test_second_oversize_over_4mib_refuses_further_larger_download(self):
        item_id = app.capture(self.database, "https://publisher.example/massive", "")
        with db.connect(self.database) as conn:
            conn.execute(
                "UPDATE runtime_settings SET allowed_hosts = 'publisher.example', analysis_enabled = 1 WHERE id = 1"
            )

        def read_massive(url, limit, *, html_only=True):
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /\n"
            raise pf.SourceSizeLimitError(limit_bytes=limit, declared_bytes=6_000_000)

        with patch("holocron.worker._read_public", side_effect=read_massive):
            with self.assertRaises(pf.SourceSizeLimitError):
                worker.process_next(self.database, analyzer=self._analyzer, app_managed=True)
        with db.connect(self.database) as conn:
            conn.execute("BEGIN IMMEDIATE")
            processing_actions.retry_with_larger_limit(conn, item_id, expected_attempts=1)
        with patch("holocron.worker._read_public", side_effect=read_massive):
            with self.assertRaises(pf.SourceSizeLimitError):
                worker.process_next(self.database, analyzer=self._analyzer, app_managed=True)
        with db.connect(self.database) as conn:
            summary = acquisition_policy.larger_download_summary(conn, item_id)
            self.assertEqual(summary["limit_bytes"], acquisition_policy.HARD_MAX_DOWNLOAD_BYTES)
            self.assertTrue(summary["already_at_hard_bound"])
            self.assertFalse(summary["eligible"])
            self.assertIsNone(summary["proposed_max_bytes"])
            with self.assertRaisesRegex(ValueError, "hard download limit|maximum"):
                processing_actions.retry_with_larger_limit(conn, item_id)

    def test_schema_migration_adds_size_limit_columns_without_data_loss(self):
        legacy_db = Path(self.directory.name) / "legacy.sqlite3"
        with db.connect(legacy_db) as conn:
            db.initialize_connection(conn)
            conn.execute("INSERT INTO source_items (canonical_url, original_url, created_at) VALUES ('https://old.example/a', 'https://old.example/a', '2026-01-01T00:00:00+00:00')")
            conn.execute("INSERT INTO jobs (item_id, status, created_at) VALUES (1, 'waiting', '2026-01-01T00:00:00+00:00')")
            conn.commit()
            for col in ("blocked_size_limit", "blocked_size_declared", "next_max_bytes"):
                conn.execute(f"ALTER TABLE jobs DROP COLUMN {col}")
            conn.commit()
        db.initialize(legacy_db)
        with db.connect(legacy_db) as conn:
            cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
            self.assertTrue({"blocked_size_limit", "blocked_size_declared", "next_max_bytes"}.issubset(cols))
            row = conn.execute("SELECT status, blocked_size_limit, next_max_bytes FROM jobs WHERE item_id = 1").fetchone()
            self.assertEqual(row, ("waiting", None, None))


class ExtractionLimitAndPartialCoverageTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def _analyzer(self, payload):
        return {
            "brief_summary": "Summary of retained material only.",
            "detailed_summary": "Detailed summary covering only retained passages.",
            "takeaways": [{"kind": "claim", "text": "Opening statement retained."}],
            "claims": [{"text": payload["passages"][0]["text"][:80], "passage_id": 1}],
            "topic": "Long Sources",
            "page_change": payload["passages"][0]["text"][:80],
        }

    def test_heavy_short_html_yields_full_coverage_while_long_text_marks_truncated_everywhere(self):
        # 1. Heavy HTML (>512 KB) with short article text -> full coverage after retry.
        item_short = app.capture(self.database, "https://publisher.example/heavy-short", "")
        heavy_short = _heavy_html(650_000).decode("utf-8")

        # 2. Small HTML (<512 KB) with >40,000 chars extracted text -> truncated coverage.
        long_article_body = "Long evidence sentence. " * 2000  # ~48,000 chars
        item_long = app.capture(self.database, "https://publisher.example/long-text", "")
        small_long_html = f"<html><head><title>Long Article</title></head><body><p>{long_article_body}</p></body></html>"
        self.assertLess(len(small_long_html.encode("utf-8")), 512_000)

        # 3. Heavy HTML (>512 KB) with >40,000 chars extracted text -> truncated after retry.
        item_both = app.capture(self.database, "https://publisher.example/heavy-long", "")
        heavy_long_html = _heavy_html(650_000, article_text=long_article_body, title="Heavy Long Article").decode("utf-8")

        pages = {
            "https://publisher.example/heavy-short": heavy_short,
            "https://publisher.example/long-text": small_long_html,
            "https://publisher.example/heavy-long": heavy_long_html,
        }

        def read_site(url, limit, *, html_only=True):
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /\n"
            body = pages[url]
            size = len(body.encode("utf-8"))
            if size > limit:
                raise pf.SourceSizeLimitError(limit_bytes=limit, declared_bytes=size)
            return body

        with db.connect(self.database) as conn:
            conn.execute(
                "UPDATE runtime_settings SET allowed_hosts = 'publisher.example', analysis_enabled = 1 WHERE id = 1"
            )

        with patch("holocron.worker._read_public", side_effect=read_site):
            with self.assertRaises(pf.SourceSizeLimitError):
                worker.process_next(self.database, analyzer=self._analyzer, app_managed=True)
            self.assertEqual(worker.process_next(self.database, analyzer=self._analyzer, app_managed=True), "proposed")
            with self.assertRaises(pf.SourceSizeLimitError):
                worker.process_next(self.database, analyzer=self._analyzer, app_managed=True)

        with db.connect(self.database) as conn:
            conn.execute("BEGIN IMMEDIATE")
            processing_actions.retry_with_larger_limit(conn, item_short, expected_attempts=1)
            processing_actions.retry_with_larger_limit(conn, item_both, expected_attempts=1)

        with patch("holocron.worker._read_public", side_effect=read_site):
            self.assertEqual(worker.process_next(self.database, analyzer=self._analyzer, app_managed=True), "proposed")
            self.assertEqual(worker.process_next(self.database, analyzer=self._analyzer, app_managed=True), "proposed")

        with db.connect(self.database) as conn:
            cov_short = conn.execute(
                "SELECT coverage, id FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
                (item_short,),
            ).fetchone()
            cov_long = conn.execute(
                "SELECT coverage, id FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
                (item_long,),
            ).fetchone()
            cov_both = conn.execute(
                "SELECT coverage, id FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
                (item_both,),
            ).fetchone()
            aid_long = conn.execute("SELECT id FROM analyses WHERE version_id = ?", (cov_long[1],)).fetchone()[0]
            pid_long = conn.execute("SELECT id FROM proposals WHERE analysis_id = ?", (aid_long,)).fetchone()[0]
            findings_long = conn.execute("SELECT findings FROM proposals WHERE id = ?", (pid_long,)).fetchone()[0]
            long_text_len = sum(
                len(r[0]) for r in conn.execute("SELECT text FROM passages WHERE version_id = ?", (cov_long[1],))
            )

        self.assertEqual(cov_short[0], "full")
        self.assertEqual(cov_long[0], "truncated")
        self.assertEqual(cov_both[0], "truncated")
        self.assertLessEqual(long_text_len, 40_000)
        self.assertIn("40,000-character", findings_long)
        self.assertIn("truncated", findings_long.lower())

        for item_id, vid in ((item_long, cov_long[1]), (item_both, cov_both[1])):
            with db.connect(self.database) as conn:
                aid = conn.execute("SELECT id FROM analyses WHERE version_id = ?", (vid,)).fetchone()[0]
                pid = conn.execute("SELECT id FROM proposals WHERE analysis_id = ?", (aid,)).fetchone()[0]
            for path in (f"/items/{item_id}", f"/sources/{vid}", f"/analyses/{aid}", f"/proposals/{pid}"):
                status, body, _ = self.request(path)
                self.assertEqual(status, 200, path)
                self.assertNotIn("Coverage: full", body, f"{path} must never label truncated as full")
                self.assertIn("40,000-character", body, path)
                self.assertIn("partial", body.lower(), path)
            status, raw_json, _ = self.request(f"/items/{item_id}/reader")
            self.assertEqual(status, 200)
            payload = json.loads(raw_json)
            self.assertEqual(payload["coverage"], "truncated")
            self.assertTrue(payload["is_partial"])
            self.assertIn("40,000-character", payload["coverage_note"])
            self.assertIn("partial", payload["coverage_note"].lower())


class NeedsFixLargerDownloadEndToEndTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def _raw_request(self, method, path, fields=None, *, headers=None, password="test-secret", include_csrf=True, origin=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            req_headers = {}
            if password is not None:
                token = base64.b64encode(f"owner:{password}".encode("utf-8")).decode("ascii")
                req_headers["Authorization"] = f"Basic {token}"
            body = None
            if method == "POST":
                payload = dict(fields or {})
                if include_csrf and "csrf_token" not in payload:
                    payload["csrf_token"] = self.server.csrf_token
                body = urlencode(payload).encode("utf-8")
                req_headers["Content-Type"] = "application/x-www-form-urlencoded"
                req_headers["Origin"] = self.base if origin is None else origin
            if headers:
                req_headers.update(headers)
            conn.request(method, path, body=body, headers=req_headers)
            resp = conn.getresponse()
            content = resp.read().decode("utf-8", errors="replace")
            return resp.status, dict(resp.getheaders()), content
        finally:
            conn.close()

    def _analyzer(self, payload):
        return {
            "brief_summary": "Brief summary of synthetic article.",
            "detailed_summary": "Detailed summary covering retained text only.",
            "takeaways": [{"kind": "claim", "text": "Short article retained completely."}],
            "claims": [{"text": payload["passages"][0]["text"][:80], "passage_id": 1}],
            "topic": "Recovery",
            "page_change": payload["passages"][0]["text"][:80],
        }

    def test_needs_fix_flow_auth_csrf_double_submit_restart_and_isolation(self):
        # Capture two heavy items (>512 KB, <4 MiB) with short article text.
        item_a = app.capture(self.database, "HTTPS://publisher.example/heavy-a", "")
        item_b = app.capture(self.database, "https://publisher.example/heavy-b", "")
        heavy_html = _heavy_html(650_000).decode("utf-8")
        seen_limits = []

        def read_site(url, limit, *, html_only=True):
            seen_limits.append((url, limit))
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /\n"
            size = len(heavy_html.encode("utf-8"))
            if size > limit:
                raise pf.SourceSizeLimitError(limit_bytes=limit, declared_bytes=size)
            return heavy_html

        with db.connect(self.database) as conn:
            conn.execute(
                "UPDATE runtime_settings SET allowed_hosts = 'publisher.example', analysis_enabled = 1 WHERE id = 1"
            )

        with patch("holocron.worker._read_public", side_effect=read_site):
            for _ in range(2):
                with self.assertRaises(pf.SourceSizeLimitError):
                    worker.process_next(self.database, analyzer=self._analyzer, app_managed=True)

        # Verify Needs fix, Home, item page, and guided recovery explain the limit and offer Retry with larger limit.
        for path in ("/?status=blocked", "/", f"/items/{item_a}", f"/items/{item_a}/recover"):
            status, _, body = self._raw_request("GET", path)
            self.assertEqual(status, 200, path)
            self.assertIn("512,000", body, path)
            self.assertIn("4,194,304", body, path)
            self.assertIn("Retry with larger limit", body, path)
            self.assertIn(f'action="/items/{item_a}/recover/larger-download"', body, path)
            self.assertIn("40,000-character", body, path)

        status, _, reader_raw = self._raw_request("GET", f"/items/{item_a}/reader")
        self.assertEqual(status, 200)
        reader_data = json.loads(reader_raw)
        self.assertTrue(reader_data["larger_download"]["eligible"])
        self.assertEqual(reader_data["larger_download"]["limit_bytes"], 512_000)
        self.assertEqual(reader_data["larger_download"]["proposed_max_bytes"], 4_194_304)

        action_path = f"/items/{item_a}/recover/larger-download"
        # Auth, CSRF, Origin, missing/huge expected_attempts, and extra field protections.
        self.assertEqual(self._raw_request("POST", action_path, {"expected_attempts": "1"}, password="wrong")[0], 401)
        self.assertEqual(self._raw_request("POST", action_path, {"expected_attempts": "1"}, include_csrf=False)[0], 403)
        self.assertEqual(self._raw_request("POST", action_path, {"expected_attempts": "1"}, origin="https://evil.example")[0], 403)
        self.assertEqual(self._raw_request("POST", action_path, {"max_bytes": "99999999"})[0], 400)
        self.assertEqual(self._raw_request("POST", action_path, {})[0], 400)
        self.assertEqual(self._raw_request("POST", action_path, {"expected_attempts": str(2**63)})[0], 400)

        # Valid submit queues one-time larger download; rapid duplicate submit is idempotent.
        st1, hdr1, _ = self._raw_request("POST", action_path, {"expected_attempts": "1"})
        self.assertEqual(st1, 303)
        self.assertEqual(hdr1.get("Location"), f"/items/{item_a}")
        st2, _, json2 = self._raw_request(
            "POST", action_path, {"expected_attempts": "1"}, headers={"Accept": "application/json"}
        )
        self.assertEqual(st2, 200)
        data2 = json.loads(json2)
        self.assertFalse(data2["applied"])
        self.assertTrue(data2["already_queued"])

        # Stale attempt count -> 409 conflict.
        st_stale, _, _ = self._raw_request("POST", action_path, {"expected_attempts": "0"})
        self.assertEqual(st_stale, 409)

        # Restart server; queued choice persists and is shown on the item page.
        self.stop_server()
        self.start_server()
        st_item, _, item_html = self._raw_request("GET", f"/items/{item_a}")
        self.assertEqual(st_item, 200)
        self.assertIn("One-time larger download queued", item_html)
        self.assertIn("4,194,304", item_html)

        # Process item_a (higher priority not needed; item_a is waiting, item_b is needs_owner_action).
        seen_limits.clear()
        with patch("holocron.worker._read_public", side_effect=read_site):
            self.assertEqual(worker.process_next(self.database, analyzer=self._analyzer, app_managed=True), "proposed")
        self.assertIn(("https://publisher.example/heavy-a", 4_194_304), seen_limits)

        # No duplicate items or jobs; item_b stays blocked at ordinary limit.
        with db.connect(self.database) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_items").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM analyses").fetchone()[0], 1)
            cov_a = conn.execute("SELECT coverage FROM source_versions WHERE item_id = ?", (item_a,)).fetchone()[0]
            job_b = conn.execute("SELECT status, next_max_bytes FROM jobs WHERE item_id = ?", (item_b,)).fetchone()
        self.assertEqual(cov_a, "full")
        self.assertEqual(job_b, ("needs_owner_action", None))

        # Refreshing item_a reverts to ordinary 512,000-byte limit.
        self.assertEqual(self._raw_request("POST", f"/items/{item_a}/refresh", {})[0], 303)
        seen_limits.clear()
        with patch("holocron.worker._read_public", side_effect=read_site):
            with self.assertRaises(pf.SourceSizeLimitError):
                worker.process_next(self.database, analyzer=self._analyzer, app_managed=True)
        self.assertIn(("https://publisher.example/heavy-a", 512_000), seen_limits)

    def test_unknown_length_and_hard_bound_failure_show_actionable_recovery(self):
        item_unk = app.capture(self.database, "https://chunked.example/heavy", "")
        item_huge = app.capture(self.database, "https://massive.example/too-big", "")
        item_robots = app.capture(self.database, "https://robots.example/article", "")
        with db.connect(self.database) as conn:
            conn.execute(
                "UPDATE runtime_settings SET allowed_hosts = 'chunked.example,massive.example,robots.example', "
                "analysis_enabled = 1, respect_personal_robots = 1 WHERE id = 1"
            )

        def read_matrix(url, limit, *, html_only=True):
            if url == "https://robots.example/robots.txt":
                raise pf.SourceSizeLimitError(limit_bytes=limit, declared_bytes=200_000)
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /\n"
            if url == "https://chunked.example/heavy":
                if limit < 4_194_304:
                    raise pf.SourceSizeLimitError(limit_bytes=limit, declared_bytes=None)
                return _heavy_html(650_000).decode("utf-8")
            raise pf.SourceSizeLimitError(limit_bytes=limit, declared_bytes=None)

        with patch("holocron.worker._read_public", side_effect=read_matrix):
            for _ in range(3):
                with self.assertRaises(pf.SourceSizeLimitError):
                    worker.process_next(self.database, analyzer=self._analyzer, app_managed=True)

        # Chunked unknown length shows unknown-length explanation and Retry with larger limit.
        _, _, unk_html = self._raw_request("GET", f"/items/{item_unk}")
        self.assertIn("unknown", unk_html.lower())
        self.assertIn("Retry with larger limit", unk_html)

        # Robots >128 KB does NOT offer Retry with larger limit and POST returns 400.
        _, _, robots_html = self._raw_request("GET", f"/items/{item_robots}")
        self.assertNotIn("Retry with larger limit", robots_html)
        self.assertIn("128,000", robots_html)
        self.assertEqual(self._raw_request("POST", f"/items/{item_robots}/recover/larger-download", {})[0], 400)

        # Approve both chunked and massive once; chunked succeeds, massive hits 4 MiB hard bound.
        self.assertEqual(self._raw_request("POST", f"/items/{item_unk}/recover/larger-download", {"expected_attempts": "1"})[0], 303)
        self.assertEqual(self._raw_request("POST", f"/items/{item_huge}/recover/larger-download", {"expected_attempts": "1"})[0], 303)

        with patch("holocron.worker._read_public", side_effect=read_matrix):
            self.assertEqual(worker.process_next(self.database, analyzer=self._analyzer, app_managed=True), "proposed")
            with self.assertRaises(pf.SourceSizeLimitError):
                worker.process_next(self.database, analyzer=self._analyzer, app_managed=True)

        for path in (f"/items/{item_huge}", f"/items/{item_huge}/recover", "/?status=blocked"):
            _, _, huge_html = self._raw_request("GET", path)
            self.assertIn("4,194,304", huge_html, path)
            self.assertIn("hard download limit", huge_html.lower(), path)
            self.assertNotIn(f'action="/items/{item_huge}/recover/larger-download"', huge_html, path)
        self.assertEqual(self._raw_request("POST", f"/items/{item_huge}/recover/larger-download", {"expected_attempts": "2"})[0], 400)

    def test_ordinary_retry_job_clears_queued_larger_download_override(self):
        item_id = app.capture(self.database, "https://publisher.example/retry-clear", "")
        with db.connect(self.database) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE runtime_settings SET allowed_hosts = 'publisher.example', analysis_enabled = 1 WHERE id = 1"
            )
            conn.execute(
                "UPDATE jobs SET status = 'needs_owner_action', blocked_size_limit = 512000, "
                "blocked_size_declared = 650000, attempts = 1 WHERE item_id = ?",
                (item_id,),
            )
            processing_actions.retry_with_larger_limit(conn, item_id, expected_attempts=1)
            self.assertEqual(
                conn.execute("SELECT next_max_bytes FROM jobs WHERE item_id = ?", (item_id,)).fetchone()[0],
                acquisition_policy.LARGER_DOWNLOAD_MAX_BYTES,
            )
            job_id = conn.execute("SELECT id FROM jobs WHERE item_id = ?", (item_id,)).fetchone()[0]
            processing_actions.retry_job(conn, job_id)
            self.assertIsNone(
                conn.execute("SELECT next_max_bytes FROM jobs WHERE item_id = ?", (item_id,)).fetchone()[0]
            )

    def test_absurd_content_length_error_persists_without_overflow(self):
        item_id = app.capture(self.database, "https://publisher.example/absurd-cl", "")
        with db.connect(self.database) as conn:
            conn.execute(
                "UPDATE runtime_settings SET allowed_hosts = 'publisher.example', analysis_enabled = 1 WHERE id = 1"
            )

        def read_absurd(url, limit, *, html_only=True):
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /\n"
            raise pf.SourceSizeLimitError(limit_bytes=limit, declared_bytes=10**30)

        with patch("holocron.worker._read_public", side_effect=read_absurd):
            with self.assertRaises(pf.SourceSizeLimitError):
                worker.process_next(self.database, analyzer=self._analyzer, app_managed=True)
        with db.connect(self.database) as conn:
            row = conn.execute(
                "SELECT status, blocked_size_limit, blocked_size_declared FROM jobs WHERE item_id = ?",
                (item_id,),
            ).fetchone()
        self.assertEqual(row, ("needs_owner_action", 512_000, None))

    def test_smart_unblock_js_disables_larger_download_button_and_resets_on_pageshow(self):
        if shutil.which("node") is None:
            self.skipTest("node is not installed")
        js_path = Path(__file__).resolve().parent.parent / "holocron" / "smart_unblock.js"
        script = f"""
const assert = require("node:assert");
const fs = require("node:fs");
const vm = require("node:vm");
const listeners = {{}};
const windowListeners = {{}};
const btn = {{ disabled: false, textContent: "Retry with larger limit" }};
const form = {{
  addEventListener(type, fn) {{ listeners[type] = fn; }},
  querySelector(sel) {{ return sel.includes("submit") ? btn : null; }},
}};
let prevented = 0;
const sandbox = {{
  document: {{
    querySelectorAll(sel) {{ return sel === "[data-larger-download-form]" ? [form] : []; }},
    addEventListener() {{}},
  }},
  window: {{ addEventListener(type, fn) {{ windowListeners[type] = fn; }} }},
}};
vm.runInNewContext(fs.readFileSync({json.dumps(str(js_path))}, "utf8"), sandbox);
assert.strictEqual(typeof listeners.submit, "function");
listeners.submit({{ preventDefault() {{ prevented += 1; }} }});
assert.strictEqual(prevented, 0);
assert.strictEqual(btn.disabled, true);
assert.strictEqual(btn.textContent, "Queueing retry…");
listeners.submit({{ preventDefault() {{ prevented += 1; }} }});
assert.strictEqual(prevented, 1);
assert.strictEqual(typeof windowListeners.pageshow, "function");
windowListeners.pageshow({{ persisted: true }});
assert.strictEqual(btn.disabled, false);
assert.strictEqual(btn.textContent, "Retry with larger limit");
listeners.submit({{ preventDefault() {{ prevented += 1; }} }});
assert.strictEqual(prevented, 1);
"""
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)


if __name__ == "__main__":
    unittest.main()

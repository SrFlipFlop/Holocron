"""Unit, worker, and HTTP end-to-end tests for issue #108 duplicate detection and merge."""

from datetime import datetime, timedelta, timezone
import http.client
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import unittest
from urllib.parse import urlencode
import base64

from holocron import (
    app,
    compilation,
    db,
    duplicates,
    reading,
    retrieval,
    source_extraction,
    source_links,
)
from holocron.worker import process_next


def _valid_analysis(topic="Agent Systems", claim="Durable checkpoints prevent duplicate work.", primary_source=None):
    out = {
        "brief_summary": claim,
        "detailed_summary": f"Detailed summary: {claim}",
        "takeaways": [{"kind": "claim", "text": claim}],
        "claims": [{"text": claim, "passage_id": 1}],
        "topic": topic,
        "page_change": claim,
    }
    if primary_source is not None:
        out["primary_source"] = primary_source
    return out


class IdentityExtractionUnitTest(unittest.TestCase):
    def test_normalize_title_fingerprint_handles_unicode_arxiv_tags_and_short_titles(self):
        self.assertEqual(
            source_extraction.normalize_title_fingerprint("[2501.12345v2] Scaling  Laws: A Café Study!"),
            source_extraction.normalize_title_fingerprint("[cs.AI] Scaling laws a cafe\u0301 study"),
        )
        self.assertIsNone(source_extraction.normalize_title_fingerprint("Home"))
        self.assertIsNone(source_extraction.normalize_title_fingerprint("Two words"))
        self.assertIsNone(source_extraction.normalize_title_fingerprint("Short title"))
        self.assertIsNone(source_extraction.normalize_title_fingerprint(None))
        long_title = "Research " * 60
        fp = source_extraction.normalize_title_fingerprint(long_title)
        self.assertIsNotNone(fp)
        self.assertLessEqual(len(fp), 300)

    def test_extract_document_collects_canonical_author_title_fingerprint_and_primary_outbound(self):
        html = """
        <html><head>
          <title>Summary: Attention Is All You Need Revisited</title>
          <link rel="alternate canonical" href="https://arxiv.org/abs/2501.12345v2?utm_source=feed">
          <meta name="citation_author" content="Alice Smith">
          <meta name="citation_author" content="Bob Jones">
          <meta name="author" content="Fallback Author">
        </head><body>
          <nav><a href="https://arxiv.org/abs/9999.99999">Read on arXiv</a></nav>
          <article>
            <p>This commentary explains a detailed research paper on transformer attention scaling across very long contexts.</p>
            <p>Read the <a href="https://arxiv.org/pdf/2501.12345.pdf">Original Paper</a> for full derivations and ablations.</p>
          </article>
        </body></html>
        """
        doc = source_extraction.extract_document("https://blog.example/posts/attention", html)
        self.assertEqual(doc["canonical_link"], "https://arxiv.org/abs/2501.12345v2")
        self.assertEqual(doc["arxiv_id"], "2501.12345")
        self.assertEqual(doc["arxiv_version"], "v2")
        self.assertEqual(doc["author"], "Alice Smith; Bob Jones")
        self.assertEqual(doc["title_fingerprint"], "summary attention is all you need revisited")
        self.assertEqual(doc["primary_outbound_url"], "https://arxiv.org/pdf/2501.12345.pdf")

    def test_extract_document_rejects_homepage_canonical_and_ambiguous_outbound_papers(self):
        html = """
        <html><head>
          <title>Survey of Recent Reasoning Papers in AI</title>
          <link rel="canonical" href="https://blog.example/">
          <meta property="article:author" content="Carol Lee">
        </head><body>
          <article>
            <p>This survey compares two independent reasoning benchmarks and reproduces key benchmark metrics across models.</p>
            <p>First paper: <a href="https://arxiv.org/abs/2501.00001">Paper A</a>.</p>
            <p>Second paper: <a href="https://arxiv.org/abs/2501.00002">Paper B</a>.</p>
            <p>Private link ignored: <a href="http://127.0.0.1/internal">Original Paper</a>.</p>
          </article>
        </body></html>
        """
        doc = source_extraction.extract_document("https://blog.example/survey/reasoning", html)
        self.assertIsNone(doc["canonical_link"])
        self.assertIsNone(doc["primary_outbound_url"])
        self.assertIsNone(doc["arxiv_id"])
        self.assertEqual(doc["author"], "Carol Lee")

    def test_extract_document_accepts_explicit_non_arxiv_primary_source_and_ignores_generic_link(self):
        html = """
        <html><head><title>Deep Dive on Compiler Optimization Techniques</title></head>
        <body><article>
          <p>We review an extended technical paper covering register allocation and loop scheduling optimizations in modern compilers.</p>
          <p>See the <a href="https://research.example/papers/compilers-2026">Original Paper</a> for benchmarks.</p>
          <p>Also mentioned: <a href="https://news.example/story">Related note</a>.</p>
        </article></body></html>
        """
        doc = source_extraction.extract_document("https://digest.example/compilers", html)
        self.assertEqual(doc["primary_outbound_url"], "https://research.example/papers/compilers-2026")
        self.assertIsNone(doc["arxiv_id"])


class DuplicatesCoreTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.database = Path(self.tmpdir.name) / "holocron.sqlite3"
        app.initialize(self.database)
        self.now = "2026-12-31T08:00:00+00:00"

    def tearDown(self):
        self.tmpdir.cleanup()

    def _seed_item(self, conn, url, *, note="", title=None, arxiv_id=None, doi=None,
                   canonical_link=None, primary_outbound_url=None, author=None,
                   analyzed=False, primary_source=None):
        item_id, _ = source_links.ensure_source_item(conn, url, now=self.now, status="captured", match_work_identity=False)
        conn.execute(
            "INSERT INTO captures (item_id, original_url, note, captured_at) VALUES (?, ?, ?, ?)",
            (item_id, url, note, self.now),
        )
        conn.execute(
            "INSERT INTO jobs (item_id, status, created_at, acquisition_scope) VALUES (?, 'waiting', ?, 'personal')",
            (item_id, self.now),
        )
        vid = None
        if title:
            vid = conn.execute(
                "INSERT INTO source_versions (item_id, title, publisher, observed_at, fingerprint, extraction_version) "
                "VALUES (?, ?, 'Example', ?, ?, 'html-v1')",
                (item_id, title, self.now, f"fp-{item_id}"),
            ).lastrowid
            conn.execute(
                "INSERT INTO passages (version_id, ordinal, text) VALUES (?, 1, ?)",
                (vid, f"Substantial retained content for {title} across benchmark experiments."),
            )
            conn.execute("UPDATE source_items SET status='waiting_for_inference' WHERE id=?", (item_id,))
        duplicates.record_identity_keys(
            conn, item_id, version_id=vid,
            arxiv_id=arxiv_id, doi=doi, canonical_link=canonical_link,
            title=title, primary_outbound_url=primary_outbound_url, author=author,
        )
        if analyzed and vid is not None:
            import json
            ps_json = json.dumps(primary_source) if primary_source else None
            aid = conn.execute(
                "INSERT INTO analyses (version_id, brief_summary, detailed_summary, model, prompt_version, created_at, primary_source_json) "
                "VALUES (?, 'Brief', 'Detail', 'fixture', 'analysis-v4', ?, ?)",
                (vid, self.now, ps_json),
            ).lastrowid
            conn.execute(
                "INSERT INTO proposals (analysis_id, topic, body, claims, findings, status) VALUES (?, 'Systems', 'Claim', '[]', '[]', 'pending')",
                (aid,),
            )
            conn.execute("UPDATE source_items SET status='proposed' WHERE id=?", (item_id,))
            conn.execute("UPDATE jobs SET status='proposed' WHERE item_id=?", (item_id,))
        return item_id, vid

    def test_title_similarity_and_authors_match(self):
        fp_a = duplicates.title_fingerprint("Scaling Sparse Mixture of Experts Models Efficiently")
        fp_b = duplicates.title_fingerprint("Scaling Sparse Mixture of Experts Models Efficiently v2")
        self.assertGreaterEqual(duplicates.title_similarity(fp_a, fp_b), 0.85)
        self.assertEqual(duplicates.title_similarity(fp_a, fp_a), 1.0)
        self.assertLess(
            duplicates.title_similarity(fp_a, duplicates.title_fingerprint("Database Indexing With Learned Trees Today")),
            0.5,
        )
        self.assertTrue(duplicates.authors_match("Alice Smith; Bob Jones", "Smith, A.; Carol Lee"))
        self.assertFalse(duplicates.authors_match("Alice Smith", "Dana Wright"))

    def test_deterministic_arxiv_auto_converges_and_split_prevents_reconvergence(self):
        with db.connect(self.database) as conn:
            conn.execute("BEGIN IMMEDIATE")
            primary, _ = self._seed_item(
                conn, "https://arxiv.org/abs/2501.99999",
                title="Durable Checkpoints for Distributed Agents", arxiv_id="2501.99999", analyzed=True,
            )
            secondary, _ = self._seed_item(
                conn, "https://mirror.example/papers/durable-checkpoints",
                title="Mirror Copy of Durable Checkpoints", arxiv_id="2501.99999",
            )
            outcome = duplicates.evaluate_duplicates(conn, secondary, now=self.now)
            self.assertIsNotNone(outcome)
            self.assertEqual(outcome.outcome, "auto_converged_self")
            self.assertEqual(outcome.primary_id, primary)
            self.assertEqual(outcome.secondary_id, secondary)
            self.assertTrue(source_links.is_resolved(conn, secondary))
            self.assertEqual(source_links.active_origin_relation(conn, secondary), (primary, "duplicate_convergence"))

            # Undo / Split restores secondary and marks pair dismissed
            restored_primary = duplicates.split_duplicate(conn, secondary, now=self.now)
            self.assertEqual(restored_primary, primary)
            self.assertFalse(source_links.is_resolved(conn, secondary))
            self.assertEqual(
                conn.execute("SELECT status FROM source_items WHERE id=?", (secondary,)).fetchone()[0],
                "waiting_for_inference",
            )
            # Re-evaluating must NOT immediately re-auto-converge the split pair
            self.assertIsNone(duplicates.evaluate_duplicates(conn, secondary, now=self.now))

    def test_owner_state_and_both_analyzed_defer_to_pending_candidate(self):
        cases = ("note", "rating", "topic", "wiki", "both_analyzed")
        for kind in cases:
            with self.subTest(kind=kind):
                with tempfile.TemporaryDirectory() as td:
                    path = Path(td) / "test.sqlite3"
                    app.initialize(path)
                    with db.connect(path) as conn:
                        conn.execute("BEGIN IMMEDIATE")
                        primary, _ = self._seed_item(
                            conn, "https://arxiv.org/abs/2501.11111",
                            title="Formal Reasoning With Search Verification", arxiv_id="2501.11111",
                            analyzed=True,
                        )
                        secondary, svid = self._seed_item(
                            conn, "https://mirror.example/reasoning-search",
                            title="Formal Reasoning With Search Verification", arxiv_id="2501.11111",
                            note="My private observation" if kind == "note" else "",
                            analyzed=(kind == "both_analyzed"),
                        )
                        if kind == "rating":
                            conn.execute(
                                "INSERT INTO rating_corrections (item_id, dimension, score, note, corrected_at) "
                                "VALUES (?, 'quality', 5, 'Strong', ?)",
                                (secondary, self.now),
                            )
                        elif kind == "topic":
                            conn.execute("INSERT INTO topic_choices (item_id, topic) VALUES (?, 'My Topic')", (secondary,))
                        elif kind == "wiki":
                            import json
                            pid = conn.execute(
                                "INSERT INTO analyses (version_id, brief_summary, detailed_summary, model, prompt_version, created_at) "
                                "VALUES (?, 'B', 'D', 'fixture', 'analysis-v4', ?)", (svid, self.now),
                            ).lastrowid
                            prop_id = conn.execute(
                                "INSERT INTO proposals (analysis_id, topic, body, claims, findings, status) "
                                "VALUES (?, 'Systems', 'Claim', '[]', '[]', 'accept')", (pid,),
                            ).lastrowid
                            page_id = conn.execute("INSERT INTO knowledge_pages (topic) VALUES ('Systems')").lastrowid
                            conn.execute(
                                "INSERT INTO page_versions (page_id, body, citations, human_edited, proposal_id, created_at) "
                                "VALUES (?, 'Text', ?, 0, ?, ?)",
                                (page_id, json.dumps([{"text": "Claim", "version": svid, "passage": 1}]), prop_id, self.now),
                            )
                        outcome = duplicates.evaluate_duplicates(conn, secondary, now=self.now)
                        self.assertIsNotNone(outcome)
                        self.assertEqual(outcome.outcome, "pending_candidate")
                        self.assertFalse(source_links.is_resolved(conn, secondary))

    def test_medium_confidence_and_undone_intermediary_and_arxiv_discovery_rules(self):
        with db.connect(self.database) as conn:
            conn.execute("BEGIN IMMEDIATE")
            # Shared primary outbound URL -> medium pending candidate
            a, _ = self._seed_item(
                conn, "https://blog-a.example/post",
                title="Blog A Review of Distributed Memory Systems",
                primary_outbound_url="https://arxiv.org/abs/2502.12345",
            )
            b, _ = self._seed_item(
                conn, "https://blog-b.example/post",
                title="Blog B Commentary on Agent Architectures",
                primary_outbound_url="https://arxiv.org/abs/2502.12345",
            )
            out = duplicates.evaluate_duplicates(conn, b, now=self.now)
            self.assertEqual(out.outcome, "pending_candidate")
            self.assertEqual(out.confidence, "medium")

            # Undone intermediary edge suppresses matching for that pair
            conn.execute(
                "INSERT INTO source_associations (origin_item_id, target_item_id, relation, note, created_at) "
                "VALUES (?, ?, ?, '', ?)",
                (b, a, source_links.UNDONE_INTERMEDIARY_RELATION, self.now),
            )
            conn.execute("DELETE FROM duplicate_candidates")
            self.assertIsNone(duplicates.evaluate_duplicates(conn, b, now=self.now))

            # Two official arXiv discovery items never match each other
            ds = conn.execute(
                "INSERT INTO discovery_sources (name, url, terms_url, kind, interval, keywords, approved_at, next_poll) "
                "VALUES ('arXiv cs.AI', 'https://rss.arxiv.org/atom/cs.AI', 'https://info.arxiv.org/', 'arxiv', 86400, '', ?, ?)",
                (self.now, self.now),
            ).lastrowid
            x, _ = self._seed_item(conn, "https://arxiv.org/abs/2503.00001v1", title="Discovery Paper Version One", arxiv_id="2503.00001")
            y, _ = self._seed_item(conn, "https://arxiv.org/abs/2503.00001v2", title="Discovery Paper Version Two", arxiv_id="2503.00001")
            for idx, item in enumerate((x, y), 1):
                conn.execute(
                    "INSERT INTO discoveries (source_id, native_id, item_id, title, excerpt, author, observed_at, relevance, novelty) "
                    "VALUES (?, ?, ?, 'T', 'E', 'A', ?, 'R', 'N')",
                    (ds, f"nid-{idx}", item, self.now),
                )
            self.assertIsNone(duplicates.evaluate_duplicates(conn, y, now=self.now))

    def test_schema_upgrade_from_pre_108_database(self):
        with tempfile.TemporaryDirectory() as td:
            legacy = Path(td) / "legacy.sqlite3"
            with sqlite3.connect(legacy) as conn:
                conn.executescript(
                    "CREATE TABLE source_items (id INTEGER PRIMARY KEY, canonical_url TEXT NOT NULL UNIQUE, "
                    "original_url TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'captured', created_at TEXT NOT NULL);"
                    "CREATE TABLE source_versions (id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL, title TEXT NOT NULL, "
                    "publisher TEXT NOT NULL, published_at TEXT, observed_at TEXT NOT NULL, fingerprint TEXT NOT NULL, "
                    "extraction_version TEXT NOT NULL, UNIQUE(item_id, fingerprint));"
                    "INSERT INTO source_items (id, canonical_url, original_url, created_at) "
                    "VALUES (1, 'https://example.com/a', 'https://example.com/a', '2026-12-01T00:00:00Z');"
                )
            app.initialize(legacy)
            with db.connect(legacy) as conn:
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertIn("duplicate_candidates", tables)
                self.assertIn("duplicate_convergences", tables)
                item_cols = {r[1] for r in conn.execute("PRAGMA table_info(source_items)")}
                for col in ("canonical_link", "title_fingerprint", "primary_outbound_url", "author"):
                    self.assertIn(col, item_cols)
                ver_cols = {r[1] for r in conn.execute("PRAGMA table_info(source_versions)")}
                for col in ("canonical_link", "title_fingerprint", "primary_outbound_url", "author"):
                    self.assertIn(col, ver_cols)


class DuplicatesWorkerAndHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.database = Path(self.tmpdir.name) / "holocron.sqlite3"
        self.password = "dup-test-pw"
        self._start_server()

    def tearDown(self):
        self._stop_server()
        self.tmpdir.cleanup()

    def _start_server(self):
        self.server = app.create_server("127.0.0.1", 0, self.database, self.password)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.csrf = self.server.csrf_token

    def _stop_server(self):
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()

    def _restart_server(self):
        self._stop_server()
        self._start_server()

    def _auth_header(self):
        token = base64.b64encode(f"owner:{self.password}".encode()).decode()
        return f"Basic {token}"

    def _get(self, path, *, auth=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            headers = {"Authorization": self._auth_header()} if auth else {}
            conn.request("GET", path, headers=headers)
            resp = conn.getresponse()
            body = resp.read().decode("utf-8", errors="replace")
            return resp.status, dict(resp.getheaders()), body
        finally:
            conn.close()

    def _post(self, path, fields=None, *, auth=True, csrf=True, origin=None, accept=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            data = dict(fields or {})
            if csrf and "csrf_token" not in data:
                data["csrf_token"] = self.csrf
            encoded = urlencode(data).encode("utf-8")
            headers = {
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": origin if origin is not None else f"http://127.0.0.1:{self.port}",
                "Content-Length": str(len(encoded)),
            }
            if auth:
                headers["Authorization"] = self._auth_header()
            if accept:
                headers["Accept"] = accept
            conn.request("POST", path, body=encoded, headers=headers)
            resp = conn.getresponse()
            body = resp.read().decode("utf-8", errors="replace")
            return resp.status, dict(resp.getheaders()), body
        finally:
            conn.close()

    def test_worker_auto_converges_arxiv_doi_canonical_and_high_title_author_and_skips_duplicate_analysis(self):
        cases = [
            (
                "arxiv_id",
                {"title": "Scaling Agent Memory Systems", "publisher": "arXiv", "arxiv_id": "2504.10001", "text": "Primary arXiv paper text on scalable agent memory with full benchmark evaluation results."},
                {"title": "Mirror: Scaling Agent Memory Systems", "publisher": "Mirror", "arxiv_id": "2504.10001", "text": "Mirror copy of the same arXiv paper text on scalable agent memory with identical claims."},
                "https://arxiv.org/abs/2504.10001",
                "https://mirror.example/agent-memory-copy",
            ),
            (
                "doi",
                {"title": "Verifiable Retrieval Pipelines", "publisher": "Journal", "doi": "10.1234/vrp.2026", "text": "Original journal article discussing verifiable retrieval pipelines and citation checks."},
                {"title": "Preprint: Verifiable Retrieval Pipelines", "publisher": "Preprint", "doi": "10.1234/VRP.2026", "text": "Preprint copy of verifiable retrieval pipelines with identical empirical evaluation."},
                "https://journal.example/vrp",
                "https://preprint.example/vrp-copy",
            ),
            (
                "canonical_link",
                {"title": "Zero Copy Indexing Explained", "publisher": "Origin", "text": "Original technical essay explaining zero copy indexing for embedded analytical databases."},
                {"title": "Syndicated: Zero Copy Indexing", "publisher": "Syndicate", "canonical_link": "https://origin.example/zero-copy", "text": "Syndicated copy of the technical essay explaining zero copy indexing for databases."},
                "https://origin.example/zero-copy",
                "https://syndicate.example/repost/zero-copy",
            ),
            (
                "high_title_author",
                {"title": "Structured Memory Compression for Long Horizon Agents", "publisher": "Lab A", "author": "Elena Vance; Marcus Cole", "text": "Detailed research report on structured memory compression techniques for long horizon agents."},
                {"title": "Structured Memory Compression for Long Horizon Agents", "publisher": "Lab B", "author": "Vance, Elena", "text": "Second host copy of the structured memory compression study for long horizon agents."},
                "https://lab-a.example/memory-compression",
                "https://lab-b.example/papers/memory-compression",
            ),
        ]
        for name, doc_a, doc_b, url_a, url_b in cases:
            with self.subTest(case=name):
                with tempfile.TemporaryDirectory() as td:
                    path = Path(td) / "dup.sqlite3"
                    app.initialize(path)
                    id_a = app.capture(path, url_a, "")
                    id_b = app.capture(path, url_b, "")
                    calls = []

                    def fake_fetch(url, _a=doc_a, _b=doc_b, _ua=url_a):
                        return dict(_a) if url == _ua else dict(_b)

                    def fake_analyze(payload):
                        calls.append(payload["url"])
                        return _valid_analysis(claim=f"Claim for {payload['title']}.")

                    self.assertEqual(process_next(path, fetcher=fake_fetch, analyzer=fake_analyze), "proposed")
                    self.assertEqual(process_next(path, fetcher=fake_fetch, analyzer=fake_analyze), "resolved")
                    # Redundant analysis MUST be skipped on auto-converged duplicate
                    self.assertEqual(len(calls), 1)
                    with db.connect(path) as conn:
                        self.assertEqual(source_links.active_origin_relation(conn, id_b), (id_a, "duplicate_convergence"))
                        self.assertEqual(
                            conn.execute("SELECT COUNT(*) FROM captures WHERE item_id IN (?, ?)", (id_a, id_b)).fetchone()[0],
                            2,
                        )
                        conv = duplicates.convergence_for_secondary(conn, id_b)
                        self.assertIsNotNone(conv)
                        self.assertEqual(conv["mode"], "auto")
                        self.assertEqual(conv["primary_id"], id_a)

    def test_http_merge_excludes_from_library_today_search_compilation_and_undo_restores(self):
        # Capture two papers with same DOI where secondary has a personal note -> pending suggestion!
        url_a = "https://arxiv.org/abs/2505.20001"
        url_b = "https://summary.example/distributed-consensus-review"
        id_a = app.capture(self.database, url_a, "Primary note alpha")
        id_b = app.capture(self.database, url_b, "SECONDARY-PRIVATE-NOTE")

        def fetcher(url):
            if url == url_a:
                return {
                    "title": "Primary Consensus Paper Alpha",
                    "publisher": "arXiv",
                    "arxiv_id": "2505.20001",
                    "text": "Primary paper about Byzantine consensus checkpoints and fault tolerance across nodes.",
                }
            return {
                "title": "Duplicate Consensus Copy Beta",
                "publisher": "Summary Site",
                "arxiv_id": "2505.20001",
                "text": "Duplicate copy describing Byzantine consensus checkpoints and fault tolerance details.",
            }

        def analyzer(payload):
            return _valid_analysis(topic="Consensus", claim=f"Finding from {payload['title']}.")

        self.assertEqual(process_next(self.database, fetcher=fetcher, analyzer=analyzer), "proposed")
        self.assertEqual(process_next(self.database, fetcher=fetcher, analyzer=analyzer), "proposed")

        with db.connect(self.database) as conn:
            pending = duplicates.pending_all(conn)
            self.assertEqual(len(pending), 1)
            cand_id = pending[0]["id"]
            self.assertEqual(pending[0]["primary_id"], id_a)
            self.assertEqual(pending[0]["secondary_id"], id_b)
            # Both items contribute to wiki compilation before merge
            before_inputs = compilation.inputs(conn, "Consensus")
            self.assertIsNotNone(before_inputs)

        # Pending banner visible on BOTH item pages, Home/Needs Fix, and Review
        for path in (f"/items/{id_a}", f"/items/{id_b}", "/", "/?status=blocked", "/review"):
            status, _, doc = self._get(path)
            self.assertEqual(status, 200)
            self.assertIn("Merge into primary", doc)
            self.assertIn("Swap primary &amp; merge", doc)
            self.assertIn("Keep both separate", doc)

        # Seed a Today reading selection that includes id_b before merging
        with db.connect(self.database) as conn:
            conn.execute("BEGIN IMMEDIATE")
            reading.current(conn)
            sec_in_today_before = conn.execute(
                "SELECT 1 FROM reading_selection_items rsi JOIN reading_selections rs ON rs.id = rsi.selection_id "
                "WHERE rs.superseded_at IS NULL AND rsi.item_id = ?",
                (id_b,),
            ).fetchone()
            self.assertIsNotNone(sec_in_today_before)

        # Click Merge into primary
        status, headers, _ = self._post(
            f"/duplicates/{cand_id}/decide",
            {"action": "merge", "return_to": "/review"},
        )
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], f"/items/{id_a}")

        # Restart server and verify persistence and non-destructive retention
        self._restart_server()

        _, _, pri_doc = self._get(f"/items/{id_a}")
        self.assertIn(f"Converged with <a href=\"/items/{id_b}\">", pri_doc)
        self.assertIn("Undo / Split", pri_doc)
        self.assertIn("SECONDARY-PRIVATE-NOTE", pri_doc)

        _, _, sec_doc = self._get(f"/items/{id_b}")
        self.assertIn(f"Converged with #{id_a}", sec_doc)
        self.assertIn("Undo / Split", sec_doc)
        self.assertIn("SECONDARY-PRIVATE-NOTE", sec_doc)

        # Excluded from active Library, Search-primary, Today, and Wiki compilation
        _, _, lib_doc = self._get("/library")
        self.assertIn(f'href="/items/{id_a}"', lib_doc)
        self.assertNotIn(f'data-item-id="{id_b}"', lib_doc)

        with db.connect(self.database) as conn:
            hits = retrieval.search(conn, "Duplicate Consensus Copy Beta", scope="sources")
            self.assertEqual([h["item_id"] for h in hits["sources"]], [])
            # Wiki compilation now has only 1 active item -> None
            self.assertIsNone(compilation.inputs(conn, "Consensus"))
            # Today rebuild drops converged duplicate
            today_sel = reading.current(conn)
            today_ids = [item["item_id"] for item in today_sel["items"]]
            self.assertNotIn(id_b, today_ids)
            # Non-destructive check: source_items, captures, versions, analyses remain intact
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_items WHERE id=?", (id_b,)).fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM captures WHERE item_id=?", (id_b,)).fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_versions WHERE item_id=?", (id_b,)).fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM analyses a JOIN source_versions v ON v.id=a.version_id WHERE v.item_id=?", (id_b,)).fetchone()[0], 1)

        # Undo / Split restores secondary cleanly and keeps it dismissed from auto-reconvergence
        status, headers, _ = self._post(f"/items/{id_b}/split", {"return_to": f"/items/{id_b}"})
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], f"/items/{id_b}")

        _, _, lib_after = self._get("/library")
        self.assertIn(f'data-item-id="{id_b}"', lib_after)
        with db.connect(self.database) as conn:
            self.assertEqual(conn.execute("SELECT status FROM source_items WHERE id=?", (id_b,)).fetchone()[0], "proposed")
            self.assertEqual(
                conn.execute(
                    "SELECT status FROM duplicate_candidates WHERE item_a_id=? AND item_b_id=?",
                    (min(id_a, id_b), max(id_a, id_b)),
                ).fetchone()[0],
                "dismissed",
            )
            self.assertIsNone(duplicates.evaluate_duplicates(conn, id_b, now="2026-12-31T09:00:00+00:00"))

    def test_swap_primary_dismiss_analysis_primary_source_and_security_guards(self):
        # Test Swap primary & merge + Keep both separate + analysis primary_source signal
        url_a = "https://site-a.example/article"
        url_b = "https://site-b.example/original"
        id_a = app.capture(self.database, url_a, "")
        id_b = app.capture(self.database, url_b, "")

        def fetcher(url):
            if url == url_a:
                return {
                    "title": "A Summary of Graph Compression",
                    "publisher": "Site A",
                    "outbound_links": [url_b],
                    "text": "Summary article discussing graph compression algorithms from an external research paper.",
                }
            return {
                "title": "Graph Compression Original Paper",
                "publisher": "Site B",
                "text": "Original research paper introducing linear-time graph compression benchmarks and proofs.",
            }

        def analyzer(payload):
            ps = None
            if payload["url"] == url_a:
                ps = {
                    "is_secondary_summary": True,
                    "url": url_b,
                    "confidence": "high",
                    "reason": "Summarizes the linked original paper.",
                }
            return _valid_analysis(claim=f"Result for {payload['title']}.", primary_source=ps)

        self.assertEqual(process_next(self.database, fetcher=fetcher, analyzer=analyzer), "proposed")
        self.assertEqual(process_next(self.database, fetcher=fetcher, analyzer=analyzer), "proposed")

        with db.connect(self.database) as conn:
            cand = duplicates.pending_all(conn)[0]
            cand_id = cand["id"]
            self.assertEqual(cand["primary_id"], id_b)
            self.assertEqual(cand["secondary_id"], id_a)

        # Auth and CSRF enforcement
        self.assertEqual(self._post(f"/duplicates/{cand_id}/decide", {"action": "dismiss"}, auth=False)[0], 401)
        self.assertEqual(self._post(f"/duplicates/{cand_id}/decide", {"action": "dismiss"}, csrf=False)[0], 403)
        self.assertEqual(
            self._post(f"/duplicates/{cand_id}/decide", {"action": "dismiss"}, origin="https://evil.example")[0],
            403,
        )
        self.assertEqual(self._post(f"/items/{id_a}/split", {}, auth=False)[0], 401)
        self.assertEqual(self._post(f"/items/{id_a}/split", {}, csrf=False)[0], 403)

        # Active worker lease rejects merge safely
        future_lease = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
        with db.connect(self.database) as conn:
            conn.execute("UPDATE jobs SET status='running', lease_until=? WHERE item_id=?", (future_lease, id_a))
        st, _, err_body = self._post(
            f"/duplicates/{cand_id}/decide",
            {"action": "merge"},
            accept="application/json",
        )
        self.assertEqual(st, 400)
        self.assertIn("active running worker lease", err_body)
        with db.connect(self.database) as conn:
            conn.execute("UPDATE jobs SET status='proposed', lease_until=NULL WHERE item_id=?", (id_a,))

        # Swap primary & merge: id_a becomes primary, id_b becomes converged secondary
        st, headers, _ = self._post(f"/duplicates/{cand_id}/decide", {"action": "swap_merge"})
        self.assertEqual(st, 303)
        self.assertEqual(headers["Location"], f"/items/{id_a}")
        with db.connect(self.database) as conn:
            self.assertEqual(source_links.active_origin_relation(conn, id_b), (id_a, "duplicate_convergence"))
            # Cycle attempt (id_a -> id_b when id_b -> id_a) must raise ValueError
            with self.assertRaisesRegex(ValueError, "circular reference"):
                duplicates.converge_duplicate(
                    conn, id_a, id_b,
                    mode="manual", confidence="high", reason="cycle test",
                    now="2026-12-31T09:00:00+00:00",
                )

        # Active lease rejects Undo / Split safely
        with db.connect(self.database) as conn:
            conn.execute("UPDATE jobs SET status='running', lease_until=? WHERE item_id=?", (future_lease, id_a))
        st, _, err_body = self._post(f"/items/{id_b}/split", {}, accept="application/json")
        self.assertEqual(st, 400)
        self.assertIn("active running worker lease", err_body)

        # Keep both separate suppresses repeat prompts across restart
        url_c = "https://blog-c.example/notes"
        url_d = "https://blog-d.example/notes"
        id_c = app.capture(self.database, url_c, "")
        id_d = app.capture(self.database, url_d, "")
        with db.connect(self.database) as conn:
            conn.execute("BEGIN IMMEDIATE")
            duplicates.record_identity_keys(
                conn, id_c, title="Distributed Cache Invalidation Strategies Explained",
                primary_outbound_url="https://arxiv.org/abs/2506.00001",
            )
            duplicates.record_identity_keys(
                conn, id_d, title="Commentary on Distributed Cache Invalidation",
                primary_outbound_url="https://arxiv.org/abs/2506.00001",
            )
            out = duplicates.evaluate_duplicates(conn, id_d, now="2026-12-31T09:00:00+00:00")
            self.assertEqual(out.outcome, "pending_candidate")
            dismiss_id = out.candidate_id
        st, headers, _ = self._post(
            f"/duplicates/{dismiss_id}/decide",
            {"action": "dismiss", "return_to": "/review"},
        )
        self.assertEqual(st, 303)
        self.assertEqual(headers["Location"], "/review")
        self._restart_server()
        with db.connect(self.database) as conn:
            self.assertIsNone(duplicates.evaluate_duplicates(conn, id_d, now="2026-12-31T09:05:00+00:00"))
            self.assertEqual(duplicates.pending_all(conn), [])


if __name__ == "__main__":
    unittest.main()

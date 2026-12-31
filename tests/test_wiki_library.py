"""Comprehensive tests for domain_grouping (#103/#105) and Wiki Prism Library (#103)."""
from __future__ import annotations

import base64
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from holocron import app, db, domain_grouping, library_ui, priorities, workspace
from holocron.pagination import PAGE_SIZE
from holocron.worker import process_next


def _seed_item(
    conn,
    idx: int,
    *,
    title: str,
    url: str | None = None,
    topic: str = "",
    item_status: str = "proposed",
    job_status: str = "proposed",
    publisher: str = "Example Press",
    brief_summary: str = "",
    note: str = "",
    rating_score: int | None = None,
    correction_score: int | None = None,
    created_at: str | None = None,
) -> int:
    stamp = created_at or (datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=idx)).isoformat()
    item_url = url or f"https://host{idx % 5}.example.com/article-{idx}"
    cur = conn.execute(
        "INSERT INTO source_items(canonical_url, original_url, status, created_at) VALUES (?,?,?,?)",
        (item_url, item_url, item_status, stamp),
    )
    item_id = cur.lastrowid
    conn.execute(
        "INSERT INTO captures(item_id, original_url, note, provenance, captured_at) VALUES (?,?,?,?,?)",
        (item_id, item_url, note, "manual capture", stamp),
    )
    conn.execute(
        "INSERT INTO jobs(item_id, status, created_at) VALUES (?,?,?)",
        (item_id, job_status, stamp),
    )
    if item_status in ("proposed", "analyzing", "waiting_for_inference") or topic or brief_summary:
        vcur = conn.execute(
            "INSERT INTO source_versions(item_id, title, publisher, observed_at, fingerprint, extraction_version, coverage) "
            "VALUES (?,?,?,?,?,?,?)",
            (item_id, title, publisher, stamp, f"fp-{item_id}", "test-v1", "full"),
        )
        vid = vcur.lastrowid
        conn.execute(
            "INSERT INTO passages(version_id, ordinal, text) VALUES (?,?,?)",
            (vid, 0, f"{title} retained passage body."),
        )
        acur = conn.execute(
            "INSERT INTO analyses(version_id, brief_summary, detailed_summary, model, prompt_version, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (vid, brief_summary or f"Brief for {title}", f"Detail for {title}", "test-model", "v1", stamp),
        )
        aid = acur.lastrowid
        if topic:
            conn.execute(
                "INSERT INTO proposals(analysis_id, topic, body, claims, findings, status) VALUES (?,?,?,?,?,?)",
                (aid, topic, f"Proposal body for {title}", "[]", "[]", "pending"),
            )
    if rating_score is not None:
        conn.execute(
            "INSERT INTO rating_assessments(item_id, dimension, score, reason, evidence_json, fingerprint, computed_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (item_id, "quality", rating_score, "fixture", "[]", "fp", stamp),
        )
    if correction_score is not None:
        conn.execute(
            "INSERT INTO rating_corrections(item_id, dimension, score, note, corrected_at) VALUES (?,?,?,?,?)",
            (item_id, "quality", correction_score, "owner override", stamp),
        )
    return item_id


class DomainGroupingTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "grouping.sqlite3"
        app.initialize(self.database)

    def test_flat_topic_fallback_when_no_active_priorities(self):
        with db.connect(self.database) as conn:
            # Add an archived priority — must be ignored!
            pid = priorities.create(conn, "interest", "AI Research", "LLM safety")
            priorities.archive(conn, pid)
            _seed_item(conn, 1, title="Transformer Paper", topic="AI Safety")
            _seed_item(conn, 2, title="Kernel Note", topic="Linux Kernel")
            _seed_item(conn, 3, title="Raw Capture", topic="", item_status="captured", job_status="waiting")
            grouping = domain_grouping.build_grouping(conn)

        self.assertFalse(grouping.has_active_priorities)
        self.assertEqual(grouping.active_priority_count, 0)
        self.assertEqual(grouping.domains, ())
        self.assertEqual(grouping.total_items, 3)
        self.assertEqual([t.name for t in grouping.topics], ["AI Safety", "Linux Kernel", "Untopiced"])
        self.assertEqual(sum(t.item_count for t in grouping.topics), 3)

    def test_priority_domain_grouping_with_acronyms_unassigned_and_provenance(self):
        with db.connect(self.database) as conn:
            priorities.create(conn, "interest", "AI Research", "Agents, evals, and interpretability")
            priorities.create(conn, "project", "Cybersecurity Defense", "Vulnerability triage and zero trust")
            _seed_item(conn, 1, title="Agent Eval Benchmark", topic="AI Agents", note="PRIVATE_CRYPTO_NOTE")
            _seed_item(conn, 2, title="Interpretability Circuits", topic="AI Agents")
            _seed_item(conn, 3, title="KEV Patch Guidance", topic="Zero Trust Security")
            _seed_item(conn, 4, title="Sourdough Hydration", topic="Bread Baking")
            _seed_item(conn, 5, title="Untopiced AI eval note", url="https://host5.example.com/ai-eval-note", topic="", item_status="captured", job_status="waiting", brief_summary="AI eval summary")
            _seed_item(conn, 6, title="Untopiced Gardening", topic="", item_status="captured", job_status="waiting", note="AI Research SECRET")
            # Converged duplicate must be excluded.
            _seed_item(conn, 7, title="Duplicate Agent Paper", topic="AI Agents")
            conn.execute(
                "INSERT INTO source_associations(origin_item_id, target_item_id, relation, note, created_at) "
                "VALUES (7, 1, 'duplicate_convergence', 'dup', '2026-01-02T00:00:00+00:00')"
            )
            grouping = domain_grouping.build_grouping(conn)

        self.assertTrue(grouping.has_active_priorities)
        self.assertEqual(grouping.total_items, 6)
        self.assertEqual(sum(d.item_count for d in grouping.domains), 6)
        for d in grouping.domains:
            self.assertEqual(sum(t.item_count for t in d.topics), d.item_count)

        ai = grouping.find_domain("ai-research")
        self.assertIsNotNone(ai)
        self.assertFalse(ai.is_unassigned)
        self.assertEqual(ai.item_count, 3)  # 2 in AI Agents + 1 untopiced AI eval note
        self.assertEqual(ai.matched_priority.title, "AI Research")
        ai_agents = grouping.find_topic("AI Agents", domain_slug="ai-research")
        self.assertIsNotNone(ai_agents)
        self.assertIn("ai", ai_agents.reason.casefold())
        self.assertNotIn("PRIVATE_CRYPTO_NOTE", json.dumps(grouping.to_dict(include_item_ids=True)))

        sec = grouping.find_domain("cybersecurity-defense")
        self.assertIsNotNone(sec)
        self.assertEqual(sec.item_count, 1)

        unassigned = grouping.find_domain(domain_grouping.UNASSIGNED_DOMAIN_SLUG)
        self.assertIsNotNone(unassigned)
        self.assertTrue(unassigned.is_unassigned)
        self.assertEqual(unassigned.label, "Unassigned / Other")
        self.assertEqual(unassigned.item_count, 2)  # Bread Baking + Untopiced Gardening (private note ignored!)
        self.assertEqual(grouping.item_domain[6], domain_grouping.UNASSIGNED_DOMAIN_SLUG)

        # Deterministic across runs.
        with db.connect(self.database) as conn:
            grouping2 = domain_grouping.build_grouping(conn)
        self.assertEqual(
            grouping.to_dict(include_item_ids=True),
            grouping2.to_dict(include_item_ids=True),
        )

    def test_slug_collision_disambiguation(self):
        grouping = domain_grouping.group_items(
            [
                {"id": 1, "kind": "interest", "title": "C / Systems", "description": ""},
                {"id": 2, "kind": "project", "title": "C-Systems", "description": ""},
            ],
            [
                {"id": 10, "status_key": "ready", "title": "Alpha", "host": "a.com"},
                {"id": 11, "status_key": "ready", "title": "Beta", "host": "b.com"},
            ],
            {10: "Foo/Bar", 11: "Foo Bar"},
        )
        topic_slugs = [t.slug for t in grouping.topics]
        self.assertEqual(len(topic_slugs), len(set(topic_slugs)))
        domain_slugs = [d.slug for d in grouping.domains]
        self.assertEqual(len(domain_slugs), len(set(domain_slugs)))

    def test_determinism_across_pythonhashseed(self):
        script = (
            "import json; from holocron import domain_grouping; "
            "ps = [{'id': i, 'kind': 'interest', 'title': f'Domain {i} alpha beta', "
            "'description': 'gamma delta epsilon zeta eta theta'} for i in range(1, 5)]; "
            "items = [{'id': j, 'status_key': 'ready', 'title': f'Item {j} beta gamma delta', "
            "'host': 'ex.com', 'publisher': 'Pub', 'brief_summary': 'epsilon zeta'} for j in range(1, 40)]; "
            "topics = {j: f'Topic {j % 6}' for j in range(1, 40)}; "
            "g = domain_grouping.group_items(ps, items, topics); "
            "print(json.dumps(g.to_dict(include_item_ids=True), sort_keys=True))"
        )
        outputs = []
        for seed in ("1", "42", "99999"):
            env = dict(os.environ, PYTHONHASHSEED=seed, PYTHONPATH=".")
            proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True, env=env)
            outputs.append(proc.stdout.strip())
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(outputs[1], outputs[2])

    def test_citation_only_topic_choice_override_matches_schema(self):
        with db.connect(self.database) as conn:
            priorities.create(conn, "interest", "AI Research", "Agents")
            priorities.create(conn, "project", "Databases", "Storage internals")
            # Item 1 creates a proposal in AI Agents and publishes a page.
            iid1 = _seed_item(conn, 1, title="Agent Paper", topic="AI Agents")
            # Item 2 has NO proposal — only cited by page 1, with owner override to "Storage Internals".
            iid2 = _seed_item(conn, 2, title="B-Tree Note", topic="", item_status="proposed", job_status="proposed")
            vid2 = conn.execute("SELECT id FROM source_versions WHERE item_id=?", (iid2,)).fetchone()[0]
            aid1 = conn.execute("SELECT id FROM analyses LIMIT 1").fetchone()[0]
            pid1 = conn.execute("SELECT id FROM proposals WHERE analysis_id=?", (aid1,)).fetchone()[0]
            stamp = "2026-01-05T00:00:00+00:00"
            kp_id = conn.execute("INSERT INTO knowledge_pages(topic) VALUES ('AI Agents')").lastrowid
            conn.execute(
                "INSERT INTO page_versions(page_id, body, citations, human_edited, proposal_id, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (kp_id, "Synthesis body", json.dumps([{"version": vid2, "passage": 1, "text": "B-Tree"}]), 0, pid1, stamp),
            )
            conn.execute("INSERT INTO topic_choices(item_id, topic) VALUES (?,?)", (iid2, "Storage Internals"))
            grouping = domain_grouping.build_grouping(conn)
        self.assertEqual(grouping.item_topic[iid2], "Storage Internals")
        self.assertIn("Storage Internals", grouping.item_topics[iid2])
        self.assertEqual(grouping.item_domain[iid2], "databases")


class WikiLibraryHTTPTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "lib_http.sqlite3"
        self.password = "pw-lib-103"
        self.server = app.create_server("127.0.0.1", 0, self.database, self.password)
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

        with db.connect(self.database) as conn:
            priorities.create(conn, "interest", "AI Research", "Agents and safety")
            priorities.create(conn, "project", "Distributed Systems", "Consensus and replication")
            _seed_item(
                conn, 1,
                title="Zebra Agent Paper",
                url="https://zeta.example.com/zebra",
                topic="AI Safety",
                rating_score=2,
                correction_score=5,
                note="TOP_SECRET_LIBRARY_NOTE",
            )
            _seed_item(
                conn, 2,
                title="Alpha Consensus Guide",
                url="https://alpha.example.com/raft",
                topic="Raft Consensus",
                rating_score=3,
            )
            _seed_item(
                conn, 3,
                title="Middle Cooking Article",
                url="https://cook.example.com/pasta",
                topic="Culinary <script>alert(1)</script>",
                item_status="needs_owner_action",
                job_status="needs_owner_action",
                rating_score=4,
            )

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _get(self, path, *, auth=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            hdrs = {}
            if auth:
                token = base64.b64encode(f"owner:{self.password}".encode()).decode()
                hdrs["Authorization"] = f"Basic {token}"
            conn.request("GET", path, headers=hdrs)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read().decode("utf-8")
        finally:
            conn.close()

    def test_auth_csp_no_drawer_and_live_regions(self):
        self.assertEqual(self._get("/library", auth=False)[0], 401)
        st, hdrs, body = self._get("/library")
        self.assertEqual(st, 200)
        self.assertIn("script-src 'self'", hdrs.get("Content-Security-Policy", ""))
        self.assertNotIn("id=\"reader-overlay\"", body)
        self.assertNotIn("TOP_SECRET_LIBRARY_NOTE", body)
        self.assertNotIn("<script>alert(1)</script>", body)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", body)
        for region in ("library-count", "library-tree", "library-mob-folders", "library-results"):
            self.assertIn(f'data-live-region="{region}"', body)
        self.assertIn('data-live-route="library"', body)
        self.assertIn('href="/items/1"', body)
        self.assertIn('href="/map"', body)
        self.assertIn("View on map", body)
        self.assertIn("Unassigned / Other", body)

    def test_folder_filter_sort_rating_override_and_view_on_map_bridge(self):
        # Folder filter preserves domain in View on map link and excludes other domains.
        st, _, body = self._get("/library?domain=ai-research")
        self.assertEqual(st, 200)
        self.assertIn("Zebra Agent Paper", body)
        self.assertNotIn("Alpha Consensus Guide", body)
        self.assertIn('href="/map?domain=ai-research"', body)

        # Sorting by title asc puts Alpha before Zebra.
        _, _, asc_body = self._get("/library?sort=title&dir=asc")
        self.assertLess(asc_body.index("Alpha Consensus Guide"), asc_body.index("Zebra Agent Paper"))

        # Sorting by rating desc puts Zebra (owner override 5.0, overriding generated 2.0) first!
        _, _, rating_body = self._get("/library?sort=rating&dir=desc")
        self.assertIn("5.0", rating_body)
        self.assertLess(rating_body.index("Zebra Agent Paper"), rating_body.index("Middle Cooking Article"))

        # Status filter shows only blocked item.
        _, _, blocked_body = self._get("/library?status=blocked")
        self.assertIn("Middle Cooking Article", blocked_body)
        self.assertNotIn("Alpha Consensus Guide", blocked_body)

        # Malformed query parameters never 500.
        for bad in (
            "/library?domain=nonexistent&sort=DROP+TABLE&dir=sideways&status=bogus&scope=bogus&page=-5",
            "/library?topic=no-such-topic",
        ):
            status, _, _ = self._get(bad)
            self.assertEqual(status, 200, bad)

    def test_invalid_topic_in_valid_domain_does_not_widen_and_breadcrumbs_clean(self):
        _, _, bad_topic = self._get("/library?domain=ai-research&topic=does-not-exist")
        self.assertIn("Folder not found.", bad_topic)
        self.assertNotIn("Zebra Agent Paper", bad_topic)
        self.assertNotIn("Alpha Consensus Guide", bad_topic)
        self.assertIn("View all in AI Research", bad_topic)

        # Valid domain with no topic does not duplicate domain label in breadcrumb.
        _, _, domain_only = self._get("/library?domain=ai-research")
        crumb_html = domain_only.split('<nav class="wl-breadcrumb"', 1)[1].split("</nav>", 1)[0]
        self.assertEqual(crumb_html.count("AI Research"), 1)
        # Mobile folder badge shows selected folder count (1), not total library count (3).
        mob_html = domain_only.split('class="wl-mob-summary"', 1)[1].split("</summary>", 1)[0]
        self.assertIn('<span class="wl-count">1</span>', mob_html)

    def test_recent_asc_preserved_and_private_recovery_draft_excluded_and_filtered_label(self):
        # Add a private recovery draft note on blocked item 3 — must NEVER appear in /library HTML.
        with db.connect(self.database) as conn:
            conn.execute(
                "INSERT INTO recovery_drafts(item_id, target_url, title, attribution, coverage, source_text, note, updated_at, active) "
                "VALUES (3, 'https://cook.example.com/pasta', 'Pasta', '', 'excerpt', 'Pasta text', 'ULTRA_PRIVATE_DRAFT_NOTE_103', '2026-01-03T00:00:00+00:00', 1)"
            )
        _, _, body = self._get("/library?sort=recent&dir=asc&status=ready")
        self.assertNotIn("ULTRA_PRIVATE_DRAFT_NOTE_103", body)
        self.assertIn("Domains · totals", body)
        self.assertIn("sort=recent&amp;dir=asc", body)
        self.assertNotIn('class="inline-unblock-strip"', body)
        self.assertNotIn("data-su-card=", body)

    def test_live_state_version_tracks_priorities_ratings_and_topic_choices(self):
        from holocron.workspace_queries import live_state_version

        with db.connect(self.database) as conn:
            v0 = live_state_version(conn)
            pid = conn.execute("SELECT id FROM priorities LIMIT 1").fetchone()[0]
            priorities.update(conn, pid, "interest", "AI Research", "Updated priority description")
            v1 = live_state_version(conn)
            self.assertNotEqual(v0, v1)

            conn.execute(
                "INSERT OR REPLACE INTO rating_corrections(item_id, dimension, score, note, corrected_at) "
                "VALUES (2, 'quality', 5, 'bump', '2026-02-01T00:00:00+00:00')"
            )
            v2 = live_state_version(conn)
            self.assertNotEqual(v1, v2)

            conn.execute(
                "INSERT OR REPLACE INTO topic_choices(item_id, topic) VALUES (2, 'Renamed Topic')"
            )
            v3 = live_state_version(conn)
            self.assertNotEqual(v2, v3)


class WikiLibraryScaleTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "scale1000.sqlite3"
        app.initialize(self.database)

        topics = [
            "AI Safety", "AI Agents", "LLM Evaluation", "ML Systems",
            "Zero Trust", "Kubernetes Security", "Threat Intelligence", "CVE Triage",
            "Macroeconomics", "Monetary Policy", "Market Structure", "Trade Policy",
            "Distributed Consensus", "Database Internals", "Baking Sourdough", "History of Maps",
        ]
        with db.connect(self.database) as conn:
            priorities.create(conn, "interest", "AI Research", "LLM agents safety evals")
            priorities.create(conn, "project", "Cybersecurity", "Zero trust CVE threat security")
            priorities.create(conn, "goal", "Economics", "Monetary policy macroeconomics markets trade")
            priorities.create(conn, "question", "Database Systems", "Consensus database internals replication")
            base_dt = datetime(2026, 1, 1, tzinfo=timezone.utc)
            for i in range(1, 1001):
                topic = topics[(i - 1) % len(topics)]
                is_blocked = i % 20 == 0
                is_working = i % 15 == 0 and not is_blocked
                status = "needs_owner_action" if is_blocked else ("captured" if is_working else "proposed")
                j_status = "needs_owner_action" if is_blocked else ("waiting" if is_working else "proposed")
                _seed_item(
                    conn, i,
                    title=f"Synthetic Source {i:04d} — {topic}",
                    url=f"https://pub{i % 12}.example.com/doc-{i}",
                    topic=topic,
                    item_status=status,
                    job_status=j_status,
                    rating_score=((i % 5) + 1) if i % 2 == 0 else None,
                    created_at=(base_dt + timedelta(minutes=i)).isoformat(),
                )
            conn.commit()

    def test_1000_item_library_renders_under_one_second_with_sql_pagination(self):
        with db.connect(self.database) as conn:
            t0 = time.perf_counter()
            title, body = workspace.render(connection=conn, path="/library")
            html_out = workspace.page(title, body, "/library")
            elapsed = time.perf_counter() - t0

        self.assertLess(elapsed, 1.0, f"1,000-item /library took {elapsed:.3f}s (must be < 1.0s)")
        self.assertEqual(html_out.count('class="wl-row '), PAGE_SIZE)
        self.assertIn("1,000 items", html_out)
        self.assertIn("1–50", html_out)
        self.assertIn("Page <span class=\"wl-num\">1</span> of <span class=\"wl-num\">20</span>", html_out)
        self.assertIn("Unassigned / Other", html_out)
        # Disjoint SQL page 20 returns oldest 50 items.
        with db.connect(self.database) as conn:
            _, p20_body = workspace.render(connection=conn, path="/library?page=20")
        self.assertEqual(p20_body.count('class="wl-row '), PAGE_SIZE)
        self.assertIn("Synthetic Source 0001", p20_body)
        self.assertNotIn("Synthetic Source 1000", p20_body)

        # Sorting by title asc returns 0001 on page 1.
        with db.connect(self.database) as conn:
            _, sort_body = workspace.render(connection=conn, path="/library?sort=title&dir=asc")
        self.assertIn("Synthetic Source 0001", sort_body)
        self.assertNotIn("Synthetic Source 1000", sort_body)
        # Check domain filter with SQL pagination.
        with db.connect(self.database) as conn:
            items, total = library_ui.query_library_page(
                conn,
                item_ids=list(range(1, 701)),
                sort_key="rating",
                sort_dir="desc",
                limit=25,
                offset=0,
            )
        self.assertEqual(total, 700)
        self.assertEqual(len(items), 25)
        self.assertEqual(items[0]["rating"], 5.0)

        # Folder-scoped search across > PAGE_SIZE items: page 1 and page 2 are disjoint and reachable!
        with db.connect(self.database) as conn:
            _, s_p1 = workspace.render(connection=conn, path="/library?domain=ai-research&q=Synthetic&page=1")
            _, s_p2 = workspace.render(connection=conn, path="/library?domain=ai-research&q=Synthetic&page=2")
        p1_ids = set(re.findall(r'data-item-id="(\d+)"', s_p1))
        p2_ids = set(re.findall(r'data-item-id="(\d+)"', s_p2))
        self.assertEqual(len(p1_ids), PAGE_SIZE)
        self.assertEqual(len(p2_ids), PAGE_SIZE)
        self.assertEqual(p1_ids & p2_ids, set())

        # Passages inside a folder whose items are older than the global newest 50 must still appear!
        with db.connect(self.database) as conn:
            passages, p_total = library_ui._query_passages(
                conn,
                query="Synthetic Source 000",
                item_ids={1, 2, 3, 4, 5},
                limit=PAGE_SIZE,
                offset=0,
            )
        self.assertEqual(p_total, 5)
        self.assertEqual(len(passages), 5)
        print(f"\nBENCHMARK: 1,000-item /library render = {elapsed * 1000:.1f} ms")


if __name__ == "__main__":
    unittest.main()

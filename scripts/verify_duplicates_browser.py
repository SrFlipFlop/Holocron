#!/usr/bin/env python3
"""Deterministic desktop & mobile Playwright verification for Issue #108 duplicate detection."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from holocron import app, db, duplicates, source_links
from holocron.worker import process_next
from scripts.verify_browser import (
    VIEWPORTS,
    assert_layout_and_controls,
    attach_error_listeners,
    start_loopback_server,
    stop_loopback_server,
)


def _analyzer(payload):
    claim = f"Verified claim for {payload['title']}."
    return {
        "brief_summary": claim,
        "detailed_summary": f"Detailed explanation: {claim}",
        "takeaways": [{"kind": "claim", "text": claim}],
        "claims": [{"text": claim, "passage_id": 1}],
        "topic": "Agent Systems",
        "page_change": claim,
    }


def _seed(database: Path) -> dict[str, int]:
    app.initialize(database)
    # Pair 1: Auto-converged duplicate (deterministic arXiv ID, no owner state on secondary)
    p1_url = "https://arxiv.org/abs/2508.10801"
    s1_url = "https://mirror.example/paper-10801"
    p1 = app.capture(database, p1_url, "")
    s1 = app.capture(database, s1_url, "")

    def fetch_pair1(url):
        if url == p1_url:
            return {
                "title": "Primary Paper 10801",
                "publisher": "arXiv",
                "arxiv_id": "2508.10801",
                "text": "Primary paper content describing deterministic duplicate convergence across domains.",
            }
        return {
            "title": "Mirror Copy 10801",
            "publisher": "Mirror",
            "arxiv_id": "2508.10801",
            "text": "Mirror copy of paper 10801 describing deterministic duplicate convergence.",
        }

    assert process_next(database, fetcher=fetch_pair1, analyzer=_analyzer) == "proposed"
    assert process_next(database, fetcher=fetch_pair1, analyzer=_analyzer) == "resolved"

    # Pair 2: Pending duplicate (secondary has personal note -> owner confirmation required)
    p2_url = "https://arxiv.org/abs/2508.10802"
    s2_url = "https://notes.example/paper-10802-copy"
    p2 = app.capture(database, p2_url, "")
    s2 = app.capture(database, s2_url, "Keep this owner observation visible")

    def fetch_pair2(url):
        if url == p2_url:
            return {
                "title": "Primary Paper 10802",
                "publisher": "arXiv",
                "arxiv_id": "2508.10802",
                "text": "Primary paper 10802 explaining owner-reviewed duplicate merge workflows.",
            }
        return {
            "title": "Annotated Copy 10802",
            "publisher": "Notes",
            "arxiv_id": "2508.10802",
            "text": "Second copy of paper 10802 with owner notes requiring explicit merge.",
        }

    assert process_next(database, fetcher=fetch_pair2, analyzer=_analyzer) == "proposed"
    assert process_next(database, fetcher=fetch_pair2, analyzer=_analyzer) == "proposed"

    # Pair 3: Pending medium-confidence duplicate for Keep both separate
    d1 = app.capture(database, "https://blog-x.example/cache", "")
    d2 = app.capture(database, "https://blog-y.example/cache", "")
    with db.connect(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        duplicates.record_identity_keys(
            conn, d1, title="Field Report on Edge Inference Latency",
            primary_outbound_url="https://arxiv.org/abs/2508.10803",
        )
        duplicates.record_identity_keys(
            conn, d2, title="Commentary About Quantized Serving Tradeoffs",
            primary_outbound_url="https://arxiv.org/abs/2508.10803",
        )
        duplicates.evaluate_duplicates(conn, d2, now="2026-12-31T08:30:00+00:00")

    return {"p1": p1, "s1": s1, "p2": p2, "s2": s2, "d1": d1, "d2": d2}


def _check_viewport(browser, name: str, viewport: dict[str, int]) -> None:
    with tempfile.TemporaryDirectory(prefix=f"holocron-108-{name}-") as tmpdir:
        database = Path(tmpdir) / "dup.sqlite3"
        password = f"dup-{name}-pw"
        ids = _seed(database)
        server, thread, base = start_loopback_server(database, password)
        errors: list[str] = []
        try:
            ctx = browser.new_context(
                viewport=viewport,
                http_credentials={"username": "owner", "password": password},
            )
            page = ctx.new_page()
            page.set_default_timeout(10000)
            attach_error_listeners(page, errors)

            # 1. Auto-converged secondary item shows notice + Undo / Split, and splits cleanly
            page.goto(f"{base}/items/{ids['s1']}")
            assert f"Converged with #{ids['p1']}" in page.inner_text("main")
            assert_layout_and_controls(page, viewport, f"{name}:auto-converged-secondary")
            page.get_by_role("button", name="Undo / Split").first.click()
            page.wait_for_url(f"**/items/{ids['s1']}")
            assert f"Converged with #{ids['p1']}" not in page.inner_text("main")
            with db.connect(database) as conn:
                assert not source_links.is_resolved(conn, ids["s1"])

            # 2. Needs Fix (home) and Review show pending duplicate suggestions
            page.goto(f"{base}/")
            assert "Duplicate suggestions" in page.inner_text("main")
            assert_layout_and_controls(page, viewport, f"{name}:home-duplicates")

            page.goto(f"{base}/review")
            assert "Duplicate suggestions" in page.inner_text("main")
            assert_layout_and_controls(page, viewport, f"{name}:review-duplicates")

            # 3. Pending duplicate banner visible on both item pages; click Merge into primary
            page.goto(f"{base}/items/{ids['s2']}")
            assert "Possible duplicate source item" in page.inner_text("main")
            assert_layout_and_controls(page, viewport, f"{name}:pending-secondary")

            page.goto(f"{base}/items/{ids['p2']}")
            assert "Possible duplicate source item" in page.inner_text("main")
            assert_layout_and_controls(page, viewport, f"{name}:pending-primary")
            page.get_by_role("button", name="Merge into primary").first.click()
            page.wait_for_url(f"**/items/{ids['p2']}")
            body = page.inner_text("main")
            assert f"Converged with #{ids['s2']}" in body
            assert "Keep this owner observation visible" in body
            assert_layout_and_controls(page, viewport, f"{name}:merged-primary")

            # Library excludes merged duplicate s2
            page.goto(f"{base}/library")
            assert page.locator(f'[data-item-id="{ids["p2"]}"]').count() == 1
            assert page.locator(f'[data-item-id="{ids["s2"]}"]').count() == 0
            assert_layout_and_controls(page, viewport, f"{name}:library-after-merge")

            # 4. Dismiss medium-confidence duplicate from Review
            page.goto(f"{base}/review")
            page.get_by_role("button", name="Keep both separate").first.click()
            page.wait_for_url("**/review")
            assert "Duplicate suggestions" not in page.inner_text("main")
            assert_layout_and_controls(page, viewport, f"{name}:review-after-dismiss")

            assert not errors, f"{name}: unexpected browser errors: {errors}"
            ctx.close()
        finally:
            stop_loopback_server(server, thread)


def main() -> int:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for name, viewport in VIEWPORTS.items():
                _check_viewport(browser, name, viewport)
                print(f"PASS {name} ({viewport['width']}x{viewport['height']})")
        finally:
            browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

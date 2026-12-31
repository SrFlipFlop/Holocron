#!/usr/bin/env python3
"""Deterministic desktop & mobile Playwright verification for Issue #107 intermediary resolution."""

from __future__ import annotations

import os
import sys
import tempfile
from functools import partial
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from holocron import app, db, source_links, worker
from scripts.verify_browser import (
    VIEWPORTS,
    assert_layout_and_controls,
    attach_error_listeners,
    start_loopback_server,
    stop_loopback_server,
)


def _analyzer(*, primary_source=None):
    def _run(payload):
        out = {
            "brief_summary": "Brief summary from the original source only.",
            "detailed_summary": "Detailed summary strictly grounded in retained passages of the source.",
            "takeaways": [{"kind": "claim", "text": "Durable checkpoints cut recovery latency."}],
            "claims": [{"text": "Durable checkpoints cut recovery latency.", "passage_id": 1}],
            "topic": "Agent Memory",
            "page_change": "Durable checkpoints cut recovery latency.",
        }
        if primary_source is not None:
            out["primary_source"] = primary_source
        return out

    return _run


def _seed(database: Path) -> dict[str, int]:
    app.initialize(database)
    post_url = "https://x.com/carol/status/107"
    dair_url = "https://academy.dair.ai/papers/checkpoint-summary"
    arxiv_html = "https://arxiv.org/html/2510.10701"
    amb_url = "https://academy.dair.ai/papers/two-candidates"
    blog_url = "https://notes.example/summary-blog"
    blog_target = "https://arxiv.org/abs/2510.10702"

    pages = {
        post_url: (
            '<html><head><title>Carol on X</title><meta name="author" content="Carol"></head>'
            "<body><article><p>CAROL-SOCIAL: Great summary thread of the checkpoint paper.</p>"
            f'<a href="{dair_url}">DAIR Summary</a></article></body></html>'
        ),
        dair_url: (
            '<html><head><title>Checkpoint Summary | DAIR.AI</title>'
            '<meta property="og:site_name" content="DAIR.AI Academy"></head>'
            "<body><article><p>DAIR-EXCERPT: Concise walkthrough of the checkpoint paper evaluation.</p>"
            '<a href="https://arxiv.org/abs/2510.10701">Original Paper</a></article></body></html>'
        ),
        arxiv_html: (
            "<html><head><title>Durable Checkpoints Paper</title></head>"
            "<body><article><p>ORIGINAL-PAPER-BODY: Durable checkpoints cut recovery latency across restarts "
            "without duplicating side effects in long-running workflows.</p></article></body></html>"
        ),
        amb_url: (
            "<html><head><title>Two Paper Comparison</title></head><body><article>"
            "<p>Comparing two separate papers on durable verification with substantial retained notes.</p>"
            '<a href="https://arxiv.org/abs/2510.10711">First Paper</a>'
            '<a href="https://arxiv.org/abs/2510.10712">Second Paper</a>'
            "</article></body></html>"
        ),
        blog_url: (
            "<html><head><title>Independent Summary Blog</title></head><body><article>"
            "<p>An independent summary essay explaining the main contribution of a linked preprint "
            "in plain language with enough text for standalone analysis.</p>"
            f'<p>Read <a href="{blog_target}">the preprint</a>.</p>'
            "</article></body></html>"
        ),
        "https://arxiv.org/html/2510.10702": (
            "<html><head><title>Linked Preprint 10702</title></head><body><article>"
            "<p>PREPRINT-10702: Original evidence drawn strictly from the underlying preprint text.</p>"
            "</article></body></html>"
        ),
    }

    def fake_read(url, max_bytes, *, html_only=True):
        if url.endswith("/robots.txt"):
            return "User-agent: *\nAllow: /\n"
        if url not in pages:
            raise AssertionError(f"Unexpected fetch of {url}")
        return pages[url]

    fetcher = partial(
        worker.fetch_public_source,
        allowed_hosts={"x.com", "academy.dair.ai", "notes.example", "arxiv.org"},
        acquisition_scope="personal",
    )

    with patch("holocron.worker._read_public", side_effect=fake_read):
        post_id = app.capture(database, post_url, "Private check note")
        assert worker.process_next(database, fetcher=fetcher, analyzer=_analyzer()) == "resolved"
        assert worker.process_next(database, fetcher=fetcher, analyzer=_analyzer()) == "resolved"
        assert worker.process_next(database, fetcher=fetcher, analyzer=_analyzer()) == "proposed"

        amb_id = app.capture(database, amb_url, "")
        assert worker.process_next(database, fetcher=fetcher, analyzer=_analyzer()) == "needs_owner_action"

        blog_id = app.capture(database, blog_url, "")
        assert worker.process_next(
            database,
            fetcher=fetcher,
            analyzer=_analyzer(
                primary_source={
                    "is_secondary_summary": True,
                    "url": blog_target,
                    "confidence": "high",
                    "reason": "Summarizes the linked arXiv preprint.",
                }
            ),
        ) == "proposed"

    with db.connect(database) as conn:
        dair_id = source_links.find_source_item(conn, dair_url)
        paper_id = source_links.terminal_item(conn, post_id)

    return {
        "paper_id": paper_id,
        "dair_id": dair_id,
        "amb_id": amb_id,
        "blog_id": blog_id,
    }


def _run_viewport(browser, label: str, viewport: dict[str, int]) -> None:
    with tempfile.TemporaryDirectory(prefix=f"holocron-int-{label}-") as tmpdir:
        database = Path(tmpdir) / f"{label}.sqlite3"
        password = f"pw-{label}"
        ids = _seed(database)
        server, thread, base = start_loopback_server(database, password)
        errors: list[str] = []
        try:
            ctx = browser.new_context(
                viewport=viewport,
                http_credentials={"username": "owner", "password": password},
            )
            ctx.route(
                "**/*",
                lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort(),
            )
            page = ctx.new_page()
            page.set_default_timeout(10000)
            attach_error_listeners(page, errors)

            # 1. Terminal arXiv paper page shows both discovery contexts separately
            page.goto(f"{base}/items/{ids['paper_id']}")
            assert_layout_and_controls(page, viewport, f"{label}:paper")
            text = page.inner_text("body")
            for expected in (
                "Durable Checkpoints Paper",
                "CAROL-SOCIAL",
                "DAIR-EXCERPT",
                "DAIR.AI Academy",
                "Attributed to the intermediary page",
                "Analyze this intermediary page separately",
            ):
                assert expected in text, f"{label}:paper missing {expected!r}"

            # 2. Slide-Over Reader on Home displays 2-hop discovery contexts
            page.goto(base + "/")
            assert_layout_and_controls(page, viewport, f"{label}:home")
            opener = page.locator(f'a[data-reader-item="{ids["paper_id"]}"]').first
            if opener.count() > 0:
                opener.click()
                page.wait_for_selector("#reader-title")
                reader_text = page.inner_text("#reader-body")
                assert "Discovery context · Intermediary" in reader_text, f"{label}:reader missing intermediary context"
                assert "DAIR-EXCERPT" in reader_text, f"{label}:reader missing intermediary excerpt"
                assert_layout_and_controls(page, viewport, f"{label}:reader")
                page.keyboard.press("Escape")

            # 3. Ambiguous intermediary page shows selection + standalone option
            page.goto(f"{base}/items/{ids['amb_id']}")
            assert_layout_and_controls(page, viewport, f"{label}:ambiguous")
            amb_text = page.inner_text("body")
            assert "Choose underlying source" in amb_text, f"{label}:ambiguous missing selection heading"
            assert "Keep & analyze this page as standalone" in amb_text, f"{label}:ambiguous missing standalone CTA"

            # 4. Unknown blog shows one-click Follow original source & converge
            page.goto(f"{base}/items/{ids['blog_id']}")
            assert_layout_and_controls(page, viewport, f"{label}:blog")
            blog_text = page.inner_text("body")
            assert "Original source detected" in blog_text, f"{label}:blog missing suggestion heading"
            assert "Follow original source & converge" in blog_text, f"{label}:blog missing follow button"
            page.get_by_role("button", name="Follow original source & converge").click()
            page.wait_for_url("**/items/*")
            assert page.url.rsplit("/", 1)[-1] != str(ids["blog_id"])
            assert_layout_and_controls(page, viewport, f"{label}:blog-followed")

            # 5. Undo intermediary resolution restores standalone page
            page.goto(f"{base}/items/{ids['dair_id']}")
            assert_layout_and_controls(page, viewport, f"{label}:dair-resolved")
            page.get_by_role("button", name="Analyze this intermediary page separately").click()
            page.wait_for_url(f"**/items/{ids['dair_id']}")
            after_text = page.inner_text("body")
            assert "Resolved to direct source" not in after_text, f"{label}:undo did not detach intermediary"
            assert "DAIR-EXCERPT" in after_text, f"{label}:undo lost intermediary content"
            assert_layout_and_controls(page, viewport, f"{label}:dair-undone")

            ctx.close()
            assert not errors, f"{label}: browser errors: {errors}"
        finally:
            stop_loopback_server(server, thread)


def _launch_chromium(playwright):
    try:
        return playwright.chromium.launch()
    except Exception:
        candidates = []
        env_path = os.environ.get("HOLOCRON_CHROMIUM_PATH")
        if env_path:
            candidates.append(Path(env_path))
        cache_dir = Path.home() / ".cache" / "ms-playwright"
        if cache_dir.is_dir():
            candidates.extend(
                sorted(
                    cache_dir.glob("chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"),
                    reverse=True,
                )
            )
            candidates.extend(
                sorted(cache_dir.glob("chromium-*/chrome-linux64/chrome"), reverse=True)
            )
        for candidate in candidates:
            if candidate.is_file():
                return playwright.chromium.launch(executable_path=str(candidate))
        raise


def main() -> int:
    with sync_playwright() as p:
        browser = _launch_chromium(p)
        try:
            for label, viewport in VIEWPORTS.items():
                _run_viewport(browser, label, viewport)
                print(f"OK {label} ({viewport['width']}x{viewport['height']})")
        finally:
            browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

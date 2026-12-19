#!/usr/bin/env python3
"""Deterministic desktop & mobile Playwright verification for Issue #32 Bento grid & Slide-Over Reader."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from holocron import app
from holocron.worker import process_next
from scripts.verify_browser import (
    VIEWPORTS,
    assert_layout_and_controls,
    start_loopback_server,
    stop_loopback_server,
)


def _attach_error_listeners(page, errors: list[str]) -> None:
    page.on("pageerror", lambda err: errors.append(f"pageerror: {err}"))
    page.on(
        "console",
        lambda msg: errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None,
    )
    page.add_init_script(
        """() => {
            window.__holocronCspViolations = [];
            document.addEventListener('securitypolicyviolation', (ev) => {
                window.__holocronCspViolations.push(`${ev.violatedDirective}:${ev.blockedURI}`);
            });
        }"""
    )


def _assert_clean_csp_and_style(page, label: str) -> None:
    info = page.evaluate(
        """() => ({
            bg: getComputedStyle(document.body).backgroundColor,
            totalStyles: document.querySelectorAll('style').length,
            mainStyles: document.querySelector('main') ? document.querySelector('main').querySelectorAll('style').length : 0,
            csp: window.__holocronCspViolations || [],
        })"""
    )
    assert info["bg"] == "rgb(9, 11, 16)", f"{label}: unexpected bg {info['bg']}"
    assert info["totalStyles"] == 1, f"{label}: expected 1 <style>, got {info['totalStyles']}"
    assert info["mainStyles"] == 0, f"{label}: unexpected inline <style> in <main>"
    assert not info["csp"], f"{label}: CSP violations {info['csp']}"


def _seed_dataset(database: Path) -> dict[str, int]:
    """Seed ready, working, and blocked items for Bento grid & reader checks."""
    ready_ids = []
    topics = ["Agent Architecture", "AI Security", "Software Design"]
    for idx in range(1, 10):
        url = f"https://arxiv.org/html/2601.048{idx:02d}v1"
        title = (
            "Bounded Context Compaction for Long-Horizon Tool Agents"
            if idx == 9
            else f"Research Source #{idx}: Durable Evidence Patterns"
        )
        note = (
            "Private owner note: compare checkpoint latency before adopting."
            if idx == 9
            else f"Private note for source {idx}."
        )
        item_id = app.capture(database, url, note)
        process_next(
            database,
            fetcher=lambda _, title=title: {
                "title": title,
                "publisher": "Example Lab",
                "published_at": "2026-12-10",
                "coverage": "full",
                "text": (
                    "First retained passage: Span-linked state checkpoints reduced regression errors by 38%.\n"
                    "Second retained passage: Immutable observation logs stay separate from working summaries."
                ),
            },
            analyzer=lambda _, title=title, idx=idx: {
                "brief_summary": f"Concise brief for {title}. Replaces raw transcripts with verified checkpoints.",
                "detailed_summary": (
                    f"Detailed explanation for {title}. Separating immutable observation logs from a verified "
                    "working summary preserves auditability across long multi-hour tasks."
                ),
                "takeaways": [
                    {
                        "kind": "claim",
                        "text": "Span-linked checkpoints reduce regression errors.",
                    },
                    {
                        "kind": "interpretation",
                        "text": "State separation matters more than raw context size.",
                    },
                    {
                        "kind": "application",
                        "text": "Snapshot tool outputs after each turn.",
                    },
                ],
                "claims": [
                    {
                        "text": "Span-linked checkpoints reduce regression errors.",
                        "passage_id": 1,
                    },
                ],
                "topic": topics[(idx - 1) % len(topics)],
            },
        )
        ready_ids.append(item_id)

    working_id = app.capture(database, "https://example.com/queued-analysis-paper", "")
    blocked_id = app.capture(database, "https://lnkd.in/p/epDnMxJS", "Check architecture diagram in comments.")
    with app.connect(database) as conn:
        conn.execute("UPDATE source_items SET status='needs_owner_action' WHERE id=?", (blocked_id,))
        conn.execute(
            "UPDATE jobs SET status='needs_owner_action', last_error='Article fetch: HTTP 403', "
            "blocked_host='lnkd.in', blocked_host_reason='login_wall', blocked_host_approvable=0 "
            "WHERE item_id=?",
            (blocked_id,),
        )
    return {
        "featured_ready_id": ready_ids[-1],
        "working_id": working_id,
        "blocked_id": blocked_id,
    }


def _grid_column_count(page) -> int:
    return page.evaluate(
        """() => {
            const grid = document.querySelector('.bento-grid');
            if (!grid) return 0;
            const cols = getComputedStyle(grid).gridTemplateColumns.split(' ').filter(Boolean);
            return cols.length;
        }"""
    )


def _run_desktop_viewport(browser, viewport: dict[str, int], label: str) -> None:
    with tempfile.TemporaryDirectory(prefix=f"holocron-bento-{label}-") as tmpdir:
        database = Path(tmpdir) / f"{label}.sqlite3"
        password = f"pw-{label}"
        server, thread, base = start_loopback_server(database, password)
        errors: list[str] = []
        try:
            ids = _seed_dataset(database)
            featured_id = ids["featured_ready_id"]
            blocked_id = ids["blocked_id"]

            ctx = browser.new_context(
                viewport=viewport,
                http_credentials={"username": "owner", "password": password},
            )
            page = ctx.new_page()
            page.set_default_timeout(10000)
            _attach_error_listeners(page, errors)

            # 1. Home Bento grid columns & cards
            page.goto(base + "/")
            _assert_clean_csp_and_style(page, f"{label}:home")
            assert_layout_and_controls(page, viewport, f"{label}:home")

            cols = _grid_column_count(page)
            min_cols = 3 if viewport["width"] >= 1440 else 2
            assert cols >= min_cols, f"{label}: expected >= {min_cols} Bento columns, got {cols}"

            home_text = page.inner_text(".bento-grid")
            for expected in ("Ready", "Working", "5s fix", "Agent Architecture", "arxiv.org", "3 takeaways", "LinkedIn requires sign-in"):
                assert expected in home_text, f"{label}: missing '{expected}' in Home Bento grid"
            assert "Worker issue:" not in home_text
            assert "needs_owner_action" not in home_text

            # 2. Library Bento grid
            page.goto(base + "/library")
            _assert_clean_csp_and_style(page, f"{label}:library")
            assert_layout_and_controls(page, viewport, f"{label}:library")
            lib_cols = _grid_column_count(page)
            assert lib_cols >= min_cols, f"{label}: expected >= {min_cols} Library Bento columns, got {lib_cols}"

            # 3. Scroll position & filter preservation on Home (?status=ready)
            page.goto(base + "/?status=ready")
            _assert_clean_csp_and_style(page, f"{label}:home-ready")
            max_scroll = page.evaluate("() => Math.max(0, document.documentElement.scrollHeight - window.innerHeight)")
            link = page.locator(f'.bento-card[data-item-id="{featured_id}"] .bento-title-link')
            target_scroll = min(220, max_scroll, max(0, link.bounding_box()["y"] - 150))
            if target_scroll > 0:
                page.evaluate("(y) => window.scrollTo(0, y)", target_scroll)
            scroll_before = page.evaluate("() => window.scrollY")

            page.locator(f'.bento-card[data-item-id="{featured_id}"] .bento-title-link').click()
            page.wait_for_selector("#reader-overlay:not([hidden])")
            page.wait_for_function(
                "() => document.getElementById('reader-title') && "
                "document.getElementById('reader-title').textContent.includes('Bounded Context Compaction')"
            )
            _assert_clean_csp_and_style(page, f"{label}:reader-open")

            sheet_text = page.inner_text("#reader-sheet")
            sheet_content = page.locator("#reader-sheet").text_content() or ""
            for expected in (
                "Full",
                "Open original ↗",
                "Claim",
                "Interpretation",
                "Application",
                "Span-linked state checkpoints reduced regression errors by 38%.",
                "Private owner note: compare checkpoint latency before adopting.",
            ):
                assert expected in sheet_content, f"{label}: missing '{expected}' in reader sheet"
            assert "CLAIM" in sheet_text and "INTERPRETATION" in sheet_text and "APPLICATION" in sheet_text

            # Verify supporting passage link points to /sources/...#passage-...
            passage_href = page.locator("#reader-sheet a.reader-passage-link").first.get_attribute("href")
            assert passage_href and "/sources/" in passage_href and "#passage-" in passage_href, passage_href

            # 4. Tab switching: Brief -> Fuller -> Retained Text
            page.focus("#reader-tab-brief")
            page.keyboard.press("ArrowRight")
            assert page.locator("#reader-tab-full:focus").count() == 1
            assert "Separating immutable observation logs" in page.inner_text("#reader-tabpanel-full")
            page.click("#reader-tab-original")
            assert "Second retained passage: Immutable observation logs" in page.inner_text("#reader-tabpanel-original")
            page.click("#reader-tab-brief")
            assert "Replaces raw transcripts with verified checkpoints." in page.inner_text("#reader-tabpanel-brief")

            # 5. Drag-resize left edge past 820px -> 2-column layout activates
            sheet = page.locator("#reader-sheet")
            initial_box = sheet.bounding_box()
            assert initial_box is not None and 636 <= initial_box["width"] <= 644, initial_box

            handle_box = page.locator("#sheet-resizer").bounding_box()
            assert handle_box is not None
            hx = handle_box["x"] + handle_box["width"] / 2
            hy = handle_box["y"] + handle_box["height"] / 2
            delta_left = 280  # 640 + 280 = 920px (>= 820px -> 2-column)
            page.mouse.move(hx, hy)
            page.mouse.down()
            page.mouse.move(hx - delta_left, hy, steps=6)
            page.mouse.up()

            wide_box = sheet.bounding_box()
            assert wide_box is not None and 880 <= wide_box["width"] <= int(viewport["width"] * 0.94) + 1, wide_box
            assert "two-col" in (sheet.get_attribute("class") or ""), "Expected .two-col class at >= 820px"

            prim_box = page.locator(".reader-primary").bounding_box()
            sec_box = page.locator(".reader-secondary").bounding_box()
            assert prim_box and sec_box and sec_box["x"] > prim_box["x"] + prim_box["width"] - 5, (prim_box, sec_box)

            # 6. Escape closes cleanly while preserving scroll position & filter URL
            page.keyboard.press("Escape")
            page.wait_for_selector("#reader-overlay", state="hidden")
            assert page.url.endswith("/?status=ready"), page.url
            scroll_after_esc = page.evaluate("() => window.scrollY")
            assert abs(scroll_after_esc - scroll_before) <= 2, (scroll_before, scroll_after_esc)

            # 7. Reload persists reader width & 2-col layout from localStorage
            page.reload()
            saved_width = page.evaluate("() => window.localStorage.getItem('holocron:reader-width')")
            assert saved_width is not None and int(saved_width) >= 880, saved_width
            page.locator(f'.bento-card[data-item-id="{featured_id}"] .bento-title-link').click()
            page.wait_for_selector("#reader-overlay:not([hidden])")
            reopened_box = sheet.bounding_box()
            assert reopened_box is not None and abs(reopened_box["width"] - int(saved_width)) <= 2, (reopened_box, saved_width)
            assert "two-col" in (sheet.get_attribute("class") or "")

            # 8. Drag far right -> clamps >= 380px and drops .two-col
            handle_box = page.locator("#sheet-resizer").bounding_box()
            hx = handle_box["x"] + handle_box["width"] / 2
            hy = handle_box["y"] + handle_box["height"] / 2
            page.mouse.move(hx, hy)
            page.mouse.down()
            page.mouse.move(viewport["width"] + 200, hy, steps=6)
            page.mouse.up()
            narrow_box = sheet.bounding_box()
            assert narrow_box is not None and 378 <= narrow_box["width"] <= 390, narrow_box
            assert "two-col" not in (sheet.get_attribute("class") or "")

            # 9. Double-click resets to 640px and updates localStorage
            page.locator("#sheet-resizer").dblclick()
            reset_box = sheet.bounding_box()
            assert reset_box is not None and 636 <= reset_box["width"] <= 644, reset_box
            assert page.evaluate("() => window.localStorage.getItem('holocron:reader-width')") == "640"

            # 10. Backdrop click closes cleanly
            page.mouse.click(20, 200)
            page.wait_for_selector("#reader-overlay", state="hidden")

            # Recheck host scope when opening a card from an older Home response.
            with app.connect(database) as conn:
                conn.execute("UPDATE jobs SET blocked_host_approvable=1, blocked_host_reason='auto_approve_disabled' WHERE item_id=?", (blocked_id,))
            page.goto(base + "/")
            assert page.locator('.su-approve-form').count() == 1
            with app.connect(database) as conn:
                conn.execute("UPDATE jobs SET acquisition_scope='discovery' WHERE item_id=?", (blocked_id,))
            page.locator(f'.bento-card[data-item-id="{blocked_id}"] .bento-title-link').click()
            page.wait_for_selector("#reader-sheet [data-su-input]")
            assert page.locator('.su-approve-form').count() == 0
            page.keyboard.press("Escape")

            # 11. Blocked card opens plain-English 5s fix sheet
            page.goto(base + "/")
            page.locator(f'.bento-card[data-item-id="{blocked_id}"] .bento-title-link').click()
            page.wait_for_selector("#reader-overlay:not([hidden])")
            smart = page.locator("#reader-sheet [data-su-input]")
            smart.wait_for(timeout=4000)
            assert page.locator(f'[data-su-card="{blocked_id}"]').count() == 1
            smart.fill("A draft typed in the reader.")
            page.keyboard.press("Escape")
            page.wait_for_selector("#reader-overlay", state="hidden")
            strip = page.locator(f'.inline-unblock-strip [data-su-card="{blocked_id}"]')
            assert strip.locator("[data-su-input]").input_value() == "A draft typed in the reader."
            strip.locator('[data-draft-state="saved"]').wait_for(timeout=5000)
            for path in (None, "/library"):
                if path:
                    page.goto(base + path)
                page.locator(f'.bento-card[data-item-id="{blocked_id}"] .bento-title-link').click()
                assert smart.input_value(timeout=4000) == "A draft typed in the reader."
                page.keyboard.press("Escape")

            ctx.close()

            # 12. Standalone /items/<id> works with JS disabled
            nojs_ctx = browser.new_context(
                viewport=viewport,
                http_credentials={"username": "owner", "password": password},
                java_script_enabled=False,
            )
            nojs_page = nojs_ctx.new_page()
            nojs_page.goto(base + f"/items/{featured_id}")
            assert_layout_and_controls(nojs_page, viewport, f"{label}:standalone-nojs")
            standalone_text = nojs_page.inner_text("main")
            for expected in (
                "Bounded Context Compaction for Long-Horizon Tool Agents",
                "Concise brief for Bounded Context Compaction",
                "Span-linked checkpoints reduce regression errors.",
                "Capture history",
                "Private owner note: compare checkpoint latency before adopting.",
            ):
                assert expected in standalone_text, f"{label}: missing '{expected}' in standalone no-JS /items/{featured_id}"
            nojs_ctx.close()

            assert not errors, f"{label}: unexpected browser errors: {errors}"
            print(f"[PASS] {label} ({viewport['width']}x{viewport['height']}): cols={cols}, resize+persist+reset+nojs OK")
        finally:
            stop_loopback_server(server, thread)


def _run_mobile(browser) -> None:
    viewport = VIEWPORTS["mobile"]
    with tempfile.TemporaryDirectory(prefix="holocron-bento-mobile-") as tmpdir:
        database = Path(tmpdir) / "mobile.sqlite3"
        password = "pw-mobile"
        server, thread, base = start_loopback_server(database, password)
        errors: list[str] = []
        try:
            ids = _seed_dataset(database)
            featured_id = ids["featured_ready_id"]
            ctx = browser.new_context(
                viewport=viewport,
                http_credentials={"username": "owner", "password": password},
                is_mobile=True,
                has_touch=True,
            )
            page = ctx.new_page()
            page.set_default_timeout(10000)
            _attach_error_listeners(page, errors)

            for route in ("/", "/library"):
                page.goto(base + route)
                _assert_clean_csp_and_style(page, f"mobile:{route}")
                assert_layout_and_controls(page, viewport, f"mobile:{route}")
                assert _grid_column_count(page) == 1, f"mobile:{route}: expected 1 column"

            page.goto(base + "/")
            mobile_link = page.locator(f'.bento-card[data-item-id="{featured_id}"] .bento-title-link')
            mobile_link.evaluate("node => node.scrollIntoView({block: 'center'})")
            scroll_before = page.evaluate("() => window.scrollY")

            mobile_link.tap()
            page.wait_for_selector("#reader-overlay:not([hidden])")
            page.wait_for_function(
                "() => document.getElementById('reader-title') && "
                "document.getElementById('reader-title').textContent.includes('Bounded Context Compaction')"
            )
            sheet_box = page.locator("#reader-sheet").bounding_box()
            assert sheet_box is not None and abs(sheet_box["width"] - viewport["width"]) <= 2, sheet_box
            assert not page.locator("#sheet-resizer").is_visible(), "mobile: resizer handle must be hidden"
            back_btn = page.locator('#reader-sheet [data-close-reader]').first
            assert back_btn.is_visible(), "mobile: ← Back button must be visible"

            page.locator("#reader-tab-full").tap()
            assert "Separating immutable observation logs" in page.inner_text("#reader-tabpanel-full")
            page.locator("#reader-tab-original").tap()
            assert "Second retained passage" in page.inner_text("#reader-tabpanel-original")

            back_btn.tap()
            page.wait_for_selector("#reader-overlay", state="hidden")
            scroll_after = page.evaluate("() => window.scrollY")
            assert abs(scroll_after - scroll_before) <= 2, (scroll_before, scroll_after)

            blocked_id = ids["blocked_id"]
            page.locator(f'.bento-card[data-item-id="{blocked_id}"] .bento-title-link').tap()
            mobile_smart = page.locator("#reader-sheet [data-su-input]")
            mobile_smart.fill("Mobile draft")
            page.wait_for_selector('#reader-sheet [data-draft-state="saved"]')
            _assert_clean_csp_and_style(page, "mobile:reader-unblock")
            assert page.locator("#reader-sheet").evaluate("node => node.scrollWidth <= node.clientWidth")
            back_btn.tap()
            assert page.locator(".inline-unblock-strip [data-su-input]").input_value() == "Mobile draft"

            page.goto(base + f"/items/{featured_id}")
            _assert_clean_csp_and_style(page, "mobile:standalone")
            assert_layout_and_controls(page, viewport, "mobile:standalone")

            ctx.close()
            assert not errors, f"mobile: unexpected browser errors: {errors}"
            print("[PASS] mobile (390x844): single-column Bento, full-screen sheet, ← Back, tabs, standalone OK")
        finally:
            stop_loopback_server(server, thread)


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            _run_desktop_viewport(browser, {"width": 1280, "height": 800}, "desktop-1280")
            _run_desktop_viewport(browser, {"width": 1440, "height": 900}, "desktop-1440")
            _run_mobile(browser)
        finally:
            browser.close()


if __name__ == "__main__":
    main()

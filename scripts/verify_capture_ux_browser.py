#!/usr/bin/env python3
"""Deterministic desktop & mobile Chromium verification for #83, #88, and #89 capture UX."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from holocron import app
from scripts.verify_browser import (
    WORKSPACE_VIEWPORTS,
    attach_error_listeners,
    assert_layout_and_controls,
    start_loopback_server,
    stop_loopback_server,
)


def _item_count(database: Path) -> int:
    with app.connect(database) as conn:
        return conn.execute("SELECT COUNT(*) FROM source_items").fetchone()[0]


def _assert_single_style(page, label: str) -> None:
    info = page.evaluate(
        """() => ({
            totalStyles: document.querySelectorAll('style').length,
            mainStyles: document.querySelector('main') ? document.querySelector('main').querySelectorAll('style').length : 0,
        })"""
    )
    assert info["totalStyles"] == 1, f"{label}: expected 1 <style>, got {info['totalStyles']}"
    assert info["mainStyles"] == 0, f"{label}: unexpected <style> inside <main>"


def run_desktop(browser, viewport) -> None:
    with tempfile.TemporaryDirectory(prefix="holocron-capture-desktop-") as tmpdir:
        database = Path(tmpdir) / "desktop.sqlite3"
        password = "desktop-capture-password"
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

            # 1. Single public URL quick capture via top bar Enter
            page.goto(base + "/")
            _assert_single_style(page, "desktop:home")
            assert_layout_and_controls(page, viewport, "desktop:home")
            page.fill("#drop-url", "https://example.com/quick-desktop")
            page.press("#drop-url", "Enter")
            page.wait_for_url("**/items/1")
            assert "https://example.com/quick-desktop" in page.inner_text("main")
            assert _item_count(database) == 1

            # 2. Shift+Enter inserts newline; batch preview shows duplicate & invalid; Cancel queues nothing
            page.goto(base + "/")
            page.click("#drop-url")
            page.keyboard.type("https://example.com/quick-desktop")
            page.keyboard.press("Shift+Enter")
            page.keyboard.type("https://example.com/new-desktop-batch")
            page.keyboard.press("Shift+Enter")
            page.keyboard.type("not-a-url")
            page.press("#drop-url", "Enter")
            page.wait_for_selector("#capture-preview, #capture-sheet-preview:not([hidden])")
            preview_text = page.inner_text("body")
            assert "1 new · 1 duplicate · 1 invalid" in preview_text, preview_text
            assert_layout_and_controls(page, viewport, "desktop:batch-preview")
            # Cancel queues nothing!
            page.click('#capture-preview a:has-text("Cancel"), #capture-sheet-preview button:has-text("Cancel")')
            page.wait_for_load_state("domcontentloaded")
            assert _item_count(database) == 1

            # 3. Plain prose in top bar opens prefilled source-text review; Escape closes without queueing
            page.goto(base + "/")
            prose = "First line of desktop note\nSecond line explaining local-first durability with no links."
            page.fill("#drop-url", prose)
            page.press("#drop-url", "Enter")
            page.wait_for_selector("#capture-sheet-preview:not([hidden])")
            assert page.input_value("#sheet-text-source") == prose
            assert_layout_and_controls(page, viewport, "desktop:prose-preview")
            page.keyboard.press("Escape")
            page.wait_for_function("() => document.getElementById('capture-sheet').hidden === true")
            assert _item_count(database) == 1

            # 4. Pasted social post with links: 3-mode chooser preserves state across switches & saves Both separately
            page.goto(base + "/inbox")
            mixed_prose = (
                "Great analysis of durable queues.\n"
                "Post permalink: https://www.linkedin.com/posts/alice-queues-89.\n"
                "Read https://publisher.example/queues-article. Also note https://example.com/quick-desktop."
            )
            page.fill("#url", mixed_prose)
            page.fill("#note", "PRIVATE-NOTE-DESKTOP-88")
            page.click('details.unified-capture-panel button[type="submit"].primary')
            page.wait_for_selector("#capture-sheet-preview:not([hidden])")
            # Verify all 3 modes exist and permalink is separated from outbound links
            for tab_label in ("Linked article only", "Post itself only", "Both (separate)"):
                assert page.locator(f'#capture-sheet-preview button[role="tab"]:has-text("{tab_label}")').count() == 1
            assert page.input_value("#sheet-social-permalink") == "https://www.linkedin.com/posts/alice-queues-89"
            # Switch to Post itself only and verify text & private note are preserved separately
            page.click('#capture-sheet-preview button[role="tab"]:has-text("Post itself only")')
            assert page.input_value("#sheet-social-source") == mixed_prose
            assert page.input_value("#sheet-social-note") == "PRIVATE-NOTE-DESKTOP-88"
            assert "PRIVATE-NOTE-DESKTOP-88" not in page.input_value("#sheet-social-source")
            assert "NOT fetched or read" in page.inner_text(".capture-scope-preview")
            # Switch to Both (separate) and verify scope preview updates and state remains intact
            page.click('#capture-sheet-preview button[role="tab"]:has-text("Both (separate)")')
            assert "two distinct source items" in page.inner_text(".capture-scope-preview")
            assert page.input_value("#sheet-social-source") == mixed_prose
            assert page.input_value("#sheet-social-note") == "PRIVATE-NOTE-DESKTOP-88"
            assert_layout_and_controls(page, viewport, "desktop:social-both-preview")
            # Save Both separately
            page.click('#capture-sheet-preview button[type="submit"].primary')
            page.wait_for_url("**/inbox?pair=*")
            assert "Saved both items separately" in page.inner_text("#capture-outcome")
            post_href = page.locator("#capture-outcome li a").nth(0).get_attribute("href")
            article_href = page.locator("#capture-outcome li a").nth(1).get_attribute("href")
            assert post_href and article_href and post_href != article_href

            # 5. Restart server and confirm saved post & article persist with honest provenance
            ctx.close()
            stop_loopback_server(server, thread)
            server, thread, base = start_loopback_server(database, password)
            ctx = browser.new_context(
                viewport=viewport,
                http_credentials={"username": "owner", "password": password},
            )
            page = ctx.new_page()
            page.set_default_timeout(10000)
            attach_error_listeners(page, errors)
            page.goto(base + post_href)
            post_text = page.inner_text("main")
            assert "Origin: Owner-supplied social post" in post_text
            assert "any linked article was not read as part of this item" in post_text
            assert "Linked article (separate source item)" in post_text
            assert "PRIVATE-NOTE-DESKTOP-88" in post_text
            page.goto(base + article_href)
            assert "Related pasted social post (separate source item)" in page.inner_text("main")

            # 6. Oversized input on Inbox shows char meter warning without clipping
            items_before = _item_count(database)
            page.goto(base + "/inbox")
            big = "x" * 40050
            page.fill("#url", big)
            page.click('details.unified-capture-panel button[type="submit"].primary')
            page.wait_for_selector("#capture-sheet-preview:not([hidden])")
            assert "40,050" in page.inner_text("#capture-sheet-preview")
            assert len(page.input_value("#sheet-error-text")) == 40050
            page.click('#capture-sheet-preview button:has-text("Cancel")')
            assert _item_count(database) == items_before

            assert not errors, f"Desktop capture UX errors: {errors}"
            ctx.close()
        finally:
            stop_loopback_server(server, thread)


def run_mobile(browser, viewport) -> None:
    with tempfile.TemporaryDirectory(prefix="holocron-capture-mobile-") as tmpdir:
        database = Path(tmpdir) / "mobile.sqlite3"
        password = "mobile-capture-password"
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

            page.goto(base + "/")
            assert_layout_and_controls(page, viewport, "mobile:home")

            # 1. Open mobile FAB capture sheet and paste multiline prose with embedded link
            page.click("#mob-capture-fab")
            page.wait_for_selector("#capture-sheet:not([hidden])")
            prose = (
                "Interesting mobile paste about local SQLite archives.\n"
                "Reference link: https://publisher.example/sqlite-guide."
            )
            page.fill("#mobile-capture-url", prose)
            page.fill("#mobile-capture-note", "MOBILE-PRIVATE-NOTE-88")
            page.click('#capture-sheet button[type="submit"]')
            page.wait_for_selector("#capture-sheet-preview:not([hidden])")
            assert_layout_and_controls(page, viewport, "mobile:prose-with-links")
            page.click('#capture-sheet-preview button[role="tab"]:has-text("Post itself only")')
            assert page.input_value("#sheet-social-source") == prose
            assert page.input_value("#sheet-social-note") == "MOBILE-PRIVATE-NOTE-88"
            assert_layout_and_controls(page, viewport, "mobile:text-review")

            # Save pasted post from mobile sheet
            page.click('#capture-sheet-preview button[type="submit"].primary')
            page.wait_for_url("**/items/1")
            assert "Origin: Owner-supplied social post" in page.inner_text("main")
            assert "MOBILE-PRIVATE-NOTE-88" in page.inner_text("main")
            assert_layout_and_controls(page, viewport, "mobile:saved-item")

            # 2. Plain prose via mobile sheet opens prefilled source-text review & Cancel queues nothing
            page.goto(base + "/")
            page.click("#mob-capture-fab")
            page.wait_for_selector("#capture-sheet:not([hidden])")
            mob_plain = "Mobile plain prose line one\nSecond line with no external links at all."
            page.fill("#mobile-capture-url", mob_plain)
            page.click('#capture-sheet button[type="submit"]')
            page.wait_for_selector("#capture-sheet-preview:not([hidden])")
            assert page.input_value("#sheet-text-source") == mob_plain
            assert_layout_and_controls(page, viewport, "mobile:plain-prose-review")
            page.click('#capture-sheet-preview button:has-text("Cancel")')
            assert _item_count(database) == 1

            # 3. Mixed batch (with duplicate + invalid) via mobile sheet previews then submits -> #capture-outcome visible at top
            page.goto(base + "/")
            page.click("#mob-capture-fab")
            page.wait_for_selector("#capture-sheet:not([hidden])")
            page.fill(
                "#mobile-capture-url",
                "https://example.com/mob-one\nhttps://example.com/mob-one#dup\nhttp://localhost/bad-mob",
            )
            page.click('#capture-sheet button[type="submit"]')
            page.wait_for_selector("#capture-preview, #capture-sheet-preview:not([hidden])")
            preview_sel = "#capture-preview" if page.locator("#capture-preview").count() else "#capture-sheet-preview"
            assert "1 new · 1 duplicate · 1 invalid" in page.inner_text(preview_sel)
            assert_layout_and_controls(page, viewport, "mobile:batch-preview")
            page.click(f'{preview_sel} button[type="submit"].primary')
            page.wait_for_url("**/inbox?batch=*")
            assert "Batch capture summary" in page.inner_text("#capture-outcome")
            assert "Fix rejected lines" in page.inner_text("#capture-outcome")
            assert_layout_and_controls(page, viewport, "mobile:batch-outcome")

            # 4. Restart server on mobile and verify saved item persists
            ctx.close()
            stop_loopback_server(server, thread)
            server, thread, base = start_loopback_server(database, password)
            ctx = browser.new_context(
                viewport=viewport,
                http_credentials={"username": "owner", "password": password},
            )
            page = ctx.new_page()
            page.set_default_timeout(10000)
            attach_error_listeners(page, errors)
            page.goto(base + "/items/1")
            assert "Origin: Owner-supplied social post" in page.inner_text("main")
            assert "MOBILE-PRIVATE-NOTE-88" in page.inner_text("main")
            assert_layout_and_controls(page, viewport, "mobile:after-restart")

            assert not errors, f"Mobile capture UX errors: {errors}"
            ctx.close()
        finally:
            stop_loopback_server(server, thread)


def main() -> None:
    desktop = WORKSPACE_VIEWPORTS["desktop"]
    mobile = WORKSPACE_VIEWPORTS["mobile"]
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            run_desktop(browser, desktop)
            print(f"OK desktop ({desktop['width']}x{desktop['height']})")
            run_mobile(browser, mobile)
            print(f"OK mobile ({mobile['width']}x{mobile['height']})")
        finally:
            browser.close()


if __name__ == "__main__":
    main()

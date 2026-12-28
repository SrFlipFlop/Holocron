#!/usr/bin/env python3
"""Deterministic desktop & mobile Playwright verification for the #31 workspace shell."""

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
    WORKSPACE_VIEWPORTS,
    attach_error_listeners,
    assert_layout_and_controls,
    start_loopback_server,
    stop_loopback_server,
)


def _assert_obsidian_and_single_style(page, label: str) -> None:
    info = page.evaluate(
        """() => ({
            bg: getComputedStyle(document.body).backgroundColor,
            totalStyles: document.querySelectorAll('style').length,
            mainStyles: document.querySelector('main') ? document.querySelector('main').querySelectorAll('style').length : 0,
            csp: window.__holocronCspListenerInstalled,
        })"""
    )
    assert info["bg"] == "rgb(9, 11, 16)", f"{label}: unexpected bg {info['bg']}"
    assert info["totalStyles"] == 1, f"{label}: expected 1 <style>, got {info['totalStyles']}"
    assert info["mainStyles"] == 0, f"{label}: unexpected inline <style> inside <main>"
    assert info["csp"], f"{label}: CSP listener missing"


def _assert_hidden(page, selector: str, label: str) -> None:
    visible = page.locator(selector).first.is_visible()
    assert not visible, f"{label}: expected {selector} to be hidden"


def _assert_visible(page, selector: str, label: str) -> None:
    visible = page.locator(selector).first.is_visible()
    assert visible, f"{label}: expected {selector} to be visible"


def run_desktop(browser, viewport) -> None:
    with tempfile.TemporaryDirectory(prefix="holocron-shell-desktop-") as tmpdir:
        database = Path(tmpdir) / "desktop.sqlite3"
        password = "desktop-shell-password"
        server, thread, base = start_loopback_server(database, password)
        errors: list[str] = []
        try:
            # Unauthenticated check
            anon = browser.new_context(viewport=viewport)
            anon_page = anon.new_page()
            resp = anon_page.goto(base + "/")
            assert resp is not None and resp.status == 401
            assert "Sign in as owner" in anon_page.content()
            anon.close()

            ctx = browser.new_context(
                viewport=viewport,
                http_credentials={"username": "owner", "password": password},
            )
            page = ctx.new_page()
            page.set_default_timeout(10000)
            attach_error_listeners(page, errors)

            # 1. Home full viewport width, expanded sidebar (~236px), mobile chrome hidden
            page.goto(base + "/")
            assert page.title() == "Home · Holocron", f"Unexpected title: {page.title()}"
            _assert_obsidian_and_single_style(page, "desktop:home-empty")
            _assert_hidden(page, ".mob-header", "desktop:home-empty")
            _assert_hidden(page, ".mob-tabbar", "desktop:home-empty")
            _assert_hidden(page, ".mob-fab", "desktop:home-empty")
            assert_layout_and_controls(page, viewport, "desktop:home-empty")

            main_box = page.locator("main#content").bounding_box()
            assert main_box is not None and main_box["x"] + main_box["width"] >= viewport["width"] - 2, main_box
            sidebar_box = page.locator("aside.sidebar").bounding_box()
            assert sidebar_box is not None and 220 <= sidebar_box["width"] <= 250, sidebar_box

            # 2. Collapse sidebar via button and confirm localStorage persistence across reload
            page.click("#sidebar-toggle")
            page.wait_for_function(
                "() => Math.round(document.querySelector('aside.sidebar').getBoundingClientRect().width) <= 72"
            )
            assert page.locator("#sidebar-toggle").inner_text().strip() == "»"
            assert page.locator("#sidebar-toggle").get_attribute("aria-expanded") == "false"

            page.reload()
            collapsed_box = page.locator("aside.sidebar").bounding_box()
            assert collapsed_box is not None and 56 <= collapsed_box["width"] <= 72, collapsed_box

            # 3. '[' shortcut ignored inside editable fields, works when blurred, persists
            page.focus("#drop-url")
            page.keyboard.press("[")
            page.fill("#drop-url", "")
            still_collapsed = page.locator("aside.sidebar").bounding_box()
            assert still_collapsed is not None and still_collapsed["width"] <= 72, still_collapsed

            page.locator("h1").click()
            page.keyboard.press("[")
            page.wait_for_function(
                "() => Math.round(document.querySelector('aside.sidebar').getBoundingClientRect().width) >= 220"
            )
            page.reload()
            reexpanded_box = page.locator("aside.sidebar").bounding_box()
            assert reexpanded_box is not None and 220 <= reexpanded_box["width"] <= 250, reexpanded_box

            # 4. Instant URL drop bar: single capture via Enter -> durable across restart
            page.fill("#drop-url", "https://example.com/desktop-single")
            page.press("#drop-url", "Enter")
            page.wait_for_url("**/items/1")
            assert "https://example.com/desktop-single" in page.inner_text("main")
            _assert_obsidian_and_single_style(page, "desktop:item-1")
            assert_layout_and_controls(page, viewport, "desktop:item-1")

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
            assert "https://example.com/desktop-single" in page.inner_text("main")

            # 5. Instant URL drop bar: multiline batch capture via Enter
            page.goto(base + "/")
            page.fill(
                "#drop-url",
                "https://example.com/desktop-batch-1\nhttps://example.com/desktop-batch-2\nnot-a-valid-url",
            )
            page.press("#drop-url", "Enter")
            assert "Batch preview" in page.inner_text("main")
            page.get_by_role("button", name="Save batch").click()
            page.wait_for_url("**/inbox?batch=*")
            batch_text = page.inner_text("main")
            assert "Batch capture summary" in batch_text
            assert "2 saved" in batch_text
            assert "1 invalid" in batch_text
            _assert_obsidian_and_single_style(page, "desktop:batch")
            assert_layout_and_controls(page, viewport, "desktop:batch")

            # 6. Seed analyzed (Ready) + blocked item and test sidebar status & topic filters
            outcome = process_next(
                database,
                fetcher=lambda _: {
                    "title": "Analyzed Shell Paper",
                    "publisher": "Example",
                    "text": "Deterministic shell test content.",
                },
                analyzer=lambda _: {
                    "brief_summary": "Brief shell summary.",
                    "detailed_summary": "Detailed shell summary.",
                    "takeaways": [{"kind": "claim", "text": "Key shell finding."}],
                    "claims": [{"text": "Deterministic shell test content.", "passage_id": 1}],
                    "topic": "Agent Architecture",
                },
            )
            assert outcome == "proposed", outcome
            with app.connect(database) as conn:
                conn.execute("UPDATE source_items SET status='needs_owner_action' WHERE id=2")
                conn.execute(
                    "UPDATE jobs SET status='needs_owner_action', last_error='HTTP 403 blocked' WHERE item_id=2"
                )

            page.goto(base + "/")
            _assert_obsidian_and_single_style(page, "desktop:home-populated")
            page.click('aside.sidebar a[href="/?status=blocked"]')
            page.wait_for_url("**/?status=blocked")
            blocked_text = page.inner_text("main")
            assert "desktop-batch-1" in blocked_text
            assert "Analyzed Shell Paper" not in blocked_text

            page.click('aside.sidebar a[href="/?status=ready"]')
            page.wait_for_url("**/?status=ready")
            ready_text = page.inner_text("main")
            assert "Analyzed Shell Paper" in ready_text
            assert "desktop-batch-1" not in ready_text

            page.click('aside.sidebar a[href="/?status=working"]')
            page.wait_for_url("**/?status=working")
            working_text = page.inner_text("main")
            assert "desktop-batch-2" in working_text
            assert "Analyzed Shell Paper" not in working_text

            page.click('aside.sidebar a[href="/?topic=Agent+Architecture"]')
            page.wait_for_url("**/?topic=Agent+Architecture")
            topic_text = page.inner_text("main")
            assert "Analyzed Shell Paper" in topic_text
            assert "desktop-batch-2" not in topic_text

            # 7. Visit all primary & legacy routes and verify theme + layout
            for route in (
                "/library",
                "/sources",
                "/backlog",
                "/processing",
                "/review",
                "/settings",
                "/inbox",
                "/items/1",
                "/items/2/recover",
            ):
                page.goto(base + route)
                _assert_obsidian_and_single_style(page, f"desktop:{route}")
                assert_layout_and_controls(page, viewport, f"desktop:{route}")

            assert not errors, f"Desktop browser errors: {errors}"
            ctx.close()
        finally:
            stop_loopback_server(server, thread)


def run_mobile(browser, viewport) -> None:
    with tempfile.TemporaryDirectory(prefix="holocron-shell-mobile-") as tmpdir:
        database = Path(tmpdir) / "mobile.sqlite3"
        password = "mobile-shell-password"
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
            _assert_obsidian_and_single_style(page, "mobile:home")
            _assert_hidden(page, "aside.sidebar", "mobile:home")
            _assert_hidden(page, ".drop-header", "mobile:home")
            _assert_visible(page, ".mob-header", "mobile:home")
            _assert_visible(page, ".mob-tabbar", "mobile:home")
            _assert_visible(page, "#mob-capture-fab", "mobile:home")
            assert_layout_and_controls(page, viewport, "mobile:home")

            header_box = page.locator(".mob-header").bounding_box()
            assert header_box is not None and header_box["height"] <= 60, header_box
            assert "Home" in page.locator(".mob-header").inner_text()
            tab_labels = page.locator(".mob-tabbar a").all_inner_texts()
            assert [t.strip() for t in tab_labels] == ["Home", "Library", "Sources", "Priorities", "Read", "Engine"], tab_labels

            # Open capture sheet via FAB -> Escape closes -> reopen -> backdrop closes
            page.click("#mob-capture-fab")
            _assert_visible(page, "#capture-sheet", "mobile:sheet-open")
            assert_layout_and_controls(page, viewport, "mobile:sheet-open")
            page.keyboard.press("Escape")
            _assert_hidden(page, "#capture-sheet", "mobile:sheet-escape")

            page.click("#mob-capture-fab")
            _assert_visible(page, "#capture-sheet", "mobile:sheet-reopen")
            page.mouse.click(20, 20)
            _assert_hidden(page, "#capture-sheet", "mobile:sheet-backdrop")

            # Submit single URL + private note through mobile capture sheet -> durable across restart
            page.click("#mob-capture-fab")
            page.fill("#mobile-capture-url", "https://example.com/mobile-single")
            page.fill("#mobile-capture-note", "Mobile private context")
            page.click("#capture-sheet button[type='submit']")
            page.wait_for_url("**/items/1")
            assert "Mobile private context" in page.inner_text("main")
            _assert_obsidian_and_single_style(page, "mobile:item-1")
            assert_layout_and_controls(page, viewport, "mobile:item-1")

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
            assert "Mobile private context" in page.inner_text("main")

            # Submit multiline batch via mobile capture sheet
            page.click("#mob-capture-fab")
            page.fill(
                "#mobile-capture-url",
                "https://example.com/mobile-batch-1\nhttps://example.com/mobile-batch-2",
            )
            page.click("#capture-sheet button[type='submit']")
            assert "Batch preview" in page.inner_text("main")
            page.get_by_role("button", name="Save batch").click()
            page.wait_for_url("**/inbox?batch=*")
            assert "2 saved" in page.inner_text("main")
            _assert_obsidian_and_single_style(page, "mobile:batch")
            assert_layout_and_controls(page, viewport, "mobile:batch")

            # Tap bottom tabs & visit legacy routes with zero horizontal overflow
            for tab_href in ("/", "/library", "/sources"):
                page.click(f'.mob-tabbar a[href="{tab_href}"]')
                page.wait_for_url(f"{base}{tab_href}")
                _assert_obsidian_and_single_style(page, f"mobile:tab-{tab_href}")
                assert_layout_and_controls(page, viewport, f"mobile:tab-{tab_href}")

            page.click("#mob-engine-tab")
            _assert_visible(page, "#engine-drawer", "mobile:engine")
            assert_layout_and_controls(page, viewport, "mobile:engine")
            page.keyboard.press("Escape")
            _assert_hidden(page, "#engine-drawer", "mobile:engine-closed")

            for route in ("/backlog", "/settings", "/items/1", "/items/1/recover", "/inbox", "/review"):
                page.goto(base + route)
                _assert_obsidian_and_single_style(page, f"mobile:{route}")
                assert_layout_and_controls(page, viewport, f"mobile:{route}")

            assert not errors, f"Mobile browser errors: {errors}"
            ctx.close()
        finally:
            stop_loopback_server(server, thread)


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            for name, viewport in WORKSPACE_VIEWPORTS.items():
                run = run_mobile if viewport["width"] <= 860 else run_desktop
                run(browser, viewport)
                print(f"PASS workspace {name} ({viewport['width']}x{viewport['height']})")
        finally:
            browser.close()


if __name__ == "__main__":
    main()

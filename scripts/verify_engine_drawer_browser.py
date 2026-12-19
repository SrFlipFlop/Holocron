#!/usr/bin/env python3
"""Exercise first-run setup and Engine controls on a private loopback app."""

import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from holocron import app
from holocron.worker import process_next
from scripts.verify_browser import (
    WORKSPACE_VIEWPORTS,
    assert_layout_and_controls,
    attach_error_listeners,
    start_loopback_server,
    stop_loopback_server,
)


def verify(browser, width, height):
    viewport = {"width": width, "height": height}
    with tempfile.TemporaryDirectory() as tmp:
        password = "engine-test"
        database = Path(tmp) / "engine.sqlite3"
        server, thread, base = start_loopback_server(database, password)
        context = browser.new_context(viewport=viewport, http_credentials={"username": "owner", "password": password})
        try:
            page = context.new_page()
            errors = []
            attach_error_listeners(page, errors)
            page.goto(base)
            assert page.evaluate("window.__holocronCspListenerInstalled")
            page.locator("[data-dismiss-setup]").click()
            page.reload()
            expect(page.locator("#first-run-setup-card")).to_be_hidden()
            assert_layout_and_controls(page, viewport, "first run")
            drawer = page.locator("#engine-drawer")
            triggers = ["#mob-engine-pill", "#mob-engine-tab"] if width <= 860 else ["#sidebar-engine-trigger"]
            for trigger in triggers:
                page.locator(trigger).click()
                expect(drawer).to_be_visible()
                assert_layout_and_controls(page, viewport, trigger)
                page.keyboard.press("Escape")
                expect(drawer).to_be_hidden()
            page.locator(triggers[0]).click()
            drawer.locator("#engine-depth").select_option("deep")
            drawer.locator('[data-form="depth"] button').click()
            expect(drawer.locator("#engine-depth")).to_have_value("deep")
            drawer.locator('[data-form="robots"] button').click()
            expect(drawer.locator('[data-form="robots"] button')).to_have_text("Strict")
            expect(drawer.locator("#engine-depth")).to_have_value("deep")
            assert_layout_and_controls(page, viewport, "saved settings")
            app.capture(database, "https://example.com/engine", "Personal note")
            page.goto(base)
            page.locator(triggers[0]).click()
            drawer.locator("#engine-depth").select_option("modest")
            expect(drawer.locator('a[href="/?status=working"] strong')).to_have_text("1")
            assert process_next(
                database,
                fetcher=lambda _: {"title": "Report", "publisher": "Example", "text": "The project launched in June."},
                analyzer=lambda _: {
                    "brief_summary": "June launch.", "detailed_summary": "The project launched in June.",
                    "takeaways": [{"kind": "claim", "text": "The project launched in June."}],
                    "claims": [{"text": "The project launched in June.", "passage_id": 1}],
                    "topic": "Projects", "page_change": "The project launched in June.",
                },
            ) == "proposed"
            expect(drawer.locator('a[href="/?status=ready"] strong')).to_have_text("1", timeout=8000)
            expect(drawer.locator("#engine-depth")).to_have_value("modest")
            page.goto(base + "/settings")
            page.locator(triggers[0]).click()
            drawer.get_by_role("link", name="Refresh").click()
            expect(drawer).to_be_visible()
            assert not errors, errors
            print(f"Engine {width}x{height} passed")
        finally:
            context.close()
            stop_loopback_server(server, thread)


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for viewport in WORKSPACE_VIEWPORTS.values():
            verify(browser, **viewport)
        browser.close()

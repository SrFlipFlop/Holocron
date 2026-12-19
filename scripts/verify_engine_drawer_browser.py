#!/usr/bin/env python3
"""Exercise first-run setup and Engine controls on a private loopback app."""

import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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
        server, thread, base = start_loopback_server(Path(tmp) / "engine.sqlite3", password)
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

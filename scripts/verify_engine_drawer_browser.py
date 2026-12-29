#!/usr/bin/env python3
"""Exercise first-run setup and Engine controls on a private loopback app."""

import json
from io import BytesIO
import sys
from unittest.mock import patch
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
        server.credentials = Path(tmp) / "fixture.json"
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
            engine = page.locator("main")
            triggers = ["#mob-engine-pill", "#mob-engine-tab"] if width <= 860 else ["#sidebar-engine-trigger"]
            for trigger in triggers:
                page.locator(trigger).focus()
                page.keyboard.press("Enter")
                expect(page).to_have_url(base + "/engine")
                expect(engine.get_by_role("heading", name="Engine", exact=True)).to_be_visible()
                expect(engine.get_by_role("button", name="Enable analysis")).to_be_disabled()
                assert_layout_and_controls(page, viewport, trigger)
                page.go_back()
            page.locator(triggers[0]).click()
            server.credentials.write_text(json.dumps({
                "client_id": "fixture", "scopes": ["chatgpt.tokens.use.direct"],
                "access_token": "fixture", "expires_at": 4102444800,
            }))
            server.credentials.chmod(0o600)
            catalog = {"models": [{"slug": slug, "visibility": "list"} for slug in ("first", "second")]}
            with patch("holocron.chatgpt_auth.urlopen", return_value=BytesIO(json.dumps(catalog).encode())):
                engine.get_by_role("button", name="Refresh models").press("Enter")
                expect(engine.locator("#rt-model")).to_be_enabled()
            engine.locator("#rt-model").select_option("second")
            engine.get_by_role("button", name="Save model").press("Enter")
            expect(engine.locator("#setup")).to_contain_text("second")
            engine.locator('[name="plan_consent"]').press("Space")
            engine.get_by_role("button", name="Enable analysis").press("Enter")
            expect(engine.get_by_role("button", name="Pause background analysis")).to_be_visible()
            engine.locator("#engine-depth").select_option("deep")
            engine.locator('[data-form="depth"] button').click()
            expect(engine.locator("#engine-depth")).to_have_value("deep")
            engine.locator('[data-form="robots"] button').click()
            expect(engine.locator('[data-form="robots"] button')).to_have_text("Strict")
            expect(engine.locator("#engine-depth")).to_have_value("deep")
            assert_layout_and_controls(page, viewport, "saved settings")
            app.capture(database, "https://example.com/engine", "Personal note")
            page.goto(base)
            page.locator(triggers[0]).click()
            engine.locator("#engine-depth").select_option("modest")
            expect(engine.locator('a[href="/?status=working"] strong')).to_have_text("1")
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
            expect(engine.locator('a[href="/?status=ready"] strong')).to_have_text("1", timeout=8000)
            expect(engine.locator("#engine-depth")).to_have_value("modest")
            page.goto(base + "/settings")
            expect(engine.locator("#setup")).to_contain_text("second")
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

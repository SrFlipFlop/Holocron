#!/usr/bin/env python3
"""Exercise paste, keyboard submission and validation in a synthetic private library."""
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from verify_browser import VIEWPORTS, assert_layout_and_controls, start_loopback_server, stop_loopback_server


def paste(page, selector, text):
    page.focus(selector)
    page.evaluate("text => navigator.clipboard.writeText(text)", text)
    page.keyboard.press("Control+v")
    page.wait_for_function("([id, text]) => document.querySelector(id).value === text", arg=[selector, text])


def exercise(browser, entry, database):
    mobile = entry == "mobile"
    viewport = VIEWPORTS["mobile" if mobile else "desktop"]
    password = "temporary-owner"
    context = browser.new_context(
        viewport=viewport, is_mobile=mobile, has_touch=mobile,
        permissions=["clipboard-read", "clipboard-write"],
        http_credentials={"username": "owner", "password": password},
    )
    server, thread, base = start_loopback_server(database, password)
    try:
        page = context.new_page()
        page.set_default_timeout(10000)
        selector = {"mobile": "#mobile-capture-url", "top": "#drop-url", "inbox": "#url"}[entry]

        def submit(text):
            page.goto(base + "/inbox")
            if mobile:
                page.tap("#mob-capture-fab")
            paste(page, selector, text)
            if entry == "top":
                page.press(selector, "Enter")
            else:
                form = page.locator(selector).locator("..")
                form.locator('[name="note"]').fill("Private idea")
                form.locator('button[type="submit"]').press("Enter")

        oversized = "Sample " + "x" * 40000
        submit(oversized)
        assert page.input_value(selector) == oversized
        assert "40,000" in page.locator('[role="alert"]:visible').first.inner_text()
        submit("http://localhost/blocked")
        assert "No source items were saved" in page.inner_text("main")
        assert page.input_value("#retry-url") == "http://localhost/blocked"
        assert_layout_and_controls(page, viewport, entry + ":rejected")

        submit("https://example.com/a\nhttps://example.com/a#same\nbad")
        assert "1 new · 1 duplicate · 1 invalid" in page.inner_text("main")
        page.get_by_role("link", name="Cancel", exact=True).click()
        assert "0 waiting jobs" in page.inner_text("main")

        text = "Pasted source evidence.\n\nSee (https://example.com/a), or https://example.com/b."
        submit(text)
        assert page.input_value("#text-source") == text
        assert page.input_value("#text-note") == ("" if entry == "top" else "Private idea")
        assert page.locator('main [name="link"]').count() == 2
        assert_layout_and_controls(page, viewport, entry + ":mixed")
        page.locator("main .text-capture-panel summary").press("Enter")
        page.locator('main [name="link"]').last.check()
        page.locator("main .text-capture-panel summary").press("Enter")
        assert page.input_value("#text-source") == text
        page.fill("#text-title", "Synthetic source")
        page.fill("#text-attribution", "Fixture author")
        page.select_option("#text-coverage", "excerpt")
        page.locator('main form[action="/capture/text"] button').press("Enter")
        page.wait_for_url("**/items/1")
        stop_loopback_server(server, thread)
        server, thread, base = start_loopback_server(database, password)
        page.goto(base + "/items/1")
        for value in ("Synthetic source", "Fixture author", "Coverage: excerpt", "Pasted source evidence."):
            assert value in page.inner_text("main"), value
        submit(text)
        page.get_by_text("Social post · Choose article, post or both").press("Enter")
        page.check('input[name="scope"][value="both"]')
        page.select_option("#destination", "https://example.com/b")
        page.fill("#permalink", "https://linkedin.com/posts/42")
        page.select_option("#post-coverage", "excerpt")
        assert_layout_and_controls(page, viewport, entry + ":post")
        page.locator('form[action="/capture/post"] button').press("Enter")
        page.wait_for_url("**/items/2")
        assert "Both · Linked article" in page.inner_text("main")
        page.goto(base + "/items/3")
        assert "Both · Supplied post (excerpt)" in page.inner_text("main")
        print("PASS capture", entry)
    finally:
        context.close()
        stop_loopback_server(server, thread)


if __name__ == "__main__":
    with sync_playwright() as playwright, tempfile.TemporaryDirectory() as tmp:
        browser = playwright.chromium.launch()
        try:
            for entry in ("top", "inbox", "mobile"):
                exercise(browser, entry, Path(tmp) / (entry + ".sqlite3"))
        finally:
            browser.close()

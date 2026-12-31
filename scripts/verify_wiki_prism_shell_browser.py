"""Headless Chromium verification for the R3-A Wiki Prism shell (#99)."""
import base64
import os
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

from holocron import app
from holocron.worker import process_next

CHROME_FALLBACK = "/home/srflipflop/.cache/ms-playwright/chromium_headless_shell-1259/chrome-headless-shell-linux64/chrome-headless-shell"


def _launch_args():
    kwargs = {"headless": True}
    if os.path.isfile(CHROME_FALLBACK):
        kwargs["executable_path"] = CHROME_FALLBACK
    return kwargs


def _verify_viewport(browser, base_url, auth_header, viewport, is_mobile=False):
    context = browser.new_context(
        viewport=viewport,
        extra_http_headers={"Authorization": auth_header},
    )
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda err: errors.append(f"pageerror: {err}"))
    page.on("console", lambda msg: errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None)

    page.goto(f"{base_url}/", wait_until="networkidle")
    assert page.locator("aside.sidebar").count() == 0, "Left sidebar must not exist"
    assert page.locator("#reader-overlay").count() == 0, "Slide-over reader drawer must not exist"
    overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
    assert not overflow, f"Horizontal overflow detected at {viewport}"

    if is_mobile:
        mob_nav = page.locator(".wp-mob-nav")
        assert mob_nav.is_visible(), "Mobile bottom nav must be visible"
        header_h = page.locator(".wp-top").evaluate("el => el.getBoundingClientRect().height")
        assert header_h <= 60, f"Mobile header must fit on one row (got {header_h}px)"
        page.click("#wp-mob-more-toggle")
        assert page.locator("#wp-mob-more-sheet").is_visible(), "Mobile More sheet should open"
        page.keyboard.press("Escape")
        assert page.locator("#wp-mob-more-sheet").is_hidden(), "Escape should close mobile More sheet"
    else:
        assert page.locator(".wp-nav").is_visible(), "Desktop primary nav must be visible"
        page.click("#wp-more-toggle")
        assert page.locator("#wp-more-menu").is_visible(), "Desktop More menu should open"
        page.keyboard.press("Escape")
        assert page.locator("#wp-more-menu").is_hidden(), "Escape should close Desktop More menu"

        # Empty focus opens nothing
        page.click("#drop-url")
        assert page.locator("#wp-cap-popover").is_hidden(), "Empty focus must not open popover"

        # Non-URL text opens search-only dropdown
        page.fill("#drop-url", "Kernel")
        page.locator("#wp-cap-popover").wait_for(state="visible", timeout=5000)
        assert "Kernel Isolation Paper" in page.locator("#wp-cap-popover").inner_text()
        page.keyboard.press("Escape")

        # Duplicate URL shows inline notice
        page.fill("#drop-url", "https://example.com/kernel-paper")
        page.click("#wp-cap-submit")
        page.locator("#wp-cap-popover").wait_for(state="visible", timeout=5000)
        assert "Already saved" in page.locator("#wp-cap-popover").inner_text()
        assert "Open page" in page.locator("#wp-cap-popover").inner_text()

        # Primary route check
        page.goto(f"{base_url}/map", wait_until="networkidle")
        assert "Knowledge map" in page.locator("h1").inner_text()

    assert not errors, f"Browser errors at {viewport}: {errors}"
    context.close()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "verify99.sqlite3"
        pw = "verify-pw-99"
        app.initialize(db)
        app.capture(db, "https://example.com/kernel-paper", "PRIVATE_NOTE_NOT_SEARCHABLE")
        process_next(
            db,
            lambda _: {"title": "Kernel Isolation Paper", "publisher": "Example", "text": "Kernel isolation evidence text."},
            lambda _: {
                "brief_summary": "Kernel isolation brief.",
                "detailed_summary": "Kernel isolation detailed.",
                "takeaways": [{"kind": "claim", "text": "Isolation limits blast radius."}],
                "claims": [{"text": "Isolation limits blast radius.", "passage_id": 1}],
                "topic": "Systems Security",
            },
        )
        server = app.create_server("127.0.0.1", 0, db, pw)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            token = base64.b64encode(f"owner:{pw}".encode()).decode()
            auth_header = f"Basic {token}"
            with sync_playwright() as p:
                browser = p.chromium.launch(**_launch_args())
                try:
                    _verify_viewport(browser, base_url, auth_header, {"width": 1280, "height": 800}, is_mobile=False)
                    _verify_viewport(browser, base_url, auth_header, {"width": 1440, "height": 900}, is_mobile=False)
                    _verify_viewport(browser, base_url, auth_header, {"width": 390, "height": 844}, is_mobile=True)
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
    print("PASS: Wiki Prism shell verified across 1280x800, 1440x900, and 390x844")


if __name__ == "__main__":
    main()

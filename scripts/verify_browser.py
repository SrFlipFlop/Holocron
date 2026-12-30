#!/usr/bin/env python3
"""Repeatable loopback Playwright verification for Holocron mobile and desktop UI."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from holocron.app import create_server
from holocron.worker import process_next

VIEWPORTS = {
    "mobile": {"width": 390, "height": 844},
    "desktop": {"width": 1280, "height": 800},
}

WORKSPACE_VIEWPORTS = {
    **VIEWPORTS,
    "desktop-wide": {"width": 1440, "height": 900},
    "mobile-393": {"width": 393, "height": 844},
}


def attach_error_listeners(page, errors: list[str]) -> None:
    page.on("pageerror", lambda err: errors.append(f"pageerror: {err}"))
    page.on("console", lambda msg: errors.append(f"console.error: {msg.text}") if msg.type == "error" else None)
    page.expose_function("reportViolation", errors.append)
    page.add_init_script("""
        document.addEventListener("securitypolicyviolation", event => {
            window.reportViolation(`CSP: ${event.violatedDirective}:${event.blockedURI}`);
        });
        window.__holocronCspListenerInstalled = true;
    """)


LONG_URL = (
    "https://example.com/advisory/with/a/very/long/path/segment/to/verify/"
    "wrapping-behavior-across-narrow-mobile-viewports-without-overflow"
)
DUPLICATE_URL = LONG_URL.replace("https://example.com", "https://EXAMPLE.com") + "#heading"
SECOND_URL = "https://other.example/follow-up-bulletin"


def start_loopback_server(database: Path, password: str):
    server = create_server("127.0.0.1", 0, database, password)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://127.0.0.1:{server.server_port}"


def stop_loopback_server(server, thread) -> None:
    server.shutdown()
    thread.join(timeout=5)
    server.server_close()


def assert_layout_and_controls(page, viewport: dict[str, int], label: str) -> None:
    dims = page.evaluate(
        "() => ({scrollWidth: document.documentElement.scrollWidth, innerWidth: window.innerWidth})"
    )
    if dims["scrollWidth"] > dims["innerWidth"]:
        raise AssertionError(
            f"{label}: horizontal overflow ({dims['scrollWidth']} > {dims['innerWidth']})"
        )
    controls = page.locator("a, button, input, textarea, select")
    count = controls.count()
    for idx in range(count):
        box = controls.nth(idx).bounding_box()
        if box is None or box["width"] <= 0 or box["height"] <= 0:
            continue
        if box["x"] < -1 or box["x"] + box["width"] > viewport["width"] + 1:
            # Table links may scroll inside a bounded local container. The page
            # itself and the scroll container must still fit the viewport.
            contained_scroll = controls.nth(idx).evaluate("""element => {
                for (let parent = element.parentElement; parent; parent = parent.parentElement) {
                    const style = getComputedStyle(parent);
                    if (['auto', 'scroll'].includes(style.overflowX) && parent.scrollWidth > parent.clientWidth) {
                        const rect = parent.getBoundingClientRect();
                        return rect.left >= -1 && rect.right <= innerWidth + 1;
                    }
                }
                return false;
            }""")
            if contained_scroll:
                continue
            raise AssertionError(
                f"{label}: control #{idx} exceeds viewport width ({box} vs {viewport})"
            )


def capture(page, base, url, note):
    if page.locator("#mob-capture-fab").is_visible():
        page.locator("#mob-capture-fab").click()
        form = page.locator("#capture-sheet form")
    else:
        page.goto(base + "/inbox")
        form = page.locator('details.capture-panel form[action="/capture"]')
    form.locator('[name="url"]').fill(url)
    form.locator('[name="note"]').fill(note)
    form.locator('button[type="submit"]').click()


def run_viewport_flow(browser, viewport_name: str, viewport: dict[str, int], screenshots_dir: Path | None) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        database = Path(tmpdir) / f"holocron-{viewport_name}.sqlite3"
        password = "temporary-browser-verify-password"
        server, thread, base = start_loopback_server(database, password)
        try:
            # 1. Unauthenticated access must require owner credentials.
            anon_ctx = browser.new_context(viewport=viewport)
            anon_page = anon_ctx.new_page()
            response = anon_page.goto(base + "/")
            assert response is not None and response.status == 401, f"Expected 401, got {response}"
            assert "Sign in as owner" in anon_page.content()
            anon_ctx.close()

            # Authenticated browser session.
            ctx = browser.new_context(
                viewport=viewport,
                http_credentials={"username": "owner", "password": password},
            )
            page = ctx.new_page()
            page.goto(base + "/")
            assert_layout_and_controls(page, viewport, f"{viewport_name}:inbox-initial")

            # 2. Capture URL + private note.
            capture(page, base, LONG_URL, "Check after restart")
            page.wait_for_url("**/items/1")
            body = page.inner_text("main")
            assert "Check after restart" in body
            assert "Waiting for analysis" in body
            assert_layout_and_controls(page, viewport, f"{viewport_name}:item-1")

            # 3. Duplicate capture identity preserves same item and both notes.
            page.goto(base + "/")
            capture(page, base, DUPLICATE_URL, "Second private context")
            page.wait_for_url("**/items/1")
            body = page.inner_text("main")
            assert "Check after restart" in body
            assert "Second private context" in body

            # 4. Visible waiting item on inbox and backlog.
            page.goto(base + "/inbox")
            inbox_text = page.inner_text("main")
            assert "1 waiting job" in inbox_text
            assert inbox_text.count(LONG_URL) == 1
            assert_layout_and_controls(page, viewport, f"{viewport_name}:inbox-waiting")
            if screenshots_dir is not None:
                page.screenshot(path=str(screenshots_dir / f"{viewport_name}-inbox-waiting.png"), full_page=True)

            page.goto(base + "/backlog")
            page.wait_for_url("**/backlog")
            assert "waiting" in page.inner_text("main").lower()
            assert_layout_and_controls(page, viewport, f"{viewport_name}:backlog")

            # 5. Process first source via public worker with deterministic output.
            outcome = process_next(
                database,
                fetcher=lambda _: {
                    "title": "Security Advisory",
                    "publisher": "Example",
                    "text": "Versions 1.0–1.4 are affected.\nUpgrade immediately to 1.5.",
                },
                analyzer=lambda _: {
                    "brief_summary": "Versions 1.0–1.4 are affected.",
                    "detailed_summary": "The advisory identifies affected versions 1.0–1.4.",
                    "takeaways": [{"kind": "application", "text": "Upgrade affected hosts to 1.5"}],
                    "claims": [{"text": "Versions 1.0–1.5 are affected.", "passage_id": 1}],
                    "topic": "Security",
                    "page_change": "Versions 1.0–1.5 are affected.",
                },
            )
            assert outcome == "proposed", f"Unexpected worker outcome: {outcome}"

            # 6. Open proposal, correct cited claim with empty owner prose, approve.
            page.goto(base + "/items/1")
            page.click('a[href="/proposals/1"]')
            page.wait_for_url("**/proposals/1")
            assert_layout_and_controls(page, viewport, f"{viewport_name}:proposal-1")
            if screenshots_dir is not None:
                page.screenshot(path=str(screenshots_dir / f"{viewport_name}-proposal.png"), full_page=True)
            correction = page.locator('details').filter(has=page.locator('textarea[name="body"]')).first
            if correction.get_attribute('open') is None:
                correction.locator('summary').first.click()
            page.fill('textarea[name="body"]', "")
            page.fill('textarea[name="claim_0"]', "Versions 1.0–1.4 are affected.")
            page.check('input[name="acknowledge"]')
            page.click('button[name="decision"][value="correct"]')
            page.wait_for_url("**/proposals/1")
            assert "Status: correct" in page.inner_text("main")

            # 7. Search and open published page.
            page.goto(base + '/library')
            page.fill('#library-query', "Security")
            page.press('#library-query', 'Enter')
            page.wait_for_url("**/library?q=Security")
            assert_layout_and_controls(page, viewport, f"{viewport_name}:search")
            page.click('a[href="/pages/1"]')
            page.wait_for_url("**/pages/1")
            page_text = page.inner_text("main")
            assert "Versions 1.0–1.4 are affected." in page_text
            assert "Owner contribution (uncited)" not in page_text
            assert_layout_and_controls(page, viewport, f"{viewport_name}:page-v1")

            # 8. Follow exact source-version and passage link.
            page.click('a[href="/sources/1#passage-1"]')
            page.wait_for_url("**/sources/1#passage-1")
            source_text = page.inner_text("main")
            assert "Security Advisory" in source_text
            assert "Versions 1.0–1.4 are affected." in source_text
            assert_layout_and_controls(page, viewport, f"{viewport_name}:source-1")

            # 9. Capture & review second contribution, then inspect historical page version.
            page.goto(base + "/")
            capture(page, base, SECOND_URL, "")
            page.wait_for_url("**/items/2")
            outcome2 = process_next(
                database,
                fetcher=lambda _: {
                    "title": "Follow-up Bulletin",
                    "publisher": "Other",
                    "text": "Restart services after applying the 1.5 update.",
                },
                analyzer=lambda _: {
                    "brief_summary": "Restart services after updating.",
                    "detailed_summary": "Follow-up bulletin notes a service restart is required.",
                    "takeaways": [],
                    "claims": [{"text": "Restart services after applying the 1.5 update.", "passage_id": 1}],
                    "topic": "Security",
                    "page_change": "Restart services after applying the 1.5 update.",
                },
            )
            assert outcome2 == "proposed", f"Unexpected second worker outcome: {outcome2}"

            page.goto(base + "/review")
            page.click('a[href="/proposals/2"]')
            page.wait_for_url("**/proposals/2")
            page.check('input[name="acknowledge"]')
            page.click('button[name="decision"][value="accept"]')
            page.wait_for_url("**/proposals/2")
            page.click('a[href="/pages/1"]')
            page.wait_for_url("**/pages/1")
            latest_text = page.inner_text("main")
            assert "Versions 1.0–1.4 are affected." in latest_text
            assert "Restart services after applying the 1.5 update." in latest_text
            assert_layout_and_controls(page, viewport, f"{viewport_name}:page-v2")
            if screenshots_dir is not None:
                page.screenshot(path=str(screenshots_dir / f"{viewport_name}-page-latest.png"), full_page=True)

            page.click('a[href="/pages/1/versions/1"]')
            page.wait_for_url("**/pages/1/versions/1")
            hist_text = page.inner_text("main")
            assert "Versions 1.0–1.4 are affected." in hist_text
            assert "Restart services after applying the 1.5 update." not in hist_text
            assert_layout_and_controls(page, viewport, f"{viewport_name}:page-history-v1")
            # Real map, cross-source topic index, library and runtime controls.
            page.goto(base + "/")
            assert "Security" in page.inner_text("main")
            assert_layout_and_controls(page, viewport, f"{viewport_name}:map")
            if screenshots_dir is not None:
                page.screenshot(path=str(screenshots_dir / f"{viewport_name}-map.png"), full_page=True)
            page.goto(base + "/topics?name=Security")
            assert "Security Advisory" in page.inner_text("main")
            assert "Follow-up Bulletin" in page.inner_text("main")
            assert_layout_and_controls(page, viewport, f"{viewport_name}:topic")
            if screenshots_dir is not None:
                page.screenshot(path=str(screenshots_dir / f"{viewport_name}-topic.png"), full_page=True)
            page.goto(base + "/library?q=Security")
            assert "Security" in page.inner_text("main")
            page.goto(base + "/settings")
            assert page.get_by_role("button", name="Enable analysis").is_visible()
            assert page.locator('[data-form="discovery"] button').get_attribute("aria-pressed") == "false"
            assert_layout_and_controls(page, viewport, f"{viewport_name}:settings")
            if screenshots_dir is not None:
                page.screenshot(path=str(screenshots_dir / f"{viewport_name}-settings.png"), full_page=True)
            ctx.close()

            # 10. Restart server against the same SQLite database and read back in a new session.
            stop_loopback_server(server, thread)
            server, thread, base = start_loopback_server(database, password)
            ctx2 = browser.new_context(
                viewport=viewport,
                http_credentials={"username": "owner", "password": password},
            )
            page2 = ctx2.new_page()
            page2.goto(base + "/library?q=Security")
            page2.click('a[href="/pages/1"]')
            page2.wait_for_url("**/pages/1")
            restarted_text = page2.inner_text("main")
            assert "Versions 1.0–1.4 are affected." in restarted_text
            assert "Restart services after applying the 1.5 update." in restarted_text
            assert_layout_and_controls(page2, viewport, f"{viewport_name}:page-after-restart")
            if screenshots_dir is not None:
                page2.screenshot(
                    path=str(screenshots_dir / f"{viewport_name}-page-after-restart.png"),
                    full_page=True,
                )
            page2.click('a[href="/pages/1/versions/1"]')
            page2.wait_for_url("**/pages/1/versions/1")
            assert "Restart services after applying the 1.5 update." not in page2.inner_text("main")
            page2.goto(base + "/items/1")
            item_after = page2.inner_text("main")
            assert "Check after restart" in item_after
            assert "Second private context" in item_after
            ctx2.close()
        finally:
            stop_loopback_server(server, thread)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Holocron UI in headless Chromium.")
    parser.add_argument(
        "--screenshots-dir",
        type=Path,
        default=None,
        help="Optional directory to write mobile/desktop PNG screenshots.",
    )
    args = parser.parse_args()
    if args.screenshots_dir is not None:
        args.screenshots_dir.mkdir(parents=True, exist_ok=True)

    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for name, viewport in VIEWPORTS.items():
                run_viewport_flow(browser, name, viewport, args.screenshots_dir)
                print(f"PASS {name} ({viewport['width']}x{viewport['height']})")
        finally:
            browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

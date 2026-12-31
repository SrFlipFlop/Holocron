"""Headless Chromium verification for R3-A Wiki Prism Needs Fix Recovery Cards & Workbench (#102)."""
import os
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

from holocron import app
from holocron.db import connect

CHROME_FALLBACK = (
    "/home/srflipflop/.cache/ms-playwright/chromium_headless_shell-1259/"
    "chrome-headless-shell-linux64/chrome-headless-shell"
)


def _launch_args():
    kwargs = {"headless": True}
    if os.path.isfile(CHROME_FALLBACK):
        kwargs["executable_path"] = CHROME_FALLBACK
    return kwargs


def _seed_item(
    db,
    url,
    *,
    title,
    error,
    blocked_size_limit=None,
    blocked_size_declared=None,
    attempts=1,
):
    item_id = app.capture(db, url, "")
    with connect(db) as conn:
        conn.execute("UPDATE source_items SET status = 'needs_owner_action' WHERE id = ?", (item_id,))
        conn.execute(
            "UPDATE jobs SET status = 'needs_owner_action', last_error = ?, attempts = ?, "
            "blocked_size_limit = ?, blocked_size_declared = ? WHERE item_id = ?",
            (error, attempts, blocked_size_limit, blocked_size_declared, item_id),
        )
    return item_id


def _assert_single_external_link(locator, expected_url, label):
    links = locator.locator('a[target="_blank"], a[href^="http://"], a[href^="https://"]')
    count = links.count()
    assert count == 1, f"{label}: expected exactly 1 external link button, got {count}"
    rel = links.first.get_attribute("rel") or ""
    assert "noopener" in rel and "noreferrer" in rel, f"{label}: missing noopener noreferrer ({rel!r})"
    plain = locator.locator("[data-wr-url]").inner_text().strip()
    assert plain == expected_url, f"{label}: plain-text URL mismatch ({plain!r} != {expected_url!r})"


def _verify_viewport(browser, base_url, pw, viewport, items, *, is_mobile=False):
    context = browser.new_context(
        viewport=viewport,
        http_credentials={"username": "owner", "password": pw},
    )
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda err: errors.append(f"pageerror: {err}"))
    page.on(
        "console",
        lambda msg: errors.append(f"console.{msg.type}: {msg.text}")
        if msg.type == "error"
        else None,
    )

    oversized_id, oversized_url = items["oversized"]
    social_id, social_url = items["social"]
    generic_id, generic_url = items["generic"]

    # 1. Home Needs Fix cards
    page.goto(f"{base_url}/", wait_until="networkidle")
    overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
    assert not overflow, f"Horizontal overflow on / at {viewport}"

    for key, (iid, url) in items.items():
        card = page.locator(f'[data-su-card="{iid}"]')
        assert card.is_visible(), f"Card {key} (#{iid}) should be visible at {viewport}"
        _assert_single_external_link(card, url, f"card:{key}@{viewport}")
        assert card.locator(".su-summary").inner_text().strip(), f"Missing 1-line summary on {key}"
        if is_mobile:
            btn_h = card.locator(".wr-open-btn").evaluate("el => el.getBoundingClientRect().height")
            assert btn_h >= 40, f"Mobile open button too small ({btn_h}px) on {key}"

    # Oversized card checks
    ov_card = page.locator(f'[data-su-card="{oversized_id}"]')
    assert ov_card.locator("[data-wr-size-gauge]").is_visible(), "Oversized gauge missing"
    gauge_text = ov_card.locator("[data-wr-size-gauge]").inner_text()
    assert "512 KB" in gauge_text and "4 MB" in gauge_text, f"Gauge labels missing: {gauge_text!r}"
    assert ov_card.locator("[data-wr-extraction-ceiling]").is_visible(), "40,000-char ceiling note missing"
    assert "40,000-character" in ov_card.locator("[data-wr-extraction-ceiling]").inner_text()
    assert ov_card.locator("button", has_text="Retry with larger limit").is_visible()

    # Social card 2-step flow + 3-way scope picker + draft & scope survive reload
    soc_card = page.locator(f'[data-su-card="{social_id}"]')
    assert soc_card.locator("[data-wr-social-steps]").is_visible(), "Social 2-step flow missing"
    picker = soc_card.locator("[data-su-scope-picker]")
    assert picker.is_visible(), "Scope picker missing"
    for label in ("Article only", "Post only", "Both items"):
        assert label in picker.inner_text(), f"Missing scope option {label!r}"
    if is_mobile:
        pill_h = picker.locator(".wr-scope-pill").first.evaluate("el => el.getBoundingClientRect().height")
        assert pill_h >= 44, f"Mobile scope pill hit target too small ({pill_h}px)"

    # Draft + scope persistence across reload (only test once on 1280 desktop to keep state clean)
    if viewport["width"] == 1280:
        draft_text = "Great breakdown of capability sandboxes:\nhttps://research.example/sandbox-browser-test"
        soc_card.locator('input[name="recovery_scope"][value="both"]').check()
        soc_card.locator("[data-su-input]").fill(draft_text)
        soc_card.locator('[data-su-status][data-draft-state="saved"]').wait_for(state="visible", timeout=5000)
        page.reload(wait_until="networkidle")
        soc_after = page.locator(f'[data-su-card="{social_id}"]')
        assert soc_after.locator('input[name="recovery_scope"][value="both"]').is_checked(), (
            "Selected scope must survive reload"
        )
        assert "sandbox-browser-test" in soc_after.locator("[data-su-input]").input_value(), (
            "Draft text must survive reload"
        )
        # Clear via discard form so subsequent viewports start clean
        page.evaluate(
            f"""() => {{
              const d = document.querySelector('[data-su-discard="{social_id}"]');
              if (d) d.dispatchEvent(new Event('submit', {{ cancelable: true }}));
              localStorage.clear();
            }}"""
        )

    # 2. Recovery Workbench views
    for key, (iid, url) in items.items():
        page.goto(f"{base_url}/items/{iid}/recover", wait_until="networkidle")
        wb_overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
        assert not wb_overflow, f"Horizontal overflow on /items/{iid}/recover at {viewport}"
        wb = page.locator(f'[data-recovery-workbench="{iid}"]')
        assert wb.is_visible(), f"Workbench {key} missing"
        _assert_single_external_link(wb, url, f"workbench:{key}@{viewport}")
        if key == "oversized":
            assert wb.locator("[data-wr-size-gauge]").is_visible()
            assert wb.locator("[data-wr-extraction-ceiling]").is_visible()
        elif key == "social":
            assert wb.locator("[data-wr-social-steps]").is_visible()
            assert wb.locator("[data-su-scope-picker]").is_visible()

    assert not errors, f"Browser/CSP errors at {viewport}: {errors}"
    context.close()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "verify102.sqlite3"
        pw = "verify-pw-102"
        app.initialize(db)
        items = {
            "oversized": (
                _seed_item(
                    db,
                    "https://publisher.example/heavy-paper-1-2mb",
                    title="Heavy HTML Research Paper",
                    error=(
                        "Article fetch: Response exceeds the configured size limit of 512,000 bytes "
                        "(declared 1,200,000 bytes)."
                    ),
                    blocked_size_limit=512_000,
                    blocked_size_declared=1_200_000,
                    attempts=2,
                ),
                "https://publisher.example/heavy-paper-1-2mb",
            ),
            "social": (
                _seed_item(
                    db,
                    "https://www.linkedin.com/posts/researcher_agent-isolation-2026",
                    title="LinkedIn Post on Agent Isolation",
                    error="Article fetch: HTTP Error 403: Forbidden",
                ),
                "https://www.linkedin.com/posts/researcher_agent-isolation-2026",
            ),
            "generic": (
                _seed_item(
                    db,
                    "https://blog.example/temporary-outage",
                    title="Temporary Outage Post",
                    error="Article fetch: HTTP Error 503: Service Unavailable",
                ),
                "https://blog.example/temporary-outage",
            ),
        }
        server = app.create_server("127.0.0.1", 0, db, pw)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            with sync_playwright() as p:
                browser = p.chromium.launch(**_launch_args())
                try:
                    _verify_viewport(browser, base_url, pw, {"width": 1280, "height": 800}, items)
                    _verify_viewport(browser, base_url, pw, {"width": 1440, "height": 900}, items)
                    _verify_viewport(
                        browser, base_url, pw, {"width": 390, "height": 844}, items, is_mobile=True
                    )
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
    print("PASS: Wiki Prism Needs Fix Recovery verified across 1280x800, 1440x900, and 390x844")


if __name__ == "__main__":
    main()

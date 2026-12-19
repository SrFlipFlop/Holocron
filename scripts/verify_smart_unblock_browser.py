#!/usr/bin/env python3
"""Deterministic desktop (1280x800) & mobile (390x844) Playwright verification for #33 smart unblock."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from holocron import app
from holocron.db import connect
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
        lambda msg: errors.append(f"console.{msg.type}: {msg.text}")
        if msg.type == "error"
        else None,
    )
    page.add_init_script(
        """() => {
            window.__holocronCspViolations = [];
            document.addEventListener('securitypolicyviolation', (ev) => {
                window.__holocronCspViolations.push(`${ev.violatedDirective}:${ev.blockedURI}`);
            });
        }"""
    )


def _assert_obsidian_single_style_no_overflow(page, viewport: dict, label: str) -> None:
    info = page.evaluate(
        """() => ({
            bg: getComputedStyle(document.body).backgroundColor,
            totalStyles: document.querySelectorAll('style').length,
            mainStyles: document.querySelector('main') ? document.querySelector('main').querySelectorAll('style').length : 0,
            csp: window.__holocronCspViolations || [],
            scrollWidth: document.documentElement.scrollWidth,
            clientWidth: document.documentElement.clientWidth,
        })"""
    )
    assert info["bg"] == "rgb(9, 11, 16)", f"{label}: unexpected bg {info['bg']}"
    assert info["totalStyles"] == 1, f"{label}: expected 1 <style>, got {info['totalStyles']}"
    assert info["mainStyles"] == 0, f"{label}: unexpected inline <style> in <main>"
    assert not info["csp"], f"{label}: CSP violations {info['csp']}"
    assert info["scrollWidth"] <= info["clientWidth"] + 1, (
        f"{label}: horizontal overflow {info['scrollWidth']} > {info['clientWidth']}"
    )
    assert_layout_and_controls(page, viewport, label)


def _seed_blocked_fixtures(database: Path) -> dict[str, int]:
    social_id = app.capture(database, "https://www.linkedin.com/posts/alice-smart-unblock", "Original social note")
    http_id = app.capture(database, "http://legacy.example/one", "Plain HTTP note")
    disc_id = app.capture(database, "https://feed.example/story", "Discovery note")
    safety_id = app.capture(database, "https://evil-redirect.example/doc", "Safety note")

    with connect(database) as connection:
        connection.execute("UPDATE source_items SET status='needs_owner_action' WHERE id IN (?, ?, ?, ?)", (social_id, http_id, disc_id, safety_id))
        connection.execute(
            "UPDATE jobs SET status='needs_owner_action', last_error='Article fetch: HTTP 403 Forbidden', "
            "acquisition_scope='personal' WHERE item_id=?",
            (social_id,),
        )
        connection.execute(
            "UPDATE jobs SET status='needs_owner_action', last_error='Host approval required for legacy.example', "
            "blocked_host='legacy.example', blocked_host_reason='plain_http', blocked_host_approvable=1, "
            "acquisition_scope='personal' WHERE item_id=?",
            (http_id,),
        )
        connection.execute(
            "UPDATE jobs SET status='needs_owner_action', last_error='Approve this publisher host in Settings', "
            "blocked_host='feed.example', blocked_host_reason='discovery_host_not_approved', blocked_host_approvable=0, "
            "acquisition_scope='discovery' WHERE item_id=?",
            (disc_id,),
        )
        connection.execute(
            "UPDATE jobs SET status='needs_owner_action', last_error='Blocked redirect to private address 127.0.0.1', "
            "blocked_host=NULL, blocked_host_reason=NULL, blocked_host_approvable=0, "
            "acquisition_scope='personal' WHERE item_id=?",
            (safety_id,),
        )
    return {
        "social": social_id,
        "http": http_id,
        "discovery": disc_id,
        "safety": safety_id,
    }


def _verify_viewport(browser, name: str, viewport: dict) -> None:
    with tempfile.TemporaryDirectory(prefix=f"holocron-su-{name}-") as tmpdir:
        database = Path(tmpdir) / f"{name}.sqlite3"
        password = f"smart-unblock-{name}-pw"
        server, thread, base = start_loopback_server(database, password)
        ids = _seed_blocked_fixtures(database)
        errors: list[str] = []
        try:
            ctx = browser.new_context(
                viewport=viewport,
                http_credentials={"username": "owner", "password": password},
            )
            page = ctx.new_page()
            page.set_default_timeout(10000)
            _attach_error_listeners(page, errors)

            # 1. Home strip renders plain-English summaries, collapsed More details, and strict host-approval gating.
            page.goto(base + "/")
            page.wait_for_selector(".inline-unblock-strip")
            _assert_obsidian_single_style_no_overflow(page, viewport, f"{name}:home-strip")

            home_text = page.locator(".inline-unblock-strip").inner_text()
            assert "LinkedIn requires sign-in" in home_text, f"{name}: missing LinkedIn plain summary"
            assert "legacy.example uses plain HTTP" in home_text, f"{name}: missing HTTP plain summary"
            assert "feed.example comes from scheduled discovery" in home_text, f"{name}: missing discovery plain summary"
            assert "private or local address" in home_text, f"{name}: missing safety plain summary"

            # More details collapsed by default across all cards.
            all_closed = page.evaluate(
                "() => Array.from(document.querySelectorAll('.su-more-details')).every(d => !d.open)"
            )
            assert all_closed, f"{name}: expected all More details disclosures to start collapsed"

            # Approve button present ONLY for legacy.example (not discovery or hard safety).
            approve_buttons = page.locator("form[action='/hosts/approve'] button")
            assert approve_buttons.count() == 1, f"{name}: expected 1 approve button, got {approve_buttons.count()}"
            assert "legacy.example" in approve_buttons.first.inner_text()

            # 2. All 3 auto-detection modes live in the single smart input box.
            social_card = page.locator(f"#smart-unblock-{ids['social']}")
            social_form = social_card.locator("[data-su-form]")
            social_input = social_card.locator("[data-su-input]")
            detect_label = social_card.locator("[data-su-detect]")

            social_input.fill("https://publisher.example/direct-article")
            assert social_form.get_attribute("data-detected-mode") == "url"
            assert "URL" in detect_label.inner_text()

            social_input.fill("https://publisher.example/direct-article\nFirst copied paragraph with useful substance.")
            assert social_form.get_attribute("data-detected-mode") == "url_and_text"
            assert "URL + pasted text" in detect_label.inner_text()

            text_only_payload = "Standalone LinkedIn post text copied by the owner for durable local retention."
            social_input.fill(text_only_payload)
            assert social_form.get_attribute("data-detected-mode") == "text"
            assert "Pasted text" in detect_label.inner_text()

            # Expand More details, fill optional fields, wait for silent durable autosave.
            social_card.locator(".su-more-details summary").click()
            assert page.evaluate(
                f"() => document.querySelector('#smart-unblock-{ids['social']} .su-more-details').open"
            ), f"{name}: More details failed to open"
            social_card.locator("input[name='title']").fill("Alice Smart Post")
            social_card.locator("input[name='attribution']").fill("Alice on LinkedIn")
            social_card.locator("select[name='coverage']").select_option("full")
            social_card.locator("input[name='note']").fill("SECRET-BROWSER-PRIVATE-NOTE")
            page.wait_for_function(
                f"() => document.querySelector('#smart-unblock-{ids['social']} [data-su-status]').getAttribute('data-draft-state') === 'saved'"
            )
            assert "Draft saved" in social_card.locator("[data-su-status]").inner_text()
            _assert_obsidian_single_style_no_overflow(page, viewport, f"{name}:home-details-open")

            # Verify autosave did NOT queue worker work.
            assert process_next(
                database,
                fetcher=lambda _u: (_ for _ in ()).throw(AssertionError("must not fetch on autosave")),
                analyzer=lambda _p: (_ for _ in ()).throw(AssertionError("must not analyze on autosave")),
            ) == "idle", f"{name}: autosave unexpectedly queued work"

            # 3. Reload survives with restored draft & collapsed More details.
            page.reload()
            page.wait_for_selector(f"#smart-unblock-{ids['social']}")
            assert page.locator(f"#smart-unblock-{ids['social']} [data-su-input]").input_value() == text_only_payload
            assert "Draft saved" in page.locator(f"#smart-unblock-{ids['social']} [data-su-status]").inner_text()
            assert not page.evaluate(
                f"() => document.querySelector('#smart-unblock-{ids['social']} .su-more-details').open"
            ), f"{name}: More details should collapse again on reload"

            # 4. Full server restart survives with restored draft.
            stop_loopback_server(server, thread)
            server, thread, base = start_loopback_server(database, password)
            page.goto(base + "/")
            page.wait_for_selector(f"#smart-unblock-{ids['social']}")
            assert page.locator(f"#smart-unblock-{ids['social']} [data-su-input]").input_value() == text_only_payload
            assert "Draft saved" in page.locator(f"#smart-unblock-{ids['social']} [data-su-status]").inner_text()
            _assert_obsidian_single_style_no_overflow(page, viewport, f"{name}:home-after-restart")

            # 5. Discard draft via sibling form inside More details actually clears draft.
            social_card = page.locator(f"#smart-unblock-{ids['social']}")
            social_card.locator(".su-more-details summary").click()
            social_card.locator("button:has-text('Discard draft')").click()
            page.wait_for_url(f"{base}/items/{ids['social']}")
            page.wait_for_selector("#smart-unblock")
            assert page.locator("#smart-unblock [data-su-input]").input_value() == ""
            _assert_obsidian_single_style_no_overflow(page, viewport, f"{name}:item-after-discard")

            # Verify /items/<id> consolidated triple forms away.
            assert page.locator("#guided-recovery").count() == 0
            assert page.locator("#recover-link").count() == 0
            assert page.locator("#recover-text").count() == 0

            # 6. Unblock & analyze submits cleanly and excludes private note from analyzer payload.
            page.locator("#smart-unblock [data-su-input]").fill(text_only_payload)
            page.locator("#smart-unblock .su-more-details summary").click()
            page.locator("#smart-unblock input[name='note']").fill("SECRET-SUBMIT-PRIVATE-NOTE")
            # The smart POST redirects back to this same URL after any pending autosave.
            with page.expect_navigation(wait_until="domcontentloaded"):
                page.locator("#smart-unblock button:has-text('Unblock & analyze')").click()
            page.wait_for_url(f"{base}/items/{ids['social']}")
            assert "Waiting for analysis" in page.content()
            seen_payloads = []
            outcome = process_next(
                database,
                fetcher=lambda _u: (_ for _ in ()).throw(AssertionError("must not refetch supplied text")),
                analyzer=lambda payload: (
                    seen_payloads.append(repr(payload))
                    or {
                        "brief_summary": "Verified browser unblock summary.",
                        "detailed_summary": "Detailed verified browser unblock summary.",
                        "takeaways": [{"kind": "claim", "text": "Unblocked cleanly."}],
                        "claims": [{"text": "Unblocked cleanly.", "passage_id": 1}],
                        "topic": "Verification",
                    }
                ),
            )
            assert outcome == "proposed", f"{name}: unexpected worker outcome {outcome}"
            assert seen_payloads and "SECRET-SUBMIT-PRIVATE-NOTE" not in seen_payloads[0]

            # 7. Hard safety and discovery blocks have NO Approve button on /items/<id>.
            for non_approvable_key in ("discovery", "safety"):
                page.goto(f"{base}/items/{ids[non_approvable_key]}")
                page.wait_for_selector("#smart-unblock")
                assert page.locator("form[action='/hosts/approve']").count() == 0, (
                    f"{name}: unexpected approve button on {non_approvable_key}"
                )
                _assert_obsidian_single_style_no_overflow(page, viewport, f"{name}:item-{non_approvable_key}")

            # 8. One-click host approval works on approvable personal host.
            page.goto(f"{base}/items/{ids['http']}")
            page.wait_for_selector("form[action='/hosts/approve']")
            _assert_obsidian_single_style_no_overflow(page, viewport, f"{name}:item-approvable-http")
            page.locator("form[action='/hosts/approve'] button").click()
            page.wait_for_url(f"{base}/items/{ids['http']}")
            assert page.locator("form[action='/hosts/approve']").count() == 0, (
                f"{name}: approve button should disappear after approval"
            )
            with connect(database) as connection:
                approved = connection.execute(
                    "SELECT host FROM personal_approved_hosts WHERE host = 'legacy.example'"
                ).fetchone()
                job_status = connection.execute(
                    "SELECT status FROM jobs WHERE item_id = ?",
                    (ids["http"],),
                ).fetchone()[0]
            assert approved is not None, f"{name}: legacy.example not saved in personal_approved_hosts"
            assert job_status == "waiting", f"{name}: expected waiting after approve, got {job_status}"

            assert not errors, f"{name}: console/page errors: {errors}"
            ctx.close()
        finally:
            stop_loopback_server(server, thread)


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            _verify_viewport(browser, "desktop", VIEWPORTS["desktop"])
            print("PASS desktop (1280x800)")
            _verify_viewport(browser, "mobile", VIEWPORTS["mobile"])
            print("PASS mobile (390x844)")
        finally:
            browser.close()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Controlled-worker Playwright verification for live workspace refresh (#84)."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from holocron import app, runtime
from holocron.worker import process_next
from scripts.verify_browser import (
    VIEWPORTS,
    assert_layout_and_controls,
    start_loopback_server,
    stop_loopback_server,
)


def _launch_chromium(playwright):
    try:
        return playwright.chromium.launch()
    except Exception:
        cache_root = Path.home() / ".cache" / "ms-playwright"
        for candidate in sorted(cache_root.glob("chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"), reverse=True):
            if candidate.exists():
                return playwright.chromium.launch(executable_path=str(candidate))
        for candidate in sorted(cache_root.glob("chromium-*/chrome-linux64/chrome"), reverse=True):
            if candidate.exists():
                return playwright.chromium.launch(executable_path=str(candidate))
        raise


def _enable_analysis(database: Path, credentials: Path) -> None:
    credentials.write_text(
        json.dumps(
            {
                "client_id": "fixture-client",
                "scopes": ["chatgpt.tokens.use.direct"],
                "access_token": "SYNTHETIC_LIVE_TOKEN",
                "expires_at": 4102444800,
            }
        )
    )
    with app.connect(database) as conn:
        runtime.save(
            conn,
            {
                "analysis_enabled": "yes",
                "plan_consent": "yes",
                "hosts_consent": "yes",
                "allowed_hosts": "example.com",
                "model": "gpt-live-fixture",
                "explanation_depth": "fuller",
            },
            credentials,
        )


def _make_controlled_worker(database: Path, title: str, summary: str, topic: str, *, fail_error: Exception | None = None):
    in_fetch = threading.Event()
    release_fetch = threading.Event()
    in_analyze = threading.Event()
    release_analyze = threading.Event()
    result: dict[str, object] = {}

    def fetcher(_url):
        in_fetch.set()
        release_fetch.wait(timeout=15)
        if fail_error is not None:
            raise fail_error
        return {
            "title": title,
            "publisher": "Example Press",
            "text": f"{summary} Supporting evidence passage for {title}.",
        }

    def analyzer(_payload):
        in_analyze.set()
        release_analyze.wait(timeout=15)
        return {
            "brief_summary": summary,
            "detailed_summary": f"Detailed view: {summary}",
            "takeaways": [{"kind": "claim", "text": summary}],
            "claims": [{"text": summary, "passage_id": 1}],
            "topic": topic,
            "page_change": summary,
        }

    def run():
        try:
            result["outcome"] = process_next(
                database,
                fetcher=fetcher,
                analyzer=analyzer,
                model="fixture",
                app_managed=True,
            )
        except Exception as exc:
            result["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    return thread, in_fetch, release_fetch, in_analyze, release_analyze, result


def _mark_retry_ready(database: Path, item_id: int) -> None:
    with app.connect(database) as conn:
        conn.execute("UPDATE source_items SET status='captured' WHERE id=?", (item_id,))
        conn.execute(
            "UPDATE jobs SET status='waiting', last_error=NULL, retry_at=NULL WHERE item_id=?",
            (item_id,),
        )


def _verify_viewport(browser, name: str, viewport: dict[str, int]) -> None:
    is_desktop = viewport["width"] > 860
    with tempfile.TemporaryDirectory() as tmp:
        password = "live-browser-secret"
        database = Path(tmp) / "live.sqlite3"
        credentials = Path(tmp) / "chatgpt-auth.json"
        _enable_analysis(database, credentials)
        server, thread, base = start_loopback_server(database, password)
        context = browser.new_context(
            viewport=viewport,
            http_credentials={"username": "owner", "password": password},
        )
        try:
            page = context.new_page()
            errors: list[str] = []
            # Allow expected console errors only during intentional 503/401 tests.
            allow_network_errors = False

            def filtered_console(msg):
                if msg.type == "error" and not allow_network_errors:
                    errors.append(f"console.error: {msg.text}")

            page.on("pageerror", lambda err: errors.append(f"pageerror: {err}"))
            page.on("console", filtered_console)
            page.expose_function("reportViolation", errors.append)
            page.add_init_script("""
                document.addEventListener("securitypolicyviolation", event => {
                    window.reportViolation(`CSP: ${event.violatedDirective}:${event.blockedURI}`);
                });
                window.__holocronCspListenerInstalled = true;
            """)

            # ------------------------------------------------------------------
            # A. Success lifecycle on Home with Engine closed + focus/input kept
            # ------------------------------------------------------------------
            item1 = app.capture(database, "https://example.com/live-success", "Synthetic note one")
            page.goto(base + "/")
            assert page.evaluate("window.__holocronCspListenerInstalled")
            assert_layout_and_controls(page, viewport, f"{name}:home-queued")
            expect(page.locator("#engine-summary")).to_have_count(0)
            card1 = page.locator(f'article.bento-card[data-item-id="{item1}"]')
            expect(card1).to_contain_text("Working")
            expect(page.locator('[data-live-region="home-items"]')).to_contain_text("Waiting for analysis")

            if is_desktop:
                drop = page.locator("#drop-url")
                drop.fill("https://unsaved.example/keep-me")
                drop.focus()

            w_thread, in_fetch, rel_fetch, in_analyze, rel_analyze, w_res = _make_controlled_worker(
                database,
                "Synthetic Live Report",
                "Concise live summary.",
                "Live Systems",
            )
            w_thread.start()
            assert in_fetch.wait(timeout=10)
            expect(card1).to_contain_text("Acquiring readable source content", timeout=6000)
            expect(page.locator("#engine-summary")).to_have_count(0)
            assert page.url.rstrip("/") == base.rstrip("/")
            if is_desktop:
                expect(page.locator("#drop-url")).to_have_value("https://unsaved.example/keep-me")
                assert page.evaluate("document.activeElement && document.activeElement.id") == "drop-url"

            rel_fetch.set()
            assert in_analyze.wait(timeout=10)
            expect(card1).to_contain_text("Analysis in progress", timeout=6000)
            expect(page.locator("#engine-summary")).to_have_count(0)
            assert page.url.rstrip("/") == base.rstrip("/")

            rel_analyze.set()
            w_thread.join(timeout=10)
            assert w_res.get("outcome") == "proposed", w_res
            expect(card1).to_contain_text("Ready", timeout=6000)
            expect(card1).to_contain_text("Synthetic Live Report", timeout=6000)
            expect(card1).to_contain_text("Concise live summary.", timeout=6000)
            expect(card1).to_contain_text("Live Systems", timeout=6000)
            expect(card1).to_contain_text("1 takeaway", timeout=6000)
            expect(page.locator('[data-engine-value="waiting_label"]')).to_have_text("0 waiting jobs", timeout=6000)
            if is_desktop:
                expect(page.locator("#drop-url")).to_have_value("https://unsaved.example/keep-me")
                assert page.evaluate("document.activeElement && document.activeElement.id") == "drop-url"
                expect(page.locator('.side-btn[href="/?status=ready"] [data-live-count="ready_count"]')).to_have_text("1")
                expect(page.locator('.side-btn[href="/?status=working"] [data-live-count="working_count"]')).to_have_text("0")
                expect(page.locator(".side-topics")).to_contain_text("Live Systems")
            else:
                expect(page.locator('.mob-filter-bar [data-live-filter-count="ready_count"]')).to_have_text("1")
                expect(page.locator('.mob-filter-bar [data-live-filter-count="working_count"]')).to_have_text("0")
            assert_layout_and_controls(page, viewport, f"{name}:home-ready")

            # Navigate to the dedicated Engine page (#86) afterwards and verify consistent status/counts/usage
            # plus live polling (including offline indicator on failure and recovery).
            trigger = "#sidebar-engine-trigger" if is_desktop else "#mob-engine-pill"
            page.locator(trigger).click()
            summary = page.locator("#engine-summary")
            expect(summary).to_be_visible()
            expect(summary.locator('[data-engine-value="ready"]')).to_have_text("1")
            expect(summary.locator('[data-engine-value="working"]')).to_have_text("0")
            expect(summary.locator('[data-engine-value="admissions_text"]').first).to_contain_text("1 /")
            allow_network_errors = True
            page.route("**/engine/status*", lambda route: route.fulfill(status=503, body="down"))
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            expect(summary.locator("[data-engine-offline]")).to_be_visible(timeout=6000)
            page.unroute("**/engine/status*")
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            expect(summary.locator("[data-engine-offline]")).to_be_hidden(timeout=6000)
            allow_network_errors = False

            # ------------------------------------------------------------------
            # B. Filtered lists: item exits /?status=working & enters /?status=ready
            # ------------------------------------------------------------------
            item2 = app.capture(database, "https://example.com/live-filter-exit", "Note two")
            page.goto(base + "/?status=working")
            card2 = page.locator(f'article.bento-card[data-item-id="{item2}"]')
            expect(card2).to_be_visible()
            assert process_next(
                database,
                fetcher=lambda _: {"title": "Filter Exit Paper", "publisher": "Example", "text": "Filter exit text."},
                analyzer=lambda _: {
                    "brief_summary": "Exited working list.",
                    "detailed_summary": "Exited working list.",
                    "takeaways": [{"kind": "claim", "text": "Exited working list."}],
                    "claims": [{"text": "Exited working list.", "passage_id": 1}],
                    "topic": "Queues",
                    "page_change": "Exited working list.",
                },
                model="fixture",
                app_managed=True,
            ) == "proposed"
            expect(card2).to_have_count(0, timeout=6000)

            page.goto(base + "/?status=ready")
            item3 = app.capture(database, "https://example.com/live-filter-enter", "Note three")
            card3 = page.locator(f'article.bento-card[data-item-id="{item3}"]')
            expect(card3).to_have_count(0)
            assert process_next(
                database,
                fetcher=lambda _: {"title": "Filter Enter Paper", "publisher": "Example", "text": "Filter enter text."},
                analyzer=lambda _: {
                    "brief_summary": "Entered ready list.",
                    "detailed_summary": "Entered ready list.",
                    "takeaways": [{"kind": "claim", "text": "Entered ready list."}],
                    "claims": [{"text": "Entered ready list.", "passage_id": 1}],
                    "topic": "Queues",
                    "page_change": "Entered ready list.",
                },
                model="fixture",
                app_managed=True,
            ) == "proposed"
            expect(card3).to_be_visible(timeout=6000)
            expect(card3).to_contain_text("Filter Enter Paper")

            # ------------------------------------------------------------------
            # C. Failure (needs-fix) + draft preservation + Retry on Home/Inbox/Backlog/Item/Reader
            # ------------------------------------------------------------------
            page.goto(base + "/")
            item4 = app.capture(database, "https://example.com/live-fail", "Note four")
            expect(page.locator(f'article.bento-card[data-item-id="{item4}"]')).to_be_visible(timeout=6000)
            w_fail, in_f, rel_f, _, _, fail_res = _make_controlled_worker(
                database, "Unused", "Unused", "Unused", fail_error=ValueError("HTTP 403 Forbidden")
            )
            w_fail.start()
            assert in_f.wait(timeout=10)
            rel_f.set()
            w_fail.join(timeout=10)
            assert "error" in fail_res
            expect(page.locator(f'article.bento-card[data-item-id="{item4}"]')).to_contain_text("5s fix", timeout=6000)
            expect(page.locator(f"#smart-unblock-{item4}")).to_be_visible(timeout=6000)
            if is_desktop:
                expect(page.locator('.side-btn[href="/?status=blocked"] [data-live-count="blocked_count"]')).to_have_text("1", timeout=6000)

            # Type recovery draft on item4 and keep focus while item5 completes in background.
            su_input = page.locator(f"#su-input-{item4}")
            su_input.fill("https://example.com/unsaved-recovery-draft")
            su_input.focus()
            item5 = app.capture(database, "https://example.com/live-parallel", "Note five")
            assert process_next(
                database,
                fetcher=lambda _: {"title": "Parallel Ready", "publisher": "Example", "text": "Parallel text."},
                analyzer=lambda _: {
                    "brief_summary": "Parallel finished.",
                    "detailed_summary": "Parallel finished.",
                    "takeaways": [{"kind": "claim", "text": "Parallel finished."}],
                    "claims": [{"text": "Parallel finished.", "passage_id": 1}],
                    "topic": "Parallel",
                    "page_change": "Parallel finished.",
                },
                model="fixture",
                app_managed=True,
            ) == "proposed"
            expect(page.locator(f'article.bento-card[data-item-id="{item5}"]')).to_contain_text("Ready", timeout=6000)
            expect(su_input).to_have_value("https://example.com/unsaved-recovery-draft")
            assert page.evaluate(f"document.activeElement && document.activeElement.id === 'su-input-{item4}'")

            # Inbox: preserve #url & #note while item4 retries through acquiring -> analyzing -> ready.
            page.goto(base + "/inbox")
            inbox_url = page.locator("#url")
            inbox_note = page.locator("#note")
            inbox_url.fill("https://unsaved-inbox.example/a")
            inbox_note.fill("Keep this unsaved inbox note")
            inbox_note.focus()
            row4 = page.locator(f'article.source-row[data-item-id="{item4}"]')
            expect(row4).to_contain_text("Blocked")

            _mark_retry_ready(database, item4)
            expect(row4).to_contain_text("Waiting for analysis", timeout=6000)
            w4, in_f4, rel_f4, in_a4, rel_a4, res4 = _make_controlled_worker(
                database, "Recovered Live Title", "Recovered summary.", "Recovery"
            )
            w4.start()
            assert in_f4.wait(timeout=10)
            expect(row4).to_contain_text("Acquiring", timeout=6000)
            rel_f4.set()
            assert in_a4.wait(timeout=10)
            expect(row4).to_contain_text("Analyzing", timeout=6000)
            rel_a4.set()
            w4.join(timeout=10)
            assert res4.get("outcome") == "proposed", res4
            expect(row4).to_contain_text("Analyzed", timeout=6000)
            expect(inbox_url).to_have_value("https://unsaved-inbox.example/a")
            expect(inbox_note).to_have_value("Keep this unsaved inbox note")
            assert page.evaluate("document.activeElement && document.activeElement.id") == "note"

            # Backlog: State: running, Stage: Acquiring/Analyzing, priority input preserved.
            item6 = app.capture(database, "https://example.com/live-backlog", "Note six")
            with app.connect(database) as conn:
                job6_id = conn.execute("SELECT id FROM jobs WHERE item_id=?", (item6,)).fetchone()[0]
            page.goto(base + "/backlog")
            job6_card = page.locator(f'article.pu-job[data-job-id="{job6_id}"]')
            prio_input = job6_card.locator('input[name="priority"]')
            prio_input.fill("42")
            prio_input.focus()
            w6, in_f6, rel_f6, in_a6, rel_a6, res6 = _make_controlled_worker(
                database, "Backlog Paper", "Backlog summary.", "Backlog"
            )
            w6.start()
            assert in_f6.wait(timeout=10)
            expect(job6_card).to_contain_text("State: running", timeout=6000)
            expect(job6_card).to_contain_text("Stage: Acquiring", timeout=6000)
            rel_f6.set()
            assert in_a6.wait(timeout=10)
            expect(job6_card).to_contain_text("Stage: Analyzing", timeout=6000)
            rel_a6.set()
            w6.join(timeout=10)
            assert res6.get("outcome") == "proposed", res6
            expect(job6_card).to_contain_text("State: proposed", timeout=6000)
            expect(prio_input).to_have_value("42")
            assert page.evaluate("document.activeElement && document.activeElement.name") == "priority"
            assert_layout_and_controls(page, viewport, f"{name}:backlog-live")

            # Open Item (/items/<id>): updates without full navigation, keeps <details open> and scroll position.
            item7 = app.capture(
                database,
                "https://example.com/live-item-page",
                "Item live note\n" + ("Additional private context line for scroll verification.\n" * 24),
            )
            page.goto(base + f"/items/{item7}")
            nav_count = [0]
            page.on("framenavigated", lambda frame: nav_count.__setitem__(0, nav_count[0] + 1) if frame == page.main_frame else None)
            page.locator('details[data-details-key="capture-history"] summary').click()
            expect(page.locator('details[data-details-key="capture-history"]')).to_have_attribute("open", "")
            page.evaluate("window.scrollTo(0, 260)")
            scroll_before = page.evaluate("window.scrollY")
            assert scroll_before > 0, f"Expected scrollable item page, got scrollY={scroll_before}"
            w7, in_f7, rel_f7, in_a7, rel_a7, res7 = _make_controlled_worker(
                database, "Live Item Title", "Live item summary text.", "Live Item"
            )
            w7.start()
            assert in_f7.wait(timeout=10)
            expect(page.locator('[data-live-region="item-side"]')).to_contain_text("Acquiring", timeout=6000)
            rel_f7.set()
            assert in_a7.wait(timeout=10)
            expect(page.locator('[data-live-region="item-side"]')).to_contain_text("Analyzing", timeout=6000)
            rel_a7.set()
            w7.join(timeout=10)
            assert res7.get("outcome") == "proposed", res7
            expect(page.locator('[data-live-region="item-header"]')).to_contain_text("Live Item Title", timeout=6000)
            expect(page.locator('[data-live-region="item-content"]')).to_contain_text("Live item summary text.", timeout=6000)
            expect(page.locator('details[data-details-key="capture-history"]')).to_have_attribute("open", "")
            scroll_after = page.evaluate("window.scrollY")
            assert scroll_after > 0, f"Scroll position reset to top during live update (before={scroll_before}, after={scroll_after})"
            assert nav_count[0] == 0, f"Unexpected full navigation on /items/{item7}"
            assert_layout_and_controls(page, viewport, f"{name}:item-live")

            # Slide-Over Reader updates in place when open.
            item8 = app.capture(database, "https://example.com/live-reader", "Reader private note")
            page.goto(base + "/")
            page.locator(f'article.bento-card[data-item-id="{item8}"] [data-open-reader]').click()
            expect(page.locator("#reader-overlay")).to_be_visible()
            expect(page.locator("#reader-body")).to_contain_text("Working")
            assert process_next(
                database,
                fetcher=lambda _: {"title": "Reader Updated Live", "publisher": "Example", "text": "Reader live evidence."},
                analyzer=lambda _: {
                    "brief_summary": "Reader brief arrived live.",
                    "detailed_summary": "Reader detailed arrived live.",
                    "takeaways": [{"kind": "claim", "text": "Reader brief arrived live."}],
                    "claims": [{"text": "Reader brief arrived live.", "passage_id": 1}],
                    "topic": "Reader",
                    "page_change": "Reader brief arrived live.",
                },
                model="fixture",
                app_managed=True,
            ) == "proposed"
            expect(page.locator("#reader-body")).to_contain_text("Reader Updated Live", timeout=6000)
            expect(page.locator("#reader-body")).to_contain_text("Reader brief arrived live.", timeout=6000)
            page.keyboard.press("Escape")
            expect(page.locator("#reader-overlay")).to_be_hidden()

            # ------------------------------------------------------------------
            # D. Request bounding (hidden tab + idle backoff) & stale/reconnect
            # ------------------------------------------------------------------
            status_reqs: list[float] = []
            page.on("request", lambda req: status_reqs.append(time.monotonic()) if "/engine/status" in req.url else None)

            page.evaluate("""() => {
                Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
                document.dispatchEvent(new Event('visibilitychange'));
            }""")
            before_hidden = len(status_reqs)
            page.wait_for_timeout(2500)
            assert len(status_reqs) == before_hidden, f"Polled while hidden: {len(status_reqs) - before_hidden}"

            page.evaluate("""() => {
                Object.defineProperty(document, 'hidden', { configurable: true, get: () => false });
                document.dispatchEvent(new Event('visibilitychange'));
            }""")
            page.wait_for_timeout(800)
            assert len(status_reqs) > before_hidden, "Did not refresh on returning visible"

            # Idle backoff: unchanged idle page makes bounded requests over 7s.
            idle_start = len(status_reqs)
            page.wait_for_timeout(7000)
            idle_count = len(status_reqs) - idle_start
            assert idle_count <= 3, f"Idle polling too frequent: {idle_count} requests in 7s"

            # Stale banner on disconnect + recovery on reconnect.
            allow_network_errors = True
            page.route("**/engine/status*", lambda route: route.fulfill(status=503, body="down"))
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            expect(page.locator("#workspace-live-stale")).to_be_visible(timeout=6000)
            assert_layout_and_controls(page, viewport, f"{name}:stale-banner")
            app.capture(database, "https://example.com/after-reconnect", "Recovered note")
            page.unroute("**/engine/status*")
            retry_btn = page.locator('#workspace-live-stale [data-live-retry]')
            try:
                retry_btn.click(timeout=1500)
            except Exception:
                # Auto-backoff reconnect may recover and hide the banner before click completes.
                pass
            expect(page.locator("#workspace-live-stale")).to_be_hidden(timeout=6000)
            expect(page.locator('[data-live-region="home-items"]')).to_contain_text("after-reconnect", timeout=6000)
            allow_network_errors = False

            # ------------------------------------------------------------------
            # E. Session loss (401) clears private content & reader and stops polling
            # ------------------------------------------------------------------
            # Ensure Slide-Over Reader is open with private text before expiring credentials.
            if is_desktop:
                page.locator("#drop-url").fill("https://private-draft.example/secret")
                page.locator("#global-search").fill("Private Query")
            page.locator(f'article.bento-card[data-item-id="{item8}"] [data-open-reader]').click()
            expect(page.locator("#reader-body")).to_contain_text("Reader private note", timeout=6000)

            allow_network_errors = True
            server.password = "rotated-live-secret"
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            expect(page.locator(".live-signed-out")).to_be_visible(timeout=6000)
            expect(page.locator(".live-signed-out")).to_contain_text("Session ended")
            expect(page.locator("#reader-overlay")).to_be_hidden()
            expect(page.locator("#engine-summary")).to_have_count(0)
            if is_desktop:
                expect(page.locator("#drop-url")).to_have_value("")
                expect(page.locator("#global-search")).to_have_value("")
            else:
                expect(page.locator(".mob-header-title")).to_have_text("Sign in")
            body_text = page.inner_text("body")
            for private_text in ("Reader private note", "Reader Updated Live", "Synthetic Live Report", "Live Systems"):
                assert private_text not in body_text, f"Leaked after session loss: {private_text}"
            after_loss = len(status_reqs)
            page.wait_for_timeout(2500)
            assert len(status_reqs) == after_loss, "Continued polling after session loss"

            assert not errors, errors
            print(f"Live refresh {name} ({viewport['width']}x{viewport['height']}) passed")
        finally:
            context.close()
            stop_loopback_server(server, thread)


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = _launch_chromium(playwright)
        try:
            for vp_name, vp in VIEWPORTS.items():
                _verify_viewport(browser, vp_name, vp)
        finally:
            browser.close()

"""Headless Chromium verification for the R3-A Wiki Prism Library (#103)."""
from __future__ import annotations

import base64
import os
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

from holocron import app, db, priorities

CHROME_FALLBACK = "/home/srflipflop/.cache/ms-playwright/chromium_headless_shell-1259/chrome-headless-shell-linux64/chrome-headless-shell"


def _launch_args():
    kwargs = {"headless": True}
    if os.path.isfile(CHROME_FALLBACK):
        kwargs["executable_path"] = CHROME_FALLBACK
    return kwargs


def _seed_synthetic(database: Path):
    app.initialize(database)
    base_dt = datetime(2026, 2, 1, tzinfo=timezone.utc)
    with db.connect(database) as conn:
        priorities.create(conn, "interest", "AI Research", "Agents, safety, evaluation")
        priorities.create(conn, "project", "Cybersecurity", "Zero trust, advisory triage")
        specs = []
        for i in range(1, 61):
            if i <= 25:
                topic = "AI Agents"
                title = f"Agent Study {i:02d}"
                host = f"arxiv{i % 3}.example.com"
                status, j_status = "proposed", "proposed"
            elif i <= 45:
                topic = "Zero Trust Security"
                title = f"Security Brief {i:02d}"
                host = f"sec{i % 2}.example.com"
                status, j_status = ("needs_owner_action", "needs_owner_action") if i % 10 == 0 else ("proposed", "proposed")
            else:
                topic = "Culinary Notes"
                title = f"Bread Essay {i:02d}"
                host = "bakery.example.com"
                status, j_status = "proposed", "proposed"
            stamp = (base_dt + timedelta(minutes=i)).isoformat()
            url = f"https://{host}/item-{i}"
            cur = conn.execute(
                "INSERT INTO source_items(canonical_url, original_url, status, created_at) VALUES (?,?,?,?)",
                (url, url, status, stamp),
            )
            iid = cur.lastrowid
            conn.execute(
                "INSERT INTO captures(item_id, original_url, note, provenance, captured_at) VALUES (?,?,?,?,?)",
                (iid, url, "PRIVATE_SYNTHETIC_NOTE_DO_NOT_SHOW", "manual capture", stamp),
            )
            conn.execute(
                "INSERT INTO jobs(item_id, status, created_at) VALUES (?,?,?)",
                (iid, j_status, stamp),
            )
            vcur = conn.execute(
                "INSERT INTO source_versions(item_id, title, publisher, observed_at, fingerprint, extraction_version, coverage) "
                "VALUES (?,?,?,?,?,?,?)",
                (iid, title, "Synthetic Press", stamp, f"fp-{iid}", "test-v1", "full"),
            )
            vid = vcur.lastrowid
            conn.execute("INSERT INTO passages(version_id, ordinal, text) VALUES (?,?,?)", (vid, 0, f"{title} body text."))
            acur = conn.execute(
                "INSERT INTO analyses(version_id, brief_summary, detailed_summary, model, prompt_version, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (vid, f"Summary {title}", f"Detail {title}", "synthetic", "v1", stamp),
            )
            aid = acur.lastrowid
            conn.execute(
                "INSERT INTO proposals(analysis_id, topic, body, claims, findings, status) VALUES (?,?,?,?,?,?)",
                (aid, topic, f"Body {title}", "[]", "[]", "pending"),
            )
            conn.execute(
                "INSERT INTO rating_assessments(item_id, dimension, score, reason, evidence_json, fingerprint, computed_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (iid, "quality", (i % 5) + 1, "synthetic", "[]", "fp", stamp),
            )
            specs.append(iid)
        conn.commit()
    return specs


def _verify_desktop(browser, base_url, auth_header, viewport, database: Path):
    context = browser.new_context(
        viewport=viewport,
        extra_http_headers={"Authorization": auth_header},
    )
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda err: errors.append(f"pageerror: {err}"))
    page.on("console", lambda msg: errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None)

    page.goto(f"{base_url}/library", wait_until="networkidle")
    assert page.locator(".wl-tree-panel").is_visible(), "Desktop folder tree must be visible"
    assert page.locator(".wl-mob-folders").is_hidden(), "Mobile folder selector must be hidden on desktop"
    assert page.locator("#reader-overlay").count() == 0, "Reader drawer must not exist"
    assert "PRIVATE_SYNTHETIC_NOTE_DO_NOT_SHOW" not in page.content(), "Private note leaked!"
    assert "AI Research" in page.locator(".wl-tree-panel").inner_text()
    assert "Cybersecurity" in page.locator(".wl-tree-panel").inner_text()
    assert "Unassigned / Other" in page.locator(".wl-tree-panel").inner_text()
    overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
    assert not overflow, f"Horizontal overflow on desktop {viewport}"

    # Verify folder filter + View on map bridge.
    page.locator(".wl-tree-panel").get_by_text("AI Agents", exact=True).click()
    page.wait_for_load_state("networkidle")
    assert "domain=ai-research" in page.url
    assert "topic=ai-agents" in page.url
    map_href = page.locator(".wl-map-link").get_attribute("href")
    assert map_href == "/map?domain=ai-research&topic=ai-agents", f"Unexpected map link: {map_href}"

    # Go back to All items, sort by Title Asc, go to Page 2, reload & test Back.
    page.goto(f"{base_url}/library", wait_until="networkidle")
    page.locator("th.wl-col-title a.wl-sort-link").click()
    page.wait_for_load_state("networkidle")
    assert "sort=title" in page.url
    page.locator(".wl-pager a[rel='next']").click()
    page.wait_for_load_state("networkidle")
    saved_url = page.url
    assert "sort=title" in saved_url and "page=2" in saved_url
    page.reload(wait_until="networkidle")
    assert page.url == saved_url
    first_row_before = page.locator("tbody tr.wl-row").first.inner_text()
    page.go_back(wait_until="networkidle")
    assert "sort=title" in page.url and "page=2" not in page.url
    page.go_forward(wait_until="networkidle")
    assert page.url == saved_url
    assert page.locator("tbody tr.wl-row").first.inner_text() == first_row_before

    # Verify #84 live refresh updates counts without resetting page or sort!
    if viewport["width"] == 1280:
        initial_pill = page.locator('[data-live-region="library-count"]').inner_text()
        with db.connect(database) as conn:
            stamp = datetime(2026, 3, 1, tzinfo=timezone.utc).isoformat()
            url = "https://live.example.com/fresh-61"
            cur = conn.execute(
                "INSERT INTO source_items(canonical_url, original_url, status, created_at) VALUES (?,?,?,?)",
                (url, url, "proposed", stamp),
            )
            iid = cur.lastrowid
            conn.execute(
                "INSERT INTO jobs(item_id, status, created_at) VALUES (?,?,?)",
                (iid, "proposed", stamp),
            )
            vcur = conn.execute(
                "INSERT INTO source_versions(item_id, title, publisher, observed_at, fingerprint, extraction_version, coverage) "
                "VALUES (?,?,?,?,?,?,?)",
                (iid, "Zzz Live Added Item", "Live Press", stamp, f"fp-live-{iid}", "test-v1", "full"),
            )
            vid = vcur.lastrowid
            acur = conn.execute(
                "INSERT INTO analyses(version_id, brief_summary, detailed_summary, model, prompt_version, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (vid, "Live brief", "Live detail", "synthetic", "v1", stamp),
            )
            conn.execute(
                "INSERT INTO proposals(analysis_id, topic, body, claims, findings, status) VALUES (?,?,?,?,?,?)",
                (acur.lastrowid, "AI Agents", "Live body", "[]", "[]", "pending"),
            )
            conn.commit()
        # Wait for #84 idle poll (5s initial delay + buffer)
        deadline = time.time() + 10.0
        updated = False
        while time.time() < deadline:
            cur_pill = page.locator('[data-live-region="library-count"]').inner_text()
            if cur_pill != initial_pill:
                updated = True
                break
            time.sleep(0.25)
        assert updated, f"Live refresh did not update library-count (remained {initial_pill})"
        assert page.url == saved_url, "Live refresh must not reset URL/page/sort"
        assert "61 items" in page.locator('[data-live-region="library-count"]').inner_text()
        assert "Zzz Live Added Item" in page.locator('[data-live-region="library-results"]').inner_text()

    assert not errors, f"Browser errors at {viewport}: {errors}"
    context.close()


def _verify_mobile(browser, base_url, auth_header, viewport):
    context = browser.new_context(
        viewport=viewport,
        extra_http_headers={"Authorization": auth_header},
    )
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda err: errors.append(f"pageerror: {err}"))
    page.on("console", lambda msg: errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None)

    page.goto(f"{base_url}/library", wait_until="networkidle")
    assert page.locator(".wl-sidebar").is_hidden(), "Desktop sidebar must be hidden on mobile"
    assert page.locator(".wl-mob-folders").is_visible(), "Mobile folder selector must be visible"
    overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
    assert not overflow, f"Horizontal overflow on mobile {viewport}"

    # Expand mobile folder selector and pick a topic.
    page.locator(".wl-mob-folders > summary").click()
    assert page.locator(".wl-mob-tree").is_visible()
    page.locator(".wl-mob-tree").get_by_text("AI Agents", exact=True).click()
    page.wait_for_load_state("networkidle")
    assert "topic=ai-agents" in page.url
    overflow_after = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
    assert not overflow_after, f"Horizontal overflow after filtering on mobile {viewport}"

    # Verify cards have clean stacked layout and zero topic/status overlap.
    row_display = page.locator("tbody tr.wl-row").first.evaluate("el => getComputedStyle(el).display")
    assert row_display == "grid", f"Expected mobile card grid layout, got {row_display}"
    overlap = page.evaluate("""() => {
        const rows = document.querySelectorAll('tbody tr.wl-row');
        for (const row of rows) {
            const topic = row.querySelector('.wl-cell-topic');
            const status = row.querySelector('.wl-cell-status .pill');
            if (!topic || !status) continue;
            const tr = topic.getBoundingClientRect();
            const sr = status.getBoundingClientRect();
            if (tr.right > sr.left + 1 && tr.bottom > sr.top + 1 && sr.bottom > tr.top + 1) {
                return { topicRight: tr.right, statusLeft: sr.left, text: topic.textContent };
            }
        }
        return null;
    }""")
    assert overlap is None, f"Topic chip overlapped status pill on mobile: {overlap}"

    assert not errors, f"Browser errors at {viewport}: {errors}"
    context.close()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        database = Path(tmp) / "verify103.sqlite3"
        pw = "verify-pw-103"
        _seed_synthetic(database)
        server = app.create_server("127.0.0.1", 0, database, pw)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            token = base64.b64encode(f"owner:{pw}".encode()).decode()
            auth_header = f"Basic {token}"
            with sync_playwright() as p:
                browser = p.chromium.launch(**_launch_args())
                try:
                    _verify_desktop(browser, base_url, auth_header, {"width": 1280, "height": 800}, database)
                    _verify_desktop(browser, base_url, auth_header, {"width": 1440, "height": 900}, database)
                    _verify_mobile(browser, base_url, auth_header, {"width": 390, "height": 844})
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
    print("PASS: Wiki Prism Library verified across 1280x800, 1440x900 (incl. #84 live refresh), and 390x844 mobile")


if __name__ == "__main__":
    main()

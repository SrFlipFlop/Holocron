#!/usr/bin/env python3
"""Headless Chromium verification for Issue #100 (3-column Wikipedia Reader)."""
import base64
import hashlib
import json
import os
import tempfile
import threading
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from holocron import app, db

CLOCK = "2026-12-30T10:00:00+00:00"
PASSWORD = "verify-password-100"
FALLBACK_CHROMIUM = (
    "/home/srflipflop/.cache/ms-playwright/chromium_headless_shell-1259/"
    "chrome-headless-shell-linux64/chrome-headless-shell"
)


def seed_database(database: Path):
    app.initialize(database)
    p1 = (
        "Deterministic local ratings evaluate claim support, library novelty, "
        "priority alignment, and practical usefulness without sending private notes to any model."
    )
    p2 = (
        "Clicking an inline citation badge jumps straight to the retained passage "
        "and exposes a return control back to the originating claim."
    )
    with db.connect(database) as conn:
        # Active priority so alignment dimension is computed
        conn.execute(
            "INSERT INTO priorities(kind, title, description, created_at, updated_at) "
            "VALUES ('project', 'Local rating calibration', 'Calibrate local ratings and citation jumps', ?, ?)",
            (CLOCK, CLOCK),
        )
        # Main analyzed item (truncated coverage)
        c1 = hashlib.sha256(p1.encode()).hexdigest()
        main_id = conn.execute(
            "INSERT INTO source_items(canonical_url, original_url, status, created_at) VALUES (?,?,?,?)",
            ("https://example.org/wiki-prism-paper", "https://example.org/wiki-prism-paper", "proposed", CLOCK),
        ).lastrowid
        conn.execute(
            "INSERT INTO captures(item_id, original_url, note, provenance, captured_at) VALUES (?,?,?,?,?)",
            (main_id, "https://example.org/wiki-prism-paper", "Saved private reading note.", "manual capture", CLOCK),
        )
        v1 = conn.execute(
            "INSERT INTO source_versions(item_id, title, publisher, published_at, observed_at, "
            "fingerprint, extraction_version, content_fingerprint, coverage) VALUES (?,?,?,?,?,?,?,?,?)",
            (main_id, "Wiki Prism Reader Architecture", "Holocron Research", "2026-12-15", CLOCK, c1, "v1", c1, "truncated"),
        ).lastrowid
        conn.execute("INSERT INTO passages(version_id, ordinal, text) VALUES (?,?,?)", (v1, 1, p1))
        conn.execute("INSERT INTO passages(version_id, ordinal, text) VALUES (?,?,?)", (v1, 2, p2))
        a1 = conn.execute(
            "INSERT INTO analyses(version_id, brief_summary, detailed_summary, model, prompt_version, created_at, explanation_depth) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                v1,
                "A calm three-column reading surface pairs a sticky table of contents with source-backed claims and live rating sliders.",
                "Detailed explanation: " + p1 + "\n\n" + p2 + "\n\n"
                + ("Additional context paragraph illustrating comfortable 70ch reading width and scroll behavior. " * 6),
                "fixture",
                "v1",
                CLOCK,
                "fuller",
            ),
        ).lastrowid
        conn.execute("INSERT INTO takeaways(analysis_id, ordinal, kind, text) VALUES (1, 1, 'claim', ?)", ("Owner corrections persist separately from generated scores.",))
        conn.execute("INSERT INTO takeaways(analysis_id, ordinal, kind, text) VALUES (1, 2, 'interpretation', ?)", ("Three-column symmetry reduces visual clutter during deep reading.",))
        conn.execute("INSERT INTO takeaways(analysis_id, ordinal, kind, text) VALUES (1, 3, 'application', ?)", ("Verify each claim via inline citation jump and return links.",))
        conn.execute("INSERT INTO claims(analysis_id, text, passage_ordinal, supported) VALUES (?, ?, 1, 1)", (a1, "Local ratings separate generated values from owner overrides."))
        conn.execute("INSERT INTO claims(analysis_id, text, passage_ordinal, supported) VALUES (?, ?, 2, 1)", (a1, "Inline citation jumps navigate directly to evidence passages."))
        conn.execute("INSERT INTO claims(analysis_id, text, passage_ordinal, supported) VALUES (?, ?, 99, 0)", (a1, "An unverified extrapolation lacking any retained source passage."))
        prop1 = conn.execute(
            "INSERT INTO proposals(analysis_id, topic, body, claims, findings, status) VALUES (?,?,?,?,?,?)",
            (a1, "Knowledge Interfaces", "Draft body", "[]", "[]", "pending"),
        ).lastrowid

        # Peer item sharing topic -> triggers See Also "Suggested" badge
        c2 = hashlib.sha256(b"peer-item").hexdigest()
        peer_id = conn.execute(
            "INSERT INTO source_items(canonical_url, original_url, status, created_at) VALUES (?,?,?,?)",
            ("https://example.org/peer-wiki-study", "https://example.org/peer-wiki-study", "proposed", CLOCK),
        ).lastrowid
        v2 = conn.execute(
            "INSERT INTO source_versions(item_id, title, publisher, published_at, observed_at, "
            "fingerprint, extraction_version, content_fingerprint, coverage) VALUES (?,?,?,?,?,?,?,?,?)",
            (peer_id, "Wikipedia Citation Patterns", "Design Institute", "2026-11-20", CLOCK, c2, "v1", c2, "full"),
        ).lastrowid
        conn.execute("INSERT INTO passages(version_id, ordinal, text) VALUES (?,?,?)", (v2, 1, "Readers verify claims faster with bi-directional footnote jumps."))
        a2 = conn.execute(
            "INSERT INTO analyses(version_id, brief_summary, detailed_summary, model, prompt_version, created_at) VALUES (?,?,?,?,?,?)",
            (v2, "Peer brief summary.", "Peer detailed summary.", "fixture", "v1", CLOCK),
        ).lastrowid
        conn.execute(
            "INSERT INTO proposals(analysis_id, topic, body, claims, findings, status) VALUES (?,?,?,?,?,?)",
            (a2, "Knowledge Interfaces", "Peer body", "[]", "[]", "pending"),
        )

        # #107 Intermediary discovery context
        origin_id = conn.execute(
            "INSERT INTO source_items(canonical_url, original_url, status, created_at) VALUES (?,?,?,?)",
            ("https://digest.example/wiki-prism", "https://digest.example/wiki-prism", "resolved", CLOCK),
        ).lastrowid
        conn.execute(
            "INSERT INTO social_post_contexts(item_id, platform, author, title, commentary, "
            "commentary_coverage, observed_at, resolution_state, context_kind) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (origin_id, "Research Digest", "A. Reader", "Digest Note", "Intermediary summary excerpt kept separate from source claims.", "full", CLOCK, "resolved", "intermediary"),
        )
        conn.execute(
            "INSERT INTO source_associations(origin_item_id, target_item_id, relation, note, created_at) VALUES (?,?,?,?,?)",
            (origin_id, main_id, "intermediary_source_resolution", "", CLOCK),
        )

        # #108 Duplicate convergence banner
        dup_id = conn.execute(
            "INSERT INTO source_items(canonical_url, original_url, status, created_at) VALUES (?,?,?,?)",
            ("https://mirror.example/wiki-prism-dup", "https://mirror.example/wiki-prism-dup", "resolved", CLOCK),
        ).lastrowid
        conn.execute(
            "INSERT INTO source_associations(origin_item_id, target_item_id, relation, note, created_at) VALUES (?,?,?,?,?)",
            (dup_id, main_id, "duplicate_convergence", "Canonical URL match", CLOCK),
        )
        conn.execute(
            "INSERT INTO duplicate_convergences(secondary_item_id, primary_item_id, mode, confidence, reason, prior_item_status, converged_at) VALUES (?,?,?,?,?,?,?)",
            (dup_id, main_id, "manual", "deterministic", "Canonical URL match", "proposed", CLOCK),
        )

        # Reviewed page citing main item -> Source-supported badge
        kp_id = conn.execute("INSERT INTO knowledge_pages(topic) VALUES ('Knowledge Interfaces')").lastrowid
        conn.execute(
            "INSERT INTO page_versions(page_id, proposal_id, body, citations, human_edited, created_at) VALUES (?,?,?,?,?,?)",
            (kp_id, prop1, "Synthesized page.", json.dumps([{"version": v1, "passage": 1, "text": "Supported rating separation claim."}]), 0, CLOCK),
        )

        # Initial owner override on novelty so Clear correction is immediately testable
        conn.execute(
            "INSERT INTO rating_corrections(item_id, dimension, score, note, corrected_at) VALUES (?, 'novelty', 4, 'Synthetic override', ?)",
            (main_id, CLOCK),
        )

    return main_id


def run_verification():
    with tempfile.TemporaryDirectory() as tmp:
        database = Path(tmp) / "verify-wiki-reader.sqlite3"
        main_id = seed_database(database)
        server = app.create_server("127.0.0.1", 0, database, PASSWORD)
        port = server.server_address[1]
        base = f"http://127.0.0.1:{port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        auth_header = "Basic " + base64.b64encode(f"owner:{PASSWORD}".encode()).decode()
        errors = []
        failed_requests = []

        try:
            with sync_playwright() as p:
                launch_kwargs = {"headless": True}
                if os.path.exists(FALLBACK_CHROMIUM):
                    launch_kwargs["executable_path"] = FALLBACK_CHROMIUM
                browser = p.chromium.launch(**launch_kwargs)

                def attach_monitors(page):
                    page.on("pageerror", lambda err: errors.append(f"pageerror: {err}"))
                    page.on(
                        "console",
                        lambda msg: errors.append(f"console.{msg.type}: {msg.text}")
                        if msg.type == "error"
                        else None,
                    )
                    page.on(
                        "requestfailed",
                        lambda req: failed_requests.append(f"requestfailed: {req.url} ({req.failure})")
                        if "favicon" not in req.url
                        else None,
                    )

                # --- Desktop 1280x800 & 1440x900 ---
                for width, height in ((1280, 800), (1440, 900)):
                    ctx = browser.new_context(
                        viewport={"width": width, "height": height},
                        extra_http_headers={"Authorization": auth_header},
                    )
                    page = ctx.new_page()
                    attach_monitors(page)
                    page.goto(f"{base}/items/{main_id}", wait_until="networkidle")

                    # Check 3-column geometry
                    toc_box = page.locator(".wr-toc").bounding_box()
                    art_box = page.locator(".wr-article").bounding_box()
                    info_box = page.locator(".wr-infobox").bounding_box()
                    assert toc_box and art_box and info_box, f"Missing 3-column elements at {width}x{height}"
                    assert toc_box["x"] < art_box["x"] < info_box["x"], (
                        f"Columns not ordered L-C-R at {width}x{height}: {toc_box['x']}, {art_box['x']}, {info_box['x']}"
                    )
                    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth"), (
                        f"Horizontal overflow on desktop {width}x{height}"
                    )

                    if width == 1280:
                        # Coverage warning, unsupported badge, #107/#108, See Also Suggested
                        assert page.locator("#overview .wr-coverage-warning").is_visible()
                        assert page.locator(".wr-unsupported-badge").is_visible()
                        assert page.locator(".wr-rel-badge.is-suggested").is_visible()
                        assert "Intermediary summary excerpt" in page.content()
                        assert "Converged with" in page.content()

                        # Citation [1] jump + Return to claim
                        page.locator('a.wr-cite[data-cite-return="claim-1"]').click()
                        page.wait_for_timeout(200)
                        assert page.url.endswith("#passage-1"), f"Expected #passage-1 hash, got {page.url}"
                        assert "is-flash" in (page.locator("#passage-1").get_attribute("class") or "")
                        page.locator('#passage-1 a[data-return-claim="claim-1"]').click()
                        page.wait_for_timeout(200)
                        assert page.url.endswith("#claim-1"), f"Expected #claim-1 hash, got {page.url}"

                        # Rating slider save-on-change + reload persistence
                        q_slider = page.locator("#wr-slider-quality")
                        q_slider.fill("2")
                        page.wait_for_selector('[data-wr-badge="quality"].is-owner')
                        assert page.locator('[data-wr-score="quality"]').text_content() == "2 / 5"

                        page.reload(wait_until="networkidle")
                        assert page.locator('[data-wr-score="quality"]').text_content() == "2 / 5"
                        assert "is-owner" in (page.locator('[data-wr-badge="quality"]').get_attribute("class") or "")

                        # Clear correction + reload persistence
                        page.locator('[data-rating-clear-form="quality"] button').click()
                        page.wait_for_selector('[data-wr-badge="quality"].is-generated')
                        page.reload(wait_until="networkidle")
                        assert "is-generated" in (page.locator('[data-wr-badge="quality"]').get_attribute("class") or "")

                        # Unsaved Personal Note preserved across a REAL live refresh update
                        draft_text = "UNSAVED_PERSONAL_DRAFT_KEEP_ME_42"
                        note_input = page.locator("#personal-note-input")
                        note_input.fill(draft_text)
                        with db.connect(database) as conn:
                            conn.execute(
                                "INSERT INTO source_versions(item_id, title, publisher, published_at, observed_at, "
                                "fingerprint, extraction_version, content_fingerprint, coverage) VALUES (?,?,?,?,?,?,?,?,?)",
                                (main_id, "Wiki Prism Reader Architecture (Live Updated)", "Holocron Research", "2026-12-15", CLOCK, "live-rev-fp", "v1", "live-rev-cfp", "truncated"),
                            )
                            conn.execute(
                                "INSERT INTO captures(item_id, original_url, note, provenance, captured_at) VALUES (?,?,?,?,?)",
                                (main_id, "https://example.org/wiki-prism-paper", "Live-arrived saved note.", "personal note", CLOCK),
                            )
                        # Wait for the live refresh poll to actually fetch /items/1 and patch the header
                        with page.expect_response(
                            lambda resp: resp.url.endswith(f"/items/{main_id}")
                            and resp.request.headers.get("x-holocron-live") == "1",
                            timeout=12000,
                        ) as live_resp:
                            page.evaluate("window.dispatchEvent(new Event('focus'));")
                        assert live_resp.value.status == 200
                        page.wait_for_function(
                            "document.querySelector('.wr-header h1').textContent.includes('Live Updated')",
                            timeout=5000,
                        )
                        assert note_input.input_value() == draft_text, (
                            f"Unsaved note was wiped! Got: {note_input.input_value()!r}"
                        )

                    ctx.close()

                # --- Mobile 390x844 ---
                mctx = browser.new_context(
                    viewport={"width": 390, "height": 844},
                    extra_http_headers={"Authorization": auth_header},
                )
                mpage = mctx.new_page()
                attach_monitors(mpage)
                mpage.goto(f"{base}/items/{main_id}", wait_until="networkidle")

                assert not mpage.locator(".wr-toc").is_visible(), "Desktop TOC must be hidden on mobile"
                mob_toc = mpage.locator("details.wr-mob-toc")
                assert mob_toc.is_visible(), "Collapsible mobile TOC must be visible"
                head_box = mpage.locator(".wr-header").bounding_box()
                info_box = mpage.locator(".wr-infobox").bounding_box()
                art_box = mpage.locator(".wr-article").bounding_box()
                assert head_box["y"] < info_box["y"] < art_box["y"], (
                    f"Mobile stack order mismatch: header={head_box['y']}, infobox={info_box['y']}, article={art_box['y']}"
                )
                overflow = mpage.evaluate(
                    "({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth})"
                )
                assert overflow["sw"] <= overflow["cw"], f"Mobile horizontal overflow: {overflow}"

                # Toggle collapsible mobile TOC and jump
                mob_toc.locator("summary").click()
                assert mob_toc.get_attribute("open") is not None
                mob_toc.locator('a[href="#claims-citations"]').click()
                mpage.wait_for_timeout(200)
                assert mob_toc.get_attribute("open") is None

                mctx.close()
                browser.close()
        finally:
            server.shutdown()
            server.server_close()

        assert not errors, f"Browser errors detected: {errors}"
        assert not failed_requests, f"Failed network requests detected: {failed_requests}"
        print("OK: Wiki Prism 3-column reader verified across 1280x800, 1440x900, and 390x844 with zero errors.")


if __name__ == "__main__":
    run_verification()

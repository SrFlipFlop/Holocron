"""Headless Chromium verification for R3-A Wiki Prism Engine page (#101).

Launches a local server against a temporary SQLite DB with synthetic data only.
Never touches production data files or makes live LLM calls.
"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading

from playwright.sync_api import sync_playwright

from holocron import app, runtime
from holocron.agy_provider import AgyConfig

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "artifacts" / "wiki-engine-101"
FALLBACK_CHROMIUM = Path(
    "/home/srflipflop/.cache/ms-playwright/chromium_headless_shell-1259/chrome-headless-shell-linux64/chrome-headless-shell"
)


def _seed_data(db_path: Path, creds_path: Path):
    creds_path.write_text(
        json.dumps({
            "client_id": "synthetic-fixture",
            "scopes": ["chatgpt.tokens.use.direct"],
            "access_token": "SYNTHETIC_NEVER_RENDER_TOKEN",
            "expires_at": 4102444800,
        }),
        encoding="utf-8",
    )
    creds_path.chmod(0o600)
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    earlier_iso = (now_dt - timedelta(minutes=25)).isoformat()
    expired_iso = (now_dt - timedelta(hours=2)).isoformat()

    with app.connect(db_path) as conn:
        runtime.save(
            conn,
            {
                "analysis_enabled": "yes",
                "discovery_enabled": "yes",
                "plan_consent": "yes",
                "model": "gpt-6.2-sol",
                "explanation_depth": "fuller",
                "workload_cap": "10",
                "reading_budget_minutes": "25",
                "timezone": "UTC",
                "hours_start": "08:00",
                "hours_end": "22:00",
            },
            creds_path,
        )
        conn.execute(
            "INSERT INTO personal_approved_hosts (host, approved_at, reason) VALUES (?, ?, ?)",
            ("arxiv.example.org", earlier_iso, "manual"),
        )
        for idx in range(1, 5):
            conn.execute(
                "INSERT INTO source_items (canonical_url, original_url, status, created_at) VALUES (?, ?, 'proposed', ?)",
                (f"https://example.com/item-{idx}", f"https://example.com/item-{idx}", earlier_iso),
            )
            conn.execute(
                "INSERT INTO jobs (item_id, status, lease_until, created_at) VALUES (?, ?, ?, ?)",
                (idx, "running" if idx == 3 else "proposed", expired_iso if idx == 3 else None, earlier_iso),
            )
            conn.execute(
                "INSERT INTO analysis_admissions (job_id, admitted_at) VALUES (?, ?)",
                (idx, now_iso),
            )
        # Measured ChatGPT attempt
        conn.execute(
            "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
            "billing_mode, started_at, ended_at, usage_origin, usage_unit, input_quantity, output_quantity, total_quantity, outcome) "
            "VALUES (1, 1, 'source_analysis', 'analyze', 'succeeded', 'chatgpt', 'gpt-6.2-sol', 'chatgpt_plan', ?, ?, "
            "'provider_reported', 'tokens', 1840, 620, 2460, 'Proposed knowledge update')",
            (earlier_iso, now_iso),
        )
        # Local estimate agy attempt
        conn.execute(
            "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
            "billing_mode, started_at, ended_at, usage_origin, estimate_unit, estimate_input_quantity, estimate_output_quantity, outcome) "
            "VALUES (2, 2, 'source_analysis', 'analyze', 'succeeded', 'agy', 'gemini-synthetic', 'antigravity_cli', ?, ?, "
            "'local_estimate', 'est. tokens', 510, 190, 'Completed via isolated bwrap profile')",
            (earlier_iso, now_iso),
        )
        # Interrupted attempt (expired lease)
        conn.execute(
            "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
            "billing_mode, started_at, usage_origin) "
            "VALUES (3, 3, 'source_analysis', 'analyze', 'running', 'chatgpt', 'gpt-6.2-sol', 'chatgpt_plan', ?, 'unavailable')",
            (earlier_iso,),
        )
        # Failed attempt with secret token that MUST be redacted
        conn.execute(
            "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
            "billing_mode, started_at, ended_at, usage_origin, outcome) "
            "VALUES (4, 4, 'source_analysis', 'analyze', 'failed', 'agy', 'gemini-synthetic', 'antigravity_cli', ?, ?, "
            "'unavailable', 'HTTP 429 rate limit Bearer sk-SYNTHETIC-SECRET-888')",
            (earlier_iso, now_iso),
        )


def _launch_browser(pw):
    kwargs = {"headless": True}
    try:
        return pw.chromium.launch(**kwargs)
    except Exception:
        if FALLBACK_CHROMIUM.is_file():
            kwargs["executable_path"] = str(FALLBACK_CHROMIUM)
            return pw.chromium.launch(**kwargs)
        raise


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    password = "browser-verify-101"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        db_path = root / "verify_engine.sqlite3"
        creds_path = root / "chatgpt-auth.json"
        agy_home = root / "agy-home"
        agy_cfg = AgyConfig(
            agy_home=agy_home,
            agy_binary=root / "missing-agy",
            bwrap_binary=root / "missing-bwrap",
        )
        server = app.create_server("127.0.0.1", 0, db_path, password, credentials=creds_path, agy_config=agy_cfg)
        _seed_data(db_path, creds_path)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with sync_playwright() as pw:
                browser = _launch_browser(pw)
                context = browser.new_context(
                    viewport={"width": 1440, "height": 900},
                    http_credentials={"username": "owner", "password": password},
                )
                page = context.new_page()
                console_errors = []
                page_errors = []
                page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
                page.on("pageerror", lambda err: page_errors.append(str(err)))

                # 1. Desktop 1440x900 (agy unavailable state)
                page.goto(f"{base}/engine", wait_until="networkidle")
                cg_box = page.locator('[data-provider-card="chatgpt"]').bounding_box()
                ag_box = page.locator('[data-provider-card="agy"]').bounding_box()
                assert cg_box and ag_box, "Provider cards missing"
                assert abs(cg_box["y"] - ag_box["y"]) < 6, f"Expected side-by-side cards at 1440px, got {cg_box} vs {ag_box}"
                assert ag_box["x"] > cg_box["x"] + cg_box["width"] - 2, "Cards overlap horizontally"
                assert page.locator("[data-agy-unavailable]").is_visible(), "Expected agy unavailable banner"
                body_text = page.inner_text("body")
                assert "Local operational brake" in body_text
                assert "not a provider balance or quota" in body_text.lower()
                assert "2,460" in body_text and "~510" in body_text
                assert "1 interrupted · 1 failed" in body_text
                assert "sk-SYNTHETIC-SECRET-888" not in body_text
                assert "SYNTHETIC_NEVER_RENDER_TOKEN" not in body_text
                overflow_1440 = page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
                assert overflow_1440, "Horizontal overflow at 1440x900"
                page.screenshot(path=str(OUT_DIR / "engine-desktop-1440-unavail.png"), full_page=True)

                # 2. Desktop 1280x800 + verify #84 live refresh preserves in-progress input
                page.set_viewport_size({"width": 1280, "height": 800})
                page.wait_for_timeout(150)
                cg_1280 = page.locator('[data-provider-card="chatgpt"]').bounding_box()
                ag_1280 = page.locator('[data-provider-card="agy"]').bounding_box()
                assert abs(cg_1280["y"] - ag_1280["y"]) < 6, "Expected side-by-side cards at 1280px"
                overflow_1280 = page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
                assert overflow_1280, "Horizontal overflow at 1280x800"

                # Type into reading budget input (do NOT submit), mutate DB admissions + attempts, wait for live poll
                budget_input = page.locator("#rt-reading-budget")
                budget_input.fill("42")
                with app.connect(db_path) as conn:
                    mut_iso = datetime.now(timezone.utc).isoformat()
                    conn.execute("INSERT INTO analysis_admissions (job_id, admitted_at) VALUES (1, ?)", (mut_iso,))
                    conn.execute(
                        "INSERT INTO processing_attempts (job_id, item_id, task_type, stage, status, provider, model, "
                        "billing_mode, started_at, ended_at, usage_origin, usage_unit, input_quantity, output_quantity, total_quantity, outcome) "
                        "VALUES (1, 1, 'source_analysis', 'analyze', 'succeeded', 'chatgpt', 'gpt-6.2-sol', 'chatgpt_plan', ?, ?, "
                        "'provider_reported', 'tokens', 160, 40, 200, 'Live refreshed synthetic attempt')",
                        (mut_iso, mut_iso),
                    )
                page.wait_for_function(
                    "() => Array.from(document.querySelectorAll('[data-engine-value=\"admissions_text\"]')).some(n => n.textContent.includes('5 / 10')) "
                    "&& document.querySelector('[data-live-region=\"engine-cap\"]')?.textContent.includes('5 / 10 admissions') "
                    "&& document.querySelector('[data-live-region=\"engine-ledger\"]')?.textContent.includes('Live refreshed synthetic attempt') "
                    "&& document.querySelector('[data-live-region=\"engine-chatgpt-accounting\"]')?.textContent.includes('2,660 total')",
                    timeout=10000,
                )
                assert page.locator('[data-live-region="engine-cap"] [role="progressbar"]').get_attribute("aria-valuenow") == "5"
                assert "5 / 10 in 24h" in page.locator('[data-engine-value="usage_line"]').inner_text()
                assert budget_input.input_value() == "42", "Live refresh wiped in-progress form input!"
                # Verify live refresh never shows a spurious provider-slug alert or downgrades provider label!
                visible_alerts = page.evaluate(
                    "() => Array.from(document.querySelectorAll('[data-engine-alert]')).filter(n => !n.hidden).map(n => n.textContent.trim())"
                )
                assert not visible_alerts, f"Unexpected visible engine alert after live refresh: {visible_alerts}"
                assert page.locator('[data-engine-value="provider_label"]').inner_text() == "ChatGPT plan"
                page.screenshot(path=str(OUT_DIR / "engine-desktop-1280.png"), full_page=True)

                # 3. Mobile 390x844 stacked cards, zero horizontal overflow
                page.set_viewport_size({"width": 390, "height": 844})
                page.wait_for_timeout(150)
                cg_mob = page.locator('[data-provider-card="chatgpt"]').bounding_box()
                ag_mob = page.locator('[data-provider-card="agy"]').bounding_box()
                assert ag_mob["y"] > cg_mob["y"] + cg_mob["height"] - 2, f"Expected stacked cards on mobile, got {cg_mob} vs {ag_mob}"
                overflow_mob = page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
                assert overflow_mob, f"Horizontal overflow on mobile 390x844: {page.evaluate('document.documentElement.scrollWidth')} > {page.evaluate('document.documentElement.clientWidth')}"
                page.screenshot(path=str(OUT_DIR / "engine-mobile-390.png"), full_page=True)

                # 4. Configured / consented agy state
                agy_bin = root / "fake-agy"
                agy_bin.write_text("#!/bin/sh\necho '1.0.0-synth'\n", encoding="utf-8")
                agy_bin.chmod(agy_bin.stat().st_mode | stat.S_IXUSR)
                bwrap_bin = root / "fake-bwrap"
                bwrap_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                bwrap_bin.chmod(bwrap_bin.stat().st_mode | stat.S_IXUSR)
                tok_dir = agy_home / ".gemini" / "antigravity-cli"
                tok_dir.mkdir(parents=True, exist_ok=True)
                tok = tok_dir / "antigravity-oauth-token"
                tok.write_text(json.dumps({"access_token": "SYNTH_AGY_TOK"}), encoding="utf-8")
                tok.chmod(0o600)
                server.agy_config = AgyConfig(agy_home=agy_home, agy_binary=agy_bin, bwrap_binary=bwrap_bin)
                with app.connect(db_path) as conn:
                    conn.execute(
                        "UPDATE runtime_settings SET provider='agy', analysis_enabled=1, agy_model='gemini-synthetic', agy_consented_at=? WHERE id=1",
                        (datetime.now(timezone.utc).isoformat(),),
                    )
                page.set_viewport_size({"width": 1280, "height": 800})
                page.goto(f"{base}/engine", wait_until="networkidle")
                agy_text = page.locator('[data-provider-card="agy"]').inner_text()
                assert "Available (bwrap)" in agy_text
                assert "Signed in (isolated profile)" in agy_text
                assert "gemini-synthetic" in agy_text
                assert page.locator("[data-agy-disclosure]").is_visible(), "Expected persistent agy disclosure when enabled"
                assert "useG1Credits: false" in agy_text
                assert page.locator("[data-agy-unavailable]").count() == 0
                assert "SYNTH_AGY_TOK" not in page.inner_text("body")
                page.screenshot(path=str(OUT_DIR / "engine-desktop-1280-agy-ready.png"), full_page=True)

                # 5. Also sanity check /processing
                page.goto(f"{base}/processing", wait_until="networkidle")
                proc_text = page.inner_text("body")
                assert "local operational brake, not a provider balance or quota" in proc_text.lower()
                assert "sk-SYNTHETIC-SECRET-888" not in proc_text

                assert not console_errors, f"Console errors: {console_errors}"
                assert not page_errors, f"Page errors: {page_errors}"
                browser.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    print("PASS: verify_wiki_engine_browser")
    print(f"  Desktop 1440x900: side-by-side cards OK, overflow=False, agy unavailable banner OK")
    print(f"  Desktop 1280x800: side-by-side cards OK, overflow=False, #84 live refresh preserved input='42'")
    print(f"  Mobile  390x844:  stacked cards OK, overflow=False")
    print(f"  Agy ready state:  Available (bwrap), Signed in (isolated profile), no secret leaks")
    print(f"  Errors:           console=0, page=0")
    print(f"  Screenshots:      {OUT_DIR}")


if __name__ == "__main__":
    main()

# Issue #18 Verification & Handoff — Safe Social Post Resolution

> **Historical handoff.** The status, next steps and permissions below describe that checkpoint only. See the [issue tracker](../agents/issue-tracker.md) for current work and [setup guide](../../README.md#run-holocron) for current defaults.

Date: 2026-12-13
Branch: `issue-18-social-resolution`
Worktree: `/tmp/holocron-spec15-issue18`
Base integration at start: `20defda`
Latest merged approved `spec-15-integration`: `8fce218` (includes reviewed `#20` scheduling/quota-aware waits `30b5771`; merged via `9480031`)

Consolidation update: this original implementer report is historical. The final candidate on `issue-18-final-fixes` merges this branch at `b15cdfb`, the independently approved deadline fix `eb42f87`, and the self-closing void-element fix `a62395b`. See [the final consolidation report](issue-18-final-consolidation-2026-12-13.md) for current deadline behavior, checks and review status. References below to a pending deadline review/consolidation describe the original branch only and are superseded for the final candidate.

## Delivered Vertical Slices

1. **Validated public connection transport (`3c9abf6`)**
   - Added [`holocron/public_fetch.py`](../../holocron/public_fetch.py) using direct `http.client.HTTPConnection` / `HTTPSConnection` subclasses pinned to single-lookup DNS addresses validated as globally routable unicast IPs (rejecting loopback, RFC1918/private, link-local, multicast, reserved, unspecified, and IPv4-mapped private IPv6 addresses before any socket connect).
   - Preserves `Host` header (including non-default ports), TLS SNI (`server_hostname`), and default certificate verification (`CERT_REQUIRED`, `check_hostname=True`), and explicitly excludes environment proxies (`HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`).
   - Enforces hop-by-hop bounded redirects (max 5 hops, cycle detection, approved host + `robots.txt` validation at every hop, route-specific size limits including exact `arxiv.org/html/...` 4 MiB bound vs 512 KiB generic and 128 KiB robots), and streaming chunk size limits without relying on `Content-Length`.
   - **Important deadline qualification (P1 fix handled separately):** The earlier claim of a hard elapsed deadline across header/body reads in `3c9abf6` is **superseded/qualified** — an independent transport review confirmed a P1 elapsed-deadline gap fixed separately by Codex on `issue-18-transport-deadline-fix` (`eb42f87`, under separate peer review). This branch intentionally does **not** reimplement or merge that transport deadline fix; root consolidation will combine the reviewed deadline branch with these social fixes.

2. **Accessible social post resolution, commentary attribution, and convergence (`15b7546`)**
   - Added [`holocron/social.py`](../../holocron/social.py) (`social_post_contexts` table, public X/LinkedIn HTML inspection, candidate extraction, and shared atomic convergence).
   - Extended [`holocron/source_links.py`](../../holocron/source_links.py), [`holocron/app.py`](../../holocron/app.py), [`holocron/worker.py`](../../holocron/worker.py), [`holocron/reader_ui.py`](../../holocron/reader_ui.py), [`holocron/workspace.py`](../../holocron/workspace.py), and [`tests/test_analysis_pause_ui.py`](../../tests/test_analysis_pause_ui.py).

3. **Ambiguous multi-link owner selection & worker network-boundary tests (`fe65573`)**
   - Added `select_social_source` and authenticated/CSRF-checked `POST /items/<id>/select-source` with candidate allowlist, active-lease/resolved guards, and optional standalone-post selection.

4. **Codex P2 social review fixes (`50e1f77`, `08c6f0d`, `771b982`)**
   - **Redirected candidate & general redirect identity convergence (`50e1f77`)**: `worker.process_next` converges any redirected fetch whose canonical `final_url` differs from its origin URL onto the final canonical source item via `redirect_resolution` in `source_links.py` before retaining versions or running inference. Two X posts linking distinct `t.co` aliases plus a general redirect alias plus a direct capture now converge onto one committed analysis with all discovery paths, attributed commentaries, and personal notes preserved across restart.
   - **Truncation coverage preserved through ambiguous standalone selection (`08c6f0d`)**: `social_post_contexts` stores `commentary_coverage` computed before the 40,000-character retention cap, conservatively migrates legacy databases (`>= 40,000` chars -> `truncated`, shorter unrecorded rows -> `excerpt`), displays truncation prior to selection, and preserves `coverage='truncated'` in `source_versions`, reader UI, and analyzer payloads after restart.
   - **Long login shells & auth chrome blocked without false rejections (`771b982`)**: `_SocialParser` strips `<aside>`, `<form>`, `<dialog>`, `<footer>`, `<header>`, `<nav>`, `<script>`, `<style>`, `<noscript>`, prefers positive `<article>` / `role="article"` post regions with balanced nesting, filters OAuth/app-store non-content hosts, and blocks long (>300 char) login shells and login shells with anchors via authwall title/gate/boilerplate checks while preserving accessible posts that include sign-in footers/banners or discuss login UX.

5. **Approved `spec-15-integration` (`#20` scheduling) sync & reconciliation (`9480031`, `c7966f8`, `45e22eb`)**
   - Merged approved `spec-15-integration` (`8fce218`).
   - Local/no-inference social resolution, ambiguity (`needs_selection`), and redirect convergence releases `analysis_admissions` workload cap reservations so zero inference cap is burned before model inference.
   - `process_now` selection propagates across automatic social/redirect resolution and `select-source` onto queued targets (still enforcing global pause, auth/provider pause, retry backoff, active leases, and workload cap), while preserving `#20`'s explicit `process_now` boundary on manual direct-link recovery (`recover_direct_link`) and keeping resolved origins terminal across `/jobs/<id>/process-now`, `/jobs/<id>/retry`, `/items/<id>/refresh`, `/items/<id>/promote`, and `/items/<id>/select-source`.

## Verification Checks Run (Post-Fixes & Post-#20 Merge)

All checks used isolated temporary SQLite databases with deterministic localhost HTTP, socket/TLS/DNS, clock, and provider fixtures. No live network requests, no live inference calls, no owner data edits, no serving checkout edits, and no pushes were performed.

- `python3 -m unittest discover -s tests -p test_public_source.py -v` — **14/14 OK**
- `python3 -m unittest discover -s tests -p test_social_resolution.py -v` — **11/11 OK** (plus targeted re-run of `test_scheduling_process_now` after `45e22eb`: **1/1 OK**)
- `python3 -m unittest discover -s tests -p test_batch_recovery.py -v` — **10/10 OK**
- `python3 -m unittest discover -s tests -p test_processing_usage.py -v` — **11/11 OK**
- `python3 -m unittest discover -s tests -p test_analysis_pause_ui.py -v` — **5/5 OK**
- `python3 -m unittest discover -s tests -p test_scheduling.py -k resolved_origin -k recovered_and_pasted -v` — **2/2 OK**
- `python3 -m unittest discover -s tests -p test_scheduling.py -k schedule_selection -k cap_survives -k proven_local_failure -k expired_preparation -v` — **4/4 OK**
- `python3 -m py_compile ...` and `git diff --check 8fce218..HEAD` — **0 issues**

## Honest Limitations & Next Steps

- **Transport elapsed deadline (pending root consolidation)**: Do not treat `holocron/public_fetch.py` on this branch as having a hard elapsed deadline over slow headers/body or DNS; Codex's separately reviewed `issue-18-transport-deadline-fix` (`eb42f87`) supersedes the transport deadline behavior and awaits root consolidation with this branch, followed by final merged verification.
- **Focused affected checks**: Per instructions, broad unrelated connector/review test files and the remaining 17 unaffected cases in `test_scheduling.py` were not rerun here; focused transport, social, recovery, accounting, pause-UI, and targeted scheduling/cap/resolved-origin suites (57 tests across 6 files) passed cleanly.
- **Owner trial (`#21`)**: Remains gated on final consolidated verification, explicit owner-selected live batch, bounded live budget authorization, and desktop/mobile browser walkthrough.

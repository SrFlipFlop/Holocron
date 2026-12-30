# Live workspace refresh · 2026-12-30

Integrated and verified issue [#84](https://github.com/SrFlipFlop/Holocron/issues/84) on branch `issue-84-live-refresh` from `origin/main` (`21d3185`). All checks used synthetic captures, isolated temporary SQLite databases and deterministic worker/provider fixtures. No live inference, credentials or private captures were used.

| Commit | Summary |
| --- | --- |
| `1d2a0bb` | Original live workspace refresh implementation (#84). |
| `05c40c1` | Merge `origin/main` (`21d3185`, including #83, #85, #86, #88, #89 and PR #97); harmonize `workspace_shell.js` with the dedicated `/engine` page (#86). |
| `a962f33` | Include #85 larger-download columns (`blocked_size_limit`, `blocked_size_declared`, `next_max_bytes`) in `live_state_version`; update `test_live_refresh.py`, `test_engine_drawer.py` and `verify_live_refresh_browser.py` for #86 `/engine` and `/settings` CSP/polling. |
| `0688d32` | Address Codex peer-review findings on session-loss hygiene, open-reader reconnect/deferred updates, paused-queue polling, promoted unblock cards, #85 banner updates, #89 disclosure state and deferred focused-region reconciliation. |

## Checks

- **Static checks (`0688d32`):** `node --check` passed for `holocron/workspace_shell.js`, `holocron/workspace_reader.js` and `holocron/smart_unblock.js`; `python3 -m compileall -q holocron scripts tests` and `git diff --check origin/main` passed.
- **Regression suite (`0688d32`):** `python3 scripts/run_tests_parallel.py -j 4 test_live_refresh test_engine_drawer test_bento_reader test_workspace_shell test_smart_unblock test_larger_download test_capture test_pasted_post test_guided_recovery test_analysis_pause_ui test_mvp_app test_priorities` passed **130 tests in 12 modules** (`399.8s`, 0 failures/errors/skipped).
- **Full suite before Codex-review fixes (`05c40c1` + `a962f33`):** `python3 scripts/run_tests_parallel.py` (8 processes) ran **718 tests across 59 modules** (`1022.6s`). 714 passed; 4 failed:
  - `test_engine_drawer` line 168: stale `/settings` CSP expectation from before #86; fixed in `a962f33` and passed serially (17/17 tests).
  - `test_processing_usage` line 217: 3 s wait timeout under 8-process load; passed serially (11/11 tests).
  - `test_missing_robots` and `test_hn` (both untouched by #84): intermittent ~0.13 s backward wall-clock steps in this container environment shifted different time-window assertions between the parallel and serial runs (e.g. `retry_dt` fell 0.132 s before `started`, and `hn.poll_next` observed `now < next_poll_at`).
- **Headless Chromium (`0688d32`):** Provisioned `libnspr4`, `libnss3` and `libasound2t64` under `/tmp/holocron-browser-libs` as documented in [browser-acceptance-2026-12-10.md](browser-acceptance-2026-12-10.md) and ran against the cached `chromium_headless_shell-1259` binary via offline `uv` Playwright. All 5 scripts passed across every viewport with zero console/page/CSP errors:
  - `scripts/verify_live_refresh_browser.py`: `390x844`, `1280x800` (updates verified on Home/Inbox/Backlog/open item without navigating to `/engine`, plus `/engine` consistency and offline/recovery check, filtered-list transitions, unsaved input/focus retention, draft preservation, bounded idle polling, stale banner/reconnect and session-loss clearing).
  - `scripts/verify_bento_reader_browser.py`: `390x844`, `1280x800`, `1440x900`, `393x844`.
  - `scripts/verify_smart_unblock_browser.py`: `390x844`, `1280x800`, `1440x900`, `393x844`.
  - `scripts/verify_engine_drawer_browser.py`: `390x844`, `1280x800`, `1440x900`, `393x844`.
  - `scripts/verify_workspace_shell_browser.py`: `390x844`, `1280x800`, `1440x900`, `393x844`.

## Peer review (Codex `gpt-6.3-astra`)

Read-only review of `origin/main...a962f33` found 3 High, 3 Medium and 2 Minor items. Committed fixes in `0688d32`:

- **Session-loss hygiene:** `smart_unblock.js` draft autosaves now send `X-Holocron-Live: 1`, treat `401`/`403`/redirect as session loss, clear `localStorage` draft backup and trigger `__holocronHandleSessionLoss()`; `handleSessionLoss()` clears `defaultValue` and HTML `value` attributes, removes `holocron:recovery-draft:*` keys and drops query strings from the sign-in link.
- **Reader reconnect & deferred edits:** `workspace_shell.js` commits `state_version` only after both document and open-reader refreshes succeed, retries on `hasPendingUpdate()` / `deferredDocUpdate` (focused or dirty regions), and `workspace_reader.js` checks `hasActiveBorrowedDraft()` before storing `lastPayloadJson`/`activeData` and returns a boolean refresh result.
- **Paused-queue polling:** `workspace.engine_status()` sets `active_work` only for running jobs or waiting jobs when analysis is enabled, so paused queues back off instead of polling at 1.5 s.
- **Home unblock cards & #85 banner:** `reconcileHomeUnblock()` promotes previously hidden unblock cards into the visible strip instead of skipping/deleting them, and refreshes `.su-larger-download-banner` on untouched cards.
- **#89 disclosure state:** `workspace_reader.js` preserves pasted-post `<details>` open state across live refreshes.

Out of scope (minor observation): `Library`/`Search` markup does not emit `data-live-region="home-items"`, so live document reconciliation targets the four #84 routes (Home, Inbox, Backlog/Processing and open item pages) plus `/engine` status polling.

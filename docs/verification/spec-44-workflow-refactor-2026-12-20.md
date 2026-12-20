# Spec #44 verification — workflow module consolidation (2026-12-20)

Integration branch: `spec-44-integration`
Base commit: `origin/main` at `e32a1bf1eb8a22a90428b5d37db86a7e62f3f458`

## Integrated commits

| Issue | Scope | Implementation commit(s) | Merge commit |
| --- | --- | --- | --- |
| #48 | Centralize explanation depth labels and generation targets (`holocron/explanation_depth.py`, `runtime.py`, `reader_ui.py`, `workspace.py`) | `ab750ed` | `98127ee` |
| #46 | Centralize pasted source text retention for direct paste and guided recovery (`holocron/source_versions.py`, `capture.py`, `recovery.py`) | `c6ad543`, `f07b97d` | `c6bbec6` |
| #45 | Consolidate guided recovery form handling and error responses (`holocron/recovery_http.py`, `app.py`) | `1039c75`, `94da1aa` | `3fd7180` |
| #47 | Move owner retry and refresh decisions out of HTTP handlers (`holocron/processing_actions.py`, `app.py`) | `1c2efa3` | `04c9e1b` |
| Review fixes | Two-axis Standards & Spec review fixes (`prior_title` `COALESCE` parity, `smart` branch content-field reuse, deduplicated `render_guide` 400 path, removed unused `_DepthProfile.takeaway_sentences`, consolidated `UPDATE jobs` SQL & avoided duplicate provenance query, `ReusePolicy` `Literal` typing, `A → B → A` provenance/status assertions) | `bbf7737` | `8a66e33` |

`holocron/app.py` shrank by ~594 lines net while keeping the existing launch command (`python3 -m holocron`), SQLite schema, worker admission (`worker_queue.py`, `preparation.py`), observed wait logic (`activity_usage.py`), and compatibility export `_apply_owner_retry_or_refresh`.

## Verification evidence on `8a66e33`

### 1. Syntax, whitespace, and module boundaries
- `python3 -m compileall -q holocron tests` — PASS (exit 0).
- `git diff --check origin/main...HEAD` — PASS (exit 0).
- AST import check across `holocron/*.py` — 0 circular imports, 0 function-local imports in changed modules.

### 2. Automated unit & integration tests
- Per-ticket targeted suites:
  - `#48`: 47/47 OK (`test_explanation_depth` 8, `test_analysis` 7, `test_runtime` 14, `test_reader_ui` 7, `test_engine_drawer` 11).
  - `#46`: 58/58 OK (`test_batch_recovery` 15, `test_guided_recovery` 12, `test_scheduling` 23, `test_explanation_depth` 8).
  - `#45`: 43/43 OK (`test_guided_recovery` 11, `test_app_csrf_and_state` 17, `test_smart_unblock` 15).
  - `#47`: 73/73 OK (`test_processing_actions` 5, `test_activity_ui_fixes` 16, `test_app_csrf_and_state` 17, `test_missing_robots` 12, `test_scheduling` 23).
  - Review fixes (`bbf7737`): 91/91 OK (`test_batch_recovery` 16, `test_guided_recovery` 14, `test_app_csrf_and_state` 17, `test_smart_unblock` 15, `test_processing_actions` 5, `test_activity_ui_fixes` 16, `test_explanation_depth` 8).
- Full suite `python3 -m unittest discover -s tests -v`: **413/414 passed** in 1157.433s.
  - 1 unrelated failure in untouched `test_arxiv.ArxivFlowTest.test_rate_limit_and_ambiguous_revision_preserve_last_good_cursor`: host wall-clock jitter (HTTP timestamps stepped backward by 1s during the run, `01:28:25` → `01:28:24`) caused `now = datetime.now(timezone.utc)` to read before `next_poll` written by `self.register()`, so the unasserted initial `poll_next` returned `'idle'`.
  - None of `holocron/arxiv.py`, `holocron/discovery.py`, `holocron/discovery_store.py`, `holocron/discovery_polling.py`, or `tests/test_arxiv.py` were changed in spec #44.
  - Immediate isolated rerun `python3 -m unittest discover -s tests -p test_arxiv.py -v`: **12/12 OK** (28.542s).

### 3. Playwright browser verification (5 scripts, 16/16 viewports, exit 0 in 5m56s)
- `verify_recovery_browser.py` — PASS (`mobile 390×844`, `desktop 1280×800`).
- `verify_smart_unblock_browser.py` — PASS (`mobile 390×844`, `desktop 1280×800`, `desktop-wide 1440×900`, `mobile-393 393×844`).
- `verify_bento_reader_browser.py` — PASS (`390×844`, `1280×800`, `1440×900`, `393×844`).
- `verify_engine_drawer_browser.py` — PASS (`390×844`, `1280×800`, `1440×900`, `393×844`).
- `verify_scheduling_browser.py` — PASS (`mobile 390×844`, `desktop 1280×800`).

### 4. Programmatic live-server HTTP API verification (6/6 checks, exit 0 in 11s)
Exercised directly against a real spawned `python3 -m holocron` process using isolated temporary SQLite, dummy credentials, HTTP requests over loopback, and a deterministic SSE fixture:
1. **Auth, CSRF, engine status, assets & CSP** — PASS (`401` unauthenticated, `200` authenticated `/`, `/engine/status` JSON, `/settings`, JS assets, `403` bad CSRF token, CSP headers present).
2. **#45 Guided recovery HTTP adapter & smart unblock** — PASS (draft save rev 1, invalid review `400` preserving values + `draft_revision=1`, concurrent Tab B save rev 2, stale resubmit `409` leaving Tab B intact, valid review → token-only confirm → idempotent replay, discard, smart unblock `400`/`409`/`200`).
3. **#46 Direct paste (`strict`) vs guided recovery (`compatible_fetched`)** — PASS (omitted attribution on strict paste appends new `owner-supplied` version, coverage change appends new version & queues work, `A → B → A` creates new version ID with `owner-supplied` provenance and waiting job, private note kept out of `passages`, `compatible_fetched` reuses matching `fetched` version preserving provenance while strict paste appends).
4. **#47 Owner retry & refresh decisions** — PASS (active observed publisher backoff + `last_error` preserved, auth/unknown pauses & `automatic_failures` cleared, known provider reset preserved, superseded wait clears to `waiting_for_inference`, external refresh sets `refresh_requested=1`, owner-supplied refresh rejected with `400`).
5. **#48 Explanation depth** — PASS (`/settings` exposes `200–300`, `300–500`, `700–1000`, `60–100`; invalid depth rejected `400` without mutating model; Engine drawer selects `deep`; deterministic worker prompt agrees with `Deep` and allows zero takeaways; `/analyses/<id>` HTML & `/items/<id>/reader` JSON show `Deep`; legacy `NULL` depth shows `Unknown (legacy analysis)`).
6. **Server restart persistence** — PASS (fresh `python3 -m holocron` process against the same SQLite DB returns identical settings, reader HTML/JSON, engine status, and legacy fallback).

### 5. Two-axis code review
- **Standards:** 0 hard violations, 0 circular imports, 0 function-local imports; judgement-call smells addressed in `bbf7737` (unused `takeaway_sentences`, duplicated `draft`/`review` error branch and `smart` inline parsing, repeated `UPDATE jobs` SQL & duplicate provenance query, `ReusePolicy` `Literal` typing).
- **Spec:** Core acceptance criteria satisfied; `prior_title` `COALESCE` parity for `strict` when `source_versions.title IS NULL`, `smart` branch `_parse_content_fields` reuse, and `A → B → A` provenance/status assertions added in `bbf7737`.

## Skips & residual risks
- **Skips:** No live external publishers, model providers, or owner database were accessed; all checks used deterministic fixtures and isolated SQLite.
- **Residual risks:** Host wall-clock jitter can cause untouched `tests/test_arxiv.py::test_rate_limit_and_ambiguous_revision_preserve_last_good_cursor` to skip its unasserted initial poll (passed 12/12 on isolated rerun). `holocron/source_versions.py:sync_post_retention_job` updates job/item tables as moved from `capture.py`/`recovery.py` with no import cycle.

# Issue #20 Scheduling Handoff (2026-12-13)

> **Historical handoff.** The status, next steps and permissions below describe that checkpoint only. See the [issue tracker](../agents/issue-tracker.md) for current work and [setup guide](../../README.md#run-holocron) for current defaults.

- **Issue:** #20 (`Ingestion: scheduled processing, process-now and quota-aware waits`, part of spec #15)
- **Branch:** `issue-20-scheduling`
- **Worktree:** `/tmp/holocron-spec15-issue20`
- **Resumed from:** `a7bebd555308c174ede3604c1386090136b028fd` (with prior Agy-reviewed predecessor `75fc60d`)
- **Synchronized with `spec-15-integration`:** `0b00b9a52b97801e394e06b269d683557670d1ec` (includes #17 at `20defda` plus resumed worktree handoff `0b00b9a`; `0` commits behind `spec-15-integration`)

## Summary of Continuation & TDD Slices

1. **Merge `spec-15-integration` (`f517539`)**
   - Resolved textual merge conflicts in `holocron/worker.py` (preserving #17's manual/owner-supplied/direct-source-recovery provenance ordering without `LIMIT 1` so #20's per-job eligibility scan can select `process_now` jobs outside hours) and `holocron/reader_ui.py` (preserving #17's `not resolved_target` guards alongside #20's `Observed provider reset` wording and timezone-aware `scheduling.description`).
2. **Slice 1 — Controlled-clock HTTP assertions (`75dc277`)**
   - Baseline `test_scheduling.py` (20 cases) at `a7bebd5` hit 1 failure (`test_cap_survives_restart_timezone_changes_and_process_now`) because `GET /processing` read wall-clock `2026-12-13` rather than controlled clock `2026-12-13T11:59+00:00` (>24h after the `2026-12-12T12:00+00:00` fixture admission).
   - Added `SchedulingTest.request_at(instant, path)` patching `holocron.activity.datetime` and `holocron.scheduling.datetime`, making time-dependent UI assertions deterministic at any wall-clock date/time.
3. **Slice 2 — Terminal protection for #17 resolved origins (`282da7f`)**
   - Updated `holocron/scheduling.py` (`eligibility`, `description`), `holocron/app.py` (`recover_direct_link`, `supply_source_text`, `POST /jobs/<id>/process-now`, `POST /jobs/<id>/retry`), `holocron/reader_ui.py`, and `holocron/activity.py` so resolved-origin jobs:
     - reject `POST /jobs/<id>/process-now` with HTTP 400 and clear any prior `process_now` / `automatic_failures` rows when resolved;
     - hide `Process now` and `Retry job` forms on resolved origins across `/items/<id>` and `/processing`;
     - render `Linked to direct source; no further work on this capture` (`Next eligible: resolved`) without false `Scheduled wait` or `owner action required` prompts even under active `provider_auth_pause`;
     - never requeue or clear `provider_auth_pause` / `provider_pause` when `POST /jobs/<id>/retry` targets a resolved or completed job.
4. **Slice 3 — Combined recovered & pasted-text scheduling, cap, accounting, and retry reset (`74b07f6`)**
   - Verified outside-hours waits, outside-hours `acquire_only` (acquiring direct-link targets once with 0 cap admissions while skipping resolved origins and already-retained pasted text), selected `process-now` under rolling-24h `workload_cap=1`, `owner-supplied` provenance, private-note exclusion, and attempt accounting.
   - Fixed `supply_source_text` in `holocron/app.py` to reset `automatic_failures` when owner-supplied text recovers a job that previously exhausted 3 automatic retries.

## Independent Audit of `a7bebd5` Auth Latch Delta

- Verified `provider_auth_pause` remains separate from `provider_pause`: HTTP 401/403 (with or without `Retry-After`) and local credential/OAuth refusals (`no_inference=True`) latch the whole backlog until explicit owner `Retry job` on a non-terminal job.
- Verified early owner `Retry job` deletes `provider_auth_pause` and `provider_pause WHERE retry_at IS NULL`, preserving any future observed `Retry-After` not-before timestamp across restart.
- Verified completed (`proposed`) and resolved (`resolved`) jobs stay free of false owner-action prompts and that retrying a completed or resolved job does not clear `provider_auth_pause`.
- Independent peer review of `a7bebd5` plus commits `f517539..HEAD` is still recommended per `docs/agents/dual-subscription.md` before merging into `spec-15-integration`.

## Verification Commands & Actual Results

All tests ran against isolated temporary SQLite databases with deterministic clock, source, and provider fixtures (no live inference/provider calls, no owner data, no pushes):

- Baseline before merge (`a7bebd5`):
  - `python3 -m unittest discover -s tests -p test_scheduling.py -v` -> 20 ran, 1 failure (`test_cap_survives_restart_timezone_changes_and_process_now`, caused by unmocked wall clock on 2026-12-13).
- Final verification after all slices (`74b07f6`):
  - `python3 -m unittest discover -s tests -p test_scheduling.py -v` -> **22/22 OK**
  - `python3 -m unittest discover -s tests -p test_batch_recovery.py -v` -> **10/10 OK**
  - `python3 -m unittest discover -s tests -p test_processing_usage.py -v` -> **11/11 OK**
  - `python3 -m unittest discover -s tests -p test_backlog.py -v` -> **8/8 OK**
  - `python3 -m unittest discover -s tests -p test_runtime.py -v` -> **14/14 OK** (ran cleanly without contention; no 2s recovery flake observed)
  - `python3 -m unittest discover -s tests -p test_analysis_pause_ui.py -v` -> **5/5 OK**
  - `python3 -m unittest discover -s tests -p test_reader_ui.py -v` -> **7/7 OK**
  - `python3 -m unittest discover -s tests -p test_source_library.py -v` -> **8/8 OK**

## Limitations & Next Action

- No real provider/source trial or browser screenshot pass was run in this offline fixture slice.
- Do not merge `issue-20-scheduling` into `spec-15-integration` until peer review of `a7bebd5` and the post-merge fixes completes.

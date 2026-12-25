# Codex integration handoff

Baseline on 2026-12-25 was main at 0da683c, matching GitHub with no open PRs. GitHub blocking links matched the parallel plan. The local #24 handoff predates merged work. Leave the main checkout, its three local documentation changes and data/app alone.

Integration worktrees are /tmp/holo-int-N for spec-N-integration. Issue branches follow issue-N-codex in /tmp/holocron-N-codex. Recreate clean worktrees from branches if needed. Run HTTP tests with loopback access.

| Branch | Work |
| --- | --- |
| spec-50-integration | #55, #56 and #57 integrated at c8d0244. #58 awaits owner |
| spec-51-integration | #59–#63 integrated at 5546a12. #64 awaits owner |
| spec-52-integration | #65–#68 integrated on spec-52-integration (`f5ff430`, synced with `spec-50` & `spec-51`). Verified #66 commit `a843247` released for Agy `#73` |

Agy owns #69–76 and specs #53 and #54. **Verified #66 commit available for Agy `#73`: `a843247` on `spec-52-integration`** (all assigned Codex implementation issues `#55–#57`, `#59–#63`, `#65–#68` complete). Keep GitHub and remote main unchanged.

## Owner assessment worksheets

Use isolated fixtures for rehearsals. Record only aggregate observations, commit, date and outstanding concerns here. Keep URLs, excerpts, private identifiers, notes, credentials and screenshots out of reports. No live calls authorized.

### #58 after #56 and #57

Rehearse with PYTHONPATH=tests python3 -m unittest test_personal_acquisition test_social_resolution test_guided_recovery test_source_library test_processing_usage. Confirm coverage labels and duplicate context retention, reopen a recovery draft and follow a citation after restart.

Before a real trial agree privately on 20–30 links including social, technical, oversized and repeated items. Agree the route, call budget including retries and stop point first. Keep paid fallback off. Count captures separately from unique items.

| Measure | Owner trial |
| --- | --- |
| Sample size, unique items, full / partial / blocked acquisitions | Pending |
| Recoveries attempted / successful, time and manual steps | Pending |
| Useful explanations / inspected, supported citations / checked | Pending |
| Items retrieved after restart / attempted | Pending |
| Calls, reported usage, estimates and unavailable measurements | Pending |
| Owner verdict, concerns and follow-ups | Pending |

### #64 after #63

Ask the owner to select a topic with overlapping evidence, disagreement and a revision. Prefer retained outputs. Obtain separate authorization before live calls. Compare the draft with each cited passage on desktop and mobile. Check scope, changed evidence and prior corrections after restart.

| Measure | Desktop | Mobile |
| --- | --- | --- |
| Faithful claims / checked, missing nuance and unresolved conflicts | Pending | Pending |
| Correction count, effort and usefulness for the intended task | Pending | Pending |
| Owner decision to proceed or revise, concerns and follow-ups | Pending | Pending |

## Integrated stabilization

- #55 a7e75b3 integrated at 0357818. Reviewed registration clock, backward step, first poll, cursor, validator and restart checks. All 13 coordinator checks passed including a repeated rate-limit case. Production polling unchanged.
- #57 53750dc integrated at 8982736. Reviewed fresh-directory creation, read-only backup and validation before publication. Three snapshot tests passed including WAL, restore, restart, overwrite, corruption, access and separate credentials. See [restore instructions](../restore.md).
- Compilation and diff checks passed for both. The baseline ran 414 tests by module with one failure. The Engine fixture expects a December 20 reset to still be in the future on December 25. Assigned to #56.
- #56 9e96851 integrated at c8d0244. Engine fixture now uses a relative UTC retry. Agent passed 74 checks and 12 Chromium viewport checks including mobile. Coordinator passed 11 Engine tests and 81 capture, usage and recovery checks. Full suite passed 417 tests by module using temporary databases on /dev/shm. Compilation and diff checks passed.
- Cleanup interrupted a redundant #55 agent run. Its earlier targeted checks and the coordinator's independent repeated tests and full suite passed.

## Wiki integration

- #59 acb03ca. Reviewed topic aliases, preview validation and membership reads. 20 agent checks and Chromium at 1366 and 390 px passed. Coordinator verified 12 topic and review checks, compilation, diff and upgrade of a synthetic 0da683c database with history, correction and queued work. Old names are reserved aliases.
- Combined #50 and #59 at 3549661 passed all 420 tests across 42 modules.

## Agy integration review

Read spec-53-integration handoff at 27f8fa8. A separate detached merge rehearsal with 3549661 resolved app imports and POST dispatch plus appended CSS. Migration, 14 combined checks and four Chromium viewports passed. Hold integration for Agy fixes to #69. Reproduced through private HTTP with synthetic data.

1. Create an interest, archive it, create another with the same title and restore the first. The client disconnects. The exception handler in app.py repeats the mutation after ValueError. Return a controlled 400 and preserve archived state.
2. Submit keywords consisting of 249 a characters, a comma and 250 b characters. The 500-character input becomes 501 characters during normalization and readback rejects it. Make validation consistent across writes and reads.

## Topic compilation

- #60 404e573 integrated at 702ee03. Reviewed shared jobs, validated provider schema, citation IDs and lease checks. Coordinator verified 65 worker and topic tests, 11 after baseline merge, plus upgrade, compile and diff checks. Full suite passed 428 tests. Agent verified Chromium at 1366 and 390 px. The UI discloses a comparison limit of the first 30 analyzed items by ID. Provider responses are fixtures.
- #62 and #61 dispatched from 702ee03 after GitHub dependency checks. Prioritize #66 as soon as review lands.
- Independent review found repeated 429 admissions and stale failures. Reproduced both. Follow-up 41adbb5 stops topic retries at three, keeps provider resets and marks outdated failures superseded. Source throttling unchanged.
- #61 c41f519 integrated at 714a464. Exact wording groups and explicit stance plus matching conditions support conservative comparison. Unstructured findings stay separate unless identical. Six browser destinations checked across mobile and desktop. 15 coordinator checks and full 432 tests passed, including retry fixes. #65 dispatched from this baseline on spec-52-integration.
- Agy handoff b69a64d adds ratings to source analysis persistence and reader. #69 findings still pending.

## Publication and consultation

- #62 cbf6918 integrated at f2d8a99. Fixed two assertions counting editable copies alongside rendered claims. Reviewed stale forms, page migration, review history and publication deduplication. Chromium 1280 and 375 px, legacy upgrade, compile, diff, 20 combined checks and full 437 tests passed.
- #65 cfc95e8 integrated on spec-52-integration at a2ae8f4. Resolved shared workspace imports. Reviewed one-hop suggestions, membership and evidence links. Chromium 1440 and 390 px, 22 combined tests, compile and diff passed.
- #63 f04fb25 + 61825a9 integrated at 5546a12. Incremental draft refresh batches pending source/revision/membership changes, shows escaped evidence change links across aliases, eagerly supersedes ineligible paused jobs, hides invalid Retry buttons on running/proposed jobs, and resolves topic aliases for already-published and unpublished drafts so pure renames schedule zero redundant work. Independent read-only review findings resolved. Chromium desktop (1280×800) and mobile (390×844) passed for pending and updated states with zero errors/overflow. Legacy 0da683c database upgrade, compileall, diff check, and full 446-test suite passed. Spec #51 implementation complete; #64 awaits owner assessment.
- #66 1218f0d + 9b351ee integrated at a843247 on spec-52-integration. Shared read-only `holocron.retrieval` (`search`, `lookup_evidence`, `PRAGMA query_only=ON` safe) powers scoped `/library` and `/search` (`all`, `sources`, `pages`, `passages`) with immutable `/pages/<id>/versions/<vid>` and `/sources/<vid>#passage-<pid>` links, partial coverage labels, deterministic `ORDER BY p.topic, p.id` pagination, and strict exclusion of private notes and unpublished drafts/proposals. Independent review findings resolved (Unicode `casefold()` length-expansion offset mapping, `version_id`/`topic` metadata on `_page()`, unused imports, overlong `q` cleared on pager). Chromium desktop (1280×800) and mobile (390×844) passed 20/20 checks with zero errors/overflow. Full 448-test suite, `compileall`, and `git diff --check` passed. **Released for Agy `#73`.**
- #68 93d89ca integrated at 7d0cb1e on spec-52-integration. Opt-in read-only local JSON-RPC 2.0 MCP (`holocron/mcp.py`), `mcp_enabled`/`mcp_token_hash` schema migration, safe settings exposure (`mcp_token_configured` only), one-time CSRF-protected token management (`POST /settings/mcp-token`, `Cache-Control: no-store`), loopback + `Host` + `Bearer` SHA-256/`hmac.compare_digest` + `?mode=ro`/`PRAGMA query_only=ON` gates, and three read-only tools (`search_library`, `lookup_relationships`, `get_evidence`) matching browser stable IDs and excluding notes/drafts/secrets/credentials. Independent review approved (only Low hardening notes). 67 targeted tests, `compileall`, `git diff --check`, and 4/4 Chromium desktop (1280×800) / mobile (390×844) checks passed.
- #67 93bea12 + 7bd7a38 integrated at f5ff430 on spec-52-integration (merged with `#68` at 80dfb0f, single import-line conflict resolved in `holocron/app.py`). Grounded browser consultation (`/consult`, `/consult/<id>`) over shared `holocron.retrieval.search`, `consultations` schema + `jobs.consultation_id`/`task_type='consultation'` migration, zero-match immediate abstention (0 jobs/attempts), strict quote-substring & citation validation, `abstained` empty-citations guard, term-fallback merge & truncated `weak_evidence` enforcement, anti-prompt-injection provider prompt, shared worker/scheduling/usage accounting, and strict separation from publication tables. Independent review findings resolved with regression tests including lease fencing. 116 targeted tests, 40 combined `#67+#68+CSRF` tests, `compileall`, `git diff --check`, and 8/8 Chromium desktop (1280×800) / mobile (390×844) checks passed.
- Final `spec-52-integration` (`f5ff430`, containing `#50`, `#51`, and `#52` implementation issues `#55–#57`, `#59–#63`, `#65–#68`) passed: **480 tests in 277.570s — OK**, synthetic legacy `0da683c` database upgrade (`PRAGMA foreign_key_check` clean), `compileall`, and `git diff --check`. All temporary Codex issue worktrees removed (branches preserved).
- At b69a64d Agy fixed the duplicate restore disconnect (retested HTTP 400). Keyword length issue remains. Static review of #70 flagged stale source versions in stored ratings, fractional overrides lost by integer dropdowns, ignored two-letter interests and potentially duplicate novelty peers. Independent read-only review of #71 (`b69a64d..fa9f481`) flagged four findings: (High) absence tracking broken on ordinary visits and redirect loses return notice / hardcodes 15 min; (High) unanalyzed retained versions shown as ready with "Read summary"; (Medium) archived priorities continue influencing cached ratings; (Medium) quadratic uncached novelty reload inside immediate write transaction. Read-only Agy coordination note: `spec-53-integration` is at `ee396de` (`32eea7c` addresses #69 and #70 review findings) and `spec-54-integration` is at `77cc52d`. Neither Agy worktree was modified. Cross-spec integration should review Agy's committed branches before merging.
- Remaining open assigned issues: **#58** (everyday capture owner assessment) and **#64** (synthesis owner assessment). Both require human participation; worksheets above are ready.

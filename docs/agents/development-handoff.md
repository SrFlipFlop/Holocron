# Development handoff

Updated 2026-12-12. Production MVP code: `spec-1-integration` at `08eb29c`; subsequent evidence/handoff commit does not change application code. PR [#11](https://github.com/SrFlipFlop/Holocron/pull/11) implements spec #1, backend issues #2–#10 and approved UI/runtime issues #12–#14. The owner merged PR #11 into main on 2026-12-11 (`a630e3e`); its old parent and implementation issues are closed.

## Current spec #15 checkpoint — 2026-12-12

`spec-15-integration` has landed #16 and #19. Issue #19 reviewed candidate `154491164ff21609aa85cb01e8a6ce329d53e676` merged with `--no-ff` as `3c90f1647799e26247f025320af34b2880b5eb7a`, preserving every issue commit. Both integration (`0ba15ed2cffbd16cf6983355f4de68a7b0005a0d`) and candidate worktrees were clean beforehand; the candidate already contained integration and the reconciled #16 acquisition-only accounting. Before this handoff edit, the merged tree exactly matched the reviewed candidate (tree `19aeb96460d8f1629ab8c5e4beb432bf05d2aeda`). Both parent ancestries, `git diff --check` and Python compilation of application and tests passed. No merge behavior changed, so the merger did not rerun the full suite.

Fresh independent Codex verification approved that exact #19 candidate after resolving malformed-result usage retention, interrupted local acquisition classification, terminal stream-error usage retention and incomplete quantity coverage. At the final pin, four targeted HTTP/worker acceptance cases and two independent regression probes passed. Earlier implementer/coordinator evidence: accounting 11/11 and combined source-library 8, fetch 8, runtime 14 and workspace 6 passed. These earlier checks are not claimed as merger or final-review reruns. Final review: `/tmp/holocron-spec15-context/codex-review19-final.md`; earlier review reports and implementation evidence remain alongside it. Tests used deterministic envelopes, localhost HTTP and isolated temporary SQLite; no live source/provider requests or owner data. #16's existing desktop/mobile browser acceptance at `0ba15ed` also passed. Historical broad-suite timing qualifications in the checkpoints below remain applicable; there is no new clean full-suite claim.

| Issue | Status / next action | Branch / saved candidate | Worktree |
| --- | --- | --- | --- |
| #16 | Landed in integration; Agy-approved source library and browser acceptance complete. | Reviewed `70ae749`; merged candidate `a028204` via `16ace729` | `/tmp/holocron-spec15-issue16` |
| #19 | Landed in integration; final independent Codex approval. | `issue-19-processing-usage` at `154491164ff21609aa85cb01e8a6ce329d53e676`; merge `3c90f1647799e26247f025320af34b2880b5eb7a` | `/tmp/holocron-spec15-issue19` |
| #17 | Official Agy candidate pending Codex review fixes: transitive recovery convergence/context and encoded non-ASCII form-size boundary. Reconcile current integration and obtain fresh verification before merge. | `issue-17-batch-recovery` at `9baa494cb4e89f4d094d0227dbed0e0b41999ae2` | `/tmp/holocron-spec15-issue17` |
| #20 | Ready now for a fresh Codex implementer from current integration, in a separate branch/worktree; then peer review. | Not yet assigned | Create separate issue worktree |
| #18 | Blocked on #17. | Not yet assigned | Not yet created |
| #21 | Owner trial gate unchanged: completed deterministic acceptance, owner-selected material, explicit bounded live-call authorization and owner quality feedback required. | Not yet assigned | Not yet created |

#17 review: `/tmp/holocron-spec15-context/codex-review17.md`. Keep one integration merger at a time and PR #22 draft through the owner trial and final review gate. No push was made by this merger; coordinator handles explicitly authorized reviewed pushes. No main merge, live calls, serving checkout edits, owner-data changes or worktree removal occurred. The pinned serving worktree remains `08eb29c`; pending owner review and publication decisions remain intact. The dated checkpoints below preserve earlier evidence and superseded assignment states.

## Delivered

The approved D/E direction now drives the production topic map, topic index, source reader, review controls, library search and settings. These screens use durable data; archived prototype branches remain separate. Capture, background analysis, evidence inspection, owner review, page history and discovery share the existing SQLite pipeline.

Codex implemented workspace, reader and HTTP integration; Antigravity implemented app-managed runtime. Cross-tool review found runtime admission defects and four search/review/settings defects; integration fixes are in `ae40d9b` and `4a3f634`. Release verification at `c90c804`: All 112 deterministic cases were exercised: the four-worker run passed 111 and hit one two-second runtime-recovery timing assertion. That case then passed alone (1/1), and the complete runtime module passed again without competing workers (14/14 in 30.460 seconds). Desktop (1280×800) and mobile (390×844) browser acceptance flows passed. The parallel timing failure remains recorded rather than described as a clean full-suite run. Independent Antigravity release review approved `c90c804`, confirmed all four fixes and reported no blocking regressions. Its targeted checks passed 23 and 18 tests respectively.

## Running app

Open <http://localhost:8765/>. A detached serving worktree at `data/app` pins `08eb29c`, independent of future development checkouts. Preserve it. Durable database: `data/holocron.sqlite3`; process ID: `data/server.pid`; log: `data/server.log`. App-only login is stored in ignored `data/prototype-access.json`. Account credentials are separate; never print or copy them.

Analysis and discovery remain disabled until the owner opts in through Settings. The saved SQLite draft remains pending. After the owner reported captures doing nothing, a bounded one-shot analysis processed their arXiv paper `2612.02442v1`: item3, analysis2, proposal2 pending; one attempt, successful. No knowledge was published. LinkedIn short-link item2 remains saved but unsupported by the public-page fetcher. Source extraction currently retains at most 40,000 characters, including for this paper. The original `data/live-trial-2026-12-10.sqlite3` is preserved; its bounded trial made two attempts, one successful. Do not interpret approval of the interface as approval of its claims.

## Continue

Use the [shared Codex/Antigravity workflow](dual-subscription.md), one branch/worktree per implementation issue and cross-tool review. Preserve prototype and implementation commits. Update the pinned serving worktree only after verifying new code; preserve the durable database. Owner feedback should come from using the app, including reviewing its actual draft. The old chat review question does not authorize publication.

## Capture follow-up

`78c0539` adds visible paused-processing/Settings guidance and LinkedIn source guidance. `aa10d62` raises the transport bound to 4 MiB only for exact arxiv.org paper HTML routes; generic/robots/text limits remain. Focused UI, reader, workspace and fetch tests pass (24 combined); an additional allowed-host regression passed. Antigravity independently approved the final diff. Serving worktree pins `08eb29c`. The actual requested paper fetch and one real model analysis succeeded; retained draft remains pending owner review.

## Product realignment and next spec draft

The owner realigned Holocron around curator/librarian/teacher roles and selected ingestion plus source understanding as the next slice. Current planning branch: `docs/ingestion-spec`. Read [the current decisions](../grill.md) and [ingestion spec](../specs/0002-ingestion-and-source-understanding.md) before further implementation. Shared processing/usage visibility is in scope; richer wiki compilation, MCP, recommendations/ratings and teaching are later slices. Source analysis should be useful without mandatory publication review.

Vision, service design and glossary have been updated. The owner confirmed the browser/worker test boundary on 2026-12-11. Parent [spec #15](https://github.com/SrFlipFlop/Holocron/issues/15) and its six owner-approved child issues are published. The serving worktree, existing database and owner review decisions remain unchanged by planning. The owner approved the breakdown and authorized publishing the child issues on 2026-12-11.

## Published ingestion issues

| Issue | Type | Blocked by | Stories |
| --- | --- | --- | --- |
| [#16: Ingestion: readable analyzed source library](https://github.com/SrFlipFlop/Holocron/issues/16) | AFK | None | 13–20, 30–31 |
| [#17: Ingestion: batch capture and direct-link or pasted-text recovery](https://github.com/SrFlipFlop/Holocron/issues/17) | AFK | #16 | 1–4, 9–11, 25 |
| [#18: Ingestion: resolve social posts to underlying sources safely](https://github.com/SrFlipFlop/Holocron/issues/18) | AFK | #17 | 5–9, 12 |
| [#19: Ingestion: shared Processing & usage activity monitor](https://github.com/SrFlipFlop/Holocron/issues/19) | AFK | None | 26–30 |
| [#20: Ingestion: scheduled processing, process-now and quota-aware waits](https://github.com/SrFlipFlop/Holocron/issues/20) | AFK | #19 | 21–26 |
| [#21: Ingestion: validate a representative owner-selected TODO batch](https://github.com/SrFlipFlop/Holocron/issues/21) | HITL | #16, #17, #18, #19, #20 | 32 |

All six have native parent links to spec #15, verified blocking dependencies and enhancement labels. AFK issues use ready-for-agent; the HITL acceptance trial uses ready-for-human. Initial frontier: #16 and #19. No application implementation has started for spec #15. During implementation use separate issue worktrees and alternate Codex/Antigravity ownership with cross-tool review. The live-batch trial requires owner-selected material, bounded live-call authorization and quality feedback; publishing #21 does not itself authorize inference or knowledge publication.

## Next-session checkpoint

Verified 2026-12-11: PR #11 merged into main at `a630e3efcdfb62e58b4c925317f2d0252bbd0ba5`; old spec #1 and issues #2–#10/#12–#14 closed. Spec #15 and child issues #16–#21 remain open. The product realignment documents are pushed on `docs/ingestion-spec` and still need integration into main/the new spec integration branch before implementation; do not revert to the old mandatory-review-first product scope. Start #15 with #16 and #19 as the independent frontier. Use Codex and official Antigravity, one worktree per issue, and peer review per the shared workflow. Keep the pinned serving worktree and owner database intact; no new live trial is authorized by starting implementation. #21 retains its bounded owner-authorized acceptance gate.

## Spec #15 implementation in progress

Planning documents integrated into `spec-15-integration` at `9a0e696` from current main (`a630e3e`) and `docs/ingestion-spec` (`8aeaaea`). Draft PR [#22](https://github.com/SrFlipFlop/Holocron/pull/22) tracks the complete spec. Codex coordinates; initial independent assignments:

| Issue | Tool | Branch | Worktree | Next action |
| --- | --- | --- | --- | --- |
| #16 | Fresh Codex implementer | `issue-16-source-library` | `/tmp/holocron-spec15-issue16` | Implement at confirmed HTTP/browser + worker boundary, then Agy review. |
| #19 | Official Agy, Gemini 4 Neon High | `issue-19-processing-usage` | `/tmp/holocron-spec15-issue19` | Implement usage/history with credit overages disabled, then fresh Codex review. |

Both issue branches start at `9a0e696`. Context snapshots and Agy brief/log are in `/tmp/holocron-spec15-context`; GitHub and committed spec remain authoritative. Temporary paths may be recreated from saved branches. The first Agy invocation was incomplete because a headless `read_file` permission was denied; retry uses documented `action(target)` syntax with scoped paths. No implementation is yet merged at this checkpoint.

After #16 merges, dispatch #17; after #19 merges, dispatch #20; #18 follows #17. Use fresh implementer contexts, separate issue worktrees, peer review and one merger at a time. #21 remains blocked on completed deterministic acceptance plus owner-selected material, explicit bounded live-call authorization and owner quality feedback. Keep PR #22 draft until that gate and final review complete. The serving worktree and owner database are untouched.

### Cross-review checkpoint

Coordinator baseline at `1da649d`: all 123 deterministic tests passed in 708.957 seconds. #16 candidate `70ae749` includes coverage, retained reading, unpublished source search, automatic acquisition while inference is disabled/provider-paused, and validated peer fixes. Initial Agy review at `868776c` found reader state, unchanged refresh, boolean HTML attribute, advertised search-field and admission/status issues; Codex fixed them with focused red/green checks. Eight source-library cases and eight fetch cases pass. Grouped regression exercised all 129 cases then present: 128 passed, one existing two-second runtime discovery timing assertion failed under concurrent load. Affected runtime/MVP checks and Agy fix verification remain pending. Do not describe this as a clean full-suite result.

#19 Agy candidate `277d9af` adds durable attempts, observed SSE usage, honest unavailable/estimated quantities, current activity and grouped usage, authenticated drill-down and provider signal documentation. Six accounting acceptance cases and focused existing regressions passed. Fresh Codex cross-review confirmed two remaining defects: observed terminal usage lost on a subsequent stream exception, and mixed partial quantities summed without indicating incomplete coverage. Agy is fixing both with acceptance regressions; also correcting two provider-note inaccuracies. No issue implementation has merged into integration yet.

Review and exploration pointers: `/tmp/holocron-spec15-context/agy-review16.md`, `codex-review19.md`, `intake-exploration.md` (#17/#18), `schedule-exploration.md` (#20). Agy logs/reports are retained in that directory. Official Agy quota observation before allowing the concurrent review: Gemini 91% weekly and 95% five-hour remaining; credit overages disabled in every session. Its implementation resumed with session-only terminal sandbox disabled after local HTTP tests failed in sandbox isolation. The code review did not reinterpret those environmental errors as application defects.

Next: finish both peer fix verifications, merge one issue at a time with a fresh merger, reconcile worker accounting for acquisition-only (local task, no inference usage), verify combined HTTP/worker paths, then dispatch #17 to fresh Agy and #20 to fresh Codex worktrees from integration. Keep #21 and PR draft gates above.

### Issue #16 merged; next frontier

Fresh merger integrated issue #16 candidate `a0282041add4b750249cc76bccac3fde8931bc85` into `spec-15-integration` with merge commit `16ace729084e491d6df8ce8b00da1e6cc3761c75` on 2026-12-11. Both pre-merge worktrees were clean; the candidate contained integration checkpoint `462b57a`. Merge ancestry was verified, and the complete merged tree exactly equals the issue candidate (tree `bc7613495e205b59649c32107c341f93087d6f68`). Application code exactly matches Agy-approved `70ae749`; subsequent `786df81` only simplifies the custom-worker test fixture and `a028204` merges the handoff-only integration checkpoint. All issue commits are preserved. No worktrees have been removed.

Validation: coordinator baseline passed all 123 deterministic cases. Issue #16 exercised all 133 cases through broad grouped checks plus affected reruns; one existing two-second runtime discovery timing assertion failed under concurrent load, then the affected runtime/MVP rerun passed all 25 cases. This is not a clean full-suite pass. Agy's final addendum approved `70ae749`, with 11 targeted tests and seven independent probes passing. The merger verified exact candidate/merge tree equality, `git diff --check`, and Python compilation of application and tests; no behavior changed during merge, so no additional suite run was performed. Review evidence: `/tmp/holocron-spec15-context/agy-review16-addendum.md`.

#19 remains on `issue-19-processing-usage` in `/tmp/holocron-spec15-issue19`, pending Agy peer fixes for terminal usage retained across a later stream exception, honest mixed partial aggregation, and provider documentation corrections, followed by fresh Codex verification. Reconcile acquisition-only accounting (local task, no inference usage) and verify combined HTTP/worker behavior before its integration merge. One merger updates integration at a time.

Next ready assignment: give #17 to a fresh official Agy implementer in a separate branch/worktree from integration including `16ace729`, with credit overages disabled; then obtain fresh Codex peer review. #20 remains blocked on #19 and is next for fresh Codex; #18 follows #17. PR #22 remains draft. #21 still requires the owner-selected batch, explicit bounded live-call authorization and owner quality feedback. The pinned serving worktree, owner database, pending review and publication decisions remain untouched; no live inference was run.

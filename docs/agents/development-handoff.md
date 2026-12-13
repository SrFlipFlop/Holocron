# Development handoff

Updated 2026-12-13. Production MVP code: `spec-1-integration` at `08eb29c`; subsequent evidence/handoff commit does not change application code. PR [#11](https://github.com/SrFlipFlop/Holocron/pull/11) implements spec #1, backend issues #2–#10 and approved UI/runtime issues #12–#14. The owner merged PR #11 into main on 2026-12-11 (`a630e3e`); its old parent and implementation issues are closed.

## Current spec #15 checkpoint — issue #20 merged, 2026-12-13

Fresh merger integrated final issue #20 candidate `afbf0cc3a4d81d069a6365498e58001e40370832` into `spec-15-integration` with `--no-ff` as `30b57714cf1d405288baeb4e8afd3a706bd62ca5`, preserving the Codex implementation, Antigravity synchronization/fixes, handoff `489c76d`, and Codex OAuth throttle fix `59da3fd`. Integration base `0b00b9a52b97801e394e06b269d683557670d1ec` and both #20 worktrees were clean beforehand; integration was already an ancestor of the candidate. The original `issue-20-scheduling` branch remains at `489c76d59fe0d5d907e8a49f8cccff9bf5b660c9`; the final branch is `issue-20-oauth-throttle-fix` in `/tmp/holocron-spec15-issue20-oauth`.

Independent Antigravity review approved application code at exact `59da3fd9fca7f06e099f87b68f20d5d460f0fb60` (`/tmp/holocron-spec15-context/agy-review20-final.md`). The merger independently inspected the remaining delta: `84f9afe` incorporates only the Agy handoff document, and `afbf0cc` removes one trailing space in `holocron/runtime.py`. Before this development-handoff checkpoint, the entire merged tree exactly matched the final candidate (tree `4f55a278feb7144ca4ffceb9fb538c443f230fc1`). Both parent ancestries, `git diff --check 0b00b9a HEAD`, and `python3 -m compileall -q holocron tests` passed. No behavior changed during merge, so suites were not rerun by the merger.

Actual prior targeted checks: scheduling 22, batch recovery 10, processing/usage 11, backlog 8, runtime 14, analysis-pause UI 5, reader UI 7 and source library 8 passed in the fresh continuation. The Codex OAuth fix passed six focused auth cases; independent Agy verification passed six auth cases, one recovered-text case and seven boundary probes. These are targeted results, not a full-suite claim. The committed original continuation report is [issue #20 scheduling handoff](../verification/issue-20-scheduling-handoff-2026-12-13.md); its then-pending review is superseded by the final independent approval above. Historical timing qualifications below remain recorded.

| Issue | Current status / next action | Saved branch / commit | Worktree |
| --- | --- | --- | --- |
| #16, #17, #19 | Landed in integration; earlier review and merge evidence below. | Preserved issue branches and merge commits | Earlier temporary paths may need recreation from Git. |
| #20 | Landed with independent Agy final approval; scheduling, quota-aware waits and OAuth throttle fix included. | `issue-20-oauth-throttle-fix` at `afbf0cc`; merge `30b57714cf1d405288baeb4e8afd3a706bd62ca5` | `/tmp/holocron-spec15-issue20-oauth` |
| #18 | Consolidated candidate includes independently approved deadline fix, three verified original social fixes, self-closing void-element fix and approved #20 integration. Complete-candidate independent review remains required before a separate merger integrates it. See [final consolidation report](../verification/issue-18-final-consolidation-2026-12-13.md). | `issue-18-final-fixes`; code/test checkpoint `4871547` preserving social `b15cdfb`, deadline `eb42f87` and integration `8fce218` | `/tmp/holocron-spec15-issue18-final` |
| #21 | Browser preparation committed; complete desktop/mobile deterministic fixture flows passed. Synchronize #18 and #20, then complete final acceptance and owner trial gate. | `issue-21-owner-acceptance` at `525f1593648b42111b4f5744af0002ad15fd5db0` | `/tmp/holocron-spec15-issue21` |

The owner explicitly selected `a630e3e` (main before spec #15) as the final code-review baseline on 2026-12-13; no further baseline confirmation is needed. Final independent Standards and Spec review axes remain pending. Context: `/tmp/holocron-spec15-context/final-review-baseline.md`. Keep PR [#22](https://github.com/SrFlipFlop/Holocron/pull/22) **draft** through final review and #21's owner-selected batch, explicit bounded live-call budget and owner quality-feedback gate. This merger made no push; the coordinator handles already-authorized reviewed pushes. No live calls, main merge, owner-data edits, serving-checkout changes or worktree cleanup occurred. The dated checkpoints below preserve historical and superseded assignment states.

## Resumed spec #15 work — 2026-12-13

Coordinator verified integration `20defda` is clean and pushed it to `origin/spec-15-integration` under the owner's explicit approval; draft PR #22 remains the review surface. The temporary issue/review directories and raw reports from the previous session were absent. Saved Git branches and commits survived. Recreated #20 from `issue-20-scheduling` at `a7bebd5` and created #18 from integration `20defda`, with separate worktrees `/tmp/holocron-spec15-issue20` and `/tmp/holocron-spec15-issue18`. Earlier verification summaries below remain historical evidence; missing raw temporary reports cannot be independently reread.

The Codex implementer reported its usage limit and a 9:47 PM retry time (no timezone supplied). Following the shared workflow, ready implementation moved to fresh official Antigravity sessions, Gemini 4 Neon High, with credit overages disabled and scoped issue-worktree permissions. Observed Antigravity quota: 76% weekly and 100% five-hour remaining. #20 verifies the saved scheduling/authentication changes, synchronizes #17 and tests combined recovery/admission/accounting. #18 implements safe social-source resolution and its HTTP/worker/network acceptance checks. Both must commit and synchronize the integration tip before independent review; neither may push or change integration.

Fresh issue snapshots, briefs and streaming session logs are in `/tmp/holocron-spec15-context`. #20 conversation: `a6737e79-ce9e-4857-a1a6-87fb0c37834d`; #18 conversation: `80a83f8e-1e4c-4a69-b680-ed1bf703764e`. One headless #18 command was denied because `sort` was missing from scoped permissions; its empty result was treated as incomplete and the same session resumed with that read-command permission. A server restart left both Agy sessions and their tests running; checked process state before continuing, without duplicate dispatch.

Next: independently review synchronized #20 and #18 candidates, merge one at a time through fresh mergers, run complete deterministic desktop/mobile acceptance and final two-axis review. #21 retains its owner-selected material, explicitly bounded live-call authorization and owner quality-feedback gate. No live inference, owner-data edits, serving-checkout changes or publication were performed.

## Current spec #15 checkpoint — 2026-12-12

`spec-15-integration` has landed #16, #19 and #17. Issue #17 approved candidate `452ffcda9e990215fe549fdd31ede34bb8436d4a` merged with `--no-ff` as `5d789ea8b729c174618f50868125568da4835268`, preserving the original Antigravity implementation, Codex review fixes and #19 synchronization commits. Integration (`6afd7668dfeae7439fc0d671a7b1754f63bed7d3`) and candidate worktrees were clean beforehand; integration was already an ancestor of the candidate. Before this handoff edit, the merged tree exactly matched the reviewed candidate (tree `34dcfe22c5e7871f8c2c7624dbc678c6bd0c5f9b`). Both parent ancestries, `git diff --check` and Python compilation of application and tests passed. No behavior changed during merge, so the merger did not rerun the full suite.

Fresh independent Antigravity addendum approved that exact #17 candidate after Codex fixed transitive recovery convergence/context, encoded Unicode form boundaries, resolved-discovery requeue paths and URL-less linked-encounter labels. Latest affected groups passed without retries: recovery/accounting 21/21 and discovery/reader/backlog 27/27. Antigravity independently passed the two new HTTP cases and probes for attempt preservation, inconsistent queued resolved origins and transitive URL-less titles. Earlier evidence covered 73 distinct affected cases: one unchanged runtime shutdown timing case failed initially and then passed in isolation; runtime implementation matched integration `6afd766`. These are qualified targeted checks, not a clean full-suite claim. Review: `/tmp/holocron-spec15-context/agy-review17-addendum.md`; implementation/check details and log pointers: `/tmp/holocron-spec15-context/issue17-fixes-handoff.md`. Fixtures used isolated temporary SQLite, localhost HTTP and deterministic source/provider responses; no live calls or owner data. Browser acceptance of the complete new flow remains pending.

#19 approved candidate `154491164ff21609aa85cb01e8a6ce329d53e676` previously merged as `3c90f1647799e26247f025320af34b2880b5eb7a`, with exact candidate-tree equality and compilation/ancestry/diff checks. Fresh Codex final review passed four targeted HTTP/worker acceptance cases and two independent probes; earlier accounting 11/11 and source-library 8, fetch 8, runtime 14 and workspace 6 results are prior evidence, not merger reruns. Review: `/tmp/holocron-spec15-context/codex-review19-final.md`. #16's desktop/mobile browser acceptance at `0ba15ed` also passed. Historical broad-suite timing qualifications below remain applicable.

| Issue | Status / next action | Branch / saved candidate | Worktree |
| --- | --- | --- | --- |
| #16 | Landed in integration; Agy-approved source library and browser acceptance complete. | Reviewed `70ae749`; merged candidate `a028204` via `16ace729` | `/tmp/holocron-spec15-issue16` |
| #19 | Landed in integration; final independent Codex approval. | `issue-19-processing-usage` at `154491164ff21609aa85cb01e8a6ce329d53e676`; merge `3c90f1647799e26247f025320af34b2880b5eb7a` | `/tmp/holocron-spec15-issue19` |
| #17 | Landed in integration; fresh independent Agy addendum approved all review fixes. | `issue-17-batch-recovery` at `452ffcda9e990215fe549fdd31ede34bb8436d4a`; merge `5d789ea8b729c174618f50868125568da4835268` | `/tmp/holocron-spec15-issue17` |
| #18 | Ready now for a fresh Codex implementer from current integration, in a separate branch/worktree; then peer review. | Not yet assigned | Create separate issue worktree |
| #20 | Codex implementation and review fixes at `75fc60d`, plus auth follow-up `a7bebd5`; pending Agy addendum and final integration synchronization/verification before merge. | `issue-20-scheduling` at `a7bebd555308c174ede3604c1386090136b028fd` | `/tmp/holocron-spec15-issue20` |
| #21 | Owner trial gate unchanged: completed deterministic acceptance, owner-selected material, explicit bounded live-call authorization and owner quality feedback required. | Not yet assigned | Not yet created |

#20 review/context: `/tmp/holocron-spec15-context/agy-review20.md` and the addendum logs in `/tmp/holocron-spec15-context`; these temporary pointers supplement the saved branches, commits and committed spec. Keep one integration merger at a time and PR [#22](https://github.com/SrFlipFlop/Holocron/pull/22) draft through the owner trial and final review gate. The owner explicitly approved coordinator-reviewed pushes to `SrFlipFlop/Holocron` for PR #22; this merger made no push, and the coordinator handles that authorized step. No main merge, live calls, serving checkout edits, owner-data changes or worktree removal occurred. The pinned serving worktree remains `08eb29c`; pending owner review and publication decisions remain intact. The dated checkpoints below preserve earlier evidence and superseded assignment states.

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

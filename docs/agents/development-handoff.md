# Development handoff

Updated 2026-12-11. Production MVP code: `spec-1-integration` at `c90c804`; subsequent evidence/handoff commit does not change application code. PR [#11](https://github.com/SrFlipFlop/Holocron/pull/11) implements spec #1, backend issues #2–#10 and approved UI/runtime issues #12–#14. Main has not been merged.

## Delivered

The approved D/E direction now drives the production topic map, topic index, source reader, review controls, library search and settings. These screens use durable data; archived prototype branches remain separate. Capture, background analysis, evidence inspection, owner review, page history and discovery share the existing SQLite pipeline.

Codex implemented workspace, reader and HTTP integration; Antigravity implemented app-managed runtime. Cross-tool review found runtime admission defects and four search/review/settings defects; integration fixes are in `ae40d9b` and `4a3f634`. Release verification: All 112 deterministic cases were exercised: the four-worker run passed 111 and hit one two-second runtime-recovery timing assertion. That case then passed alone (1/1), and the complete runtime module passed again without competing workers (14/14 in 30.460 seconds). Desktop (1280×800) and mobile (390×844) browser acceptance flows passed. The parallel timing failure remains recorded rather than described as a clean full-suite run.. Independent Antigravity release review approved `c90c804`, confirmed all four fixes and reported no blocking regressions. Its targeted checks passed 23 and 18 tests respectively.

## Running app

Open <http://localhost:8765/>. A detached serving worktree at `data/app` pins `c90c804`, independent of future development checkouts. Preserve it. Durable database: `data/holocron.sqlite3`; process ID: `data/server.pid`; log: `data/server.log`. App-only login is stored in ignored `data/prototype-access.json`. Account credentials are separate; never print or copy them.

Analysis and discovery remain disabled until the owner opts in through Settings. The saved real SQLite source analysis and proposal are pending owner review. No knowledge has been published and no additional live inference was performed during this implementation. The original `data/live-trial-2026-12-10.sqlite3` is preserved; its bounded trial made two attempts, one successful. Do not interpret approval of the interface as approval of its claims.

## Continue

Use the [shared Codex/Antigravity workflow](dual-subscription.md), one branch/worktree per implementation issue and cross-tool review. Preserve prototype and implementation commits. Update the pinned serving worktree only after verifying new code; preserve the durable database. Owner feedback should come from using the app, including reviewing its actual draft. The old chat review question does not authorize publication.

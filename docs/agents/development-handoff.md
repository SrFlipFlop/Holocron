# Development handoff

Updated 2026-12-11. Production MVP code: `spec-1-integration` at `08eb29c`; subsequent evidence/handoff commit does not change application code. PR [#11](https://github.com/SrFlipFlop/Holocron/pull/11) implements spec #1, backend issues #2–#10 and approved UI/runtime issues #12–#14. Main has not been merged.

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

Vision, service design and glossary have been updated. The owner confirmed the browser/worker test boundary on 2026-12-11. Parent [spec #15](https://github.com/SrFlipFlop/Holocron/issues/15) is published; child issues require review of a vertical breakdown. The serving worktree, existing database and owner review decisions remain unchanged by planning. Present a vertical issue breakdown for review, then publish approved implementation issues.

Proposed child slices (not published): (1) readable analyzed source library, AFK, no blockers, stories13–20/30–31; (2) batch intake and direct-link/text recovery, AFK, blocked by1, stories1–4/9–11/25; (3) resolve social discovery to underlying sources, AFK, blocked by2, stories5–9/12; (4) shared Processing & usage history, AFK, no blockers, stories26–30; (5) scheduled processing/priority/process-now/quota waits, AFK, blocked by4, stories21–26; (6) representative real-batch acceptance, HITL, blocked by1–5, story32. Ask about granularity, dependencies, splits/merges and HITL classification before publishing children. AFK means agents implement and verify end to end; the HITL trial requires the owner's selected batch, bounded live-call authorization and quality feedback. No application implementation started from spec15.

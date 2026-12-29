# Engine, capture and reader handoff · 2026-12-28

Codex integrated the following work on local `main` through `d45e6f8` from `561c36e`. The merged temporary worktrees were removed. The branches retain the implementation commits.

| Issue | Branch and commit | Outcome |
| --- | --- | --- |
| #83, #88 | `issue-88-capture` · `44980aa` | Correct rejected lines and preview batches, prose or selected links from each entry point. |
| #86 | `issue-86-engine` · `348c085` | Engine page, setup, account models and independent saves. |
| #89 | `issue-89-post` · `9c10310` | Separate discovery context, linked article and supplied post evidence. |
| #90 | `issue-90-gate` · `d84e568` | [Isolation blocker](../../README.md#antigravity-availability) documented. Keep application inference disabled for agy. |
| #87 | `issue-87-reader` · `39ed9f7` | Antigravity generated the standalone prototype. Codex verified it in the separate reader worktree. Owner feedback pending. |

## Checks

All examples used synthetic captures, isolated databases and fake application providers. No live application inference, push or deployment was performed.

- `python3 scripts/run_tests_parallel.py` passed 693 tests in 57 modules using a temporary memory-backed directory. Byte compilation, whitespace checks and mypy with `--check-untyped-defs --follow-imports=silent --ignore-missing-imports` passed for the changed application modules.
- Chromium exercised Engine and the workspace shell at four widths, capture from the top bar, Inbox and mobile sheet, and desktop/mobile ingestion, social, recovery, scheduling and general browser flows. Run the scripts under `scripts/verify_*browser.py` with Playwright and Chromium installed.
- Independent reviews found no confirmed security regression. Follow-up fixes covered short multiline pastes, no-script validation, redirects back to the post, queue navigation, shared coverage choices and input bounds. Both Engine routes allow same-origin status polling.

## Reader exercise

Open `docs/prototypes/reader-87.html` on branch `issue-87-reader` or extract it with
`git show 39ed9f7:docs/prototypes/reader-87.html > /tmp/reader-87.html`.
Switch with the arrow keys or the floating bar. A opens a page, B keeps a split view on desktop, and C expands a card.

At 1280×844 and 390×844, all three returned to the original scroll offset after opening a Ready item, expanding coverage and following a citation. They also restored the offset after recovering a blocked source with the sample clip. The prototype simulates recovery in memory.

The owner decision remains open. Which layout makes the source and queue position easiest to identify? Which is most comfortable for reading and checking evidence? Does returning to the queue feel predictable on each device? Record the answers before scoping a separate production change.

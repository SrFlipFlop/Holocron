# MVP release verification

Code checkpoint: `c90c804`. Verification uses isolated fixture databases; the owner database remains separate.

## Browser acceptance

Chromium 160 / Playwright 1.66.0 passed `scripts/verify_browser.py` on 2026-12-11:

```text
PASS mobile (390x844)
PASS desktop (1280x800)
```

Flows cover private access, capture and duplicate retention, analysis output, source evidence, correction/review, publication, version history, topic map, library, settings and restart/read-back. Checks reject horizontal overflow and controls outside the viewport. The [desktop map](assets/mvp/desktop-map.png), [desktop review](assets/mvp/desktop-proposal.png), [mobile map](assets/mvp/mobile-map.png) and remaining screenshots in `assets/mvp/` show fixture content, not published owner knowledge.

## Deterministic and peer checks

All 112 deterministic cases were exercised: the four-worker run passed 111 and hit one two-second runtime-recovery timing assertion. That case then passed alone (1/1), and the complete runtime module passed again without competing workers (14/14 in 30.460 seconds). Desktop (1280×800) and mobile (390×844) browser acceptance flows passed. The parallel timing failure remains recorded rather than described as a clean full-suite run.

Codex and Antigravity implemented separate production slices. Codex peer review reproduced and fixed runtime admission/stop defects. Antigravity identified four final search, provenance, settings-guidance and finalized-review defects; regression corrections are in `4a3f634`. Independent Antigravity release review approved `c90c804`, confirmed all four fixes and reported no blocking regressions. Its targeted checks passed 23 and 18 tests respectively.

## Owner instance

Authenticated read-only requests to map, inbox, library, topics, settings and proposal returned HTTP 200. One real source item, analysis and pending proposal are retained; zero knowledge pages are published. Processing remains disabled pending owner opt-in in Settings. No new live inference was performed for this release. The earlier bounded trial is recorded in [the trial report](live-trial-2026-12-10.md).

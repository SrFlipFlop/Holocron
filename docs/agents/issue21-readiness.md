# Issue #21 deterministic readiness

> **Historical handoff.** The status, next steps and permissions below describe that checkpoint only. See the [issue tracker](issue-tracker.md) for current work and [setup guide](../../README.md#run-holocron) for current defaults.

Latest checkpoint: the owner requested advancing PR #22 for their review and merge after the six-source trial and three-depth comparison. Fuller remains the default; samples support the owner’s final preference/quality review. Lifetime live usage is6/10, all trial workers stopped. See [depth comparison evidence](../verification/spec15-reading-depth-2026-12-14.md). Earlier draft-hold/preparation chronology below is historical.

Status: ingestion, scheduling and social deterministic browser preparation passed, 2026-12-14. This is bounded deterministic evidence for [#21](https://github.com/SrFlipFlop/Holocron/issues/21), not completion of its human acceptance gate. Initial base integration: `0b00b9a`; scheduling preparation merged approved integration `8fce218` through issue-branch merge `3927166`. The owner database and serving checkout are outside this work.

## Reproduction

With Python and Playwright Chromium available, run from the repository root:

```bash
python3 scripts/verify_browser.py
python3 scripts/verify_ingestion_browser.py
python3 scripts/verify_scheduling_browser.py
python3 scripts/verify_social_browser.py
```

All four scripts create disposable SQLite databases and loopback HTTP servers. The ingestion driver runs the real supervisor, acquisition, durable jobs and browser forms; only external source transport and the provider adapter are deterministic fixtures. Dummy credentials and publisher/analysis settings exist only in the temporary database. No source requests or inference calls reach an external service. No test-only HTTP routes or production records are introduced.

The legacy browser driver required three selectors to follow the multiline capture input added by #17. Its desktop (1280×800) and mobile (390×844) flows pass after that correction, including existing temporary publication/correction/history regressions. That legacy fixture regression does not authorize publication in the owner's app.

## Deterministic ingestion coverage

The new ingestion driver independently checks source-library payoff without approving any knowledge-page proposal:

- Private access rejects anonymous requests and cross-site mutations.
- A real multiline form submits five distinct URLs, one duplicate and one invalid entry; the per-entry batch receipt survives restart.
- Background acquisition retains full article, abstract-only and truncated paper content while inference is disabled; blocked captures expose direct-link and pasted-text recovery.
- Direct recovery converges on an existing article while retaining encounter notes. Explicitly pasted excerpts and standalone posts retain coverage and provenance, with private notes separate.
- Background analysis exposes brief/detailed summaries, claim/interpretation/application takeaways and exact retained evidence. Five distinct retained source versions produce five fixture analyses; private notes never enter provider payloads.
- Source search, topic membership and map navigation find those explanations before publication. Browser layout checks cover both viewports.
- Processing history exposes source acquisition and source analysis with fixture provider/model accounting, unavailable measurements and source drill-down; monitoring excludes private notes.
- A fresh HTTP session and supervisor against the same temporary SQLite retain the receipt, original encounters, notes, source explanations and attempt detail. Completed work is idle after restart, with external boundaries configured to fail if called again.

This driver substitutes source transport; lower network-policy tests remain necessary to prove private-address/redirect/access-policy enforcement. Synthetic output checks workflow and evidence navigation, not semantic fidelity or usefulness.

## Initial preparation result

The initial two browser commands exited zero: legacy mobile/desktop and ingestion mobile/desktop all passed. Python compilation and `git diff --check` also passed. No broad deterministic suite or live trial was run here. Initial new-driver attempts exposed driver assumptions about an already expanded capture panel, rendered label capitalization and a collapsed detailed summary; those assertions/actions were corrected without changing application behavior. The previous legacy selector failure is recorded in the coordinator's temporary `browser-resume.log`; the completed ingestion execution log is `issue21-ingestion-prep.log` in the same session context directory. These temporary logs supplement this committed reproducible report and are not required to recreate the fixtures.

## Scheduling integration preparation

Approved #20 is included in this branch. `verify_scheduling_browser.py` uses the real browser forms, normal supervisor/default app-managed worker and authorization/SSE adapter. It substitutes source/provider transports and a controlled clock, using only dummy credentials and disposable data. Simulated provider-reported quantities exercise rendering/accounting and are not real subscription consumption.

The scheduling flow verifies:

- Outside-hours acquisition retains readable source content and timezone/next-window explanations with zero model calls and zero analysis admissions.
- Selected process-now bypasses hours once, runs the selected source and still respects the rolling-24-hour cap. The cap survives a timezone change and restart, blocks one minute before expiry and permits work at exact expiry.
- Disabling background analysis during an active provider fixture call permits that call to finish, blocks selected new work and admits it after resume.
- A simulated provider HTTP 429 with an observed one-hour reset retains unavailable failure usage. Process-now, early retry and restart do not bypass the reset; the worker resumes at that exact instant.
- Actual local credential rejection happens before the provider transport, records the authenticate stage and no inference, and leaves no analysis admission. Auth owner-action state survives elapsed time, process-now and restart. Repairing only the dummy credentials plus browser Retry job resumes processing.
- Provider-reported input/output/total (11/7/18), local estimates when the fixture omits usage and unavailable failed inference remain distinguishable in attempts and aggregation after restart. Private notes stay out of request bodies and monitoring. Source explanations remain searchable without publication.

The first new mobile layout check found a confirmed defect: two outside-hours acquisitions made Processing & usage expand to 1,082 pixels on a 390-pixel viewport. DOM evidence showed a 354-pixel section containing 1,062-pixel grid cards. The minimal production correction is `min-width:0` on `.pu-card`, which lets existing table wrappers scroll within the viewport. The browser layout helper continues rejecting page overflow and controls outside the viewport, while allowing table links inside bounded horizontal scroll containers; it now includes select controls. All three browser drivers then passed sequentially on desktop (1280×800) and mobile (390×844), including the immediate zero-admission assertion after failed authentication. Python compilation and `git diff --check` passed. No broad deterministic suite was run at this checkpoint, and no CSS-mirroring unit test was added.

The initial checkpoint recorded temporary evidence named `issue21-scheduling-overflow-red.log`, `issue21-scheduling-overflow-evidence.log`, `issue21-scheduling-overflow-mobile.png`, `issue21-scheduling-first-green.log`, `issue21-legacy-after20.log`, `issue21-ingestion-after20.log` and `issue21-scheduling-prep.log`. Those raw artifacts, including the earlier ingestion/legacy preparation logs, were lost during a later temporary-worktree reset; this committed historical report and the reproducible drivers preserve that checkpoint. Include the small production layout correction in independent review.

## Social integration preparation

Approved #18 integration `74d8a4f` is included in this branch; merging the current integration tip before handoff reported already up to date. The new `verify_social_browser.py` driver is committed as `d88e18c`. It uses real private HTTP forms, a running Supervisor and durable worker, disposable SQLite and dummy credentials. Only the external source transport and provider responses are fixtures; unexpected provider/OAuth transport calls fail. Browser requests are restricted to the temporary local application. No test-only app routes, inserted production fixtures or live source/model calls are used.

The social browser flow verifies:

- Direct capture plus two social posts with distinct redirect aliases converge on one publisher source analysis. Both original encounters, authors, private notes and commentary remain readable; commentary and notes stay out of the publisher payload.
- Self-closing `br` and `img` elements preserve following commentary and article links, including a `role="article"` wrapper.
- An accessible substantive standalone post retains its own full source coverage and explanation without inventing an underlying article.
- An inaccessible JavaScript gate and a long login shell become blocked items with both recovery actions. Browser direct-link recovery converges on the existing article; pasted-text recovery retains explicit excerpt coverage and the original encounter.
- Ambiguous links require owner choice before any candidate fetch. A server/Supervisor/browser restart retains the pending choice, author, commentary and notes. Choosing one source acquires only that target; the other target is guarded against every fetch throughout the run.
- A separate 40,000-character bounded ambiguous post can be selected as standalone; truncated coverage remains visible in acquisition, provider input, analysis and restart read-back.
- Acquisition while analysis is paused makes zero provider calls, and local history explicitly reports no inference. Five resulting retained sources produce five fixture analyses total, with exactly one for the canonical publisher article. All five explanations remain readable and searchable after another restart, with no refetch or reanalysis.

The final social command exited zero on mobile (390×844) and desktop (1280×800), including layout/control checks on pending selection, blocked recovery, local attempts, truncated standalone content, analyzed sources, converged attribution and restarted search. No production behavior change was required. The initial new-driver execution also passed both viewports; a fixture helper's closing tag was then corrected to valid HTML before the final rerun. Temporary supplementary execution evidence is `/tmp/issue21-social-final.log`; the committed driver and this report are sufficient to recreate it. The existing legacy, ingestion and scheduling commands were then rerun sequentially after approved #18 integration; each exited zero with both mobile and desktop passing. Python `compileall` for `holocron` and `scripts` and `git diff --check` passed. Current temporary supplementary logs are `/tmp/issue21-legacy-final.log`, `/tmp/issue21-ingestion-final.log` and `/tmp/issue21-scheduling-final.log`. This was a browser acceptance rerun, not the broad deterministic suite reserved for final review/fixes.

## Historical remaining work at the preparation checkpoint

Social browser preparation is complete, but final independent Antigravity addendum and the formal final Standards + Spec review against owner-selected base `a630e3e` remain pending. A confirmed coverage-refresh defect is reserved for the final fresh fixer: when fetched coverage changes from full to truncated while the retained 40,000 characters are identical, the old full source version/analysis can be reused and the reader still says full. This driver does not claim to verify that refresh case. Complete the fresh fix and one sequential broad deterministic regression suite after final review. Do not treat preparation coverage as final integrated acceptance.

The live trial remains unstarted. Before any real source/model work, the owner must select the material and expected access/coverage cases and authorize a bounded call budget. Then record actual source outcomes, provider/model, attempts and observed usage without inventing allowance/reset values; restart/read back and obtain the owner's judgments of fidelity, usefulness and remaining UX problems. No real account consent, provider expansion, paid fallback, overages or knowledge publication is authorized by this report. Issue #21 and the parent PR remain human-gated.

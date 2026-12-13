# Issue #21 deterministic readiness

Status: ingestion and scheduling deterministic preparation passed, 2026-12-13. This is bounded deterministic evidence for [#21](https://github.com/SrFlipFlop/Holocron/issues/21), not completion of its human acceptance gate. Initial base integration: `0b00b9a`; scheduling preparation merged approved integration `8fce218` through issue-branch merge `3927166`. The owner database and serving checkout are outside this work.

## Reproduction

With Python and Playwright Chromium available, run from the repository root:

```bash
python3 scripts/verify_browser.py
python3 scripts/verify_ingestion_browser.py
python3 scripts/verify_scheduling_browser.py
```

All three scripts create disposable SQLite databases and loopback HTTP servers. The ingestion driver runs the real supervisor, acquisition, durable jobs and browser forms; only external source transport and the provider adapter are deterministic fixtures. Dummy credentials and publisher/analysis settings exist only in the temporary database. No source requests or inference calls reach an external service. No test-only HTTP routes or production records are introduced.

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

Session evidence is retained in `/tmp/holocron-spec15-context/issue21-scheduling-overflow-red.log`, `issue21-scheduling-overflow-evidence.log` and the actual `issue21-scheduling-overflow-mobile.png`. The initial green scheduling run is in `issue21-scheduling-first-green.log`. The final preparation rerun logs are `issue21-legacy-after20.log`, `issue21-ingestion-after20.log` and `issue21-scheduling-prep.log`. These temporary artifacts are supplements to the reproducible committed drivers. Include the small production layout correction in independent review.

## Remaining acceptance work

Issue #18 social resolution still awaits final reviewed integration at this preparation checkpoint. Extend and rerun browser acceptance for accessible/ambiguous social discoveries after that merge. Then run the combined deterministic suite sequentially and retain actual outcomes. Do not treat preparation coverage as final integrated acceptance.

The live trial remains unstarted. Before any real source/model work, the owner must select the material and expected access/coverage cases and authorize a bounded call budget. Then record actual source outcomes, provider/model, attempts and observed usage without inventing allowance/reset values; restart/read back and obtain the owner's judgments of fidelity, usefulness and remaining UX problems. No real account consent, provider expansion, paid fallback, overages or knowledge publication is authorized by this report. Issue #21 and the parent PR remain human-gated.

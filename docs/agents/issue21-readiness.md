# Issue #21 deterministic readiness

Status: first-half deterministic preparation passed, 2026-12-13. This is bounded deterministic evidence for [#21](https://github.com/SrFlipFlop/Holocron/issues/21), not completion of its human acceptance gate. Base integration: `0b00b9a` on `spec-15-integration`. The owner database and serving checkout are outside this work.

## Reproduction

With Python and Playwright Chromium available, run from the repository root:

```bash
python3 scripts/verify_browser.py
python3 scripts/verify_ingestion_browser.py
```

Both scripts create disposable SQLite databases and loopback HTTP servers. The ingestion driver runs the real supervisor, acquisition, durable jobs and browser forms; only external source transport and the provider adapter are deterministic fixtures. Dummy credentials and publisher/analysis settings exist only in the temporary database. No source requests or inference calls reach an external service. No test-only HTTP routes or production records are introduced.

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

## Observed preparation result

Both browser commands exited zero on this checkpoint: legacy mobile/desktop and ingestion mobile/desktop all passed. Python compilation and `git diff --check` also passed. No broad deterministic suite or live trial was run here. Initial new-driver attempts exposed driver assumptions about an already expanded capture panel, rendered label capitalization and a collapsed detailed summary; those assertions/actions were corrected without changing application behavior. The previous legacy selector failure is recorded in the coordinator's temporary `browser-resume.log`; the completed ingestion execution log is `issue21-ingestion-prep.log` in the same session context directory. These temporary logs supplement this committed reproducible report and are not required to recreate the fixtures.

## Remaining acceptance work

Issue #18 social resolution and #20 scheduling are still awaiting approved integration at this preparation checkpoint. Extend and rerun browser acceptance for accessible/ambiguous social discoveries, scheduling/timezone/process-now/caps, provider reset/authentication waits and measured/estimated usage after those merges. Then run the combined deterministic suite sequentially and retain actual outcomes. Do not treat preparation coverage as final integrated acceptance.

The live trial remains unstarted. Before any real source/model work, the owner must select the material and expected access/coverage cases and authorize a bounded call budget. Then record actual source outcomes, provider/model, attempts and observed usage without inventing allowance/reset values; restart/read back and obtain the owner's judgments of fidelity, usefulness and remaining UX problems. No real account consent, provider expansion, paid fallback, overages or knowledge publication is authorized by this report. Issue #21 and the parent PR remain human-gated.

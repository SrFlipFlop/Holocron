# Spec #15 bounded owner trial — 2026-12-14

The owner supplied six URLs and explicitly authorized **10 total application model attempts**, including retries, using the existing rolling 24-hour workload limit. The trial used isolated ignored storage `data/spec15-owner-trial-2026-12-14/`, real public-source transport, real private browser forms and the default background Supervisor/worker. The original owner inbox database and serving checkout (`08eb29c`) were untouched. Existing OAuth credentials refreshed through the normal application flow; no new sign-in, provider or paid fallback was enabled.

## Observed outcome

**Three sources analyzed successfully in three model attempts; zero model retries; seven authorized attempts unused.** Analysis is paused and the trial worker has stopped. Three knowledge-page proposals remain pending; nothing was published. Owner-selected URLs, retained content, summaries, screenshots and account-related artifacts stay in private ignored storage, not this report.

| Private case | Observed outcome |
| --- | --- |
| 01 | Original encounter retained and connected to the owner's explicitly supplied direct source through the recovery form. Acquisition stops at the publisher's `robots.txt` HTTP 404; this does not establish that the article is missing. |
| 02 | Publisher robots rules disallow acquisition. Direct-source/text recovery remains available. |
| 03 | Public HTML exceeds the configured 512,000-byte bound. Recovery remains available. |
| 04–06 | Retained HTML, each labeled full for that acquired page, analyzed with summaries, typed takeaways and exact retained evidence. Repository pages are not audits of entire codebases. |

Provider/model: existing ChatGPT plan route, `gpt-6.2-sol`, confirmed in the live account model catalog before inference. All three completed attempts report provider-measured usage: **16,274 input, 3,983 output, 20,257 total tokens**. These quantities are consumption, not remaining allowance or monetary cost. Twelve acquisition attempts are recorded separately as local/no-inference work. All 45 generated citation anchors exist; passage existence is not semantic verification.

The completed analysis pass exited zero and paused. A fresh server/browser readback at mobile 390×844 exited zero, retained the three analyses and usage, and made no additional model attempts. Actual-data mobile layout/control checks also passed on five private pages (library, Processing and the three analyzed items), with model admissions still three. A separate password-protected loopback viewer has no background worker. Private owner review material is `data/spec15-owner-trial-2026-12-14/owner-report.md`.

## Defect found by real acquisition

The initial live acquisition exposed `[Errno 9] Bad file descriptor`, missed by the earlier fixture suite. A local AF_UNIX reproduction failed at the next socket timeout update after a complete `Content-Length` response. A peer-open, no-timer stdlib probe isolated the cause: `HTTPResponse` closes its socket-backed file on completion. The loop now stops at response completion and rejects incomplete declared-length bodies instead of accepting them as full.

Codex fix `ee9b1dd` has seven real local HTTP/TLS body-framing regressions and a slow-chunked deadline case. Author checks passed: 16 body/deadline, 14 public-source policy and two HTTP/worker acquisition cases (**32 total**). [Independent Agy review](spec15-final-review/trial-fetch-fix-agy.md) approved the production fix and independently passed the 16 body/deadline cases. Test-only `8fd32ba` removes a redundant post-cleanup assertion; seven body cases passed again. Fresh merger verified exact candidate/merge tree equality and integrated as `c1754d3`. The trial checkout fast-forwarded to that merge before retries and inference.

The five unresolved software failures were retried only through normal backlog forms; prior captures and attempts were preserved. Publisher restrictions and size limits were not bypassed. The prior **207-test complete-suite pass at `dd9653b` predates this new fix**; no new complete-suite pass is claimed.

## Temporary runner qualifications

Agy's initial static review identified five runner issues while Codex was completing it; its subsequent addendum approved the corrected cleanup, synchronized form submissions, explicit recovery, readback routes and budget handling before live inference. A fragment-only navigation error interrupted the first acquisition screenshot pass; fresh readback then passed. A later acquisition screenshot traversal was stopped after retention completed to deduplicate citation anchors before screenshot collection. Both interruptions were during analysis-disabled collection, with pause/cleanup retained and zero inference. The final analysis and fresh mobile readback completed successfully. These were temporary acceptance-runner changes, not production behavior changes or fabricated records.

## Remaining gate

**HUMAN21 remains open for owner fidelity/usefulness and workflow feedback**, including whether blocked-source recovery is adequate. Actual URLs and the numeric budget have been supplied; do not ask for them again. A feedback request points to the concrete private report. Keep #21 and PR #22 draft until that judgment and any requested changes are complete. No main merge or deployment occurred.

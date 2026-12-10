# Owner-authorized live trial, 2026-12-10

**Latest status: attempt 2 produced a durable draft, pending owner review.**
Source fidelity, usefulness and the proposal review decision remain owner
judgments. The two attempts are recorded chronologically below.

## Attempt 1: historical validation failure

**Blocked at model-result validation.** One worker invocation completed a ChatGPT
response, then failed with `Invalid takeaway.` No analysis or proposal was saved.
Source fidelity and product usefulness remain pending owner judgment.

| Evidence | Observation |
| --- | --- |
| Trial date, repository commit, database location | 2026-12-10, capture at 15:20:59 UTC; code `be742b77521011cb2170a99c33ff557b29616538`; durable isolated DB `/home/srflipflop/repos/Holocron/data/live-trial-2026-12-10.sqlite3`. Created exclusively without replacing an existing file; mode 0600; ignored runtime data. |
| Route | Official `python3 -m holocron.worker --provider chatgpt --model gpt-6.2-sol`, public Responses API using Holocron's own Sign in with ChatGPT plan-usage credentials. Exactly one worker invocation and one inference attempt; no retry or fallback. |
| Actual eligibility | Owner reported completed Holocron OAuth consent and a successful account model list before authorizing this trial. The worker reached `response.completed`, parsed its output as JSON, and then failed local validation. This establishes live inference access for this attempt, but not a usable analysis. Credentials were handled only by Holocron; no credential contents or account identity were inspected or copied. |
| Model | `gpt-6.2-sol`, selected from the owner-supplied successful model list; passed explicitly to the worker. |
| Observed limits | Settings/app allowance, shared limits, extra-credit setting and provider reset times were not observed; pending owner confirmation. No usage/auth pause or provider reset was recorded. The next-eligible time below is an application retry timer, not a plan reset. |
| Source and retained version | SQLite, [Single File Database](https://www.sqlite.org/onefile.html). Coordinator checked [SQLite copyright](https://www.sqlite.org/copyright.html) on the trial date: documentation is dedicated to the public domain. Coordinator observed [robots.txt](https://www.sqlite.org/robots.txt) HTTP 200, disallowing `/cvstrac`, `/src`, `/docsrc`, `/cgi`, `/contrib`, not this page. The worker independently passed its normal robots/fetch/SSRF checks with `HOLOCRON_ALLOWED_HOSTS=www.sqlite.org`. Item 1 (`/items/1`), retained version 1 (`/sources/1`), publisher `www.sqlite.org`, observed `2026-12-10T15:20:59.752990+00:00`; publication time unavailable. |
| Summaries and takeaways | None persisted. Returned JSON passed the brief/detailed-summary and array-bound checks, then at least one takeaway failed validation. Its exact invalid field and generated wording are unavailable: the official worker does not persist the rejected response. Fidelity, labels, uncertainty and corrections cannot be assessed. |
| Cited claims | None persisted; no model claim-to-passage check is possible. The 48 retained passages survive, with evidence links described below. |
| Proposal and verifier findings | No proposal ID or verifier findings exist because validation failed before analysis/proposal commit. Nothing was approved or published. |
| Usefulness | Pending owner judgment; this failed run does not verify usefulness. |
| Review decision and read-back | No review decision was made. An isolated server restart returned HTTP 200 for `/`, `/items/1`, `/backlog`, `/review`, `/search`, `/sources/1`; item/backlog displayed the actual error, source-version HTML contained retained passages, and review/search had no published result. Unauthenticated inbox returned 401; authenticated `POST /capture` returned 303 to `/items/1`, then 200. Capture note was empty. |
| Outcome and follow-up | Worker exit 1; job 1, attempts 1, state `retry_at`, `last_error=Invalid takeaway.`, lease cleared. Application next eligible `2026-12-10T15:36:17.738903+00:00`; provider-pause table empty. No second worker was run. Diagnose output-contract failure before any separately authorized new inference; owner must still assess fidelity/usefulness and make any future proposal review decision. |

## Retained evidence and provisional check

Version 1 extraction is `html-v1`. Both revision and content fingerprints are
`8219bd4a6dac13fbaee656b0132e8c3a1a1b23a15b209ed0be48557f6a26af56`.
The attempted code path would record prompt version `analysis-v2` on success;
there is no persisted analysis/prompt-version row in this failed trial.

After restart, `/sources/1` served all 48 retained passages. Passage IDs equal
ordinals in this isolated DB; open `/sources/1#passage-19`, for example.
The following is an agent's provisional reading of retained source text, **not
model output or owner-approved knowledge**:

| Retained passage references | Evidence-relative observation |
| --- | --- |
| `/sources/1#passage-19`; passages 47–48 | Single disk file statement has a qualification: temporary transaction journals exist outside the steady-state database. |
| `/sources/1#passage-20`; passages 21–28 | Cross-platform portability is discussed, including architecture, word size and byte order. |
| `/sources/1#passage-29`; passages 30–38 | File-format stability and backwards compatibility are described; forwards compatibility is explicitly incomplete. |
| `/sources/1#passage-39`; passages 40–45 | The publisher recommends application-file use and reports a Library of Congress recommendation; this trial does not independently verify that external recommendation. |

Extraction retained navigation in passages 1–17 and split several sentences over
multiple passages. These limits are visible in HTTP read-back and matter for any
future citation-fidelity review. They do not establish the cause of the takeaway
validation failure. The validator accepts only `claim`, `interpretation` and
`application` takeaway kinds; the actual rejected value was not retained.

## Owner inspection

From the repository root, choose your own password interactively:

```bash
read -r -s -p 'Choose a Holocron password: ' HOLOCRON_PASSWORD
export HOLOCRON_PASSWORD
python3 -m holocron --database /home/srflipflop/repos/Holocron/data/live-trial-2026-12-10.sqlite3
```

Open `http://127.0.0.1:8765/items/1`, sign in as `owner`, then inspect
`/backlog` and `/sources/1`. Starting the app alone makes no inference request.
Leave the trial DB intact for review. A new worker invocation would be another
inference attempt and is outside this completed one-attempt trial.

Validation for this evidence-only change: inspected actual authenticated HTTP
read-back and durable rows, checked Markdown links and `git diff --check`.
No product changes or full-suite rerun.


## Attempt 2: separately authorized follow-up after the contract fix

This entry preserves attempt 1 above as the historical failure. The coordinator
explicitly authorized one follow-up under the owner's continuing task and plan
consent after the tested schema/prompt correction
([diagnosis](live-contract-diagnosis-2026-12-10.md)). **Attempt 2 succeeded in
creating a reviewable draft; source fidelity and usefulness remain owner
judgments.** No further inference was run.

| Evidence | Follow-up observation |
| --- | --- |
| Date and code | 2026-12-10, worker started `15:49:35.812867 UTC`, completed/read back around `15:49:53–54 UTC`; code `cb1b399a16f73bb05d04e3ca8260fb372b19febf`. |
| Preflight and retry route | Read-only checks confirmed exactly one prior job attempt, item 1 at the original SQLite URL, no analyses/proposals, one retained version and no refresh request. Authenticated `POST /jobs/1/retry` returned 303 to `/backlog`, then 200. No direct state writes, recapture or new source fetch. |
| Provider/model/schema | One official worker invocation, `--provider chatgpt --model gpt-6.2-sol`, same application-handled credentials and DB as attempt 1. Public Responses API accepted the strict `holocron_analysis` JSON-schema request; response completed and local validation passed. Worker exit 0, stdout `proposed`. |
| Durable result | Job 1 now has exactly **2 total attempts**, state `proposed`, no last error/retry time/lease; analysis 1, prompt `analysis-v3`, model `gpt-6.2-sol`; proposal 1, topic `SQLite Database File Format`, status `pending`. Four takeaways and eight cited claims persisted. |
| Source identity | Same item 1/version 1, `html-v1`, 48 passages, observation time and fingerprints recorded above. Prepared evidence was reused; no replacement version or capture was created. |
| Restart/read-back | New server instance, same DB: authenticated HTTP 200 on `/`, `/items/1`, `/backlog`, `/review`, `/search`, `/sources/1`, `/proposals/1`. Both summary texts, all four takeaways and eight claims were checked in returned item/proposal HTML; each citation target exists in source-version HTML. Unauthenticated `/` returned 401. |
| Verifier findings | Eight “Possible mismatched passage: wording differs; compare claim with retained passage.” findings, plus “Uncited draft prose is excluded from publication. Only retained claims publish; explicit owner text is labeled separately.” and “Mechanical evidence check only. Semantic support and source truth require owner review.” No missing passages. |
| Usage/reset signals | None observed; shared/app allowance, extra-credit setting and reset times remain pending owner confirmation. Provider-pause table empty. No quota conclusions drawn. |
| Review/publication | No accept, correct, reject or defer action. Proposal remains pending; zero knowledge pages and page versions. Search has nothing published to return. Owner must decide fidelity/usefulness and the review outcome. |

### Actual model summaries

Brief:

> An SQLite database is a single file in steady state. Its cross-platform format and SQLite 3’s backward compatibility make it suitable as an application file format and for long-term preservation.

Detailed:

> An SQLite database file can be copied between machines with different architectures, including 32-bit and 64-bit systems and systems with different byte orders (passages 19–28). All SQLite 3 releases can read and write files created by SQLite 3.0.0, released on June 18, 2004, and the developers commit to preserving backward compatibility in future SQLite 3 releases. Forward compatibility is less certain: older releases can usually, but not always, read and write files created by newer releases (passages 29–38). SQLite’s documentation recommends the format for application files and notes that the U.S. Library of Congress lists it as a recommended format for long-term preservation of digital content (passages 39–45). Transactions can create temporary journal files, which are not part of the steady-state database (passages 47–48).

### Actual model takeaways

| Kind | Text |
| --- | --- |
| claim | SQLite’s single-file description applies to the steady-state database; transaction control can create temporary journal files. |
| claim | SQLite database files can move between machines with different word sizes and byte orders. |
| claim | SQLite 3’s backward compatibility commitment does not imply full forward compatibility with older releases. |
| application | Consider SQLite when choosing a portable application file format, and verify compatibility if older SQLite releases must open files written by newer ones. |

### Actual model claims and provisional evidence check

All citations point to retained source version 1. Passage IDs equal ordinals in
this DB. `supported=1` records passage existence, not semantic verification.
The assessment below is the agent’s provisional comparison; owner judgment is
pending. Most claims need neighboring fragments to support their full wording.

| Claim | Actual wording | Saved citation | Provisional assessment |
| --- | --- | --- | --- |
| 1 | An SQLite database is stored as a single disk file, apart from temporary transaction files. | `/sources/1#passage-19` | Cited passage states the single-file claim; the transaction-file qualification requires additional passages 47–48. |
| 2 | The SQLite database file format is cross-platform. | `/sources/1#passage-20` | Cited passage supports the cross-platform paraphrase. |
| 3 | SQLite database files are portable across 32-bit and 64-bit machines and between big-endian and little-endian architectures. | `/sources/1#passage-24` | Cited passage supports word sizes; byte-order wording requires additional passages 25–28. |
| 4 | All SQLite 3 releases can read and write database files created by SQLite 3.0.0. | `/sources/1#passage-30` | Cited passage begins the statement; the SQLite 3.0.0 qualification requires passage 31, with date in 32. |
| 5 | SQLite’s developers promise to maintain database file format backward compatibility in future SQLite 3 releases. | `/sources/1#passage-33` | Cited passage begins the promise; its future-SQLite-3 scope requires passage 34. |
| 6 | SQLite is usually, but not completely, forward compatible. | `/sources/1#passage-37` | Cited passage is truncated; passage 38 completes it, and passages 35–36 define forwards compatibility. |
| 7 | The U.S. Library of Congress lists SQLite as a recommended storage format for long-term preservation of digital content. | `/sources/1#passage-43` | Cited passage begins the publisher’s reported recommendation; passages 44–45 complete it. No independent Library of Congress verification. |
| 8 | Temporary journal files are created for transaction control and are not part of the steady-state database. | `/sources/1#passage-47` | Cited passage supports temporary journals for transaction control; the steady-state qualification requires passage 48. |

The summaries preserve the source’s distinction between backward and incomplete
forward compatibility and its temporary-journal qualification. The application
suggestion is labeled `application`. At the source-version level, the output
appears consistent with the retained text; individual citation anchors often
provide only part of the support. Owner review should address those incomplete
anchors and publisher attribution before publication. This trial establishes
successful authenticated analysis and durable draft read-back, not usefulness.

### Actual proposal draft and owner action

Proposal `/proposals/1`, topic **SQLite Database File Format**:

> Document that SQLite stores its steady-state database in one portable file, while transactions can create temporary journal files (passages 19–28, 47–48). Distinguish SQLite 3’s backward compatibility commitment from its incomplete forward compatibility (passages 29–38), and note the format’s use for application files and its Library of Congress recommendation for long-term preservation (passages 39–45).

Use the owner inspection command above with the same DB, then open
`http://127.0.0.1:8765/proposals/1`. Judge the summaries, usefulness, claim wording
and retained evidence before choosing a review action. No third attempt is
part of this authorization.

Evidence-only checks: all eight saved citation targets exist in restarted HTTP
source read-back; all summary/takeaway/claim texts match the HTTP read-back;
local documentation link resolves and `git diff --check` passes. No full-suite
rerun or product-code changes for this report.

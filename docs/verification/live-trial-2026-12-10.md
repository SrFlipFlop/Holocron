# Owner-authorized live trial, 2026-12-10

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

# Verify capture and source analysis

This guide checks the real browser route with isolated data. It requires Python 3.12 or newer. The deterministic analysis fixture needs no model account or external source.

## Automated path

From the repository root, run:

```bash
python3 -m unittest discover -s tests -v
```

For a faster run, `python3 scripts/run_tests_parallel.py` starts each test module in its own process (`-j N` limits the processes; name modules to run a subset). It prints output only for failing modules and exits non-zero on any failure. Use the serial command above as the reference when a parallel failure needs a second look. On 2026-12-26 the full suite of 572 tests took about 76 s serially and 18 s with 15 processes on an Apple silicon Mac.

[Continuous integration](../../.github/workflows/tests.yml) runs on every push and pull request with Python 3.12 and 3.13 on Ubuntu: it installs `requirements.txt`, byte-compiles `holocron`, `scripts` and `tests`, then runs the parallel suite. The checkout fetches full history because one migration test reads a legacy schema with `git show`. Browser scripts and live trials are not part of CI.

The tests start a local HTTP server on an ephemeral port with a temporary SQLite database, submit the same form as the browser, process a fixed source and model result through the durable worker, restart the server, and read the item back. They check authentication, note and provenance retention, one item and job for repeated URLs, separate items for independent publishers, input rejection, summaries, cited passages, missing support, private-note exclusion, provider failure, and retry. The fixture source contains an embedded instruction; the worker treats it as source text rather than a command. The temporary database is removed after each test.

## Check capture defaults and recovery (#56)

Use a clean checkout without owner data. These focused checks use temporary SQLite databases, loopback servers and fixture responses. The browser scripts require Playwright for Python and its Chromium browser. They exercise the app without starting live discovery or inference.

```bash
PYTHONPATH=tests python3 -m unittest test_engine_drawer test_personal_acquisition test_app_csrf_and_state test_bento_reader test_smart_unblock test_capture
python3 scripts/verify_engine_drawer_browser.py
python3 scripts/verify_bento_reader_browser.py
python3 scripts/verify_smart_unblock_browser.py
```

Compare the [setup guide](../../README.md#which-links-fetch-automatically) with these observations.

1. Open Engine from the sidebar or mobile bar. On a fresh database expect **Auto-approve personal links** On and **Respect robots.txt (personal)** Off. On **Engine**, analysis and discovery are disabled and the publisher list is empty. The Engine browser check uses an isolated account catalog, selects a model and enables analysis with the keyboard. The HTTP check processes a queued excerpt with the selected model after restart. The worker fixture acquires an ordinary public HTTPS article without a robots request or inference. Promoted discoveries retain publisher restrictions even when a personal capture shares the host.
2. Change a personal preference and check it after restart. A blocked item stays blocked until you act. Verify anonymous requests receive 401 and invalid cross-site or missing-token submissions receive 403.
3. Open a card title, compare the summary tabs with **Retained Text**, then close with Escape or mobile **Back**. On a blocked item check draft persistence, discard, **Unblock & analyze** and the separate exact-host approval action.

On 2026-12-25, 74 targeted tests passed. The three Chromium scripts passed at 1280×800, 1440×900, 390×844 and 393×844. A separate fresh browser check confirmed both personal switches, both disabled services and the empty publisher field at 1280×800 and 390×844. The Engine HTTP test previously failed because its December 20 pause had expired. It now sets the retry one hour after the fixture's UTC time and checks that exact value and secret redaction.

## Owner live trial

Follow the [analysis setup](../../README.md#enable-analysis) with one permitted public HTML article and the owner's explicit **ChatGPT plan-usage OAuth consent** for Holocron. Select a model returned by `python3 -m holocron.chatgpt_auth models` for that account. Eligibility is established by the granted plan-usage scope, available model and completed inference; a subscription or successful identity sign-in alone is insufficient. This route needs no ordinary OpenAI API project or API key. See the official [sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in) and [model/inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) requirements.

In ChatGPT Settings → Usage, choose a small Holocron allowance, leave extra credit spending disabled, and record only the limits/reset times actually displayed. Run one worker invocation against the same database as the app, then follow [the review path](#review-a-knowledge-page-proposal) through search and published-page read-back if accepting or correcting. On a provider failure, retain its error and the backlog state; resolve eligibility or usage before retrying. Fixture success proves repeatable state transitions and visible evidence links; source fidelity and usefulness remain owner judgments.

### Live-trial evidence template

Copy this table into the trial record and replace each pending field with an observation or an explicit reason it could not be checked. Keep credentials, authorization callback URLs and private account details out of the record. A failed or deferred trial remains pending; it does not establish product usefulness.

| Evidence | Observation |
| --- | --- |
| Trial date, repository commit, database location | Pending owner trial. |
| Route | Holocron `--provider chatgpt`; Sign in with ChatGPT plan usage; public Responses API. Live confirmation pending. |
| Actual eligibility | Pending: consent granted, `chatgpt.tokens.use.direct` accepted by the sign-in command, account model list returned, one inference completed; record any refusal/error. |
| Model | Pending: exact account-listed slug passed to `--model`. |
| Observed limits | Pending: shared/app allowance and reset times before/after, or “not shown”; confirm extra credit spending disabled. |
| Source and retained version | Pending: publisher, permitted URL/retention basis, item URL/ID, retained source-version link/ID, observed time and fingerprint. |
| Summaries and takeaways | Pending: fidelity of brief/detailed summaries, uncertainty, and takeaway labels against retained source passages; record corrections. |
| Cited claims | Pending: each claim's wording and passage/version link, whether that passage supports it, and any missing/overstated support. |
| Proposal and verifier findings | Pending: topic/proposal link, findings inspected and evidence concerns resolved or acknowledged. |
| Usefulness | Pending owner judgment: useful for what task, what was missing, and whether to repeat with more sources. |
| Review decision and read-back | Pending: accept/correct/reject/defer with reason and corrections; if published, page link and successful search/read-back with evidence/history. |
| Outcome and follow-up | Pending: completed or blocked step, observed error/backlog state, and next owner action. |

## Backlog pause and restart

Open **Work backlog** from the inbox (`/backlog`). Every job shows its queue time, state, claim count, pause reason, next eligible time, lease and priority. A stopped worker leaves captures waiting without blocking capture. Set a priority between -100 and 100 using the job form; higher values run first, then manual captures, then older jobs. Publisher feeds, arXiv, Hacker News and CISA KEV already discover source items into the inbox; explicit **Promote for analysis** queues selected items for this worker. Discovery itself makes no inference requests. See [connector setup](../../README.md#discover-an-approved-publisher-feed).

Each worker invocation claims at most one job, with at most one live five-minute lease across workers. An expired lease can be reclaimed; a stale worker cannot save source preparation, overwrite the winning result, or change its state. A crash can repeat an external inference call, but cannot duplicate the committed analysis. Prepared passages survive inference failures and are reused on retry even if the publisher is offline.

HTTP 401/403/429 and recognized streaming usage/auth signals pause the provider for the entire backlog. `Retry-After` seconds or an HTTP date supplies the observed reset time. Without a reliable reset the UI requires **Retry job** after the owner resolves the provider problem; no subscription reset schedule is assumed. A known reset remains enforced even when the owner presses Retry early. Other failures retain the item and diagnostic and leave the job waiting for a later invocation or owner retry.

The automated backlog tests submit real capture, priority and retry forms, inspect the private UI after restart, simulate observed provider resets, and expire a worker lease while another invocation completes. They verify retained evidence, source notes, manual priority, provider-wide pauses and one committed result. All provider responses and clock movement are deterministic boundary fixtures; these checks make no claim about model quality or live account eligibility.

## Review a knowledge-page proposal

After analysis, follow **Review proposal** from the source item or **Review proposals** from the inbox. Inspect the proposed topic, additive diff, cited claims and retained passages, current page evidence, and verifier findings. Accept publishes only after this explicit owner action. Correct lets the owner change the topic, contribution, and cited claim wording; clearing a claim removes it from the published citations while its original remains in the audit. Missing passages block publication unless the owner removes those claims. A correction without citations is a personal contribution, not a supported source claim.

When evidence concerns appear, explicitly acknowledge them before accepting or correcting. The checker verifies retained evidence and flags differing wording and possible conflicts conservatively; it does not prove semantic support or source truth. Publication appends contributions and preserves earlier evidence and human corrections. Follow **Published page**, **Previous versions**, and each **Source version** link to read the retained history. Each decision appears as a reviewed example with its evidence and findings. Reject and defer retain the proposal and decision without changing the page; a deferred proposal can be reviewed again.

Use **Check source revision** on an item to queue another fetch. Run the worker again, then inspect its new proposal and the earlier source version links. An unchanged source creates no second proposal. The deterministic HTTP tests cover accept, correct, reject, defer, revision replay, missing and mismatched evidence, protected human edits, and read-back after server restart. No live semantic-quality claim is made by those fixtures.

## Publisher feed discovery

`tests/test_discovery.py` registers a source through its authenticated form, polls deterministic RSS/Atom boundary fixtures, restarts the server and reads the inbox, metadata, native IDs, relevance/novelty reasons and provenance back over HTTP. It promotes one selected source item through the existing worker, accepts its proposal and reads the published page after restart. Discovery creates no inference jobs before promotion. Replay, edited entries, shared URLs and a missed poll retain one source item per identity and independent discovery provenance. Conditional GET and interval enforcement, `304`, `429`/`Retry-After`, an oversized feed, error recovery and obsolete validator clearing are verified with feed/time boundary fixtures. No live publisher or model request is needed.

For a live owner-approved feed, follow **Discover an approved publisher feed** in the README and run its scheduled command manually once. Inspect **Sources** and the inbox. Stop and restart the app with the same database; run another due poll and verify the source IDs and provenance remain. Select **Promote for analysis** on one relevant entry, run the analysis worker with its existing publisher permissions, review the proposal and read its published page. Polls only recover entries that remain available in the feed's publication window.

## Search and evidence read-back

Open **Find knowledge** from the inbox. Search by a topic or retained source title (case-insensitive substring); only published pages appear. An empty query lists published pages. Open a result and follow a cited claim to its retained source version and highlighted passage. The source version also links to the source item and its capture history. Titles cited by earlier page versions remain searchable after a source revision.

After correcting another proposal for the same topic, restart the app with the same database. Search again, open the current page, then follow **Previous versions** to inspect the earlier text and evidence. A page without citations shows **Insufficient evidence**; a page with citations explains that mechanical retention does not verify semantic support or source truth. Owner contributions may contain uncited text.

`python3 -m unittest discover -s tests -p test_retrieval.py` exercises these HTTP actions and restart read-back with deterministic worker results. For a mobile check, open the same path at a 390px viewport: search controls, page text, source links, and retained passages should wrap within the screen. Long page text uses wrapping rather than a horizontally scrolling preformatted block. Automated HTTP tests do not establish browser layout or knowledge quality.

## Learning progress (#73)

Capture and analyze a source, search for it in **Library**, choose **Track learning**, then mark **Understood** only. Explored and Applied stay unmarked. Clear it, mark **Applied**, restart with the same database and check the marks and activity history. Opening the reader, retained versions, pages and the learning page itself must leave `learning_progress` and `learning_activity` empty. Refresh the source and publish a new page version; progress stays attached. Rename a topic; its progress follows. `python3 -m unittest discover -s tests -p test_learning.py` covers these with deterministic workers. At a 390px viewport the three progress cards stack in one column; real-browser checks are separate from the HTTP tests.

## Recall practice (#74)

Publish a reviewed page for a source, open its learning page and choose **Practise recall**. The prompt page shows no claim or passage until an answer is submitted; a blank answer is refused. After **Reveal guidance**, check the claim, the cited passage and links to `/sources/<version>#passage-<id>` and `/pages/<id>/versions/<revision>`, and that progress marks are unchanged. **Skip** moves the prompt to the back; **Flag as poor prompt** removes it from future practice until **Unflag** on the subject page (listed without guidance) restores it and records `recall_unflagged`; an over-long answer returns 400 with the typed text kept and nothing stored. A source without a reviewed page offers no prompts and refuses forged ones. Refresh the source and accept the new proposal: the earlier guidance keeps its version links and says the evidence was revised. Searching the Library (or MCP) for a word only in an answer finds nothing. `python3 -m unittest discover -s tests -p test_recall.py` covers these with deterministic workers; at a 390px viewport the guidance cards stack and the actions span the width. Real-browser checks are separate from the HTTP tests.

## Practical exercises (#76)

Add an active goal in **Priorities**, open a learning subject and choose **Suggest an exercise**. With analysis paused the exercise waits in **Processing & usage** as `Practical exercise · #N`; it follows the same hours, workload cap, retries and owner retry as other jobs. Once processed, check that suggested steps sit in the dashed "Generated suggestion" card and quotes sit in the "Cited evidence" card, each linking to an immutable source or page version. Ask about a captured but unacquired source: no job is queued and the page explains the missing evidence; a model "insufficient" result shows its explanation and limitations. An over-long reflection returns 400 with the typed text kept in the form and the saved reflection unchanged. Save a reflection, mark the exercise done, restart, and confirm `learning_progress` is unchanged until you press **Mark subject applied**; searching the Library or consulting for the reflection text finds nothing. `python3 -m unittest discover -s tests -p test_exercises.py` covers these with a deterministic provider. At a 390px viewport the prerequisites and limitations cards stack; real-browser checks are separate from the HTTP tests.

## Discover an arXiv paper and review its abstract evidence

Use an isolated database and start the private app as above. Open **Sources**, select `cs.AI`, check the arXiv terms approval, and enable the subject. Restart the app: Sources must retain `https://rss.arxiv.org/atom/cs.AI`, the terms URL and 86400-second interval. A second different subject is rejected; repeated selection of the same subject is harmless.

Run `python3 -m holocron.arxiv --database <isolated-database>`. The inbox must show paper metadata and zero newly waiting jobs. Repeating the command before the daily interval must return `idle`. The subject's current feed may be empty; the deterministic HTTP/worker fixture below covers papers and replacements without external access.

Open a paper, inspect its arXiv version ID, versioned source URL and subject provenance, and select **Promote for analysis**. Run the normal configured worker against the same database. The retained abstract supplies evidence without a PDF request or publisher-host permission. Follow the proposal's source-version passage link, review and accept the supported change, then restart and read the knowledge page again. The abstract is the evidence boundary; this flow does not verify claims against the full paper.

Run `PYTHONPATH=tests python3 -m unittest test_arxiv.ArxivFlowTest -v` for fixture verification of daily polling, conditional requests, replay deduplication, immutable revision metadata, retry preservation, restart/read-back, and selected paper → cited proposal → owner review. The only external fixtures are feed HTTP responses, time and analyzer output.

## Hacker News discovery

On **Sources**, register one official HN list, 1–50 stories per poll, an interval of at least 900 seconds and relevance keywords after approving the API documentation. Run `python3 -m holocron.hn --database "$verify_dir/inbox.sqlite3"` once or on a conservative schedule. Each invocation polls one due list. Inspect the inbox and an item: title, HN story ID/discussion URL, linked publisher URL, author, publication time, relevance and novelty reasons remain available after restart. Low-interest entries remain metadata only; no analysis job exists until **Promote for analysis** is selected. Then use the existing permitted publisher fetch, analysis and owner review path. The page's citation should open the publisher's retained passage, while the HN story context remains on the source item.

`tests/test_hn.py` drives authenticated registration, bounded polling, restart read-back, promotion, deterministic analysis, acceptance and durable cited page read-back. Additional fixtures check invalid bounds, dead/deleted/non-story entries, shared publisher URLs with independent story identities, native-ID replay/edits, and `429` backoff preserving the last successful cursor and items. HN lists are finite moving windows; the configured bound can omit stories between polls. No comment traversal, live model quality or all-stories recovery is claimed.

## CISA KEV discovery

`PYTHONPATH=tests python3 -m unittest test_kev` exercises authenticated CISA approval, scheduled catalog fixtures, daily interval and conditional validators, transient HTTP errors and Retry-After, malformed snapshot retention, immutable earlier revisions after restart, selected structured-record analysis and cited proposal review/read-back. A later record revision can be promoted again without erasing its earlier analysis; refresh continues using retained CVE evidence. No external model or live catalog is needed for these deterministic checks. For a live run, enable KEV in Sources and run `python3 -m holocron.kev --database "$verify_dir/inbox.sqlite3"`, inspect its catalog provenance and promote one entry for the existing owner live trial.

## Source library and automatic reading

Run `PYTHONPATH=tests python3 -m unittest test_source_library test_public_source -v`. The private HTTP fixtures start the app-managed supervisor with deterministic source/provider responses. They capture a public article, an arXiv HTML paper exceeding the extraction bound and an abstract page; inspect full/truncated/abstract-only coverage and exact passages; enable analysis through Settings; and restart/read back without publishing a knowledge page. They also search unpublished titles/explanations, navigate topic membership, exclude private notes from provider payloads, and keep acquired content readable while analysis is disabled. Existing authentication, cross-site, evidence history and review regression tests remain required.

For a separately authorized live run, check [capture permissions](../../README.md#which-links-fetch-automatically), capture an article or arXiv HTML/abstract URL, and wait with the app running. Retained content should appear before model output. With analysis credentials and consent configured, enable analysis and return to the source reader for summaries, typed takeaways and citations. Search Library by its title or an explanation phrase and open its topic from Map. No proposal acceptance or worker command is needed to read the source explanation. Check coverage before treating a paper explanation as complete. Provider/source fixtures prove the workflow, not extraction quality or model fidelity on a live paper.

## Priorities (#69)

Run `PYTHONPATH=tests python3 -m unittest test_priorities -v`. Private HTTP fixtures with isolated SQLite and a controlled clock create, edit, archive and restore an interest, project, goal and ongoing question. They restart the app to confirm active priorities persist and archived entries stay inactive but recoverable. They also check the empty-state explanation, desktop sidebar and mobile tab-bar hooks, 401 for anonymous requests, 403 for missing CSRF or cross-origin POSTs, validation, duplicate refusal, HTML escaping, the upgrade from a database without priorities, and the `priorities.active/get/by_kind/archived` query API. Real-browser desktop/mobile checks are separate.

## Item ratings (#70)

Run `PYTHONPATH=tests python3 -m unittest test_ratings -v`. Private HTTP fixtures with isolated SQLite, a controlled clock and directly seeded versions, passages, claims and takeaways check the four 1–5 dimensions with reasons, comparison evidence and the visible average; missing dimensions shown as missing and excluded from an average that states its coverage; duplicated claims, takeaways and near-identical retained copies counted once (also through the large-library sketch shortlist); exclusion of resolved and linked encounters from novelty; owner corrections kept apart from generated values through priority and library recalculation and restart, and cleared back to the generated value; capture notes never used; no jobs scheduled; 401/403 boundaries; validation and escaping; the upgrade from a database without rating tables; and the `ratings.effective/effective_many` API. Desktop and mobile layout hooks are checked in rendered HTML; real-browser checks are separate.

## Reading selection (#71)

Run `PYTHONPATH=tests python3 -m unittest test_reading -v`. Private HTTP fixtures with isolated SQLite, a patched `reading._now` clock and directly seeded retained versions check the default 15-minute budget and its validated, persisted setting; estimated time from retained words (partial coverage marked), relevance from ratings and priorities with incomplete ratings flagged, and the benefit of opening the original; a tight budget that is never exceeded; a single long item offered only when nothing fits and marked as longer than the budget; insufficient material explained rather than padded; a stable selection across reloads and restart; a fresh, bounded selection after several days with no backlog; no duplicates and no re-suggestion of opened items; the scheduling-timezone day; 401/403 boundaries; escaping; and the upgrade from a database without selection tables or the budget column. Follow-ups also check the budget set from `/settings` (same validation, persistence, fresh selection), notes recomputed after a dismissal refill, and older unread items rotating into the bounded candidate set (patched `CANDIDATE_LIMIT`). Desktop and mobile layout hooks (including the six-column mobile tab bar with **Read**) are checked in rendered HTML; real-browser checks are separate.

## Reading feedback (#72)

Run `PYTHONPATH=tests python3 -m unittest test_reading_feedback -v`. With four fixed candidates, a 5-minute budget and owner-pinned ratings, private HTTP fixtures mark an item less like this and show the explained ranking change (own and same-publisher components with reasons) at the next build while today's selection stays stable; they restart to confirm persistence, then clear the mark and check that the full ranking equals the original exactly. They also check priority-based similarity, the ±0.6 cap and cancelling marks; dismissal removing an item at once and refilling the freed time without reshuffling, exclusion across days and restart, and restore returning the exact original ranking at the next build; dismissing opened or unlisted items refused; source content, rating corrections and priorities unchanged; the append-only feedback history; 401/403 boundaries, validation and escaping; desktop/mobile layout hooks in rendered HTML; and the upgrade from a database without feedback tables. Real-browser checks are separate.

## Processing & usage monitor

Open **Processing & usage** (`/processing` or `/backlog`) from the workspace sidebar. The screen combines live running activity, queued item age, waiting/reset reasons, existing priority/retry controls, observed consumption grouped by task type, source, provider/model/billing mode and UTC day, and durable attempt history with per-attempt drill-down (`/processing/attempts/<id>`).

`python3 -m unittest discover -s tests -p test_processing_usage.py -v` exercises the real private HTTP app, durable SQLite store, server restarts and background worker with deterministic OpenAI Responses API SSE envelopes and controlled clocks. It verifies measured usage, local estimates vs unavailable/unknown values, failed/incomplete usage retention, retry history preservation without double-counting known provider events, interrupted lease restart honesty, future/unknown task-type aggregation, credential/note redaction, HTTP 401 auth and HTTP 403 cross-site protections. See [verified provider usage signals](../research/provider-usage-signals.md) for documented vs unavailable ChatGPT plan-usage signals.

## Scheduled analysis

`PYTHONPATH=tests python3 -m unittest test_scheduling -v` exercises private Settings and selected Process now forms plus the durable worker against source/provider and UTC-clock fixtures. It covers overnight Europe/Madrid hours, DST gap/fold, cap/restart/timezone edits, pause during an active call, retained readable content outside hours, observed provider reset/authentication and bounded automatic retry. No live model or publisher calls occur.

Settings use an IANA timezone and minute precision. Start is inclusive, end exclusive; equal times mean all day. UTC conversion skips nonexistent local minutes and permits both occurrences of a repeated minute. Process now persists for the selected queued job and is consumed on its next analysis admission, including a failed attempt. It bypasses hours only; pause, provider/access/authentication, workload cap, backoff and the global lease still apply. Use Retry job separately after resolving an owner-action failure.

The app-managed worker snapshots saved admission policy, approved hosts and model together inside the claim transaction; configuration saved before claim takes effect, while admitted work uses that snapshot and may finish.

The optional cap limits app-managed **analysis admissions per rolling 24 hours**, including inference retries and uncertain interrupted inference. Admission reserves a slot atomically with the lease; proven local failures, unchanged-analysis reuse and expired preparation-only leases release their own reservation. Acquisition-only work and eligibility skips do not count. Admissions are reserved with the lease, survive restart and timezone changes, and are not represented as token use or provider allowance. Pre-upgrade attempts are not reconstructed as admissions; app-managed admissions since this upgrade count even when the cap was initially blank. Automatic transient failures retry after an observed reset, or after 15 minutes when no reset is supplied; after three consecutive analysis failures, owner action is required. Successful analysis and owner Retry job reset that retry budget. Authentication/access failures pause the whole backlog until owner Retry job, even when a reported reset has passed. Early owner Retry preserves that observed not-before time. Local credential and OAuth authorization refusals are labeled as authentication failures with proven no-inference provenance. Observed provider pauses/reset times retain precedence. Active work can finish after pause. The explicit `python3 -m holocron.worker` CLI remains a separately authorized manual legacy route and does not apply the app's enabled/hours/workload policy; it continues respecting provider pause and leases.

## Missing robots resources (#23)

Run `PYTHONPATH=tests python3 -m unittest test_missing_robots test_public_source -v`. Private HTTP/settings and background worker fixtures verify robots 404/410 → readable retained content while analysis is paused with zero inference; permitted fixture analysis; restart and normal Retry job of a prior missing-robots block with attempt history preserved. Early Retry job and Process now preserve observed publisher backoff across restart; work resumes after the wait expires. Resource-specific failures cover article 404, robots 401/403, 429 with observed Retry-After, 503, timeout, DNS, TLS and explicit Disallow. Transport fixtures exercise redirected missing robots, original-authority scope and unsafe/unapproved redirect rejection. Existing real-wire framing/deadline regressions continue to cover the unchanged shared budget, TLS and response cleanup.

When strict checks apply, the application treats only validated robots 404/410 as no published rules. Other robots HTTP errors and network failures remain failures; explicit Disallow still prevents article acquisition. This narrow policy is permitted by RFC 9309 §2.3.1.3, while §2.3.1.4 distinguishes unreachable robots resources. Host policy still applies. Missing robots rules grant no retention rights. Article 404/410 is always a source-fetch failure. No live model or owner-trial rerun is needed for these checks.

## Optional revisits (#75)

Publish a reviewed page for a source and open its learning page: **Optional revisit** asks you to answer a recall prompt first, and a forged request is refused. Answer one, choose **Revisit in 3 days**, then request again (still one revisit) and **Postpone**. Restart; the time persists. With a controlled clock past the time, `/learn` and `/` show the revisit under **Ready to revisit**; with four ready revisits only three show, with a note but no count, and the selection is identical after six months or ten years. Dismissing brings the next one in; answering a recall prompt closes it; progress marks never change. `python3 -m unittest discover -s tests -p test_revisits.py` covers these; at a 390px viewport the cards stack and actions span the width. Real-browser checks are separate from the HTTP tests.

# Holocron

Every day brings more AI research, security advisories, technical posts, and economic news than I can reasonably read or remember. I often find something interesting, save the link, and never return to it. Holocron is my attempt to turn that stream of raw information into a personal, useful body of knowledge.

The goal is to help me decide **what deserves attention**, understand **what I learned**, and see **where an idea might be useful**. A good result is more than a collection of bookmarks or article summaries: related claims should come together, disagreements should remain visible, and I should be able to trace an idea back to the source that supports it.

## What I want it to do

- **Gather information.** I can send Holocron a link when I find an interesting article, paper, advisory, or post. It can also discover material from selected feeds and public sources. Links found on X or LinkedIn can be added manually.
- **Filter the noise.** It should help me spot relevant or novel material without requiring me to read every feed entry. My own choices and feedback should help it improve what it surfaces.
- **Make each useful source digestible.** For material chosen for processing, it should keep the source and produce a short summary, a fuller explanation, and distinct, worthwhile takeaways. I want to see uncertainty and limitations, not just confident-sounding conclusions.
- **Build connected knowledge.** Instead of leaving insights isolated in separate summaries, it should suggest where they belong in revisable topic pages. Claims should link to the source passages behind them. I can correct a proposed change, and my corrections should remain intact when new material arrives.
- **Help me use what I learn.** Over time, the knowledge base could support questions that test my understanding, suggestions for experiments or applications, and source-backed answers for other tools or agents.

For example, if several sources discuss the same security technique, I want to see the key facts and disagreements together, understand which versions or conditions matter, and later find the original evidence when I need to apply that knowledge.

## How I imagine using it

Holocron is a private tool for me. I want to capture something quickly from a browser or phone, then return to an inbox that shows what has been discovered, what is waiting, and what is ready to review. Gathering should continue independently of AI processing: a burst of links can wait in a durable queue and be analysed later when a worker and its model access are available.

The next slice makes ingestion dependable: submit selected sources, return to readable content and explanations, and see exactly what is processing or blocked, with shared usage visibility. Source analysis should be useful without reviewing a knowledge-page proposal. Later slices add richer wiki compilation, MCP consultation, recommendations and learning. See the [agreed direction](docs/grill.md) and [ingestion spec](docs/specs/0002-ingestion-and-source-understanding.md). Browser access comes first; Telegram, Discord, and other ways to capture or receive information may follow if they prove useful.

The longer-term ambition is a second brain that helps me keep up with fast-moving fields and turn what I encounter into things I can remember, check, and act on.

## Run Holocron

Use Python 3.12 or newer (older interpreters stop with a message naming the required version):

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export HOLOCRON_PASSWORD='choose-a-long-private-password'
.venv/bin/python -m holocron
```

Open `http://127.0.0.1:8765/` and sign in as `owner` with that password. Use **Home** to capture links and private notes, **Library** to search and **Sources** to register discovery connectors. SQLite stores the workspace and settings in `data/holocron.sqlite3` by default (`--database PATH` selects another).

### Capture a link, a batch or a post

Use the top bar, Inbox or mobile **+**. A single public URL saves immediately. For a batch, enter one URL per line and check the preview before saving. The report links saved items and lets you correct rejected lines separately. Paste prose to review the text, edit the attribution and choose full, excerpt or abstract-only coverage. Cancel to leave the queue unchanged.

For prose containing links, choose selected URLs alone to discard the prose, or open **Social post** to keep it. Choose the article destination separately from the optional post permalink.

- **Article only** keeps the post as discovery context. The worker must acquire the article before it can analyze it.
- **Post only** analyzes only the supplied text with the coverage you confirm.
- **Both** links two items, each with its own evidence and citations. If acquisition is blocked, open the article to retry or supply evidence.

The worker excludes private notes from source analysis. Keep personal commentary in the private note field. A repeated URL reuses the source item. Without a permalink, repeated social posts are matched by normalized text.

### Which links fetch automatically?

On a fresh database **Background analysis** and **discovery** are off. **Engine paused still allows personal captures to fetch and retain content** while the app runs. Check access and retention rights before submitting a link. To require approval for unfamiliar hosts, turn off auto-approval before capturing.

Open **Engine** from the desktop sidebar, mobile status indicator or bottom bar. Bookmark `/engine` for direct access. Existing `/settings` links open the same page. Under **Acquisition**, two switches control personal captures independently.

- **Auto-approve personal links** starts **On**. Ordinary public HTTPS DNS names on port 443 qualify per request, including a fresh check at each redirect. This adds nothing to your saved approvals. Unapproved plain HTTP hosts, public IP literals, internationalized names and uncertain hosts require review. Private network and unsafe destinations remain blocked.
- **Respect robots.txt (personal)** starts **Off**. Personal requests skip both robots lookups and cached decisions. Choose **Strict** to check every hop. This works independently of host approval.

Changes persist across restarts and apply when the worker next claims a job. They do not replay blocked jobs. Older queued captures can retain their previous restrictions until you explicitly retry or refresh them.

**Discovery is separate.** Register and approve the connector under **Sources**. Enable scheduled discovery in **Engine → Discovery**. Personal switches and personal host approvals never authorize discovery. For publisher article fetches from promoted discoveries, add the exact host to **Approved publisher hosts** in Discovery. Strict robots checks still apply. Connectors that use retained metadata for analysis need no article fetch.

### Enable analysis

Sign in once using Holocron's own official ChatGPT plan-usage flow:

```bash
.venv/bin/python -m holocron.chatgpt_auth sign-in
```

1. Complete consent in your browser. Open **Engine → Setup** and choose **Refresh models**. This checks account access without sending a source for analysis. You can also list models with `.venv/bin/python -m holocron.chatgpt_auth models`.
2. Select a listed model and choose **Save model**. Save your preferred explanation depth separately. Changes apply when the worker picks up the next analysis, including previously queued work. A failed refresh keeps your saved choice.
3. Review the ChatGPT plan usage checkbox and choose **Enable analysis**. While the app runs, queued items process one at a time. Private capture notes stay outside model requests.
4. Open **Queue & usage** to check progress, observed resets and limits. **Pause background analysis** stops new admissions. Active work can finish. For authentication failures, repeat sign-in, refresh models and use **Retry job** in **Queue & retries**. For a provider limit, wait until the displayed reset or check your allowance before retrying if no reset was supplied.

When strict robots checks apply, a matching explicit Disallow prevents fetching. A validated `robots.txt` HTTP 404 or 410 is treated as no published rules and permits the already-approved public fetch; this does not establish retention rights. Robots 401/403 remain access blocks, 429 waits with any observed Retry-After, and 5xx, timeout, DNS and TLS transport failures remain retryable; certificate verification failures require owner action. Other robots errors remain failures. Article 404/410 still fails acquisition. Private item and Processing views identify the failed resource; use Retry job after resolving a block. Retrying preserves observed publisher retry times; an owner retry can clear the default wait after other transient failures.

Credentials stay in ignored `data/chatgpt-auth.json`; `--credentials PATH` selects another file. The [official plan-usage flow](https://developers.openai.com/siwc/token-sharing-open-source/) has its own eligibility and shared limits; ordinary ChatGPT subscriptions do not provide general API credits.

For an optional single analysis job while app-managed analysis is disabled:

```bash
export HOLOCRON_ALLOWED_HOSTS='example.org'
.venv/bin/python -m holocron.worker --provider chatgpt --model '<available-model>'
```

The app listens on loopback. For phone access, use a private HTTPS reverse proxy or private network tunnel; Basic authentication needs HTTPS outside the local machine. Do not expose the HTTP listener directly to the internet.

Run deterministic checks with `python3 -m unittest discover -s tests -v`, or `python3 scripts/run_tests_parallel.py` to run each test module in its own process. GitHub Actions runs the parallel suite on Python 3.12 and 3.13 for every push and pull request. The [verification guide](docs/agents/verification.md) covers browser checks and isolated live trials.

### Read and search captured sources

Open a captured item to read its retained content, original link, summaries, typed takeaways and exact supporting passages. Source explanations appear automatically after analysis; reviewing a knowledge-page proposal is a separate publishing action. **Library** searches source titles and retained explanations, including unpublished items, alongside reviewed pages. **Map** and **Topics** provide source membership navigation; membership does not assert a stronger conceptual relationship.

Select a card title on **Home**. On desktop the reader opens alongside the workspace. On mobile it fills the screen. Switch between **Brief**, **Fuller** and **Retained Text** to compare an explanation with the saved source. Close with Escape on desktop or **Back** on mobile. Check the coverage label before treating an explanation as complete. Review proposals separately before publishing knowledge pages.

For a blocked item, open **Needs 5s fix** on Home or open the item directly. Check the reason and exact host before using **Approve** when offered. Manage saved approvals under **Engine → Approved personal hosts**. For an inaccessible post, paste the direct article URL, permitted source text or both (URL first, on its own line) in **5s unblock**. Check the detected input before choosing **Unblock & analyze**. Saving a draft alone does not queue analysis. Keep personal notes out of the source text. Use the guided recovery link to review before confirming, or **Retry job** after fixing a temporary block.

**Settings → Explanation depth** controls new summaries and takeaways: **Modest** aims for 200–300 detailed-summary words and two-sentence takeaways; **Fuller** (default) aims for 300–500 words and takeaways of 2–4 sentences; **Deep** aims for 700–1000 words and expanded takeaways. The source determines how many distinct takeaways are worth keeping. Depth controls how fully each is explained. Brief summaries aim for 60–100 words. These are soft, source-proportionate targets: excerpts, abstracts and thin sources can be shorter, with their scope explicit. Unsupported claims are never added to reach a length. The preference survives restart, applies when a worker claims a job, and does not regenerate existing explanations. Readers show the depth requested for each new analysis; legacy analyses have unknown depth.


### Track learning progress

Search the **Library** and choose **Track learning** on a source card or knowledge page, or open **Learning progress** from a source item or topic index. Mark **Explored**, **Understood** and **Applied** independently, and clear any of them later. Only you change these marks: reading, searching and later practice never do. Progress for a source stays with the source item across revised versions; progress for a topic follows owner renames and merges (a merge keeps every mark either topic had). Each change is added to the subject's activity history. `/learn` lists the subjects you have marked.

### Practise recall

On a learning subject page choose **Practise recall**. Each prompt comes from a claim on a reviewed knowledge page whose cited passage is retained; claims without that support are never offered, and no model is called. Write your answer first: **Reveal guidance** then shows the reviewed claim and its cited passage, linked to the exact source version and page revision the prompt used, and says when that evidence has since been revised. You can **Skip** a prompt or **Flag as poor prompt** (flagged prompts are not offered again until you **Unflag** them from the subject page or the guidance page). A rejected answer is shown again for you to fix but is never stored. Answers stay private to this page: they are not searched, sent to a provider, exposed through MCP or used for consultation. Practice never changes your progress marks.

### Optional revisits

After you answer a recall prompt for a subject, its learning page offers an **Optional revisit**: choose **in 3 days**, **1 week** or **1 month**, and later **Postpone** or **Dismiss** it. A subject has at most one revisit; requesting again replaces its time. When a revisit's time arrives, `/learn` and the home page show at most three, oldest request first, with a quiet note if more are waiting. Nothing becomes overdue: after any absence the same few are shown, and answering a recall prompt for the subject closes it. Revisits never change your progress marks; requests, postponements and dismissals appear in the activity history.

### Practise with a suggested exercise

On a learning subject page, choose one of your active **goals** and select **Suggest an exercise**. A shared background job asks your configured model for an exercise grounded in the subject's retained evidence; it receives only the subject's title, those evidence excerpts and the goal's title and description, never reflections, recall answers or capture notes. The exercise lists prerequisites, limitations and a self-check. **Suggested steps** are labelled as generated and kept apart from **Cited evidence**, whose quotes must match the retained passage or page version they link to (otherwise the result is rejected and retried). With no retained evidence no job is queued and the page explains why; when the model judges the evidence insufficient, its explanation and limitations are shown instead of steps. Write a private reflection (a rejected one stays in the form, unsaved), mark the exercise done, and mark the subject **Applied** yourself when you judge it so: neither reflecting nor finishing changes progress.

Coverage is displayed beside content and explanations: full, truncated, abstract-only, excerpt or owner-supplied. HTML transport is bounded to 512,000 bytes (4 MiB for exact arXiv paper HTML routes), and readable extraction to 40,000 characters. Direct arXiv abstract pages retain only their abstract; a partial/abstract explanation is not a complete-paper analysis. Older versions whose full scope was not recorded are conservatively labeled excerpt. Unsupported or oversized material remains saved with recovery instructions.

### Set your priorities

Open **Priorities** from the sidebar or mobile tab bar. Add the interests you follow, projects you are working on, goals you want to reach and questions you are still trying to answer, each with an optional description. Edit an entry at any time. **Archive** keeps an entry but makes it inactive. Archived entries are listed separately and can be restored. Active priorities persist across restarts. Later curator features use them to judge alignment and choose reading selections.

### Check and correct item ratings

Each source item page shows a **Ratings** panel (also at `/items/<id>/ratings`) with quality, library novelty, alignment and usefulness on one 1–5 scale. Every dimension states a reason and comparison evidence: quality from how many distinct analysis claims cite a retained passage, usefulness from distinct takeaways and proposed applications, alignment from words shared with your active priorities, and novelty from word overlap with the most similar *retained* library items (never a claim about worldwide originality). Near-identical copies are cited once and do not count twice. The average covers only the dimensions that have a value and says how many; missing dimensions (for example quality and usefulness while analysis is off) are shown as missing, not zero. Ratings are computed on this device and nothing is sent to a provider; capture notes are not used. They recalculate the next time you view them after your library or priorities change.

Choose **Your rating** on any dimension to correct it, with an optional private note. The panel shows whether your correction or the generated value is in effect. Recalculation updates generated values but never your corrections; **Clear correction** returns to the generated value.

### Choose what to read now

Open **Read now** from the sidebar, **Read** in the mobile tab bar, or **Reading selection** on Home, to get a short selection at `/reading`. It fills your time budget (15 minutes by default; change it from 5 to 240 minutes on the same screen or in **Settings**, kept across restarts) with unread retained items, best rated first, and never exceeds it. Only when nothing fits is a single longer item offered, marked **Longer than your budget**. Each item explains its estimated reading time (retained words at 230 words per minute; times marked * come from partial coverage, so the original is probably longer), why it is relevant (its rating average, the strong dimensions and matching priorities, and any missing dimensions), and what opening the original adds (the rest of a truncated or excerpted text, figures, code, or little when the retained text is complete). **How it ranked** lists the score components.

The selection is computed on this device and stays the same when you reload during the day, even if new material arrives; **Rebuild with current material** picks up changes. Each day in your scheduling timezone brings a fresh, equally short selection: skipped days never pile up, and items suggested earlier but not opened rank a little lower. **Open** (in the Holocron reader) or **Mark read** records an item as opened, and it is never suggested again. The same retained content captured under several items is suggested once, and not again after one copy is opened or dismissed. The external **Open original** link is not tracked. If there is not enough unread material, the selection says so instead of padding. Each build considers at most 200 unread items: three quarters are the most recently retained, and the remaining quarter rotates daily through older unread items (never-suggested ones first), so older material still gets its turn.

Each suggestion has **More like this**, **Less like this** and **Dismiss**. **Dismiss** takes the item out of today's selection at once and fills the freed time with the next best unread item that fits, without reshuffling the rest; dismissed items are listed under **How your feedback is used** and never suggested again until you **Restore** them. A mark is saved at once and shapes the next selection (a new day, a budget change or **Rebuild**): +1.0 (or −1.0) for that item, ±0.3 for each other item from the same publisher and ±0.2 for items matching the same priorities, capped at ±0.6. Every effect appears under the item with its reason, and **How it ranked** lists it as a score component. Marks can be changed or cleared on the item or in the marked list; clearing a mark or restoring an item returns rankings to exactly what they were. Feedback never changes source content, rating corrections or priorities, is kept across restarts, and every choice is recorded in a feedback history.

## Discover an approved publisher feed

Open **Sources**. Register an actual publisher RSS 2.0 or Atom feed URL, its terms URL, a polling interval (15 minutes to seven days), and optional comma-separated relevance keywords. Check the approval box after reviewing the publisher's terms and polling rules. The source retains its owner, public/no-auth access method, validators, last success, cursor and next eligible poll. Only metadata is retained during discovery; feed content is never sent to inference automatically.

Run one bounded discovery tick against the same database:

```bash
python3 -m holocron.discovery --database data/holocron.sqlite3
```

Enable discovery in **Settings** to let the running app poll registered sources when due. As an alternative when app-managed discovery is disabled, schedule the standalone command with the host's scheduler. For example, replace these paths:

```cron
*/15 * * * * cd /absolute/path/to/Holocron && /absolute/path/to/python3 -m holocron.discovery --database /absolute/path/to/Holocron/data/holocron.sqlite3 >> /absolute/path/to/Holocron/data/discovery.log 2>&1
```

Each invocation polls at most one due source, with a five-minute durable lease, a 20-second HTTP timeout, a 2 MB response limit and at most 500 entries. Replays deduplicate native IDs and article URLs, retain provenance from distinct feed events, and update metadata for edited native records. A successful response saves all entries and its validators/cursor atomically; failures retain the previous cursor and back off, honoring a longer `Retry-After`. A stopped invocation becomes eligible again when its lease expires. Missed polls recover entries still present in the publisher's bounded feed; entries already removed upstream cannot be recovered from RSS alone. Oversized or invalid feeds show an error on Sources and retain the prior cursor instead of silently truncating entries.

Open a discovered source item to see its title, excerpt, publisher/author, native ID, publication/update timestamps, relevance keyword reason and URL novelty. These are simple metadata heuristics for owner selection, not model judgments. **Promote for analysis** queues one job through the existing analysis and review path. The discovery event retains publisher provenance; manual captures continue to receive worker priority. For article fetching, follow the [discovery host requirements](#which-links-fetch-automatically) above.

### Discover an arXiv subject

On **Sources**, select one official arXiv subject (`cs.AI`, `cs.LG` or `cs.CR`) and approve its linked terms. Run `python3 -m holocron.arxiv --database data/holocron.sqlite3` from a scheduler using the same working directory/database as the app. Each tick requests at most one due subject, no more than daily, using the same response bounds, conditional requests, durable lease and retry rules as publisher discovery. Run one Holocron database for this connector; coordinate any other arXiv clients under your control with [arXiv's shared request limits](https://info.arxiv.org/help/api/tou.html).

The inbox retains descriptive metadata only. Each explicit arXiv version becomes a separate source item with a stable versioned abstract URL, selected subject provenance, author and announcement/update timestamps. Replayed versions leave the first metadata observation intact; revisions retain earlier items and evidence. Daily feeds cannot recover announcements that disappeared before a missed poll. Unknown or absent version IDs stop the poll without advancing its cursor.

Promote a selected paper to run the existing worker and review its cited knowledge-page proposal. For arXiv, the worker uses the retained abstract as source text and labels it **abstract metadata**; it fetches no PDF and makes no claim to analyse the full paper. This descriptive metadata, including abstracts, is reusable under arXiv's CC0 metadata terms. Claims and summaries must stay within the retained abstract's support. Owner review remains required to publish a knowledge page; source explanations are readable immediately.

### Discover Hacker News stories

Open **Sources** and register a supported official HN list (`newstories`, `topstories` or `beststories`), a maximum of 1–50 story records, an interval of at least 900 seconds and optional relevance keywords. Approve the official API documentation before registration. Poll a single due list with:

```bash
python3 -m holocron.hn --database data/holocron.sqlite3
```

Schedule that command conservatively alongside the publisher feed command. Each HN poll retains metadata only, without inference or comment traversal. Story identity/discussion context remains distinct from the original linked publisher URL. Keyword matches and URL novelty help owner selection; choose **Promote for analysis** to send a selected publisher source through the existing cited proposal and review path. HN context is not publisher claim evidence. Errors retain the last successful snapshot and use backoff; finite list windows and the configured bound cannot guarantee complete recovery of intervening stories.

### Discover CISA KEV changes

Open **Sources** and enable the official CISA Known Exploited Vulnerabilities catalog after reviewing its CC0 data terms. Run `python3 -m holocron.kev --database data/holocron.sqlite3` from a timer (for example hourly); each invocation polls at most one due KEV source, with a daily minimum interval, a five-minute lease, a 20-second timeout, and a 10 MB / 20,000-record bound. Failures retain the previous valid catalog and use bounded exponential backoff; a longer server `Retry-After` takes precedence. Validators avoid downloading unchanged catalogs.

Each CVE has one source item. New or changed records appear in the inbox without creating analysis jobs. The item retains every observed distinct record as an immutable structured source version, linked to the CISA catalog and its catalog version, release time and observation time. **Promote for analysis** processes the latest retained record through the existing cited proposal and owner review path. A later changed record can be promoted again; its earlier evidence remains linked under retained revisions. The worker uses the selected structured record rather than fetching generic catalog HTML. Polling observes current snapshots; edits made and reverted between polls cannot be recovered.

### Google Antigravity (`agy`) analysis engine

Holocron supports the official unmodified `agy` CLI as an **opt-in** background analysis engine alongside ChatGPT (#90). Existing databases default to ChatGPT and remain unchanged until the owner explicitly switches providers and consents. No automatic provider fallback ever occurs, and installing or signing in to `agy` grants Holocron no consent.

#### Isolation boundary

Earlier investigation (`issue-90-gate`) noted that invoking `agy` directly under the host `$HOME` loads global hooks (`~/.gemini/config/hooks.json`), plugins, MCP configs, and exposes private files. Holocron solves this technically by running **every** `agy` call inside a mandatory Linux `bwrap` (bubblewrap) namespace jail (`--unshare-all --share-net --die-with-parent --new-session --clearenv`):

- Minimal read-only OS mounts only (`/usr`, `/lib*`, `/bin`, `/sbin`, and required `/etc` TLS/DNS/loader files); host `/home`, the repository, SQLite database, and ChatGPT credentials are not mounted.
- A per-invocation ephemeral `HOME` (`/home/agy`) seeded only with Holocron's isolated `antigravity-oauth-token` (`0600`), synced back atomically with mode `0600` only if refreshed with valid JSON, then deleted.
- Read-only empty `/home/agy/.gemini/config` (physically prevents `hooks.json`, plugins, and MCP configs) and read-only empty `/work`.
- Headless defense-in-depth flags: `--no-server --disable-slash-commands --mode plan --model <pinned> --input-format stream-json --output-format stream-json --json-schema /cfg/schema.json --settings /cfg/settings.json --print-timeout <timeout>s`, with `useG1Credits: false`, `toolPermission: "strict"`, empty allow/ask lists, and wildcard deny rules for `read_file(*)`, `write_file(*)`, `command(*)`, `mcp(*)`, `read_url(*)`, `execute_url(*)`, and `download_url(*)`.
- Any executed tool step reported in `stream-json` causes the result to be rejected.

If `bwrap` or Linux user namespaces are unavailable, `agy` fails closed and refuses to run unsandboxed.

#### Setup and switching

1. Sign in to an isolated profile (separate from your personal `~/.gemini` and OS keyring):

   ```bash
   python3 -m holocron.agy_auth sign-in
   python3 -m holocron.agy_auth status
   python3 -m holocron.agy_auth models
   ```

   Pass `--agy-home PATH` to match `python3 -m holocron.app --agy-home PATH` if you use a custom location (default: `data/agy-home`).

2. Open **Engine** (`/engine`), select **Google Antigravity (agy CLI)**, and click **Switch provider**. Switching pauses background analysis, clears the prior provider's pause, and preserves your ChatGPT model setting for switching back.
3. Click **Refresh models**, choose and save a model, review the data-sent notice, check the Antigravity consent box, and click **Enable analysis**. ChatGPT credentials are not required when `agy` is selected.
4. Switch back to **ChatGPT plan** at any time from **Engine**.

#### Eligibility, usage signals and limitations

- Model discovery uses `agy --no-server models` inside the jail. A model listing does not establish billing terms; `useG1Credits: false` disables paid AI credit overages, while account/PAYG billing still depends on your plan.
- Token usage is recorded as `provider_reported` only when `agy` reports nonzero counts on a successful result; missing or zero counts are recorded as `unavailable` (never zero or locally estimated).
- Affected tasks: source analyses, topic compilations, consultations and practical exercises. Private notes, repository files, host hooks and ChatGPT credentials are never sent.
- Requires Linux with `bwrap` and user namespaces. Non-Linux hosts or environments blocking user namespaces cannot enable `agy`.
- Network access uses `--share-net` so `agy` can reach Google APIs over HTTPS; `bwrap` alone cannot enforce per-destination egress filtering. Keep local services authenticated (Holocron and MCP require owner password/bearer token).
- Automated tests (`tests/test_agy_provider.py`) verify the full flow using a fake `bwrap` and fake `agy` with an isolated database so tests stay runnable inside nested sandboxes. Real `/usr/bin/bwrap` kernel-namespace isolation was verified separately on Linux with a fake `agy`. Live provider inference calls require separate owner authorization.

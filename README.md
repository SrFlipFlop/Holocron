# Holocron

Every day brings more AI research, security advisories, technical posts, and economic news than I can reasonably read or remember. I often find something interesting, save the link, and never return to it. Holocron is my attempt to turn that stream of raw information into a personal, useful body of knowledge.

The goal is to help me decide **what deserves attention**, understand **what I learned**, and see **where an idea might be useful**. A good result is more than a collection of bookmarks or article summaries: related claims should come together, disagreements should remain visible, and I should be able to trace an idea back to the source that supports it.

## What I want it to do

- **Gather information.** I can send Holocron a link when I find an interesting article, paper, advisory, or post. It can also discover material from selected feeds and public sources. Links found on X or LinkedIn can be added manually.
- **Filter the noise.** It should help me spot relevant or novel material without requiring me to read every feed entry. My own choices and feedback should help it improve what it surfaces.
- **Make each useful source digestible.** For material chosen for processing, it should keep the source and produce a short summary, a fuller explanation, and a small set of worthwhile takeaways. I want to see uncertainty and limitations, not just confident-sounding conclusions.
- **Build connected knowledge.** Instead of leaving insights isolated in separate summaries, it should suggest where they belong in revisable topic pages. Claims should link to the source passages behind them. I can correct a proposed change, and my corrections should remain intact when new material arrives.
- **Help me use what I learn.** Over time, the knowledge base could support questions that test my understanding, suggestions for experiments or applications, and source-backed answers for other tools or agents.

For example, if several sources discuss the same security technique, I want to see the key facts and disagreements together, understand which versions or conditions matter, and later find the original evidence when I need to apply that knowledge.

## How I imagine using it

Holocron is a private tool for me. I want to capture something quickly from a browser or phone, then return to an inbox that shows what has been discovered, what is waiting, and what is ready to review. Gathering should continue independently of AI processing: a burst of links can wait in a durable queue and be analysed later when a worker and its model access are available.

The first useful experience is simple: save a source, turn it into a source-backed explanation, review a proposed addition to a knowledge page, and find that page again when it matters. I want to use that experience before adding more sources or interfaces. Browser access comes first; Telegram, Discord, and other ways to capture or receive information may follow if they prove useful.

The longer-term ambition is a second brain that helps me keep up with fast-moving fields and turn what I encounter into things I can remember, check, and act on.

## Run the capture inbox

Python 3.12 or newer is the only runtime requirement. Set an owner password and start the local app:

```bash
export HOLOCRON_PASSWORD='choose-a-long-private-password'
python3 -m holocron
```

Open `http://127.0.0.1:8765/` and sign in with username `owner` and that password. Submit a public HTTP or HTTPS link and an optional private note. The resulting source item page shows its ID, original URL, capture history, and waiting work state. Capture does not require an analysis worker. SQLite data is stored in `data/holocron.sqlite3` by default; set `--database` to choose another path.

The app listens on loopback by default. For phone access, place it behind a private HTTPS reverse proxy or private network tunnel and use `--host` to bind the address the proxy reaches. Basic authentication must be carried over HTTPS outside the local machine. Do not expose the HTTP listener directly to the internet.

The repeatable browser and restart checks are in [the verification guide](docs/agents/verification.md). Automated checks run with `python3 -m unittest discover -s tests -v`.

## Analyse a captured source

Analysis is opt-in. The worker uses the official [Sign in with ChatGPT open-source flow](https://developers.openai.com/siwc/token-sharing-open-source/) with its [Responses API preview requirements](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations). The owner must explicitly approve Holocron's use of their ChatGPT plan. [ChatGPT Plus does not include ordinary API credits](https://help.openai.com/en/articles/6950777-what-is-chatgpt-plus); this separate plan-usage route has its own eligibility and shared limits. No source text is sent until the owner runs the worker with `--provider chatgpt`.

Use a Python environment that satisfies `requirements.txt`. If setup is needed, install the sign-in dependency in a local virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

Keep that environment active for the app, sign-in and worker commands.

1. Run `python3 -m holocron.chatgpt_auth sign-in`. The command opens a browser for **Continue with ChatGPT** and plan-usage consent, then saves owner-only credentials in ignored `data/chatgpt-auth.json`. Run `python3 -m holocron.chatgpt_auth models` and choose a model slug shown for the signed-in account. The browser sign-in requires the owner at the same machine as the loopback callback.
2. Select a public publisher that permits this use. Check its terms and retention rights, then add its exact hostname to `HOLOCRON_ALLOWED_HOSTS`. The worker also checks `robots.txt`; a missing or disallowing file stops processing. Start with one short HTML article.
3. Capture the article through the browser. Run one job from the same directory and database:

```bash
export HOLOCRON_ALLOWED_HOSTS='example.org'
python3 -m holocron.worker --provider chatgpt --model '<listed-model-slug>' --database data/holocron.sqlite3
```

Open the captured item again. It shows the retained source version, brief and detailed summaries, up to five takeaways, and each claim's passage link. Missing passages are marked unsupported. Private capture notes stay in Holocron and are excluded from model input. The source page is sent as untrusted data with instructions to ignore embedded commands. A provider or source failure leaves the item and job in the inbox with an error message; rerun the worker after resolving it.

For the first live trial, use the [evidence template](docs/agents/verification.md#live-trial-evidence-template) to record actual account eligibility, observed plan limits, retained source evidence, fidelity, usefulness and the review decision. The deterministic fixture test in the [verification guide](docs/agents/verification.md) needs no account or external source.

After processing, open **Review proposal** on the source item. Inspect the cited change and verifier findings, then accept, correct, reject, or defer. Corrections can change the topic and claim wording; earlier source evidence and human contributions remain retained. **Check source revision** queues a new fetch without replacing the earlier source version. See the [review verification path](docs/agents/verification.md#review-a-knowledge-page-proposal) for the full workflow and checker limitations.

### Discover an approved publisher feed

Open **Sources** from the private inbox. Register an actual publisher RSS 2.0 or Atom feed URL, its terms URL, a polling interval (15 minutes to seven days), and optional comma-separated relevance keywords. Check the approval box after reviewing the publisher's terms and polling rules. The source retains its owner, public/no-auth access method, validators, last success, cursor and next eligible poll. Only metadata is retained during discovery; feed content is never sent to inference automatically.

Run one bounded discovery tick against the same database:

```bash
python3 -m holocron.discovery --database data/holocron.sqlite3
```

For continuous discovery, schedule that command every 15 minutes with the host's scheduler, using absolute paths and the repository as its working directory. For example, replace the paths in this crontab entry:

```cron
*/15 * * * * cd /absolute/path/to/Holocron && /absolute/path/to/python3 -m holocron.discovery --database /absolute/path/to/Holocron/data/holocron.sqlite3 >> /absolute/path/to/Holocron/data/discovery.log 2>&1
```

Each invocation polls at most one due source, with a five-minute durable lease, a 20-second HTTP timeout, a 2 MB response limit and at most 500 entries. Replays deduplicate native IDs and article URLs, retain provenance from distinct feed events, and update metadata for edited native records. A successful response saves all entries and its validators/cursor atomically; failures retain the previous cursor and back off, honoring a longer `Retry-After`. A stopped invocation becomes eligible again when its lease expires. Missed polls recover entries still present in the publisher's bounded feed; entries already removed upstream cannot be recovered from RSS alone. Oversized or invalid feeds show an error on Sources and retain the prior cursor instead of silently truncating entries.

Open a discovered source item to see its title, excerpt, publisher/author, native ID, publication/update timestamps, relevance keyword reason and URL novelty. These are simple metadata heuristics for owner selection, not model judgments. **Promote for analysis** queues one job through the existing analysis and review path. The discovery event retains publisher provenance; manual captures continue to receive worker priority. Full article fetching still requires the separate `HOLOCRON_ALLOWED_HOSTS` permission and publisher access checks described above.

### Discover an arXiv subject

On **Sources**, select one official arXiv subject (`cs.AI`, `cs.LG` or `cs.CR`) and approve its linked terms. Run `python3 -m holocron.arxiv --database data/holocron.sqlite3` from a scheduler using the same working directory/database as the app. Each tick requests at most one due subject, no more than daily, using the same response bounds, conditional requests, durable lease and retry rules as publisher discovery. Run one Holocron database for this connector; coordinate any other arXiv clients under your control with [arXiv's shared request limits](https://info.arxiv.org/help/api/tou.html).

The inbox retains descriptive metadata only. Each explicit arXiv version becomes a separate source item with a stable versioned abstract URL, selected subject provenance, author and announcement/update timestamps. Replayed versions leave the first metadata observation intact; revisions retain earlier items and evidence. Daily feeds cannot recover announcements that disappeared before a missed poll. Unknown or absent version IDs stop the poll without advancing its cursor.

Promote a selected paper to run the existing worker and review its cited knowledge-page proposal. For arXiv, the worker uses the retained abstract as source text and labels it **abstract metadata**; it fetches no PDF and makes no claim to analyse the full paper. This descriptive metadata, including abstracts, is reusable under arXiv's CC0 metadata terms. Claims and summaries must stay within the retained abstract's support. Owner review remains required.

### Discover Hacker News stories

Open **Sources** and register a supported official HN list (`newstories`, `topstories` or `beststories`), a maximum of 1–50 story records, an interval of at least 900 seconds and optional relevance keywords. Approve the official API documentation before registration. Poll a single due list with:

```bash
python3 -m holocron.hn --database data/holocron.sqlite3
```

Schedule that command conservatively alongside the publisher feed command. Each HN poll retains metadata only, without inference or comment traversal. Story identity/discussion context remains distinct from the original linked publisher URL. Keyword matches and URL novelty help owner selection; choose **Promote for analysis** to send a selected publisher source through the existing cited proposal and review path. HN context is not publisher claim evidence. Errors retain the last successful snapshot and use backoff; finite list windows and the configured bound cannot guarantee complete recovery of intervening stories.

### Discover CISA KEV changes

Open **Sources** and enable the official CISA Known Exploited Vulnerabilities catalog after reviewing its CC0 data terms. Run `python3 -m holocron.kev --database data/holocron.sqlite3` from a timer (for example hourly); each invocation polls at most one due KEV source, with a daily minimum interval, a five-minute lease, a 20-second timeout, and a 10 MB / 20,000-record bound. Failures retain the previous valid catalog and use bounded exponential backoff; a longer server `Retry-After` takes precedence. Validators avoid downloading unchanged catalogs.

Each CVE has one source item. New or changed records appear in the inbox without creating analysis jobs. The item retains every observed distinct record as an immutable structured source version, linked to the CISA catalog and its catalog version, release time and observation time. **Promote for analysis** processes the latest retained record through the existing cited proposal and owner review path. A later changed record can be promoted again; its earlier evidence remains linked under retained revisions. The worker uses the selected structured record rather than fetching generic catalog HTML. Polling observes current snapshots; edits made and reverted between polls cannot be recovered.

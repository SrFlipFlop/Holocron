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

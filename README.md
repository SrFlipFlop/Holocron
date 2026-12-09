# Holocron

Holocron is a private second brain for turning a stream of AI, security, and other useful sources into knowledge that can be checked and reused. The first release starts with links I choose. It saves each source, processes it when an AI worker is available, and proposes source-backed changes to topic pages for my review.

**Status:** product design and the [MVP spec](https://github.com/SrFlipFlop/Holocron/issues/1) are ready; the application has not been built yet. Start with [issue #2: capture a link into a durable private inbox](https://github.com/SrFlipFlop/Holocron/issues/2).

## The first useful loop

1. Capture a URL in a private browser UI, with an optional note. A link found on X or LinkedIn can be shared manually.
2. Keep the source item and its work state in durable storage, even if the worker or AI provider is unavailable.
3. Process selected items into a brief summary, a detailed summary, a few useful takeaways, and claims linked to source passages.
4. Propose a change to an existing or new topic page. Review, correct, reject, or defer it before publication.
5. Search and reopen the page with its supporting sources and earlier versions.

Automatic discovery comes after this loop works. The planned first sources are one publisher RSS/Atom feed, an arXiv subject feed, CISA's KEV catalog, and a bounded Hacker News feed. Discovered items can remain metadata-only until selected for full analysis. The work queue should absorb bursts and pause around real provider limits.

## Build in phases

| Phase | Outcome |
| --- | --- |
| Walking skeleton | Private capture, durable inbox, and a runnable worker path. |
| Useful MVP | Source-backed analysis, reviewed knowledge pages, search, a visible queue, and selected automatic sources. |
| Later, if usage warrants it | A verifier calibrated against my review decisions, learning and application prompts, agent retrieval, and additional capture surfaces. |

The MVP is split into small, demonstrable [GitHub issues](https://github.com/SrFlipFlop/Holocron/issues/1):

| Issue | User-visible slice |
| --- | --- |
| [#2](https://github.com/SrFlipFlop/Holocron/issues/2) | Capture a link into a durable private inbox. |
| [#3](https://github.com/SrFlipFlop/Holocron/issues/3) | Turn one captured item into a reviewable analysis; the first provider sign-in needs owner participation. |
| [#4](https://github.com/SrFlipFlop/Holocron/issues/4) | Review a cited topic-page change. |
| [#5](https://github.com/SrFlipFlop/Holocron/issues/5) | Pause and resume an analysis job. |
| [#6](https://github.com/SrFlipFlop/Holocron/issues/6) | Find a knowledge page with its evidence. |
| [#7](https://github.com/SrFlipFlop/Holocron/issues/7) | Discover one publisher RSS/Atom feed. |
| [#8](https://github.com/SrFlipFlop/Holocron/issues/8) | Discover one arXiv subject feed. |
| [#9](https://github.com/SrFlipFlop/Holocron/issues/9) | Discover CISA KEV changes. |
| [#10](https://github.com/SrFlipFlop/Holocron/issues/10) | Discover bounded Hacker News stories. |

## Working in this repo

Use `/grill-with-docs` to settle a product decision and update the docs, `/to-spec` to publish an agreed spec, and `/to-issues` to break it into verifiable slices. [AGENTS.md](AGENTS.md) tells coding agents where to find the issue-tracker and domain conventions. Each slice should include a user action, an observable result, and a repeatable read-back after restart where persistence matters. The [system design](docs/system-design.md) explains the durable queue, evidence checks, and review path.

The runtime, host, and AI route are still implementation choices. Local operation is sufficient for the first slice. ChatGPT Plus access needs a real account-level integration trial; an interactive subscription is not assumed to be API capacity. Deployment options, including Cloudflare and a Raspberry Pi, are [researched](docs/research/deployment.md) for a later decision.

## Project documents

- [Vision and phases](docs/vision.md)
- [Domain glossary](GLOSSARY.md)
- [System design](docs/system-design.md)
- [First-slice draft](docs/specs/0001-first-knowledge-slice.md)
- [Research notes](docs/research/)
- [Design grill](docs/grill.md)

The repository began as a cybersecurity news aggregation blueprint. Its original README remains available in Git history; the current direction is the reviewed, source-backed knowledge workflow above.

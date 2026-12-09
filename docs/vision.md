# Holocron: working product vision

Status: **proposal for discussion**, with the settled choices recorded in [the grill](grill.md). The [core service design](system-design.md) is the current focus. See the [original blueprint](../README.md) and the research notes in [`research/`](research/).

## The job to be done

Holocron helps one person turn a flood of AI, security, hacking, and economic information into **reusable, source-backed knowledge**. It first captures raw sources and reconciles them into a form that can be corrected and revisited. Later, the same knowledge supports learning, application suggestions, and access from other agents through a suitable retrieval or tool interface. A useful item should preserve its source and make three questions quick to answer:

1. **Should I spend time on this?** A short relevance judgment, with a reason and a way to dismiss it.
2. **What did I learn?** A source-grounded summary, key claims, uncertainty, and my own notes.
3. **What can I do with it?** A concrete application, experiment, or decision, with a way to revisit the outcome.

The system should learn from explicit feedback about what was useful. Its success is measured by useful decisions and retained knowledge, not the number of items collected or generated summaries.

## Product loop to test first

`Capture a URL or discover it in a small set of feeds → store source and text → detect duplicates → extract source-backed claims → update a revisable knowledge artifact → review/correct → retrieve for learning or application`

The loop must work when AI extraction fails: the original link, title, source, and user's note remain usable. AI output is a draft with traceable evidence, not a replacement for the source.

## Proposed phases

| Phase | Deliverable | Gate to continue |
| --- | --- | --- |
| 0. Walking skeleton | A private browser app that accepts a URL, stores a durable item, and lets the user find it again. A separate worker can claim and complete one stored job. | A restart or repeated capture neither loses nor double-processes the item. |
| 1. Useful MVP | Manual capture, including links found on X/LinkedIn, plus scheduled RSS/Atom, arXiv, CISA, and one bounded discovery source; continuous discovery into a durable inbox; quota-aware analysis by a worker; brief and detailed summaries plus bounded takeaways for processed items; source-backed knowledge pages with review/correction; a queue with duplicate handling, save/dismiss feedback, and mobile browser search. | Use it weekly on real reading for several weeks; useful knowledge accumulates with clear source lineage, and the queue stays manageable even when analysis pauses. |
| 2. Better discovery and verified automation | More sources, relevance tuning from feedback, portable export, and a verifier calibrated against your reviewed corrections. Consider automatic publication only for narrowly defined changes whose checks have earned trust. | New sources improve worthwhile-item yield; sampled automatic changes remain source-backed and correctable. |
| 3. Learning and use | Review prompts, questions that test understanding, spaced revisits if useful, suggestions for experiments or decisions, and a narrow retrieval/tool interface for other agents. | Revisit prompts lead to remembered or applied ideas; agent answers point back to sources. |
| 4. Extra surfaces and scale | Telegram/Discord capture or delivery, optional PWA/native client, social like/repost capture where authorized, stronger relationship views, additional providers and sources. | Add a surface only when a repeated workflow demands it. |

These are gates, not a commitment to implement every phase. Phase 1 can be cut further after the grill.

## Small, replaceable core

Start with one durable store and two independent loops: scheduled **discovery** and quota-aware **analysis**. Record a discovered item and its state before analysis, claim it with a lease, and make retries safe. Discovery must continue when a model provider is unavailable. Keep source fetching, text extraction, AI assessment, and delivery behind small interfaces, so their implementations can change after usage shows where the pressure is. A separate message broker, multiple databases, and a graph database are scale responses, not prerequisites for a personal MVP. The [core service design](system-design.md) details the behavior. Hosting remains open; [deployment research](research/deployment.md) and a [hybrid Pi/Cloudflare proposal](research/hybrid-pi-cloud.md) are available when that decision becomes useful.

```mermaid
flowchart LR
  Sources[Feeds and supported APIs] --> Discover[Scheduled discovery]
  Capture[Browser and mobile capture] --> Inbox[(Durable inbox and items)]
  Discover --> Inbox
  Inbox --> Worker[Quota-aware analysis worker]
  Worker -->|assessment and provenance| Inbox
  Inbox --> App[Private review and learning app]
  App -->|save, dismiss, notes, outcomes| Inbox
```

Use official subscription-backed agent tooling for analysis only where its documented automation behavior and usage terms permit it. The adapter needs bounded concurrency, pause/resume behavior, and a fallback for exhausted quota. Do not equate an interactive AI subscription with prepaid API capacity. For the owner's ChatGPT Plus plan, [the dedicated research](research/plus-worker-options.md) recommends testing the official Sign in with ChatGPT plan-usage preview first, then a small Codex CLI trial if unavailable. Both require account-level validation. Google AI Pro's consumer Antigravity access is unsuitable as Holocron's independent worker backend under the [provider clarification](https://discuss.ai.google.dev/t/clarification-on-subscription-based-agy-p-integration-with-a-local-multi-agent-framework/196472).

Initial source candidates and their official access routes are compared in [source research](research/sources.md). The [local architecture note](research/local-architecture.md) details source cursors, bounded polling, SQLite job leases, and stack trade-offs. Source selection and the implementation language remain open decisions.

The system must buffer discoveries and manual captures independently of inference. The exact host and the desired availability during local downtime remain for later design.

Candidate records: `Source`, `Item`, `Assessment`, `UserDecision`, `Note`, and later `Relationship` and `Review`; see the [working glossary](../GLOSSARY.md) for product terms. Store canonical source URL, original URL, capture time, publication time when known, content hash, provenance, and assessment version. Record the model and prompt version behind generated text so summaries can be re-run and compared.

For other agents, start with a small search/read API that returns source-linked passages or knowledge entries. RAG describes how an agent retrieves that evidence before answering; MCP is one possible protocol for exposing the same search/read operations to compatible agents. Neither requires a graph database. Choose the protocol only after the retrieval behavior works in Holocron itself.

## Autonomous development hypothesis

Each small feature should start with a user-observable behavior and a clear completion check. The implementation loop is: write an example and acceptance criteria; make a narrow change; run automated checks; exercise the real workflow; inspect the result; update the docs. For AI outputs, use a small set of real source examples and evaluate source fidelity, relevance, and usefulness with explicit human review before treating an automated score as trustworthy. Preserve failure examples as regression fixtures.

Agent autonomy depends on the quality of the checks and the reversibility of actions. The system can propose, implement, test, and report a change independently when tests cover the behavior. Product judgments such as whether a summary is useful still need your feedback until examples make those judgments reproducible.

Once the first app exists, give coding agents a **project-local verification guide**: exact startup and readiness commands, isolated test data, each user-visible flow, the action to perform, the state to inspect afterward, and where to keep evidence. Keep that guide current as features change. This is the practical form of [Poteto/pstack's verification approach](research/verification.md), and complements [Pocock's spec → small slice → test → review workflow](research/matt-pocock.md). A passing typecheck or an agent's report alone cannot verify a working user flow.

## Design tree for the grill

The first decisions are product scope and constraints. Their answers determine the later technology choices.

1. **First user and privacy:** settled as a private personal tool; remote storage policy is still open.
2. **First habit:** settled as manual capture plus scheduled discovery; first source set is still open.
3. **First payoff:** settled as turning raw sources into reusable knowledge; the form of the first knowledge artifact needs a decision.
4. **Operating constraint:** hosting is deferred. ChatGPT Plus and Google AI Pro are available, subject to their documented integration boundaries.
5. **Source boundary:** initial automatic sources selected provisionally; X/LinkedIn links are captured manually, with like/repost automation researched for later.
6. **Learning goal:** Go is no longer a requirement. Bend 2 is the language the owner meant; choose the stack after defining deployment and verification needs.

Once these are settled, decide the exact MVP slice, evaluation examples, data portability, hosting, identity, model provider, and chat integrations.

## Open evidence and risks

- [Research notes](research/) have refined the interpretation of Matt Pocock's methods, the “Poteto” verification idea, and what the Karpathy wiki actually demonstrates.
- Free hosting limits and AI pricing change. Deployment must be chosen against current first-party documentation and real expected usage.
- Extracting and summarizing copyrighted or private source content needs a conservative source policy. Linking and quoting minimally are safer defaults.
- A graph is useful only when relationships answer a real question. Begin with explicit links and inspect whether a graph view improves retrieval or application.
- [Karpathy's LLM Wiki](research/landscape.md) is a proposal for maintaining linked knowledge pages from source material, not a finished product. Source-backed topic pages are a candidate for Holocron's first knowledge artifact; a graph database is a separate choice.
- Automatic X like/repost capture appears possible through a paid official API; LinkedIn does not document a generally available personal like/save trigger. The [social capture note](research/social-capture-triggers.md) makes user-initiated URL sharing the first route for both.

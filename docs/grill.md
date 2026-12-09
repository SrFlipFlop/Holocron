# Holocron design grill

Status: **Core workflow discussion**. This file records the decisions as they are made. The [working vision](vision.md) is a proposal; research lives in [`research/`](research/).

## Decision tree

```text
First user and privacy ─────┬─> identity and access
                            └─> storage and source policy
First daily/weekly habit ───┬─> MVP capture and feed slice
                            └─> review queue design
First payoff ───────────────┬─> success measure and examples
                            └─> briefing, learning, application flow
Budget and machine ────────┬─> hosting and backup plan
                            └─> inference provider and limits
First source boundary ────────> connectors and extraction scope
Go learning goal ─────────────> implementation stack and verification harness
```

## Round 1: choices needed from the project owner

| # | Decision | Working recommendation | State |
| --- | --- | --- | --- |
| 1 | Is Holocron initially a private tool for one user? | Yes. | **Settled:** private personal use. |
| 2 | Should the MVP combine manual URL capture with two or three curated RSS/Atom feeds? | Yes. | **Settled:** both; research broader programmatic/social sources. |
| 3 | What is the first payoff: filtering, learning, or applying ideas? | Turn raw information into reusable knowledge first. | **Settled:** ingest raw information and turn it into knowledge; learning, application suggestions, and agent access build on that foundation. |
| 4 | Is local hosting acceptable for the first version? | Yes. | **Settled:** local MVP; continuously gather into durable storage and process with a worker. |
| 5 | Is zero recurring spend a hard MVP limit? | No artificial cost constraint now. | **Settled:** use existing AI subscriptions for agentic analysis where officially supported. |
| 6 | Must sources extend beyond public links and RSS? | Start with selected RSS, arXiv, CISA, and a bounded HN/GitHub source; add manual X/LinkedIn link capture. | **Settled:** yes; a future like/repost capture on X or LinkedIn is a research topic. |
| 7 | Is learning Go still a goal? | No. | **Settled:** choose the implementation language for convenience, safety, and deployment. |

### Example for decision 3

Suppose three sources publish articles on a new attack technique. The **filtering** result is one queue entry explaining why it is worth attention, with links to all three sources. The **learning** result is a short explanation plus a question you answer without looking. The **application** result is a concrete experiment, such as checking a detection rule against a safe sample, with a place to record what happened. All three can exist in the MVP; the decision is which one must work exceptionally well before expanding scope.

### New operating requirement

Source discovery should continue on a schedule even while AI processing is paused or its quota is exhausted. A durable inbox holds each discovered item and its processing state. A separate worker claims jobs, applies the available subscription-backed agent or other provider if permitted, records the result and cost/quota signals, and retries safely. The exact subscription integration and its usage restrictions are under research; a personal chat subscription must not be assumed to provide an API allowance.

**New constraints (second reply):** the owner has ChatGPT Plus (USD 20) and Google AI Pro; the primary computer cannot be assumed always on, but a home Raspberry Pi is available. The user wants private browser/mobile access and cloud continuity if practical. “Bend 2” means the [Bend language](https://github.com/bendlang/bend), not Bun. The [hybrid hosting](research/hybrid-pi-cloud.md), [plan integration](research/plus-worker-options.md), and [social capture](research/social-capture-triggers.md) notes now inform the next decisions.

After the remaining product decisions: define the exact first vertical slice, checkable success examples, deployment and provider choice, then record consequential choices as ADRs before implementation.

## Next frontier after source and subscription research

The [source comparison](research/sources.md) and [subscription-worker note](research/subscription-workers.md) resolve the factual research needed for the next choices. The owner still needs to decide:

1. **Knowledge artifact:** Should each source remain preserved, with AI-drafted claims merged into a small, revisable topic page that cites those sources? Recommendation: yes, starting with one narrow topic and human review.
2. **Availability:** Should the private capture/review app and durable inbox live online in one Cloudflare Worker + D1, while the Pi handles analysis when available? Recommendation: yes; this keeps intake alive during Pi downtime.
3. **Pi facts:** Can the Raspberry Pi stay on most of the time? Which model, OS, and storage does it have? This determines how much it should process locally.
4. **Provider data boundary:** May public source text and generated knowledge pages be sent to an AI provider? Recommendation: yes for public source text, with private notes off by default until the owner opts in.
5. **Fallback:** If Plus plan-usage preview is unavailable or exhausted, should a separately billed API run within an explicit cap? Recommendation: trial Plus first, measure cost and quality, then enable a capped API fallback by explicit choice; keep queued jobs during the trial.

After those answers: choose the first vertical slice and runtime. Bend 2 is a possible narrow proof experiment, but its own README lists missing TLS, HTTP, JSON, regex, and a test framework, making it a poor first host for this web/ingest service. [Bend limitations](https://github.com/bendlang/bend#limitations).

## Latest answers

| Question | Decision |
| --- | --- |
| Knowledge artifact | **Settled:** preserve original source items; draft revisable topic/knowledge pages whose claims cite those sources. |
| Cloudflare inbox and review UI | **Open for detailed review:** no hosting shape chosen. |
| Raspberry Pi / uptime | **Deferred:** deployment is an example, not the current design focus. Prefer a free online service if it fits; Pi is a fallback. |
| Provider data | **Settled:** public source text may be sent for analysis; private notes stay out of provider requests by default. |
| Plus quota and fallback | **Direction settled:** buffer bursts of captures, then process accumulated jobs during otherwise idle subscription windows. Exact adapter and quota behavior still need a small real trial. |

**Current focus:** define the source → claim → knowledge-page pipeline, the buffer and scheduler, human review, and observable checks. Revisit hosting only after the core flow is concrete.

## Core-service frontier

The [system design hypothesis](system-design.md) makes four independent product choices concrete:

1. **Review policy:** Should every AI-drafted change to a knowledge page await your approval in the MVP? Recommendation: yes initially; collect correction examples before considering automatic publication.
2. **Source retention:** Should Holocron keep the original URL and metadata for every item, plus full text or supporting excerpts when access rules permit? Recommendation: yes; version revisions and make deletion possible.
3. **First trial corpus:** Which narrow topic and three to five sources should provide the first real weekly workload? A cybersecurity advisory topic or a specific AI research theme would be easier to evaluate than all interests at once.
4. **Freshness:** Is overnight processing acceptable for manually captured links, with feed discoveries allowed to wait longer when quota is exhausted? Recommendation: yes, with a visible queue and manual priority override.

## Latest core-service answers

| Decision | Owner's direction |
| --- | --- |
| Review and trust | **MVP:** owner reviews AI-drafted page changes. **Later:** a verification service should check proposals and earn enough trust to automate suitable changes, drawing inspiration from Lauren Tan/poteto's evidence-driven verification. |
| Retention | Keep source identity and metadata; for processed items keep at least a brief summary, a detailed summary, and perhaps top five or ten takeaways. Full source text may be useful when permitted, but volume and selectivity need a policy. |
| Initial corpus and topic routing | Start with AI and security blogs/posts the owner chooses because they are interesting. The analysis process proposes topics and routes claims to the appropriate knowledge page, creating a new topic only when justified. |
| Freshness | Overnight processing of manual captures is acceptable. The durable buffer can spread inference work across available subscription windows. |

The next design questions concern **what a verification result actually proves**, **when to publish automatically**, **how to prevent topic sprawl or wrong merges**, and **which outputs every captured item must receive**. See the [core service design](system-design.md); hosting remains deferred.

## Proposed verification policy

The [verification research](research/knowledge-verification.md) separates three checks: the cited passage exists; it actually supports the proposed claim; the publisher's claim is credible and current. The MVP can automate the first and screen the second, while the owner approves page changes. After collecting owner-reviewed examples, a separate verifier can be measured on false acceptance, missed contradictions, and source/claim classes before any low-risk auto-publication. Another model agreeing with the generator is insufficient evidence by itself.

The [retention research](research/retention-policy.md) supports a small record for every discovery and a deeper record for items chosen for processing. This matches the owner's request: every **processed** item receives brief and detailed summaries and a bounded set of takeaways; not every headline in a feed must consume inference.

## Next frontier: MVP behavior

1. **Processing priority — settled:** every manually captured link receives full analysis; feed discoveries are filtered for relevance and novelty first.
2. **Topic changes — settled:** the analyst proposes an existing topic or a new page; the owner reviews new topics and page edits in the MVP. Later, an evidence-based trust policy may allow suitable changes to publish automatically.
3. **Verification scope — settled:** source/version and protected-edit checks belong in the MVP; page changes still need owner approval. Owner corrections become examples for a later semantic verifier and automatic approval policy. See below.

### Concrete verification example

An advisory says “versions **1.0–1.4** are affected.” The analyst drafts a knowledge-page change saying “versions **1.0–1.5** are affected” and attaches the real advisory URL. A citation **exists**, yet the source does **not support** the extra version. The first version should store the specific cited passage, check that it really belongs to the saved source version, and show the proposed change to the owner. The owner corrects `1.5` to `1.4`; that correction becomes a future verification example. A later semantic verifier can compare new claims with source passages and flag or reject this kind of mismatch. Only after measured success on owner-reviewed examples should it approve a low-risk class of changes without the owner.

A second check is simpler: if a new draft deletes a sentence the owner wrote, the system can detect and block that page change mechanically, before any model judges the content.

**Rephrased decision — agreed:** the MVP includes mechanical checks and owner approval for page edits. Corrections become evidence for the later semantic verifier and automatic approval policy.

The core behavior is now specific enough for the [first vertical-slice spec](specs/0001-first-knowledge-slice.md). Hosting and subscription adapter details remain open until implementation planning.

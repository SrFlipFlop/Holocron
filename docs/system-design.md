# Holocron core service: design hypothesis

Status: **for the next grill round**. This describes behavior and invariants without choosing a runtime or host. The owner has agreed that original [source items](../GLOSSARY.md) remain available and that Holocron drafts revisable knowledge pages with source-linked claims.

## The continuous loop

```mermaid
flowchart LR
  Manual[Manual link] --> Accept[Accept capture]
  Feeds[Registered feeds and APIs] --> Discover[Scheduled discovery]
  Discover --> Accept
  Accept --> Items[(Source items)]
  Items --> Buffer[(Durable work buffer)]
  Buffer --> Prepare[Fetch and extract]
  Prepare --> Analyse[Quota-aware inference]
  Analyse --> Digest[Brief and detailed summary; takeaways]
  Digest --> Route[Propose topics]
  Route --> Propose[Claims and page change]
  Propose --> Verify[Check evidence and consistency]
  Verify --> Review[Review or auto-apply policy]
  Review --> Pages[(Knowledge pages)]
  Pages --> Find[Search and read]
  Find --> Learn[Learning and applications later]
  Find --> Agent[Agent retrieval later]
```

### A concrete example

1. A selected feed and a manually submitted X link both point to articles about the same new attack. Holocron records both original URLs, publisher identities, capture paths, timestamps, and text or permitted excerpts. The capture is acknowledged once the record is durable, before any AI call.
2. It recognizes that the two URLs describe the same event, but retains **two source items**. Repeated submission of the *same* URL is idempotent. A revised advisory becomes a new version of its source item, not an invisible overwrite.
3. Each processed source item gets metadata, a brief summary, a detailed summary, and a small set of takeaways. The processor proposes: “Technique T affects product P under condition C,” cites the supporting passages, and flags any disagreement about affected versions. It assigns the item to an existing topic or proposes a new one.
4. It proposes a change to the **Technique T** knowledge page. The page shows what is known, what remains disputed, when the evidence was observed, and links back to both sources. An independent verification pass checks that the proposed claims have evidence, the source was represented faithfully, and prior human corrections are preserved. In the MVP, the owner approves or corrects the change.
5. A future search or agent request can retrieve the page **with its supporting source items**. A later learning prompt or application suggestion starts from that same evidence.

This example tests “raw information → knowledge”: a pile of article summaries alone is not the final artifact.

## Processing and retention tiers

Separate **discovered**, **captured**, and **processed** items. Discovery records identity and metadata without committing to expensive full analysis. A manual capture signals interest and receives priority. A selected feed item may be promoted for processing based on source, topic, novelty, and the owner's prior feedback. Each **processed** item receives the same minimum useful output: source metadata, a brief summary, a detailed summary, a bounded list of important takeaways, proposed topics, and evidence links. “Top five or ten” is a display cap, not a requirement to invent ten points from a thin source.

Keep the original URL and provenance for every item. Store supporting excerpts and, where permitted and useful, extracted full text so claims remain auditable if a publisher changes its page. Do not equate retention of metadata with permission to archive or republish full content. Store processing version and generated output separately so a source revision or improved model can be reprocessed without erasing prior evidence. The [retention research](research/retention-policy.md) will refine this policy.

## Earning trust in page changes

The MVP publishes no model-drafted page change without the owner's review. The later verifier should be a separate module that produces **findings and evidence**, not a self-declared confidence score:

1. **Mechanical checks:** the cited source version and passage exist; the proposed page diff is well formed; no human-authored text or older evidence is silently removed; the same item has not already been applied.
2. **Evidence-relative checks:** split the change into small claims, compare each with its cited passages and relevant counterevidence, and classify it as supported, contradicted, or insufficient. A separate model can help screen these, but agreement between models is not independent proof.
3. **Source appraisal:** distinguish “this source reports X” from “X is true.” Conflicting reports, stale advisories, changed versions, and high-consequence security claims require review even when the passage supports the wording.
4. **Calibration:** compare verifier findings against the owner's accepted, corrected, and rejected proposals in a held-out corpus. Only later consider automatic publication for a narrowly defined low-risk class with a low observed false-acceptance rate, audit samples, and immediate rollback. Recheck after changing source type, prompt, or model.

This borrows the **observable evidence** principle from Poteto's software verification. The verification claim is narrower for knowledge: a test can prove that the pipeline followed its rules for an example; a cited passage and another model's agreement cannot prove the publisher is right or the synthesis is useful. See the [knowledge-verification research](research/knowledge-verification.md).

## Durable work and subscription windows

Discovery and manual capture are independent of inference. A burst of 50 links can create 50 prepared or unprepared jobs without immediately invoking a model. A worker claims a bounded number only when its chosen inference route is eligible. Processing can continue at night, but the scheduler responds to **actual** availability and owner-set limits; it does not assume a five-hour reset means a fixed number of jobs.

Proposed states: `captured → prepared → waiting_for_inference → analysing → proposed → reviewed/applied`, with `retry_at`, `needs_owner_action`, and `failed` branches. Each stage records attempts and a versioned result. The work buffer survives a process restart and a provider pause. A lease prevents two workers from committing the same stage concurrently; idempotency prevents duplicate final records. An external model call can still be repeated after a crash, so “exactly once” inference and zero duplicate usage are not promises.

**Scheduling policy to test:** bound input size and concurrency to one at first; reserve part of the subscription for the owner's interactive use; prefer older and explicitly user-captured items over bulk-feed items; apply a daily job cap; pause on usage/auth errors and store the provider's reset time if one is supplied. When no reliable usage signal exists, use a conservative local estimate and trust actual limit responses. Show queue age, attempted/completed counts, pause reason, and next eligible time. The owner can raise/lower priority, pause, or replay a job. Inference retries never discard the source item.

The [Plus research](research/plus-worker-options.md) identifies two possible OpenAI routes that require an account-level trial. A subscription is not an unlimited API allocation, and Google's consumer Antigravity route is not an approved independent worker backend. The buffer remains useful whichever provider adapter is ultimately chosen.

## Modules and their interfaces

| Module | Small interface the rest of Holocron needs | Behavior hidden inside |
| --- | --- | --- |
| Source intake | `accept(source event or user capture) → item identity` | Validate input, preserve provenance, normalize identity, make duplicate submission safe, create durable work. |
| Work manager | `claim(capacity) → jobs`; `complete/fail(job, result)` | Leases, retry timing, priority, provider pauses, idempotent completion, backlog visibility. |
| Knowledge compiler | `propose(item evidence, current page) → cited page change` | Claim extraction, topic matching, conflict detection, versioning, protection of human edits. |
| Verifier | `check(proposal, cited evidence, current page) → findings` | Evidence coverage, unsupported or contradictory claims, source revisions, protected human edits, and a record of what was actually checked. |
| Review and publication | `decide(proposal, decision) → page version` | Accept/correct/reject, audit trail, rollback, publication policy. |
| Retrieval | `search(query) → source-linked results`; `read(id) → page plus evidence` | Text/metadata indexing and source expansion. Later an MCP adapter may expose the same behavior to other agents. |

Implement these as parts of one deployable application first. Introduce a source or model **adapter** only when a second real integration requires that seam; keep the rest of the system unaware of feed-specific IDs or provider-specific quota messages. The important interface facts are the invariants and error modes, not just method names.

## Invariants that enable verification

1. A successful capture returns an ID whose original URL and provenance can be read back after restart.
2. Repeating the same source event does not create another source item or duplicate assessment. Two independent reports of one event remain distinguishable.
3. Every nontrivial generated claim points to source evidence. A claim with missing support is withheld from a published page or visibly marked for review.
4. Conflicting source claims remain visible; a newer item cannot silently erase older evidence or a human correction.
5. Quota exhaustion or worker downtime changes **when** a job runs, not whether the captured item exists.
6. A knowledge page and its previous versions can be read back with source links. Deleting or correcting a source item triggers a deliberate review of claims that depend on it.
7. A verifier records the evidence and checks it performed. A pass cannot claim to prove a summary useful or a source itself truthful; those remain separate judgments.

For agentic development, start with a small fixture corpus: one duplicate URL, two reports about one event, one revised advisory, one contradictory claim, and one user-corrected page. The project-local verification guide should launch an isolated instance, submit these through real capture/discovery paths, pause inference, resume it, inspect proposed page changes in the UI, and read back durable state. A live-model quality check uses the same sources and asks a human whether the claims are faithful and the page is useful; automated checks can detect missing citations and broken transitions but cannot decide usefulness alone. See [Poteto verification research](research/verification.md) and [Pocock workflow research](research/matt-pocock.md).

## Product choices still open

- When the verifier has a track record against owner-reviewed examples, which low-risk page changes may it publish without asking the owner?
- How should the system choose between an existing topic and a new one, and how should wrong topic assignments be corrected?
- Should a captured item's original full text be archived where permitted, or should Holocron retain only URL, metadata, excerpts, and extracted claims?
- What should be retained for low-interest discovered items that are never fully processed?
- What maximum backlog age feels acceptable before the system is no longer useful?

Hosting, runtime, and the precise AI adapter follow these behavior choices. The [hybrid deployment note](research/hybrid-pi-cloud.md) remains a candidate, not a decision.

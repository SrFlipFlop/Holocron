# Holocron service design

Status: product-aligned design, 2026-12-11. See [decisions](grill.md), [vision](vision.md), [glossary](../GLOSSARY.md) and the [next ingestion spec](specs/0002-ingestion-and-source-understanding.md). This document describes intended behavior; it is not a claim that every module exists.

## First slice: build the source library

```text
Capture URL or source text
  → persist capture and discovery context
  → resolve source or request owner input
  → acquire bounded readable content and record coverage
  → queue source analysis
  → generate source-specific explanations and evidence
  → read/search the source library
```

Manual captures signal interest. Preserve source identities separately from discovery paths: two social posts linking to one article produce two capture contexts and one underlying source item. A post's own commentary remains attributed to the post. An inaccessible post yields an actionable blocked capture, not invented content or a forever-waiting job. Safe link resolution validates every hop and observes publisher access boundaries; direct-link/text fallback remains available.

A processed source exposes metadata, acquired content, brief and detailed summaries, typed takeaways and source-backed claims. Partial or abstract-only acquisition is visible before interpreting its output. Personal notes stay separate from source text and are excluded from model requests by default. Supplied source text has an explicit analysis boundary. Source analysis is readable without reviewing or publishing a knowledge-page proposal.

## Shared processing and usage

Work is durable before processing. Capture intake is independent of model availability. Claim bounded sequential work with leases, retain stage results, prioritize explicit owner requests, and make committed results idempotent. A crash can repeat an external call; do not promise exactly-once token consumption.

Allowed hours use an explicit timezone. Manual process-now can bypass hours but still respects access, authentication, provider backoff and concurrency limits. A pause prevents new admissions while active work may finish. Local execution requires the host/app to be running; restart resumes durable work, not an imaginary always-on service.

One task history and usage model supports ingestion/analysis now and future compilation, recommendation and teaching work. Record task type, source association where applicable, provider/model, timing, outcome, attempts and available usage signals. Preserve failed attempts that consumed usage. Label measurements, estimates and unavailable data; do not infer an exact balance from completed jobs. Provider-reported resets drive eligibility where available; unknown capacity and authentication failures have explicit states. Never silently enable a paid fallback.

The private Processing & usage view explains current work, queue age, waiting reasons, next eligibility and observed consumption by task/provider/time. Optional caps are workload controls, not simulated provider balances. Scheduling and accounting share existing durable work rather than creating an unrelated queue per future feature.

## Persistence and portable views

SQLite is the authoritative store for source items, immutable retained versions/passages, analyses, typed takeaways, evidence-linked claims, reviews and processing history. The model's validated JSON is stored as structured records. Markdown/HTML comparison documents are derived reading views; they do not replace the database.

For future interoperability, use versioned JSON exports that preserve stable identifiers, provenance and relationships, with Markdown exports for reading and personal-note tools. General export/import is future work; the current comparison files are acceptance artifacts. Maintain one authoritative record of edits and decisions instead of independently editing database and exported copies.

The current application commits one analysis per retained source version. A future explicit regeneration workflow should introduce analysis revisions before retaining multiple depths or prompt results for the same source version, preserving earlier evidence and owner corrections. Richer typed relationships and learning feedback/progress should link to those records. These are future capabilities, not claims about the ingestion implementation.

## Later: compile the wiki

Source items contribute to revisable topic knowledge. Automatically organize clearly attributed generated material; protect owner notes, corrections and decisions. Existing published knowledge and legacy review records remain intact. Define any migration of publication policy in the compilation slice.

Relationships distinguish topic membership, source-supported links and suggested connections/applications. Each inspectable relationship retains meaning, direction, origin and supporting evidence when asserted. A useful graph answers a question; visual proximity alone does not establish a relationship. Users and MCP clients navigate the same knowledge and evidence.

Future consultation retrieves wiki/source evidence for answers. Recommendations use interests, projects, questions, editable ratings and feedback. The teacher builds learning experiences from that knowledge. These are separate specs, not additional requirements for ingestion.

## Verification

Prefer the actual private browser/HTTP app and background worker against an isolated database, substituting only external website/provider and time boundaries where needed for deterministic examples. Verify persistence through restart, safe acquisition, duplicate provenance, inaccessible-source recovery, source analysis, schedule/limit waits and truthful usage displays. Exercise one bounded real-source/model trial only with explicit authorization; tests prove workflow behavior, not source truth or owner usefulness. Preserve source/version and protected-edit checks from the first implementation.

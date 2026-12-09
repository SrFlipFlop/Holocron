# First vertical slice: source to reviewed knowledge

Status: **agreed first slice** within the [MVP spec issue](https://github.com/SrFlipFlop/Holocron/issues/1). This slice implements the first complete user-visible path through the [core service design](../system-design.md). It does not choose a programming language, host, or AI provider. Product terms are in the [glossary](../../GLOSSARY.md).

## Goal

The owner submits one interesting public AI or security blog/post URL. Holocron preserves it, processes it when inference is available, produces source-specific summaries and takeaways, proposes a topic and a cited change to a knowledge page, and lets the owner approve or correct that change. The approved page can be found and read with its supporting source item.

The slice should be useful with a small real corpus and verifiable through the same path the owner uses. It creates examples for future trust calibration without granting automatic publication yet.

## User path

1. **Capture:** submit a URL and optional private note. Holocron immediately returns a durable item ID and shows its current processing state. Repeating the same capture returns the same item, while preserving any distinct capture context.
2. **Prepare:** fetch the permitted page, record source URL, title, publisher, observed time, publication time when available, content fingerprint, and an extraction version. The original URL and note remain available if fetching fails. Source text is treated as untrusted input.
3. **Buffer:** create a durable job. Manual captures take priority. Processing may wait overnight, pause when the chosen inference route is unavailable, and resume without losing the item or duplicating a committed result.
4. **Analyse:** produce a brief summary, a detailed summary, and up to five nonredundant takeaways. Propose topic assignment, each substantive claim with a pointer to a retained supporting passage, and a draft change to one knowledge page. The draft identifies uncertainty and conflicting evidence when present.
5. **Check:** verify that the cited item version and passages exist, that the draft does not erase a human correction or prior source evidence, and that this item/version has not already been applied. A separate semantic check may flag unsupported claims, but its verdict does not approve the page.
6. **Review:** the owner sees the source item, both summaries, takeaways, topic proposal, cited page change, and check findings. They can accept, edit, reject, or defer the change. A correction is saved as a reviewed example for future verifier evaluation.
7. **Read back:** the published knowledge page shows its current text, source links, claim evidence, and prior version. Search by topic or source title finds it.

## Invariants

- A captured URL and its provenance survive restart, model failure, and a quota pause.
- The same URL submitted twice does not trigger two committed analyses. Two independent publishers covering the same event remain separate source items.
- Every claim proposed for a page points to a saved source version and passage. A missing passage is shown as unverifiable and cannot be published as a supported claim.
- A model draft cannot silently overwrite a sentence written or corrected by the owner. A new source revision cannot erase the prior cited version.
- The brief and detailed summaries belong to the source item; the knowledge page synthesizes across items and remains revisable.
- A check records what it examined and its result. A passing mechanical check does not claim the publisher is correct or the page useful.

## Observable acceptance examples

| Example | Action and result to inspect |
| --- | --- |
| Happy path | Submit a real permitted blog URL; wait for processing; inspect both summaries, takeaways, cited page proposal; approve it; search and open the page with source links. |
| Duplicate | Submit the same URL again; inspect one item ID and one committed analysis, with both capture events retained as context. |
| Pause and resume | Stop the worker or simulate a provider limit after capture; the item remains visible as waiting; restart/resume; one final result appears. |
| Unsupported version | A fixture source says versions `1.0–1.4`; a proposed claim says `1.0–1.5`; the claim is shown for correction and the cited passage can be opened. The owner corrects it, and that correction is retained. |
| Protected edit | The owner edits a page sentence; a later draft attempts to remove it; the change is flagged and cannot silently replace the owner's text. |
| Revised or conflicting source | A later source version or second publisher disagrees; prior evidence remains readable and the new proposal identifies the disagreement. |

The verification guide for coding agents will launch an isolated instance, drive these paths through the real UI and worker, read back stored state, and retain evidence of actions and outcomes. A fixed model-output fixture makes state-transition checks reproducible; at least one real model run on owner-selected material is needed before calling the product path useful. The owner judges source fidelity and usefulness on that small corpus. See [verification research](../research/knowledge-verification.md).

## Follow-on slices

After this path works: add a selected RSS/Atom source; automatically discover items into the same buffer; filter feed items before full processing; then add more source adapters and evaluate retrieval for learning or other agents. The trust service first accumulates reviewed cases, then evaluates a separate semantic verifier and only later considers automatic publication for a narrow, measured class of changes.

Hosting, exact source retention rights, subscription eligibility, and runtime are implementation decisions to resolve against the first real sources and account test. The [vision](../vision.md) and [research notes](../research/) retain the alternatives.

# Holocron: personal knowledge and learning

Status: agreed direction, 2026-12-11. Decisions live in [the grill](grill.md). The next deliverable is the [ingestion and source-understanding slice](specs/0002-ingestion-and-source-understanding.md).

Holocron helps one person turn more information than they can consume into knowledge they can consult, connect, learn and apply. The owner chooses material; Holocron reduces the work of processing and organizing it. The eventual payoff is a useful selection whenever the owner returns and source-backed consultation through the website or a local LLM using MCP.

## The library metaphor

- **Curator:** accepts the owner's choices and later selects worthwhile discoveries using interests, projects, goals and questions.
- **Librarian:** acquires and understands sources, preserves provenance, connects related material and maintains topic knowledge.
- **Teacher:** helps the owner understand and apply ideas through explanations, questions, exercises, revisits and eventually audio/video.

These roles describe product responsibilities, not a requirement for separate autonomous agents or services.

## From source library to knowledge wiki

A source item keeps the identity, acquired content and source-specific explanation of one paper, article or substantive post. A knowledge page synthesizes a subject across sources, retaining agreements, disagreements and supporting evidence. The source library and wiki are complementary.

The map exposes meaningful relationships: topic membership, source-supported relationships and suggested applications or connections. Both users and agents should be able to inspect why a connection exists. A shared relationship model matters first; a graph database, Obsidian dependency or particular export format has not been selected.

Social posts are the main discovery doorway. Usually they introduce a linked article or paper; sometimes they are the source. Keep that distinction and attribution visible. When access fails, preserve the capture and offer a direct-source URL or pasted text.

## Attention and learning

Future recommendations explain why an item matters to the owner's interests and whether reading the original adds value. A global average opens into editable quality, novelty, alignment and usefulness ratings; corrections are retained for calibration. Novelty to the library is distinct from an unsupported claim of worldwide originality.

A roughly 15-minute selection fits the owner's next visit, with deeper exploration available. Returning after several days refreshes the selection instead of creating overdue work. Exploring, understanding and applying are distinct owner-controlled progress states. Rich learning belongs to the teacher slice.

## Delivery

| Slice | Useful outcome |
| --- | --- |
| Ingestion and understanding | Submit selected sources and return to readable retained content, summaries, takeaways, evidence and clear processing/usage status. |
| Wiki compilation | Automatically maintain clearly attributed cross-source topic knowledge while protecting owner contributions. |
| Consultation and exploration | Navigate meaningful relationships, search knowledge and consult it through MCP. |
| Recommendations | Receive manageable interest-aware selections and calibrate ratings with feedback. |
| Teacher | Understand, remember and apply ideas through guided learning. |

The [first implementation](specs/0001-first-knowledge-slice.md) delivered capture, worker, analysis, review and durable knowledge-page foundations. It did not deliver this full product. Preserve and improve useful code against the next slice's acceptance examples.

## Operation

Run privately and locally first. Captures and work survive processing pauses, provider limits and restarts. Configure background hours, process selected work now, and optionally cap workload. Shared Processing & usage shows task history, queue reasons and provider/model consumption across current and future task types, distinguishing reported usage, estimates and unavailable information.

Provider automation support, eligibility and observable capacity require verification for each route. Development with Codex and Antigravity is separate from application inference. Existing subscriptions do not imply an unlimited or interchangeable API pool. Always-on hosting and additional analysis providers follow evidence from local use; no paid fallback is assumed.

Success means useful understanding and applications with a manageable attention burden, not more generated summaries or approval chores.

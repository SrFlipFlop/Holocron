# Holocron product decisions

Status: agreed product direction, 2026-12-11. This realignment supersedes the earlier requirement to make reviewing every page proposal the main product workflow. Existing implementation and trial evidence remain historical records. The [vision](vision.md) defines the destination; the [ingestion spec](specs/0002-ingestion-and-source-understanding.md) defines the next slice.

## Settled decisions

| Area | Owner decision |
| --- | --- |
| Purpose | Turn an unmanageable stream of material into reusable knowledge, useful recommendations and learning. Preserve the owner's active role in understanding and applying it. |
| Metaphor | The curator selects what enters the library; the librarian understands and organizes it; the teacher helps the owner learn and apply it. |
| First corpus | Material already selected into the owner's TODO collection. Manual captures already signal interest; interest filtering must not silently discard them. |
| Social intake | X/LinkedIn posts usually introduce an underlying article or paper, but occasionally contain the substantive material themselves. Preserve discovery context and distinguish post commentary from the linked source. |
| Link resolution | Process a clear accessible underlying source automatically; ask when several plausible targets exist. Repeated discovery paths retain provenance without duplicate source analysis. |
| Access failure | Save the capture, explain the blocker immediately when known, and offer direct-source URL or pasted-text recovery. A stored URL does not imply its content was acquired. |
| Source output | Readable retained content, brief and detailed summaries, typed takeaways selected for their value without a fixed count and supporting evidence. Source understanding comes before richer cross-source wiki compilation. |
| Organization | Automatic organization and clearly attributed AI drafts should reduce the owner's workload. Human corrections and personal notes remain distinct and protected. |
| Wiki and map | Preserve source items and build revisable topic knowledge later. The map and agents navigate the same underlying relationships. |
| Relationship meaning | Distinguish topic membership, source-supported relationships, and suggested connections/applications; expose explanation, evidence and origin. |
| Interests | Dedicated projects, interests, learning goals and ongoing questions guide future recommendations. |
| Ratings | Overall arithmetic average with expandable quality, novelty, alignment and usefulness dimensions; click/tap as well as hover. Preserve initial generated assessments and owner edits for calibration. Missing dimensions remain unknown; do not treat them as zero. |
| Learning habit | A configurable roughly 15-minute selection whenever the owner returns. No overdue daily obligations or broken streaks. Refresh relevance after an absence. |
| Progress and teacher | Explored, understood and applied are distinct owner-controlled states. Rich progress, tests, explanations, exercises, audio and video belong to later learning slices. |
| Agent access | MCP search/read access is an intended product surface. A local LLM can consult the same knowledge and evidence as the website; MCP is a later slice. |
| Operating model | Private local MVP. Background work runs while the host/app is available. Always-on or free hosting is a later deployment decision. |
| Scheduling | Configurable allowed hours, manual process-now, optional workload caps, durable queue and visible next eligible attempt. Small normal volume must remain easy; backlog imports must also work. |
| Shared consumption | One Processing & usage view accounts for work across task types. Show task/provider/model/time, outcomes and available usage signals. Future compilation, recommendations and learning share accounting. |
| Honest capacity | Distinguish provider-reported usage, estimates and unavailable data. Completed-job counts are not remaining-token balances; do not assume fixed five-hour reset or cross-provider interchangeability. |
| Provider boundary | Use supported, authorized analysis routes. The two subscriptions used for development do not automatically become interchangeable application providers. No paid fallback or overages are enabled by this discussion. |
| Data boundary | Public source material may be analyzed; private notes remain outside model requests by default. Pasted content has an explicit sending boundary and stays distinct from personal notes. |

## Delivery sequence

1. Ingestion, source-level understanding, a growing source library and shared processing/usage visibility.
2. Richer cross-source wiki compilation and organization.
3. Relationship exploration, knowledge consultation and MCP access.
4. Interest-aware recommendations, editable ratings and feedback calibration.
5. The teacher and learning experiences.

This sequence sets the next spec boundary, not a promise that every later feature is implemented. Useful existing source review and discovery screens remain available. Automatic wiki organization does not authorize silently replacing the owner's existing published pages or decisions.

## First-slice acceptance

The owner submits a representative batch from their TODO collection, leaves supported work processing, and returns to readable explanations and originals. Every remaining item explains whether it is awaiting source input, outside processing hours, paused, quota-limited, running or failed. The library, provenance, outputs and work/usage history survive restart. No manual publication approval is required to read source analysis.

## Planning state

Product decisions are sufficient for the ingestion draft. The proposed highest test boundary is the actual private HTTP/browser app and background worker with isolated durable data and deterministic website/provider fixtures. A bounded real-source/model trial is separate and requires explicit authorization. The owner confirmed this test boundary on 2026-12-11; implementation issues follow a reviewed breakdown. Technical investigations must resolve observable provider signals and supported access behavior without asking the owner to supply facts available from code or official documentation.

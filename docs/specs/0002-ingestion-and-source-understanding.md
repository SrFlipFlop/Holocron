# Ingestion and source understanding

Status: published as [spec #15](https://github.com/SrFlipFlop/Holocron/issues/15), 2026-12-11. Product direction and browser/worker test boundary confirmed by the owner. This is the next slice after the implementation tracked by spec #1 and PR #11, not a claim that the earlier prototype already meets these requirements. [Product decisions](../grill.md), [vision](../vision.md), [service design](../system-design.md), [glossary](../../GLOSSARY.md).

## Problem Statement

The owner already discovers worthwhile material on X, LinkedIn and elsewhere, but cannot consume their saved TODO collection. Saving a link is insufficient: inaccessible posts, indirect links, unclear processing state and invisible model availability leave work stranded. The owner needs a growing source library they can trust to acquire and explain supported material, preserve discovery context, and show what is happening without operating worker commands or approving every summary.

This slice supplies the ingestion and source-understanding foundation for a later knowledge wiki, relationship map, recommendations and teacher. The local host need not run continuously, but its durable work must resume when it returns.

## Solution

Submit a public article/paper URL, a social-post URL or pasted source text. Holocron immediately retains the capture, resolves its underlying source when accessible, acquires readable material, and schedules source analysis. The source library exposes the retained content, originals, brief/detailed summaries, typed takeaways and supporting evidence. Unsupported or inaccessible material offers direct-link or pasted-text recovery.

Processing & usage explains queue state, task history, allowed hours, provider/model, outcomes and available consumption information. Work uses supported authorized model routes, pauses on observed limits and survives restart. Accounting accommodates later task types; only ingestion and analysis are executed in this slice.

## User Stories

1. As the owner, I want to save a URL quickly, so that selected material survives before analysis begins.
2. As the owner, I want to submit a batch of selected URLs, so that I can bring over my existing TODO collection without repeating a form for every item.
3. As the owner, I want deliberately captured items retained without interest filtering, so that the platform respects my selection.
4. As the owner, I want a readable capture acknowledgment and source link, so that I know what was saved.
5. As the owner, I want a clear underlying article/paper link resolved from an accessible social post, so that I do not have to resubmit it manually.
6. As the owner, I want substantive standalone post content processed when accessible or supplied by me, so that good ideas without external links are retained.
7. As the owner, I want discovery context and social commentary attributed separately, so that another person's interpretation is not mistaken for the paper's claims.
8. As the owner, I want to choose when several plausible source links exist, so that the platform does not silently analyze the wrong material.
9. As the owner, I want repeated captures and several posts linking to one article to preserve their contexts without duplicate committed analysis, so that the library stays coherent.
10. As the owner, I want inaccessible or unsupported captures explained with a direct-source-link or pasted-text action, so that I can unblock them.
11. As the owner, I want pasted source text distinguished from private notes and labeled with its origin, so that I understand what is sent for analysis.
12. As the owner, I want supported public articles and arXiv material acquired safely, so that ordinary sources do not fail silently because of redirects, paper markup or unsupported formats.
13. As the owner, I want to know whether retained material is full, truncated, an abstract or an excerpt, so that I can judge the scope of its explanation.
14. As the owner, I want readable acquired content alongside its original URL and metadata, so that the platform remains useful when inference is waiting.
15. As the owner, I want brief and detailed summaries, so that I can choose how deeply to explore each source.
16. As the owner, I want distinct, worthwhile takeaways labeled as claims, interpretations or applications. The source determines their number without a minimum or maximum. Explanation depth guides the detail of each takeaway.
17. As the owner, I want supporting passages for generated source claims, so that I can inspect their basis and limitations.
18. As the owner, I want source explanations available automatically after successful analysis, so that publication review does not become another reading backlog.
19. As the owner, I want a simple source-library index, basic topic grouping and search over source titles and retained explanations, so that I can recover processed material before a full wiki exists.
20. As the owner, I want basic map/index navigation to retained source items, so that I can see the library growing without treating topic membership as a stronger relationship.
21. As the owner, I want clear saved, acquiring, waiting, analyzing, analyzed and blocked states, so that I do not mistake a stored link for a finished analysis.
22. As the owner, I want allowed processing hours with an explicit timezone, so that background work fits around my interactive use.
23. As the owner, I want to process selected work now, adjust priority, pause/resume and optionally cap workload, so that I can handle both normal volume and a backlog.
24. As the owner, I want provider limits, authentication problems and scheduled waits explained with the next eligible action/time where known, so that I know whether intervention is required.
25. As the owner, I want captures, acquired content, analyses and processing history to survive restart, so that local downtime does not lose progress.
26. As the owner, I want Processing & usage to show current work and waiting reasons, so that I can tell whether the worker is making progress.
27. As the owner, I want activity grouped by task type, source, provider/model and time period, so that future types of work can share consumption accounting.
28. As the owner, I want usage reported honestly as measured, estimated or unavailable, so that I am not misled by a fictional remaining-token balance.
29. As the owner, I want usage-consuming failed attempts retained when observable, so that retries do not hide consumption.
30. As the owner, I want private notes and account credentials protected, so that processing and monitoring do not disclose them.
31. As the owner, I want existing knowledge pages, corrections and source history preserved, so that this slice improves the app without replacing my earlier decisions.
32. As the owner, I want to judge a small real batch through the browser, so that success means a useful workflow rather than passing fixtures alone.

## Implementation Decisions

- Extend the existing private local app, durable store and leased worker. Preserve existing records and source-version lineage. A running local app/host is required for background execution; persistence is not an always-on guarantee.
- Intake, source acquisition and analysis have distinguishable durable outcomes. Captures are saved before external work. A batch produces per-item acknowledgments and failures; one bad URL does not discard the batch. A simple multiline URL input is sufficient; automatic import from an external TODO service is not required.
- Preserve the original capture and discovery context separately from the resolved underlying source item. Multiple discovery paths may converge on one source identity. Substantive post commentary is attributed independently. Owner-supplied source text has an explicit provenance/coverage label and visible analysis action; it is not silently taken from a personal-note field.
- Apply the [personal capture policy](../grill.md#acquisition-of-personal-captures-30) for owner submissions and their clear social destinations. Keep scheduled discovery and discovery promotions under their existing rules.
- Resolve accessible public links through bounded acquisition. Validate every redirect hop and candidate target for public-network access, approved access policy, size and time limits. Ask the owner when several plausible targets exist. Do not fetch an arbitrary set of all links or execute a post's instructions. Authenticated social scraping is not required; blocked captures must have usable manual fallbacks.
- Support public HTML articles and arXiv HTML/abstract material. Unsupported PDF/video/newsletter/social acquisition is clearly labeled, with direct supported-source or text fallback. An abstract-only explanation is labeled as such. Existing extracted-text bounds must be visible as partial coverage rather than represented as full-paper analysis; an improved extraction implementation may replace them while remaining bounded.
- Reuse the source-analysis contract for brief/detailed summaries, typed takeaways and evidence-linked claims. Attribute claims to source items and retained passages; mechanical citation checks do not prove semantic truth. Existing published-page review decisions remain unchanged. Reading source analysis never requires accepting a knowledge-page proposal.
- Extend the source library with source-level search and basic topic membership/map navigation. Rich cross-source relationship generation and a new graph storage engine are outside this slice. Topic membership is not presented as an evidence-supported conceptual link.
- Store scheduling policy with timezone, allowed hours and optional job-count caps. Manual process-now bypasses hours only; it still respects authentication, access policy, active leases, pause/backoff and observed provider limits. Disabling background admissions does not falsely mark an active call stopped. Test time boundaries with controlled clocks instead of waiting for wall-clock windows.
- Capture intake remains independent of inference. Start with sequential bounded model work and safe retry/idempotent commit behavior. Local restarts resume eligible durable work. Do not promise exactly-once external calls or reconstruct unreported usage after a crash as measured consumption.
- Use one coherent work/attempt history and usage record format that can classify future compilation, recommendation and learning tasks without implementing those task producers. Associate records with source items where applicable. Record provider/model, timestamps, status, attempts and available usage quantities; retain failure observations.
- Consumption fields include measurement origin and units. Distinguish provider-reported input/output usage, explicit local estimates, unavailable values, any reported reset and task counts. Unknown fields are neither zero nor an invented balance. Display monetary cost only when reliably known, and distinguish plan use from separately billed API use.
- Processing & usage integrates schedule and queue controls with per-task drill-down and aggregation by task type, provider/model and period. Never display raw credentials, access tokens or account authentication payloads. Safe errors explain resolution without dumping sensitive response bodies.
- Reuse a supported authorized analysis route first. Development authorization for Codex/Antigravity does not establish a second application-inference provider. Verify each adapter's observable usage/reset signals before implementation and document unavailable values. No additional subscription provider, paid fallback or overages are enabled implicitly.
- Preserve the existing private-notes exclusion. Supplied source content is untrusted data rather than agent instructions. Keep existing private access, cross-site request checks, escaping and source-fetch protections through acquisition and monitoring changes.

## Testing Decisions

Proposed highest acceptance boundary: the actual private HTTP/browser app and its background worker, with isolated durable data. Substitute external source/provider responses and clock boundaries for deterministic behavior; exercise real capture, source acquisition, queue, worker, persistence and UI integration. Prefer existing app/worker/browser patterns over new test-only application endpoints. Test observable outcomes and retained evidence, not internal helper call sequences.

Prior art includes the existing capture, background-analysis/restart, source-reader, workspace, fetch-boundary and quota/retry tests, plus browser verification on desktop and mobile. Add lower-boundary network-policy checks where browser-only examples cannot safely prove redirect/private-address rejection. Verify schedules with a controlled time boundary and provider responses with deterministic fixtures; no real quota exhaustion or paid fallback is required.

Acceptance examples:

| Scenario | Observable outcome |
| --- | --- |
| TODO batch | Submit direct articles/papers and one bad URL; every valid capture persists with per-item status and the invalid entry is actionable. |
| Linked source | An accessible post points to one article; both discovery context and underlying identity remain readable, while article claims keep article attribution. |
| Ambiguous/inaccessible post | Several plausible links request selection; a blocked post offers direct-link/text fallback. Completing fallback retains the original encounter and queues the source once. |
| Standalone post | Supplied or accessible post text receives a source-specific explanation without inventing an underlying article. |
| Duplicate discoveries | The same article submitted directly and through two posts retains all capture contexts with one committed analysis for that source version. |
| Paper size and partial text | Bounded acquisition accepts a representative arXiv HTML paper; oversize/unsupported inputs explain recovery. Partial/abstract-only coverage is visible beside content and summaries. |
| Automatic source payoff | A successful analysis exposes source content, summaries, typed takeaways and exact evidence in the library without reviewing a page proposal. |
| Safe acquisition | Redirect to a private address, disallowed publisher, redirect cycle or oversize target is rejected safely and produces an actionable retained item. |
| Scheduled wait and override | Work waits outside hours with timezone and next eligibility visible; process-now runs eligible selected work while still respecting provider backoff and leases. |
| Pause and restart | Pause stops new admissions; active work may finish. Restart preserves captures, stage results, history and usage observations, with no duplicate committed analysis. |
| Quota/authentication | Provider fixtures report a reset, unknown capacity or invalid credentials; UI distinguishes automatic eligibility from owner action, and sources are retained. |
| Honest usage | Measured, estimated and unavailable usage remain distinct; failures with observed usage are included; future task-type records aggregate without implementing future workers. |
| Private operation | Anonymous access is rejected, cross-site mutations fail, private notes stay out of provider payloads, and monitoring/errors contain no credentials. |
| Read-back | Search and basic map/index navigation find retained source explanations after restart; original knowledge-page decisions are intact. |

A small explicitly authorized real-source/model trial complements fixtures: process a representative owner-selected batch, inspect fidelity and usefulness, restart/read back, and record actual successes/blocks and observed consumption. Reusing the earlier trial is baseline evidence, not proof of new intake/scheduling/usage behavior. The owner confirmed this boundary on 2026-12-11. Publish the parent spec before implementation and review the vertical issue breakdown before publishing child issues.

## Out of Scope

- Rich cross-source wiki compilation, automatic modification of existing reviewed knowledge pages, semantic-verifier automation, graph-database selection and advanced relationship visualization.
- MCP, conversational answers over knowledge, interest management, recommendation generation, editable multidimensional ratings and feedback calibration.
- Learning progress, tests, exercises, streaks, gamification and generated video/audio.
- Automatic X/LinkedIn likes, reposts or bookmarks import, authenticated scraping, browser-extension/mobile-share installation, new discovery connectors, YouTube transcription, full PDF parsing and newsletter-account integration.
- A second application-inference provider, assuming both development subscriptions can power unattended work, paid API fallback, provider-limit circumvention or exact remaining-capacity promises.
- Cloud migration, always-on hosting, new multi-service infrastructure and external TODO-service import.

## Further Notes

The product is a personal library and future learning companion. A review queue is a tool, not its primary payoff. The current app already provides useful capture, source analyses, discovery connectors, topic views, review/history and a worker; verify each against this spec instead of rebuilding them wholesale.

Known gaps at draft time include direct social-source resolution/fallback, batch/text intake, visibly honest partial extraction, source-level library retrieval, owner-configured hours/process-now semantics and shared measured usage history. Existing fixed polling intervals and enabled/disabled controls do not establish scheduling or exact consumption reporting. The prior LinkedIn/arXiv failures are regression examples, not just documentation problems.

Spec #15 is the ready-for-agent parent. Draft independently demoable vertical implementation slices against existing capabilities, review their granularity/dependencies, then publish child issues. Keep spec #1 and PR #11 as historical implementation records. Alternate Codex/Antigravity ownership with separate worktrees and cross-tool review during implementation.

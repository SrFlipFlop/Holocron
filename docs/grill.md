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

## Acquisition of personal captures ([#30](https://github.com/SrFlipFlop/Holocron/issues/30))

This decision defines the behavior to implement for the Engine drawer and the app-managed acquisition worker. The prototype simulates these controls.

### Engine defaults and approval order

1. **Auto-approve personal links** defaults to on for new captures. Save the capture, then evaluate the URL locally before making any HTTP request, including a robots request. Recheck each hop. Use deterministic heuristics so the decision works offline from the model, costs no inference admission and sends no URL or note to an external classifier. A model-assisted classifier is deferred.
2. **Block unsafe destinations** regardless of settings or approval. Enforce the network protections below before connecting, including on retries. Never present an override for a failed safety check.
3. **Approve or ask.** For the initial heuristic, auto-approve an ordinary HTTPS URL on a public DNS hostname with the standard port. Ask for explicit approval on unfamiliar plain HTTP hosts, public IP literals or internationalized hostnames (including punycode) that pass the hard checks. Treat uncertain classifications as requiring review. Automatic approval applies to this request only. With auto-approval off, every unapproved host requires review. These rules reduce repetitive decisions and make no guarantee about publisher trustworthiness.
4. **Approve host** shows the exact normalized host, reason and local retention effect. One authenticated, CSRF-protected click remembers that exact host for personal captures and resumes eligible work under normal retry limits. Allow revocation in Settings. Existing explicit host approvals remain valid. Never grant sibling hosts, subdomains or discovery jobs access by association. Keep approved-host decisions separate from network safety and robots enforcement.
5. **Respect robots.txt for personal captures** defaults to off. Skip the robots request and its cache entirely in this mode. When enabled, apply the existing strict checks at every hop. This avoids robots-only failures by default but can disregard a publisher’s stated crawler preferences. Neither mode grants access or retention permission. See [RFC 9309](https://www.rfc-editor.org/rfc/rfc9309.html#section-1).
6. Persist the two switches independently and snapshot them when claiming work. Show the effective choices during setup. Preserve the previous restrictions for pre-upgrade queued work until the owner explicitly retries under the new policy. Changing a setting must never silently replay blocked jobs.

### Scope

- A personal capture starts with an owner-submitted URL, including each URL in a batch, a confirmed direct recovery URL or an explicitly selected social link. Saving a recovery draft never authorizes a fetch. Pasted source text can be retained without fetching it again.
- Follow one unambiguous underlying article from a personally submitted social post under the same policy. Evaluate its URL independently, preserve discovery context and ask the owner to choose among multiple plausible targets. Do not crawl comments or other links.
- Scheduled discovery keeps its existing connector approvals and polling rules. Articles queued by promoting a discovery still require approved hosts and strict robots checks. Classify each acquisition by what triggered it. Sharing a source item, publisher, cache or queue priority with a personal capture never gives discovery broader access.
- Keep acquisition separate from inference. Save the capture first. Eligible acquisition can run with analysis paused or unconfigured. Model consent, scheduling, caps, private-note exclusion and publication review remain independent.
- Validate the original URL, every redirect and every selected destination. Preserve public HTTP(S) and port checks, DNS and private-network protections, TLS verification, downgrade rejection, redirect limits, shared time and size budgets and publisher backoff. Never import browser credentials, scrape authenticated sessions or bypass login or paywall controls.
- Explain access and local retention when configuring the policy. A public response or missing robots file does not establish retention rights. When a source cannot be acquired, preserve the capture, show the actual blocker and offer direct-link or pasted-text recovery.

### Checks for implementation

1. On a fresh database with an empty approved-host list and analysis paused, submit a public URL. An ordinary HTTPS article should become readable automatically. An unfamiliar HTTP host should prompt before any HTTP request. Approve once, restart and verify exact-host reuse and revocation. Repeat with automatic approval off. Never leave the item silently waiting. Verify zero provider calls.
2. Exercise a public redirect to another host and a redirect to a private address. Apply the host policy at every hop and reject the private address before connecting.
3. With personal robots checks off, verify zero robots requests and no reuse of cached denials. Exercise an explicit robots denial, a missing robots file and a publisher rate limit with strict checks on. Under strict enforcement preserve [#23](https://github.com/SrFlipFlop/Holocron/issues/23), including validated robots 404/410 handling, explicit denial and retry waits. An article 404/410 remains an acquisition failure.
4. Save settings, restart and verify the next claim observes them. Recheck a discovery from the same host after a personal capture to prove policy isolation. Test both a single social destination and multiple candidates.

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

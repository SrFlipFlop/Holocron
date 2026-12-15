# Processing boundaries before wiki compilation

Issue #26 improves the current source pipeline without adding a second queue or
provider. SQLite remains authoritative; existing jobs, attempts, admissions,
versions and owner review decisions retain their meaning.

## Current boundaries

- `worker_queue.claim_next` selects one source job and records its fenced lease
  and preparation attempt inside the caller's transaction. It snapshots policy
  once; workers perform no network calls while holding that transaction.
- `worker.process_next` coordinates preparation, retained evidence, inference
  and fenced result/failure commits. The callable fetcher and analyzer remain
  the externally replaceable boundaries used by deterministic tests.
- `analysis_provider.chatgpt_analysis` owns the current Responses transport,
  authorization, structured result contract and usage observations. Its result
  includes an observation when available; failures can carry an observation and
  proven `no_inference` provenance.
- `source_extraction` extracts readable source content. `social_document` inspects
  public social HTML; `social` stores discovery contexts and source convergence.
- `source_versions.retain_or_reuse_version` owns consecutive-observation reuse
  and immutable revision lineage. Fetched observations match content and
  coverage. Supplied observations also match explicit title, attribution and
  provenance. A return to older text appends a new version after the latest.

## Jobs generalization gate

Before implementing wiki compilation, specify one non-source work example and
its observable result, retry policy and idempotency key. Introduce a stable
`task_type` on durable jobs and a subject reference that can represent a source
item or knowledge page; migrate existing rows to `source_analysis` without
reconstructing historical usage. Preserve attempts and source links rather than
reusing source-item IDs for unrelated subjects.

Keep one sequential claim/lease path, global provider pause, policy snapshot and
rolling admission budget. Task handlers should supply preparation and fenced
commit behavior while the runner owns lifecycle. Acquisition remains local
work and does not consume an analysis admission. Wiki writes must retain
contribution history, protect owner edits and define the publication policy in
that slice's spec; the current review policy is not changed here.

## ProviderAdapter gate

The existing analyzer callable is sufficient for the current single provider.
Before adding another provider or compilation inference, define the minimal
adapter contract from real task examples: request data, validated structured
result, measured/estimated/unavailable usage observation, provider identity,
billing mode, and failure signals (authentication, observed reset, transient,
permanent, and proven no-inference). Keep account authorization and transport
inside the adapter; keep database admission, retry budgets and lease fencing in
the runner. Never derive eligibility or retry semantics from rendered prose.

Add adapter conformance checks at the worker boundary with deterministic
provider/time fixtures. Verify admission accounting, failed-attempt usage and
restart recovery before authorizing a live trial. Do not select or enable an
additional provider, paid fallback or automatic wiki publication as part of
this refactor.

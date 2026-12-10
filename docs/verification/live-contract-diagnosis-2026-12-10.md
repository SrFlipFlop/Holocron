# Live analysis output-contract diagnosis, 2026-12-10

The first live trial reached completed inference and then failed local validation.
Its rejected JSON was not retained, so the exact live predicate and value remain
unknown. See the [original evidence](live-trial-2026-12-10.md). No additional live
inference was performed during this diagnosis.

## Reproduction and probes

The deterministic feedback loop uses authenticated HTTP capture, the public
worker, the actual ChatGPT adapter with fixture SSE transport and generated
credentials, then server restart and HTTP read-back. It reproduced the exact
original `Invalid takeaway.` exception twice before changes, in about three
seconds each. It also reproduced retained source evidence, one attempt, cleared
lease, `retry_at`, no provider pause, and no committed analysis or proposal.
The synthetic `supported_claim` label was an illustrative fixture, not captured
model output.

After the four ranked hypotheses were presented, one-variable probes produced:

| Synthetic input | Original worker | Change to the same response | Outcome |
| --- | --- | --- | --- |
| Unsupported `kind` | `Invalid takeaway.` | Change only `kind` to `claim` | Persisted proposal |
| `type` instead of `kind` | `Invalid takeaway.` | Rename only the key to `kind` | Persisted proposal |
| `content` instead of `text` | `Invalid takeaway.` | Rename only the key to `text` | Persisted proposal |
| String takeaway entry | `Invalid takeaway.` | Replace only the entry with a valid object | Persisted proposal |

These establish that all four hypotheses are possible failure paths, not which
one happened live. The original validator's predicate also rejects null or
nonstring text, empty/whitespace text, and missing/noncanonical kinds. Earlier
summary/object/array checks had passed in the live trial; duplicate takeaways,
claim validation, JSON parsing and stream completion have different symptoms.

## Confirmed mismatch and change

The old prompt requested `kind` without its allowed values; it did not provide an
enforced shape or require nonempty text. The adapter now sends a strict Responses
JSON Schema with required keys, exact `claim`/`interpretation`/`application` kinds,
non-whitespace text patterns, and existing array bounds. Existing summary, topic
and page text bounds remain enforced locally. Optional string-length schema
keywords were omitted after peer review to avoid compatibility uncertainty;
this does not establish that the base model rejects those keywords. The prompt
states the labels and their meanings. Successful analyses record `analysis-v3`.

The [Structured Outputs guide](https://developers.openai.com/api/docs/guides/structured-outputs)
documents `text.format` with `type: json_schema`, `name`, `schema`, and
`strict: true`; required keys and closed object shapes are used here. Streaming
is supported, while refusals, incomplete streams and business rules still need
application handling. The [GPT-6.2 Sol model page](https://developers.openai.com/api/docs/models/gpt-6.2-sol)
lists Structured Outputs support. Checked 2026-12-10.

The official [plan-usage inference guide](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)
uses public Responses with `store: false` and `stream: true`. Its
[preview exclusions](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
do not exclude `text.format`. This documents the selected request contract;
its acceptance on the owner's account awaits the separately authorized follow-up
trial. No fallback or automatic second inference was added.

Local validation remains in place. Malformed takeaways now identify a one-based
position, field, expected shape and observed type. Only lowercase enum-like
labels of at most 40 characters are echoed; other kind strings report length.
Takeaway text, nested values, markup, control characters, headers and credentials
are not copied into these diagnostics. Example:

```text
Invalid takeaway #1.kind: expected claim, interpretation, or application; got str 'supported_claim'.
Invalid takeaway #2.text: expected nonempty string; got dict.
```

## Regression verification

Both changes followed red-before-green: the request test initially failed with
missing `text`; diagnostic tests initially received only `Invalid takeaway.`.
The durable regression verifies specific diagnostics, source retention, no
partial proposal, no private capture note in the model request, no implicit
immediate retry, explicit owner retry reusing retained evidence, all three valid
labels, citation links, and successful proposal read-back after restart.

```bash
PYTHONPATH=tests python3 -m unittest test_analysis test_live_contract_repro test_backlog test_review test_retrieval -v
```

No temporary debug logging or probe harness remains in the repository. The
preventive measure is an adapter-boundary test that asserts the outgoing contract
against the validator's documented domain labels, combined with public worker
and HTTP read-back tests. Existing public seams were sufficient; no architecture
change or new dependency was needed. Live fidelity and usefulness remain owner
judgments.

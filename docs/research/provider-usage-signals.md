# Verified provider usage signals (ChatGPT plan usage / Responses API)

Checked **2026-12-11** against official OpenAI documentation for **Sign in with ChatGPT (SIWC)** open-source plan usage (`developers.openai.com/siwc/token-sharing-open-source/models-and-inference`) and the **OpenAI Responses API** streaming specification (`POST https://api.openai.com/v1/responses`).

## Supported route

- **Adapter:** `holocron.worker.chatgpt_analysis`
- **Endpoint:** `POST https://api.openai.com/v1/responses` with `store: false` and `stream: true`
- **Authorization scope:** `chatgpt.tokens.use.direct` (owner's explicit Sign in with ChatGPT consent)
- **Billing classification:** `chatgpt_plan` (included in the owner's ChatGPT subscription plan; not separately billed per-token API spend)

## Verified observable signals

| Signal | Source | Unit / format | Provenance recorded by Holocron |
| --- | --- | --- | --- |
| Input tokens | SSE terminal event `event.response.usage.input_tokens` | `tokens` (integer) | `provider_reported` (`OpenAI Responses API (<event_type>) response.usage`) |
| Output tokens | SSE terminal event `event.response.usage.output_tokens` | `tokens` (integer) | `provider_reported` |
| Total tokens | SSE terminal event `event.response.usage.total_tokens` | `tokens` (integer) | `provider_reported` |
| Cached input tokens | `event.response.usage.input_tokens_details.cached_tokens` | `tokens` (integer, subset of input) | `provider_reported` |
| Reasoning output tokens | `event.response.usage.output_tokens_details.reasoning_tokens` | `tokens` (integer, subset of output) | `provider_reported` |
| Provider event ID | `event.response.id` | opaque string | Used for idempotency / preventing duplicate counting of a known event |
| Served model | `event.response.model` | model slug | Stored in `processing_attempts.model` when reported (falling back to the configured model; configured and served slugs are not stored in separate columns) |
| Incomplete / failure usage | `response.incomplete` and `response.failed` `event.response.usage` (when supplied) | `tokens` (integer) | Retained on failed/incomplete attempts (including subsequent stream/parse/transport errors); never erased on retry |
| Observed retry / reset | HTTP `Retry-After` header (seconds or HTTP-date) | UTC ISO-8601 timestamp | Enforced on `provider_pause` and job `retry_at` |
| Rate-limit & request headers | HTTP `x-ratelimit-*`, `x-request-id` (when present) | safe header summary | Stored redacted in `rate_limit_note` |
| SIWC error codes | Stream `error.code` or JSON HTTP error `error.code` (`subscription_sharing_usage_limit_exceeded`, `subscription_sharing_user_not_eligible`, `subscription_sharing_usage_unavailable`) | syntax-validated code (`[a-z0-9_.-]{1,80}`) | Syntax-filtered by `safe_error_code`; provider-pause classification uses a fixed set (`_PAUSE_ERROR_CODES`) for auth/quota/SIWC-limit pauses (`429`/`403`) while `503` uses bounded retry; raw response bodies are never stored |

## Unavailable signals (recorded honestly)

Holocron does **not** fabricate or infer the following signals because they are unavailable on this route:

1. **Remaining ChatGPT plan allowance or token balance:** Neither `GET /v1/models` nor `POST /v1/responses` exposes remaining ChatGPT plan percentage or token quota for SIWC open-source apps. Attempt counts are never presented as remaining token balances; the owner checks **ChatGPT Settings → Usage** directly.
2. **Exact monetary cost for plan usage:** ChatGPT plan usage is included in the owner's subscription rather than separately billed per token. Holocron displays `Included in plan (not separately billed)` and shows monetary USD cost only for separately billed records with reliably known cost.
3. **Reset timestamp on `subscription_sharing_usage_limit_exceeded`:** OpenAI's SIWC documentation notes that this error does not establish a reset schedule or guarantee full-plan exhaustion (per-app limits may also apply). Unless `Retry-After` is explicitly returned, Holocron displays `owner retry required` and does not invent a reset time.
4. **Consumption on interrupted, crashed, or unreported failures:** If a stream terminates before a terminal event with `usage`, an HTTP error occurs before completion, or the worker crashes mid-call, consumption is recorded as **`Unavailable (unknown)`** — never `0` and never promoted to `provider_reported`.
5. **Completed responses omitting `usage`:** When a completed response (or custom/fixture analyzer) omits provider-reported `usage`, measured usage remains **`Unavailable`** while any local character-based estimate (`~4 chars/token`) is stored and aggregated in separate explicitly labeled **`Local estimate (unmeasured)`** columns.

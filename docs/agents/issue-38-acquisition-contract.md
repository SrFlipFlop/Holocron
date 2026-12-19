# Issue #38 acquisition policy integration contract (for #34 and #33)

Implements the personal-capture acquisition policy settled in [Decision #30](../grill.md#acquisition-of-personal-captures-30).
This document defines the durable settings fields, authenticated CSRF-protected POST endpoints,
and actionable blocked-state contract for the Engine drawer (#34) and inline 5-second unblock UI (#33).

## Durable settings fields

Read via `holocron.settings_store.settings(connection)` (also re-exported as `runtime.settings(connection)`).
Reading works on read-only SQLite connections.

| Field | Type | Default | Semantics |
| --- | --- | --- | --- |
| `auto_approve_personal_links` | `bool` | `True` | When `True`, ordinary public HTTPS DNS hostnames on port 443 are auto-approved **for that request only** on `personal` jobs. When `False`, every unapproved host requires review. |
| `respect_personal_robots` | `bool` | `False` | When `False`, `personal` jobs skip `/robots.txt` requests and cached decisions entirely. When `True`, strict #23 robots checks run at every hop. |
| `personal_approved_hosts` | `list[dict]` | `[]` | Exact normalized host approvals from `personal_approved_hosts` table: `{"host": str, "approved_at": str, "reason": str}`, sorted by `host`. |
| `allowed_hosts` | `str` | `""` | Existing comma-separated approved publisher DNS hostnames (still governs `discovery` and pre-upgrade `restricted` jobs, and is also honored for `personal` jobs). |

Notes:
- Both switches persist independently and are snapshotted atomically when a worker claims a job.
- Changing any setting **never** replays blocked jobs or mutates `jobs`.
- Neither switch overrides URL, port, DNS, private-network, TLS, downgrade, time, or size checks.
- Scheduled discovery and promoted discoveries always require `allowed_hosts` and strict `robots.txt` enforcement, even when the host or `source_items` row overlaps a personal capture.
- Pre-upgrade queued jobs migrate to `acquisition_scope = 'restricted'` and keep previous restrictions until an explicit owner retry/refresh (`POST /jobs/<id>/retry` or `POST /items/<id>/refresh`) promotes manual captures to `'personal'`. Discovery items are never promoted to `'personal'`.

## Authenticated POST endpoints

All POST endpoints require:
- HTTP Basic authentication (`owner` password).
- Same-origin check (`Origin` or `Referer`, plus `Sec-Fetch-Site: same-origin` when present).
- Valid `csrf_token` hidden field matching the server token (`403` on failure).
- `Content-Type: application/x-www-form-urlencoded`.

Send `Accept: application/json` for structured JSON responses (`200` on success, `400` on validation error). Omit `Accept: application/json` for standard HTML `303` redirects.

### `POST /settings`

New form fields (all optional single text values):
- `auto_approve_personal_links`: `"yes"` | `"no"` | `""`
- `respect_personal_robots`: `"yes"` | `"no"` | `""`
- `personal_policy_submitted`: `"yes"` | `"no"` | `""`

Omission rules for partial updates:
- If `auto_approve_personal_links` or `respect_personal_robots` is present, its value is applied (`"yes"` → `True`, `""` or `"no"` → `False`).
- If omitted and `personal_policy_submitted="yes"` (used by HTML checkbox forms such as `/settings`), omitted switches become `False`.
- If omitted and `personal_policy_submitted` is not `"yes"`, existing persisted values for those two switches are preserved.

The Engine drawer submits `engine_setting` naming exactly one of `analysis_enabled`, `auto_approve_personal_links`, `respect_personal_robots` or `explanation_depth`, together with that setting’s new value. The server reads current settings inside the write transaction and preserves every other setting. Enabling analysis requires credentials and `plan_consent="yes"`. Extra settings are rejected. The HTTP handler accepts an optional same-origin relative `return_to` for the HTML redirect.

Regular Settings forms omit `engine_setting`. On those forms, omitted `analysis_enabled` and `discovery_enabled` checkboxes mean false.

Responses:
- HTML: `303 See Other` → `/settings` (or `400` re-rendered `/settings` on error).
- JSON (`Accept: application/json`): `200 OK` with the full saved `settings_store.settings(connection)` dict (or `400 {"error": "..."}`).

### `POST /hosts/approve`

Approves one exact normalized host for **personal captures only**, never granting subdomains, sibling hosts, or discovery jobs. Resumes eligible blocked `personal` jobs (`status = 'needs_owner_action'`, `blocked_host = <host>`, `blocked_host_approvable = 1`) while respecting active observed `Retry-After` backoff. Does **not** clear `automatic_failures`, `provider_pause`, or `provider_auth_pause`.

Fields (single value each):
- `host` *(required)*: exact public hostname, Unicode/punycode IDN, or public IP literal (no schemes, paths, ports, wildcards, commas, or private/loopback addresses).
- `item_id` *(optional)*: positive integer; validated to exist; used as redirect target `/items/<item_id>` on HTML `303`.
- `job_id` *(optional)*: positive integer; if provided, must exist and have `acquisition_scope = 'personal'`.
- `reason` *(optional)*: short owner/system note (trimmed to 200 chars).

Responses:
- HTML: `303 See Other` → `/items/<item_id>` when `item_id` is supplied, else `/settings` (`400` error page on invalid host or scope).
- JSON (`Accept: application/json`): `200 OK`:
  ```json
  {
    "approved": true,
    "host": "legacy.example",
    "scope": "personal",
    "reason": "plain_http",
    "retention_notice": "Approving legacy.example allows Holocron to fetch public pages from this exact host for personal captures and retain extracted text locally. A public response or missing robots.txt does not establish copyright or retention rights.",
    "resumed_job_ids": [3],
    "deferred_job_ids": []
  }
  ```
  or `400 Bad Request` with `{"error": "..."}`.

### `POST /hosts/revoke`

Removes one exact normalized host from `personal_approved_hosts`. Does not replay or mutate jobs.

Fields:
- `host` *(required, only accepted field)*: exact normalized host to revoke.

Responses:
- HTML: `303 See Other` → `/settings`.
- JSON (`Accept: application/json`): `200 OK`:
  ```json
  {
    "revoked": true,
    "host": "legacy.example",
    "scope": "personal"
  }
  ```
  or `400 Bad Request` with `{"error": "..."}`.

## Actionable blocked-state contract (for #33 and #34)

Use:
- `holocron.recovery.explain_acquisition_failure(connection, item_id)` → returns dict containing `"host_approval": dict | None`.
- `holocron.acquisition_policy.blocked_host_summary(connection, item_id)` → single-item `dict | None`.
- `holocron.acquisition_policy.blocked_host_summaries(connection, item_ids)` → batched `{item_id: dict}` in one SQL query for Bento/queue lists.

Shape when a job is blocked on host approval (`status == 'needs_owner_action'` and `blocked_host` is non-empty):
```python
{
    "host": "legacy.example",                  # normalized exact host (punycode for IDN, compressed IP)
    "reason_code": "plain_http",               # stable machine code
    "reason": "Unfamiliar plain HTTP host requires explicit approval before fetching.",
    "retention_notice": "Approving legacy.example allows Holocron to fetch public pages ...",
    "approvable": True,                        # False for discovery / restricted / non-personal blocks
    "scope": "personal",                       # "personal" | "discovery" | "restricted"
    "approve_action": "/hosts/approve",        # None when approvable is False
}
```

### `reason_code` values

| `reason_code` | `approvable` | Meaning |
| --- | --- | --- |
| `plain_http` | `True` (`personal`) | Unfamiliar plain HTTP host. |
| `public_ip_literal` | `True` (`personal`) | Direct public IPv4 or IPv6 literal. |
| `internationalized_host` | `True` (`personal`) | Unicode or punycode internationalized hostname. |
| `non_standard_port` | `True` (`personal`) | HTTPS URL on a non-standard port (allowed port list check still enforced). |
| `uncertain_host` | `True` (`personal`) | Hostname classification did not match ordinary public ASCII DNS rules. |
| `auto_approve_disabled` | `True` (`personal`) | `auto_approve_personal_links` is off. |
| `discovery_host_not_approved` | `False` (`discovery`) | Promoted discovery requires `allowed_hosts` in Settings. |
| `restricted_host_not_approved` | `False` (`restricted`) | Pre-upgrade queued work requires `allowed_hosts` in Settings or explicit retry. |

**Hard safety blocks:** Invalid URLs, disallowed ports (e.g. `:8443`, `:0`), localhost/private/loopback/mapped IPs, DNS resolving to private addresses, HTTPS → HTTP downgrades, TLS verification failures, redirect limits, time budgets, and size limits set `host_approval = None`. **Never** render an "Approve host" button when `host_approval` is `None` or `host_approval["approvable"]` is `False`.

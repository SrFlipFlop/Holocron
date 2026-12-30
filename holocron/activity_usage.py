"""Durable work/attempt history, usage accounting, and Processing & usage screen."""

import json
import math
from .redaction import redact_text
import re
from datetime import datetime, timedelta, timezone

_REAL_DATETIME = datetime


from .schema import ACTIVITY_SCHEMA as SCHEMA, initialize_activity as initialize

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,120}$")
_SAFE_CODE_RE = re.compile(r"^[a-z0-9_.-]{1,80}$")

_RATE_LIMIT_HEADERS = (
    "retry-after",
    "x-ratelimit-limit-requests",
    "x-ratelimit-remaining-requests",
    "x-ratelimit-reset-requests",
    "x-ratelimit-limit-tokens",
    "x-ratelimit-remaining-tokens",
    "x-ratelimit-reset-tokens",
    "x-request-id",
)

BILLING_LABELS = {
    "chatgpt_plan": "ChatGPT plan (included; not separately billed)",
    "antigravity_cli": "Antigravity CLI (account plan; overage credits disabled)",
    "separately_billed_api": "Separately billed API",
    "local_no_inference": "Local (no inference)",
    "fixture": "Fixture (unbilled)",
    "unknown": "Unknown billing mode",
}

USAGE_ORIGIN_LABELS = {
    "provider_reported": "Provider-reported",
    "local_estimate": "Local estimate (unmeasured)",
    "unavailable": "Unavailable (unknown)",
    "not_applicable": "No inference",
}


class ProviderResult(dict):
    """Analysis result dictionary carrying safe provider usage observations."""

    def __init__(self, data, *, provider_observation=None):
        super().__init__(data)
        self.provider_observation = provider_observation


def observed_source_retry_at(connection, job_id, now):
    """Return the active publisher wait from the latest valid attempt, if any."""
    attempt = connection.execute(
        "SELECT task_type, observed_retry_at FROM processing_attempts WHERE job_id=? "
        "AND status != 'superseded' ORDER BY id DESC LIMIT 1",
        (job_id,),
    ).fetchone()
    if not attempt or attempt[0] != "source_acquisition" or not attempt[1]:
        return None
    if isinstance(now, _REAL_DATETIME):
        now_dt = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    else:
        parsed_now = _parse_iso(now)
        now_dt = parsed_now.astimezone(timezone.utc) if parsed_now is not None else None
    retry_dt = _parse_iso(attempt[1])
    if retry_dt is not None and now_dt is not None and retry_dt.astimezone(timezone.utc) > now_dt:
        return attempt[1]
    return None


def _safe_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 0:
        return value
    return None


def _safe_float(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0:
        return float(value)
    return None


def _safe_identifier(value):
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or not _SAFE_ID_RE.fullmatch(cleaned):
        return None
    return cleaned


def safe_error_code(value):
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if not cleaned or not _SAFE_CODE_RE.fullmatch(cleaned):
        return None
    return cleaned


def extract_rate_limit_note(headers):
    """Extract only safe documented rate-limit/correlation headers."""
    if not headers:
        return None
    parts = []
    for name in _RATE_LIMIT_HEADERS:
        try:
            raw = headers.get(name)
        except Exception:
            raw = None
        if raw:
            safe_val = redact_text(raw, max_len=80)
            if safe_val:
                parts.append(f"{name}={safe_val}")
    return "; ".join(parts)[:300] if parts else None


def extract_responses_observation(
    event,
    *,
    headers=None,
    provider="chatgpt",
    model=None,
    billing_mode="chatgpt_plan",
):
    """Extract verified OpenAI Responses API usage and safe metadata from an SSE event."""
    event = event if isinstance(event, dict) else {}
    event_type = event.get("type") or "unknown"
    response = event.get("response") if isinstance(event.get("response"), dict) else {}
    usage = response.get("usage") if isinstance(response.get("usage"), dict) else None

    observed_model = _safe_identifier(response.get("model")) or _safe_identifier(model)
    event_id = _safe_identifier(response.get("id"))
    rate_limit_note = extract_rate_limit_note(headers)

    obs = {
        "provider": provider,
        "model": observed_model,
        "billing_mode": billing_mode,
        "provider_event_id": event_id,
        "rate_limit_note": rate_limit_note,
        "cost_usd": None,
        "cost_origin": "not_applicable_plan" if billing_mode == "chatgpt_plan" else "unavailable",
    }

    if usage is not None:
        in_qty = _safe_int(usage.get("input_tokens"))
        out_qty = _safe_int(usage.get("output_tokens"))
        tot_qty = _safe_int(usage.get("total_tokens"))
        if tot_qty is None and in_qty is not None and out_qty is not None:
            tot_qty = in_qty + out_qty
        in_details = usage.get("input_tokens_details") if isinstance(usage.get("input_tokens_details"), dict) else {}
        out_details = usage.get("output_tokens_details") if isinstance(usage.get("output_tokens_details"), dict) else {}
        cached_qty = _safe_int(in_details.get("cached_tokens"))
        reasoning_qty = _safe_int(out_details.get("reasoning_tokens"))
        if in_qty is not None or out_qty is not None or tot_qty is not None:
            obs.update({
                "usage_origin": "provider_reported",
                "usage_unit": "tokens",
                "input_quantity": in_qty,
                "output_quantity": out_qty,
                "total_quantity": tot_qty,
                "cached_input_quantity": cached_qty,
                "reasoning_output_quantity": reasoning_qty,
                "usage_note": f"OpenAI Responses API ({event_type}) response.usage",
            })
            return obs

    obs.update({
        "usage_origin": "unavailable",
        "usage_unit": None,
        "usage_note": f"Provider did not report usage on {event_type}; consumption unknown.",
    })
    return obs


def local_estimate_observation(
    input_payload,
    output_payload,
    *,
    provider=None,
    model=None,
    billing_mode="unknown",
    provider_event_id=None,
    rate_limit_note=None,
):
    """Build an explicitly labeled local character-based estimate (never provider-reported)."""
    in_text = input_payload if isinstance(input_payload, str) else json.dumps(input_payload, ensure_ascii=False)
    out_text = output_payload if isinstance(output_payload, str) else json.dumps(output_payload, ensure_ascii=False)
    est_in = max(1, (len(in_text) + 3) // 4) if in_text else 0
    est_out = max(1, (len(out_text) + 3) // 4) if out_text else 0
    return {
        "provider": provider,
        "model": _safe_identifier(model) or model,
        "billing_mode": billing_mode,
        "provider_event_id": _safe_identifier(provider_event_id),
        "usage_origin": "local_estimate",
        "usage_unit": None,
        "input_quantity": None,
        "output_quantity": None,
        "total_quantity": None,
        "cached_input_quantity": None,
        "reasoning_output_quantity": None,
        "estimate_input_quantity": est_in,
        "estimate_output_quantity": est_out,
        "estimate_unit": "est. tokens (~4 chars/token)",
        "cost_usd": None,
        "cost_origin": "not_applicable_plan" if billing_mode == "chatgpt_plan" else "unavailable",
        "usage_note": "Local character-based estimate (~4 chars/token); provider did not report usage.",
        "rate_limit_note": rate_limit_note,
    }


def _now_iso(now=None):
    if now is None:
        return datetime.now(timezone.utc).isoformat()
    if isinstance(now, datetime):
        return now.astimezone(timezone.utc).isoformat()
    return str(now)


def _parse_iso(value):
    if not value or not isinstance(value, str):
        return None
    try:
        dt = _REAL_DATETIME.fromisoformat(value)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def start_attempt(
    connection,
    *,
    job_id=None,
    item_id=None,
    source_version_id=None,
    task_type="source_analysis",
    stage="prepare",
    provider=None,
    model=None,
    billing_mode="unknown",
    started_at=None,
    claim_token=None,
):
    """Record the start of a durable attempt and mark any stale running attempt interrupted."""
    now = _now_iso(started_at)
    if job_id is not None:
        connection.execute(
            "UPDATE processing_attempts SET status = 'interrupted', ended_at = ?, "
            "usage_origin = CASE "
            "WHEN usage_origin = 'provider_reported' THEN 'provider_reported' "
            "WHEN usage_origin = 'not_applicable' OR stage = 'prepare' THEN 'not_applicable' "
            "ELSE 'unavailable' END, "
            "outcome = COALESCE(outcome, CASE "
            "WHEN usage_origin = 'not_applicable' OR stage = 'prepare' "
            "THEN 'Interrupted during local preparation before inference (lease expired or restart); no inference call made.' "
            "ELSE 'Interrupted before completion (lease expired or restart); consumption unknown.' END), "
            "usage_note = CASE "
            "WHEN usage_origin = 'provider_reported' THEN usage_note "
            "WHEN usage_origin = 'not_applicable' OR stage = 'prepare' "
            "THEN 'Interrupted during local preparation before any inference call; no model usage.' "
            "ELSE 'Interrupted before provider reported usage; consumption unknown.' END "
            "WHERE job_id = ? AND status = 'running'",
            (now, job_id),
        )
    usage_origin = "not_applicable" if stage == "prepare" else "unavailable"
    usage_note = (
        "Preparing source material before any inference call."
        if stage == "prepare"
        else "Inference call in progress; consumption unknown until provider responds."
    )
    return connection.execute(
        "INSERT INTO processing_attempts "
        "(job_id, item_id, source_version_id, task_type, stage, status, provider, model, billing_mode, "
        "started_at, claim_token, usage_origin, cost_origin, usage_note) "
        "VALUES (?, ?, ?, ?, ?, 'running', ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            job_id,
            item_id,
            source_version_id,
            task_type,
            stage,
            provider,
            model,
            billing_mode,
            now,
            claim_token,
            usage_origin,
            "not_applicable_plan" if billing_mode == "chatgpt_plan" else "unavailable",
            usage_note,
        ),
    ).lastrowid


def mark_inference_started(
    connection,
    attempt_id,
    *,
    source_version_id=None,
    provider=None,
    model=None,
    billing_mode="unknown",
):
    """Record that an active attempt has entered model inference."""
    cost_origin = "not_applicable_plan" if billing_mode == "chatgpt_plan" else "unavailable"
    connection.execute(
        "UPDATE processing_attempts SET stage = 'inference', source_version_id = COALESCE(?, source_version_id), "
        "provider = ?, model = ?, billing_mode = ?, usage_origin = 'unavailable', cost_origin = ?, "
        "usage_note = 'Inference call in progress or interrupted; consumption unknown unless reported by provider.' "
        "WHERE id = ?",
        (source_version_id, provider, model, billing_mode, cost_origin, attempt_id),
    )


def _normalize_usage_fields(connection, observation, *, exclude_attempt_id=None, fallback_provider=None, fallback_billing="unknown"):
    obs = dict(observation or {})
    provider = obs.get("provider") if "provider" in obs else fallback_provider
    model = obs.get("model")
    billing_mode = obs.get("billing_mode") or fallback_billing
    usage_origin = obs.get("usage_origin") or "unavailable"
    if usage_origin not in USAGE_ORIGIN_LABELS:
        usage_origin = "unavailable"

    provider_event_id = _safe_identifier(obs.get("provider_event_id"))
    usage_note = redact_text(obs.get("usage_note"), max_len=240)
    rate_limit_note = redact_text(obs.get("rate_limit_note"), max_len=300)

    input_qty = output_qty = total_qty = cached_qty = reasoning_qty = None
    usage_unit = None
    est_in = est_out = None
    est_unit = None

    # Guard against silently double-counting an already-accounted provider event.
    if provider and provider_event_id:
        existing = connection.execute(
            "SELECT id FROM processing_attempts WHERE provider = ? AND provider_event_id = ? AND id <> ?",
            (provider, provider_event_id, exclude_attempt_id or -1),
        ).fetchone()
        if existing:
            provider_event_id = None
            usage_origin = "unavailable"
            usage_note = f"Provider event already accounted on attempt #{existing[0]}; duplicate usage not double-counted."

    if usage_origin == "provider_reported":
        input_qty = _safe_int(obs.get("input_quantity"))
        output_qty = _safe_int(obs.get("output_quantity"))
        total_qty = _safe_int(obs.get("total_quantity"))
        if total_qty is None and input_qty is not None and output_qty is not None:
            total_qty = input_qty + output_qty
        cached_qty = _safe_int(obs.get("cached_input_quantity"))
        reasoning_qty = _safe_int(obs.get("reasoning_output_quantity"))
        usage_unit = redact_text(obs.get("usage_unit") or "tokens", max_len=40)
        if input_qty is None and output_qty is None and total_qty is None:
            usage_origin = "unavailable"
            usage_unit = None
    elif usage_origin == "local_estimate":
        est_in = _safe_int(obs.get("estimate_input_quantity"))
        est_out = _safe_int(obs.get("estimate_output_quantity"))
        est_unit = redact_text(obs.get("estimate_unit") or "est. tokens", max_len=60)
        if est_in is None and est_out is None:
            usage_origin = "unavailable"
            est_unit = None

    cost_origin = obs.get("cost_origin") or (
        "not_applicable_plan" if billing_mode == "chatgpt_plan" else "unavailable"
    )
    cost_usd = _safe_float(obs.get("cost_usd")) if cost_origin in ("provider_reported", "verified_pricing") else None
    if cost_usd is None and cost_origin in ("provider_reported", "verified_pricing"):
        cost_origin = "unavailable"

    return {
        "provider": provider,
        "model": model,
        "billing_mode": billing_mode,
        "provider_event_id": provider_event_id,
        "usage_origin": usage_origin,
        "usage_unit": usage_unit,
        "input_quantity": input_qty,
        "output_quantity": output_qty,
        "total_quantity": total_qty,
        "cached_input_quantity": cached_qty,
        "reasoning_output_quantity": reasoning_qty,
        "estimate_input_quantity": est_in,
        "estimate_output_quantity": est_out,
        "estimate_unit": est_unit,
        "cost_usd": cost_usd,
        "cost_origin": cost_origin,
        "usage_note": usage_note,
        "rate_limit_note": rate_limit_note,
    }


def finish_attempt(
    connection,
    attempt_id,
    *,
    status,
    outcome=None,
    ended_at=None,
    task_type=None,
    stage=None,
    source_version_id=None,
    provider=None,
    model=None,
    billing_mode=None,
    observation=None,
    retry_at=None,
    observed_retry_at=None,
):
    """Finalize an active attempt with safe redacted outcome and observed usage."""
    row = connection.execute(
        "SELECT task_type, stage, source_version_id, provider, model, billing_mode "
        "FROM processing_attempts WHERE id = ?",
        (attempt_id,),
    ).fetchone()
    if not row:
        return None
    cur_task, cur_stage, cur_vid, cur_provider, cur_model, cur_billing = row
    final_task = task_type or cur_task
    final_stage = stage or cur_stage
    final_vid = source_version_id if source_version_id is not None else cur_vid
    base_provider = provider if provider is not None else cur_provider
    base_model = model if model is not None else cur_model
    base_billing = billing_mode or cur_billing
    obs_dict = dict(observation or {})
    if "provider" not in obs_dict:
        obs_dict["provider"] = base_provider
    if not obs_dict.get("model"):
        obs_dict["model"] = base_model
    if not obs_dict.get("billing_mode"):
        obs_dict["billing_mode"] = base_billing
    if final_task == "source_acquisition" and "usage_origin" not in (observation or {}):
        obs_dict["provider"] = None
        obs_dict["model"] = None
        obs_dict["billing_mode"] = "local_no_inference"
        obs_dict["usage_origin"] = "not_applicable"

    fields = _normalize_usage_fields(
        connection,
        obs_dict,
        exclude_attempt_id=attempt_id,
        fallback_provider=base_provider,
        fallback_billing=base_billing,
    )
    connection.execute(
        "UPDATE processing_attempts SET task_type = ?, stage = ?, source_version_id = ?, status = ?, "
        "outcome = ?, ended_at = ?, provider = ?, model = ?, billing_mode = ?, provider_event_id = ?, "
        "usage_origin = ?, usage_unit = ?, input_quantity = ?, output_quantity = ?, total_quantity = ?, "
        "cached_input_quantity = ?, reasoning_output_quantity = ?, estimate_input_quantity = ?, "
        "estimate_output_quantity = ?, estimate_unit = ?, cost_usd = ?, cost_origin = ?, "
        "usage_note = ?, rate_limit_note = ?, retry_at = ?, observed_retry_at = ? WHERE id = ?",
        (
            final_task,
            final_stage,
            final_vid,
            status,
            redact_text(outcome, max_len=300),
            _now_iso(ended_at),
            fields["provider"],
            fields["model"],
            fields["billing_mode"],
            fields["provider_event_id"],
            fields["usage_origin"],
            fields["usage_unit"],
            fields["input_quantity"],
            fields["output_quantity"],
            fields["total_quantity"],
            fields["cached_input_quantity"],
            fields["reasoning_output_quantity"],
            fields["estimate_input_quantity"],
            fields["estimate_output_quantity"],
            fields["estimate_unit"],
            fields["cost_usd"],
            fields["cost_origin"],
            fields["usage_note"],
            fields["rate_limit_note"],
            retry_at,
            observed_retry_at,
            attempt_id,
        ),
    )
    return attempt_id


def record_attempt(
    connection,
    *,
    task_type,
    status,
    started_at,
    ended_at=None,
    job_id=None,
    item_id=None,
    source_version_id=None,
    stage="inference",
    outcome=None,
    provider=None,
    model=None,
    billing_mode="unknown",
    observation=None,
    retry_at=None,
    observed_retry_at=None,
):
    """Durably persist any attempt record (including future task types) with dedup & redaction."""
    obs = dict(observation or {})
    obs.setdefault("provider", provider)
    obs.setdefault("model", model)
    obs.setdefault("billing_mode", billing_mode)
    # Idempotent guard: if (provider, provider_event_id) already exists, return existing id without double-counting.
    ev_id = _safe_identifier(obs.get("provider_event_id"))
    if obs.get("provider") and ev_id:
        existing = connection.execute(
            "SELECT id FROM processing_attempts WHERE provider = ? AND provider_event_id = ?",
            (obs["provider"], ev_id),
        ).fetchone()
        if existing:
            return existing[0]
    fields = _normalize_usage_fields(
        connection, obs, fallback_provider=provider, fallback_billing=billing_mode
    )
    return connection.execute(
        "INSERT INTO processing_attempts "
        "(job_id, item_id, source_version_id, task_type, stage, status, outcome, provider, model, "
        "billing_mode, started_at, ended_at, provider_event_id, usage_origin, usage_unit, "
        "input_quantity, output_quantity, total_quantity, cached_input_quantity, "
        "reasoning_output_quantity, estimate_input_quantity, estimate_output_quantity, "
        "estimate_unit, cost_usd, cost_origin, usage_note, rate_limit_note, retry_at, observed_retry_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            job_id,
            item_id,
            source_version_id,
            task_type,
            stage,
            status,
            redact_text(outcome, max_len=300),
            fields["provider"],
            fields["model"],
            fields["billing_mode"],
            _now_iso(started_at),
            _now_iso(ended_at) if ended_at is not None else None,
            fields["provider_event_id"],
            fields["usage_origin"],
            fields["usage_unit"],
            fields["input_quantity"],
            fields["output_quantity"],
            fields["total_quantity"],
            fields["cached_input_quantity"],
            fields["reasoning_output_quantity"],
            fields["estimate_input_quantity"],
            fields["estimate_output_quantity"],
            fields["estimate_unit"],
            fields["cost_usd"],
            fields["cost_origin"],
            fields["usage_note"],
            fields["rate_limit_note"],
            retry_at,
            observed_retry_at,
        ),
    ).lastrowid

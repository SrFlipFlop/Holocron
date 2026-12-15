"""Durable work/attempt history, usage accounting, and Processing & usage screen."""

import html
import json
import math
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

_REAL_DATETIME = datetime


SCHEMA = """
CREATE TABLE IF NOT EXISTS processing_attempts (
    id INTEGER PRIMARY KEY,
    job_id INTEGER REFERENCES jobs(id),
    item_id INTEGER REFERENCES source_items(id),
    source_version_id INTEGER REFERENCES source_versions(id),
    task_type TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT 'inference',
    status TEXT NOT NULL,
    outcome TEXT,
    provider TEXT,
    model TEXT,
    billing_mode TEXT NOT NULL DEFAULT 'unknown',
    started_at TEXT NOT NULL,
    ended_at TEXT,
    claim_token TEXT,
    provider_event_id TEXT,
    usage_origin TEXT NOT NULL DEFAULT 'unavailable',
    usage_unit TEXT,
    input_quantity INTEGER,
    output_quantity INTEGER,
    total_quantity INTEGER,
    cached_input_quantity INTEGER,
    reasoning_output_quantity INTEGER,
    estimate_input_quantity INTEGER,
    estimate_output_quantity INTEGER,
    estimate_unit TEXT,
    cost_usd REAL,
    cost_origin TEXT NOT NULL DEFAULT 'unavailable',
    usage_note TEXT,
    rate_limit_note TEXT,
    retry_at TEXT,
    observed_retry_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_processing_attempts_provider_event
    ON processing_attempts(provider, provider_event_id)
    WHERE provider IS NOT NULL AND provider_event_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_processing_attempts_started_at
    ON processing_attempts(started_at);
CREATE INDEX IF NOT EXISTS idx_processing_attempts_task_type
    ON processing_attempts(task_type);
CREATE INDEX IF NOT EXISTS idx_processing_attempts_job_id
    ON processing_attempts(job_id);
CREATE INDEX IF NOT EXISTS idx_processing_attempts_job_status
    ON processing_attempts(job_id, status);
CREATE INDEX IF NOT EXISTS idx_processing_attempts_stage_claim
    ON processing_attempts(stage, claim_token);
"""

_SECRET_PATTERNS = (
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE),
    re.compile(r"Basic\s+[A-Za-z0-9+/=]{6,}", re.IGNORECASE),
    re.compile(r"eyJ[A-Za-z0-9_-]{4,}(?:\.[A-Za-z0-9_-]{2,}){1,2}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"\b(?:rt|at|oaiapp_secret)_[A-Za-z0-9._-]{6,}"),
    re.compile(
        r'"(?:access_token|refresh_token|id_token|client_secret|authorization|password|cookie|set-cookie)"\s*:\s*"[^"]*"',
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:access_token|refresh_token|id_token|client_secret|password|authorization)=[^\s&;,\"']+",
        re.IGNORECASE,
    ),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
)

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


def initialize(connection):
    """Ensure durable processing attempt and usage tables exist."""
    connection.executescript(SCHEMA)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(processing_attempts)")}
    if "observed_retry_at" not in columns:
        connection.execute("ALTER TABLE processing_attempts ADD COLUMN observed_retry_at TEXT")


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


def redact_text(value, max_len=300):
    """Remove credentials, tokens, auth payloads, and emails from diagnostic text."""
    if value is None:
        return None
    text = " ".join(str(value).split())
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[redacted]", text)
    text = text.strip()
    if not text:
        return None
    return text[:max_len]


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


def _esc(value):
    return html.escape(str(value), quote=True)


def _fmt_int(value):
    return f"{value:,}"


def _format_duration(started_iso, ended_iso, now_dt):
    start_dt = _parse_iso(started_iso)
    end_dt = _parse_iso(ended_iso) if ended_iso else now_dt
    if not start_dt or not end_dt:
        return "Unknown"
    seconds = max(0, int((end_dt - start_dt).total_seconds()))
    if seconds < 60:
        return f"{seconds}s"
    minutes, rem = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {rem}s"
    hours, rem_m = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {rem_m}m"
    days, rem_h = divmod(hours, 24)
    return f"{days}d {rem_h}h"


def _effective_status(attempt, job_map, now_iso):
    status = attempt["status"]
    if status == "running" and attempt["job_id"] is not None:
        job = job_map.get(attempt["job_id"])
        if not job or job["status"] != "running":
            return "interrupted"
        if job["lease_until"]:
            lease_dt = _parse_iso(job["lease_until"])
            now_dt = _parse_iso(now_iso)
            lease_active = (lease_dt > now_dt) if (lease_dt and now_dt) else (job["lease_until"] > now_iso)
            if not lease_active:
                return "interrupted"
        if attempt["claim_token"] and job["claim_token"] and attempt["claim_token"] != job["claim_token"]:
            return "interrupted"
    return status


def _is_local_no_inference(attempt):
    return attempt["usage_origin"] == "not_applicable" or attempt["stage"] == "prepare"


def _default_interrupted_outcome(attempt):
    if attempt["effective_usage_origin"] == "not_applicable":
        return "Interrupted during local preparation before inference; no inference call made."
    return "Interrupted before completion; consumption unknown."


def _usage_summary_text(attempt, effective_status):
    origin = attempt.get("effective_usage_origin") or attempt["usage_origin"]
    if origin == "not_applicable":
        if effective_status == "interrupted":
            return "No inference (interrupted during local preparation)"
        return "No inference (local step)"
    if effective_status == "interrupted" and origin != "provider_reported":
        return "Unavailable (unknown — interrupted before completion)"
    if origin == "provider_reported":
        unit = attempt["usage_unit"] or "tokens"
        parts = []
        if attempt["input_quantity"] is not None:
            parts.append(f"{_fmt_int(attempt['input_quantity'])} in")
        if attempt["output_quantity"] is not None:
            parts.append(f"{_fmt_int(attempt['output_quantity'])} out")
        if attempt["total_quantity"] is not None:
            parts.append(f"{_fmt_int(attempt['total_quantity'])} total")
        return f"Provider-reported: {' / '.join(parts)} {unit}"
    if origin == "local_estimate":
        unit = attempt["estimate_unit"] or "est. tokens"
        parts = []
        if attempt["estimate_input_quantity"] is not None:
            parts.append(f"~{_fmt_int(attempt['estimate_input_quantity'])} in")
        if attempt["estimate_output_quantity"] is not None:
            parts.append(f"~{_fmt_int(attempt['estimate_output_quantity'])} out")
        return f"Local estimate (unmeasured): {' / '.join(parts)} {unit}"
    return "Unavailable (unknown)"


def _cost_text(attempt):
    if attempt["cost_origin"] in ("provider_reported", "verified_pricing") and attempt["cost_usd"] is not None:
        return f"${attempt['cost_usd']:.4f} ({attempt['cost_origin'].replace('_', ' ')})"
    if attempt["billing_mode"] == "chatgpt_plan" or attempt["cost_origin"] == "not_applicable_plan":
        return "Included in plan (not separately billed)"
    if attempt["billing_mode"] in ("local_no_inference", "fixture"):
        return "Not billed"
    return "Unavailable"


def _aggregate_rows(attempts, key_fn):
    groups = {}
    for attempt in attempts:
        key = key_fn(attempt)
        bucket = groups.setdefault(key, {
            "attempts": 0,
            "measured_attempts": 0,
            "in_qty": None,
            "in_known": 0,
            "out_qty": None,
            "out_known": 0,
            "tot_qty": None,
            "tot_known": 0,
            "partial_measured": 0,
            "units": set(),
            "estimated_attempts": 0,
            "est_in": None,
            "est_in_known": 0,
            "est_out": None,
            "est_out_known": 0,
            "est_units": set(),
            "unavailable_attempts": 0,
            "no_inference_attempts": 0,
            "known_cost_attempts": 0,
            "cost_usd": 0.0,
            "billing_modes": set(),
        })
        bucket["attempts"] += 1
        bucket["billing_modes"].add(attempt["billing_mode"])
        origin = attempt["effective_usage_origin"]
        if origin == "provider_reported":
            bucket["measured_attempts"] += 1
            if attempt["input_quantity"] is not None:
                bucket["in_qty"] = (bucket["in_qty"] or 0) + attempt["input_quantity"]
                bucket["in_known"] += 1
            if attempt["output_quantity"] is not None:
                bucket["out_qty"] = (bucket["out_qty"] or 0) + attempt["output_quantity"]
                bucket["out_known"] += 1
            if attempt["total_quantity"] is not None:
                bucket["tot_qty"] = (bucket["tot_qty"] or 0) + attempt["total_quantity"]
                bucket["tot_known"] += 1
            if (
                attempt["input_quantity"] is None
                or attempt["output_quantity"] is None
                or attempt["total_quantity"] is None
            ):
                bucket["partial_measured"] += 1
            if attempt["usage_unit"]:
                bucket["units"].add(attempt["usage_unit"])
        elif origin == "local_estimate":
            bucket["estimated_attempts"] += 1
            if attempt["estimate_input_quantity"] is not None:
                bucket["est_in"] = (bucket["est_in"] or 0) + attempt["estimate_input_quantity"]
                bucket["est_in_known"] += 1
            if attempt["estimate_output_quantity"] is not None:
                bucket["est_out"] = (bucket["est_out"] or 0) + attempt["estimate_output_quantity"]
                bucket["est_out_known"] += 1
            if attempt["estimate_unit"]:
                bucket["est_units"].add(attempt["estimate_unit"])
        elif origin == "not_applicable":
            bucket["no_inference_attempts"] += 1
        else:
            bucket["unavailable_attempts"] += 1
        if attempt["cost_origin"] in ("provider_reported", "verified_pricing") and attempt["cost_usd"] is not None:
            bucket["known_cost_attempts"] += 1
            bucket["cost_usd"] += attempt["cost_usd"]
    return groups


def _fmt_qty(value, known, total, label, *, prefix=""):
    if known == 0 or value is None:
        return f"unknown {label}"
    text = f"{prefix}{_fmt_int(value)} {label}"
    if known < total:
        text += f" ({known}/{total} known)"
    return text


def _render_agg_cells(bucket):
    if bucket["measured_attempts"]:
        m = bucket["measured_attempts"]
        unit = ", ".join(sorted(bucket["units"])) or "tokens"
        in_str = _fmt_qty(bucket["in_qty"], bucket["in_known"], m, "in")
        out_str = _fmt_qty(bucket["out_qty"], bucket["out_known"], m, "out")
        tot_str = _fmt_qty(bucket["tot_qty"], bucket["tot_known"], m, f"total {_esc(unit)}")
        measured_cell = f"{in_str} / {out_str} ({tot_str}; {m} measured)"
    elif bucket["no_inference_attempts"] == bucket["attempts"]:
        measured_cell = "No inference"
    else:
        measured_cell = "Unavailable"

    if bucket["estimated_attempts"]:
        e = bucket["estimated_attempts"]
        est_unit = ", ".join(sorted(bucket["est_units"])) or "est. tokens"
        ein = _fmt_qty(bucket["est_in"], bucket["est_in_known"], e, "in", prefix="~")
        eout = _fmt_qty(bucket["est_out"], bucket["est_out_known"], e, "out", prefix="~")
        est_cell = f"{ein} / {eout} ({_esc(est_unit)}; {e} estimated)"
    else:
        est_cell = "None"

    unknown_cell = str(bucket["unavailable_attempts"])
    if bucket["partial_measured"]:
        unknown_cell += f" (+{bucket['partial_measured']} partial)"
    if bucket["known_cost_attempts"]:
        if bucket["known_cost_attempts"] == bucket["attempts"]:
            suffix = ""
        elif "chatgpt_plan" in bucket["billing_modes"]:
            suffix = f" ({bucket['known_cost_attempts']} billed; +plan usage)"
        else:
            suffix = f" ({bucket['known_cost_attempts']}/{bucket['attempts']} known)"
        cost_cell = f"${bucket['cost_usd']:.4f}{suffix}"
    elif bucket["billing_modes"] == {"chatgpt_plan"}:
        cost_cell = "Included in plan"
    elif bucket["billing_modes"].issubset({"local_no_inference", "fixture"}):
        cost_cell = "Not billed"
    else:
        cost_cell = "Unavailable"
    return (
        f"<td>{bucket['attempts']}</td>"
        f"<td>{measured_cell}</td>"
        f"<td>{est_cell}</td>"
        f"<td>{unknown_cell}</td>"
        f"<td>{cost_cell}</td>"
    )


_CSS = """<style>
.pu-wrap{display:grid;gap:22px}
.pu-card{min-width:0;background:var(--panel,#151f25);border:1px solid var(--line,#2c383e);border-radius:6px;padding:20px}
.pu-card h2,.pu-card h3{margin-top:0}
.pu-stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin:12px 0}
.pu-stat{background:var(--bg,#0e161b);border:1px solid var(--line,#2c383e);border-radius:5px;padding:12px}
.pu-stat small{display:block;color:var(--muted,#a0afa9);margin-bottom:4px}
.pu-stat strong{font-size:16px}
.pu-banner{border:1px solid var(--gold,#c8aa73);background:#1b1a14;color:#f1dfb8;padding:12px 16px;border-radius:5px;margin:10px 0}
.pu-note{border-left:2px solid var(--accent,#8edbc3);padding-left:14px;color:var(--muted,#a0afa9);font-size:13px}
.pu-filters{display:flex;flex-wrap:wrap;gap:12px;align-items:end;margin:12px 0}
.pu-filters label{min-width:160px;flex:1}
.pu-filters select{margin:4px 0 0}
.pu-table-wrap{overflow-x:auto;margin:10px 0}
.pu-table{width:100%;border-collapse:collapse;font-size:13px}
.pu-table th,.pu-table td{text-align:left;padding:10px 12px;border-bottom:1px solid var(--line,#2c383e);vertical-align:top}
.pu-table th{color:var(--muted,#a0afa9);font-weight:600;white-space:nowrap}
.pu-job{border-top:1px solid var(--line,#2c383e);padding:16px 0}
.pu-job:first-of-type{border-top:0;padding-top:0}
.pu-controls{display:flex;flex-wrap:wrap;gap:12px;align-items:end;margin-top:8px}
.pu-controls form{margin:0;display:flex;gap:8px;align-items:end;flex-wrap:wrap}
.pu-controls input{width:100px;margin:4px 0 0}
.pu-kv{display:grid;grid-template-columns:minmax(150px,220px) minmax(0,1fr);gap:8px 16px;margin:12px 0}
.pu-kv dt{color:var(--muted,#a0afa9);font-size:13px}
.pu-kv dd{margin:0}
@media(max-width:700px){.pu-kv{grid-template-columns:1fr}}
</style>"""


_ATTEMPT_SELECT_COLS = (
    "a.id, a.job_id, a.item_id, a.source_version_id, a.task_type, a.stage, a.status, "
    "a.outcome, a.provider, a.model, a.billing_mode, a.started_at, a.ended_at, a.claim_token, "
    "a.provider_event_id, a.usage_origin, a.usage_unit, a.input_quantity, a.output_quantity, "
    "a.total_quantity, a.cached_input_quantity, a.reasoning_output_quantity, "
    "a.estimate_input_quantity, a.estimate_output_quantity, a.estimate_unit, "
    "a.cost_usd, a.cost_origin, a.usage_note, a.rate_limit_note, a.retry_at, a.observed_retry_at, "
    "COALESCE((SELECT title FROM source_versions WHERE id = a.source_version_id), "
    "(SELECT title FROM source_versions WHERE item_id = a.item_id ORDER BY id DESC LIMIT 1), "
    "(SELECT original_url FROM source_items WHERE id = a.item_id))"
)


def _attempt_from_row(row, job_map, now_iso):
    item = {
        "id": row[0],
        "job_id": row[1],
        "item_id": row[2],
        "source_version_id": row[3],
        "task_type": row[4],
        "stage": row[5],
        "status": row[6],
        "outcome": row[7],
        "provider": row[8],
        "model": row[9],
        "billing_mode": row[10],
        "started_at": row[11],
        "ended_at": row[12],
        "claim_token": row[13],
        "provider_event_id": row[14],
        "usage_origin": row[15],
        "usage_unit": row[16],
        "input_quantity": row[17],
        "output_quantity": row[18],
        "total_quantity": row[19],
        "cached_input_quantity": row[20],
        "reasoning_output_quantity": row[21],
        "estimate_input_quantity": row[22],
        "estimate_output_quantity": row[23],
        "estimate_unit": row[24],
        "cost_usd": row[25],
        "cost_origin": row[26],
        "usage_note": row[27],
        "rate_limit_note": row[28],
        "retry_at": row[29],
        "observed_retry_at": row[30],
        "source_label": row[31],
    }
    item["effective_status"] = _effective_status(item, job_map, now_iso)
    if item["usage_origin"] == "provider_reported":
        item["effective_usage_origin"] = "provider_reported"
    elif _is_local_no_inference(item):
        item["effective_usage_origin"] = "not_applicable"
    elif item["effective_status"] == "interrupted":
        item["effective_usage_origin"] = "unavailable"
    else:
        item["effective_usage_origin"] = item["usage_origin"]
    return item


def _load_attempts(connection, job_map, now_iso):
    rows = connection.execute(
        f"SELECT {_ATTEMPT_SELECT_COLS} "
        "FROM processing_attempts a ORDER BY a.started_at DESC, a.id DESC"
    ).fetchall()
    return [_attempt_from_row(row, job_map, now_iso) for row in rows]


def _render_attempt_detail(connection, attempt_id, *, now=None):
    now_dt = now or datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    row = connection.execute(
        f"SELECT {_ATTEMPT_SELECT_COLS}, j.status, j.lease_until, j.claim_token "
        "FROM processing_attempts a LEFT JOIN jobs j ON j.id = a.job_id "
        "WHERE a.id = ?",
        (attempt_id,),
    ).fetchone()
    if not row:
        return None
    job_map = (
        {row[1]: {"status": row[32], "lease_until": row[33], "claim_token": row[34]}}
        if row[1] is not None and row[32] is not None
        else {}
    )
    attempt = _attempt_from_row(row, job_map, now_iso)
    eff_status = attempt["effective_status"]
    source_html = (
        f'<a href="/items/{attempt["item_id"]}">{_esc(attempt["source_label"] or f"Source item #{attempt["item_id"]}")}</a>'
        if attempt["item_id"] is not None
        else "Not source-specific"
    )
    if attempt["source_version_id"] is not None:
        source_html += f' · <a href="/sources/{attempt["source_version_id"]}">Source version #{attempt["source_version_id"]}</a>'

    usage_rows = ""
    if attempt["effective_usage_origin"] == "provider_reported":
        unit = attempt["usage_unit"] or "tokens"
        usage_rows += (
            f"<dt>Measured input ({_esc(unit)})</dt><dd>{_fmt_int(attempt['input_quantity']) if attempt['input_quantity'] is not None else 'Unavailable'}</dd>"
            f"<dt>Measured output ({_esc(unit)})</dt><dd>{_fmt_int(attempt['output_quantity']) if attempt['output_quantity'] is not None else 'Unavailable'}</dd>"
            f"<dt>Measured total ({_esc(unit)})</dt><dd>{_fmt_int(attempt['total_quantity']) if attempt['total_quantity'] is not None else 'Unavailable'}</dd>"
        )
        if attempt["cached_input_quantity"] is not None:
            usage_rows += f"<dt>Cached input ({_esc(unit)})</dt><dd>{_fmt_int(attempt['cached_input_quantity'])}</dd>"
        if attempt["reasoning_output_quantity"] is not None:
            usage_rows += f"<dt>Reasoning output ({_esc(unit)})</dt><dd>{_fmt_int(attempt['reasoning_output_quantity'])}</dd>"
    elif attempt["effective_usage_origin"] == "local_estimate":
        est_unit = attempt["estimate_unit"] or "est. tokens"
        usage_rows += (
            "<dt>Measured provider usage</dt><dd>Unavailable (provider did not report usage)</dd>"
            f"<dt>Local estimate ({_esc(est_unit)})</dt><dd>"
            f"~{_fmt_int(attempt['estimate_input_quantity']) if attempt['estimate_input_quantity'] is not None else 'unknown'} in / "
            f"~{_fmt_int(attempt['estimate_output_quantity']) if attempt['estimate_output_quantity'] is not None else 'unknown'} out</dd>"
        )
    elif attempt["effective_usage_origin"] == "not_applicable":
        usage_rows += "<dt>Inference usage</dt><dd>No model inference performed</dd>"
    else:
        usage_rows += "<dt>Measured provider usage</dt><dd>Unavailable (unknown; never treated as zero)</dd>"

    body = (
        _CSS
        + '<section class="pu-wrap"><p><a href="/processing">← Processing &amp; usage</a> · '
        '<a href="/backlog">Work backlog</a></p>'
        + f'<div class="pu-card"><p class="eyebrow">TASK ATTEMPT #{attempt["id"]}</p>'
        + f'<h1>{_esc(attempt["task_type"])} · {_esc(eff_status)}</h1>'
        + '<dl class="pu-kv">'
        + f'<dt>Task type</dt><dd>{_esc(attempt["task_type"])}</dd>'
        + f'<dt>Stage</dt><dd>{_esc(attempt["stage"])}</dd>'
        + f'<dt>Status</dt><dd>{_esc(eff_status)}</dd>'
        + f'<dt>Associated source</dt><dd>{source_html}</dd>'
        + f'<dt>Provider</dt><dd>{_esc(attempt["provider"] or "None (local)")}</dd>'
        + f'<dt>Model</dt><dd>{_esc(attempt["model"] or "None")}</dd>'
        + f'<dt>Billing classification</dt><dd>{_esc(BILLING_LABELS.get(attempt["billing_mode"], attempt["billing_mode"]))}</dd>'
        + f'<dt>Started at (UTC)</dt><dd>{_esc(attempt["started_at"])}</dd>'
        + f'<dt>Ended at (UTC)</dt><dd>{_esc(attempt["ended_at"] or ("Interrupted (no end recorded)" if eff_status == "interrupted" else "In progress"))}</dd>'
        + f'<dt>Duration</dt><dd>{_esc(_format_duration(attempt["started_at"], attempt["ended_at"], now_dt))}</dd>'
        + f'<dt>Usage provenance</dt><dd>{_esc(USAGE_ORIGIN_LABELS.get(attempt["effective_usage_origin"], attempt["effective_usage_origin"]))}</dd>'
        + usage_rows
        + f'<dt>Cost</dt><dd>{_esc(_cost_text(attempt))}</dd>'
        + f'<dt>Provider event ID</dt><dd>{_esc(attempt["provider_event_id"] or "Not reported")}</dd>'
        + f'<dt>Next eligible / reset</dt><dd>{_esc(attempt["retry_at"] or "None recorded")}</dd>'
        + (
            f'<dt>Observed publisher wait</dt><dd>{_esc(attempt["observed_retry_at"])}</dd>'
            if attempt["observed_retry_at"]
            else ""
        )
        + f'<dt>Rate-limit signal</dt><dd>{_esc(attempt["rate_limit_note"] or "Not reported")}</dd>'
        + f'<dt>Usage provenance note</dt><dd>{_esc(attempt["usage_note"] or "None")}</dd>'
        + f'<dt>Attempt outcome</dt><dd>{_esc(attempt["outcome"] or (_default_interrupted_outcome(attempt) if eff_status == "interrupted" else "No outcome recorded"))}</dd>'
        + "</dl></div></section>"
    )
    return f"Attempt #{attempt['id']}", body


def render(connection, path, *, now=None):
    """Render Processing & usage (/processing, /backlog) or attempt drill-down."""
    location = urlsplit(path)
    detail_match = re.fullmatch(r"/(?:processing|backlog)/attempts/(\d+)", location.path)
    if detail_match:
        return _render_attempt_detail(connection, int(detail_match[1]), now=now)
    if location.path not in ("/backlog", "/processing"):
        return None

    now_dt = now or datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    params = parse_qs(location.query)
    period = params.get("period", ["all"])[0]
    if period not in ("all", "24h", "7d", "30d"):
        period = "all"
    task_filter = params.get("task_type", [""])[0].strip()

    from . import scheduling, source_links
    snapshot = scheduling.load_snapshot(connection, now_dt)
    rt = snapshot.policy
    auth_pause = snapshot.auth_pause
    pause = snapshot.provider_pause
    jobs_rows = connection.execute(
        "SELECT j.id, j.item_id, i.original_url, j.status, j.created_at, j.attempts, "
        "j.retry_at, j.last_error, j.priority, j.lease_until, j.claim_token, i.status, "
        "COALESCE((SELECT title FROM source_versions WHERE item_id = j.item_id ORDER BY id DESC LIMIT 1), "
        "(SELECT title FROM discoveries WHERE item_id = j.item_id ORDER BY id LIMIT 1), i.original_url) "
        "FROM jobs j JOIN source_items i ON i.id = j.item_id ORDER BY j.priority DESC, "
        f"EXISTS(SELECT 1 FROM captures c WHERE c.item_id = j.item_id AND c.provenance IN {scheduling.MANUAL_PROVENANCES_SQL}) DESC, j.id"
    ).fetchall()
    job_map = {
        row[0]: {"status": row[3], "lease_until": row[9], "claim_token": row[10]}
        for row in jobs_rows
    }
    all_attempts = _load_attempts(connection, job_map, now_iso)

    cutoff = None
    if period == "24h":
        cutoff = (now_dt - timedelta(hours=24)).isoformat()
    elif period == "7d":
        cutoff = (now_dt - timedelta(days=7)).isoformat()
    elif period == "30d":
        cutoff = (now_dt - timedelta(days=30)).isoformat()

    filtered = [
        a for a in all_attempts
        if (cutoff is None or a["started_at"] >= cutoff)
        and (not task_filter or a["task_type"] == task_filter)
    ]

    active_attempts = [a for a in all_attempts if a["effective_status"] == "running"]
    waiting_jobs = [row for row in jobs_rows if row[3] in ("waiting", "retry_at", "needs_owner_action")]
    oldest_queued = min((row[4] for row in waiting_jobs), default=None)
    oldest_age = _format_duration(oldest_queued, now_iso, now_dt) if oldest_queued else "None queued"

    body = _CSS + '<section class="pu-wrap">'
    body += (
        '<p><a href="/inbox">← Inbox</a> · <a href="/settings">Runtime settings</a></p>'
        '<p class="eyebrow">SHARED PROCESSING &amp; USAGE MONITOR</p>'
        "<h1>Processing &amp; usage</h1>"
        '<p class="lead">Durable activity, work backlog controls, and honest observed consumption across task types, providers, models, and periods.</p>'
    )

    admitted = connection.execute("SELECT COUNT(*) FROM analysis_admissions WHERE admitted_at > ?", ((now_dt - timedelta(hours=24)).isoformat(),)).fetchone()[0]
    body += ('<div class="pu-banner">Allowed analysis hours: ' + _esc(rt['hours_start']) + '–' + _esc(rt['hours_end']) + ' ' + _esc(rt['timezone']) +
             ' (equal times: all day). Workload cap: ' + _esc(str(rt['workload_cap']) if rt['workload_cap'] else 'uncapped') +
             ' · ' + str(admitted) + ' analysis admissions in the last rolling 24 hours, including retries. Acquisition and eligibility waits are not inference attempts. '
             'Process now bypasses hours once; other waits still apply.</div>')
    if auth_pause:
        body += (
            f'<div class="pu-banner"><strong>Provider authentication pause:</strong> {_esc(auth_pause)} · '
            "Owner action required (reconnect or resolve eligibility, then Retry job).</div>"
        )
    if pause:
        body += (
            f'<div class="pu-banner"><strong>Provider pause:</strong> {_esc(pause[0])} · '
            f'Observed provider reset: {_esc(pause[1] or "not supplied; owner retry required")}</div>'
        )
    if not rt["analysis_enabled"]:
        body += (
            '<div class="pu-banner">Background analysis is paused in <a href="/settings">Settings</a>. '
            "Queued items remain durable; an active call may finish.</div>"
        )

    # Current activity card
    body += '<div class="pu-card"><h2>Current activity</h2><div class="pu-stats">'
    body += f'<div class="pu-stat"><small>Active work</small><strong>{len(active_attempts)} running</strong></div>'
    body += f'<div class="pu-stat"><small>Queued / waiting</small><strong>{len(waiting_jobs)} items</strong></div>'
    body += f'<div class="pu-stat"><small>Oldest queued age</small><strong>{_esc(oldest_age)}</strong></div>'
    body += f'<div class="pu-stat"><small>Background analysis</small><strong>{"Enabled" if rt["analysis_enabled"] else "Paused"}</strong></div>'
    body += f'<div class="pu-stat"><small>Recorded attempts</small><strong>{len(all_attempts)} total</strong></div>'
    body += "</div>"
    if active_attempts:
        for active in active_attempts:
            src = (
                f'<a href="/items/{active["item_id"]}">{_esc(active["source_label"] or f"Source item #{active["item_id"]}")}</a>'
                if active["item_id"] is not None
                else "Not source-specific"
            )
            body += (
                f'<p>Running: <strong>{_esc(active["task_type"])}</strong> ({_esc(active["stage"])}) · '
                f'{src} · {_esc(active["provider"] or "local")}/{_esc(active["model"] or "none")} · '
                f'Elapsed {_esc(_format_duration(active["started_at"], None, now_dt))} · '
                f'<a href="/processing/attempts/{active["id"]}">Inspect attempt #{active["id"]}</a></p>'
            )
    else:
        body += '<p class="meta">No attempt is currently running.</p>'
    body += "</div>"

    # Observed consumption card
    task_types = sorted({a["task_type"] for a in all_attempts})
    period_options = "".join(
        f'<option value="{val}"{" selected" if period == val else ""}>{label}</option>'
        for val, label in (
            ("all", "All time"),
            ("24h", "Last 24 hours"),
            ("7d", "Last 7 days"),
            ("30d", "Last 30 days"),
        )
    )
    task_options = '<option value="">All task types</option>' + "".join(
        f'<option value="{_esc(tt)}"{" selected" if task_filter == tt else ""}>{_esc(tt)}</option>'
        for tt in task_types
    )
    body += (
        '<div class="pu-card"><h2>Observed consumption</h2>'
        '<p class="pu-note">Provider-reported usage, local character-based estimates, and unavailable/unknown attempts '
        "are kept strictly separate. Unknown consumption is never zero, and attempt counts are not remaining token balances. "
        "ChatGPT plan remaining allowance is not exposed by the Responses API; check ChatGPT Settings → Usage directly.</p>"
        f'<form method="get" action="{_esc(location.path)}" class="pu-filters">'
        f'<label>Time period<select name="period">{period_options}</select></label>'
        f'<label>Task type<select name="task_type">{task_options}</select></label>'
        '<button type="submit">Apply filter</button></form>'
    )

    by_task = _aggregate_rows(filtered, lambda a: a["task_type"])
    by_source = _aggregate_rows(filtered, lambda a: a["item_id"])
    source_labels = {row[1]: row[12] for row in jobs_rows if row[12]}
    for a in filtered:
        if a["item_id"] is not None and a["item_id"] not in source_labels and a["source_label"]:
            source_labels[a["item_id"]] = a["source_label"]
    by_provider_model = _aggregate_rows(
        filtered,
        lambda a: (a["provider"] or "local", a["model"] or "none", a["billing_mode"]),
    )
    by_day = _aggregate_rows(filtered, lambda a: (a["started_at"] or "unknown")[:10])

    body += "<h3>By task type</h3>"
    if by_task:
        body += (
            '<div class="pu-table-wrap"><table class="pu-table"><thead><tr>'
            "<th>Task type</th><th>Attempts</th><th>Measured provider usage</th>"
            "<th>Local estimate (unmeasured)</th><th>Unknown attempts</th><th>Cost</th>"
            "</tr></thead><tbody>"
        )
        for tt, bucket in sorted(by_task.items()):
            body += f"<tr><td><strong>{_esc(tt)}</strong></td>{_render_agg_cells(bucket)}</tr>"
        body += "</tbody></table></div>"
    else:
        body += '<p class="meta">No recorded attempts match this filter.</p>'

    body += "<h3>By source</h3>"
    if by_source:
        body += (
            '<div class="pu-table-wrap"><table class="pu-table"><thead><tr>'
            "<th>Source</th><th>Attempts</th><th>Measured provider usage</th>"
            "<th>Local estimate (unmeasured)</th><th>Unknown attempts</th><th>Cost</th>"
            "</tr></thead><tbody>"
        )
        def _source_label(src_id):
            if src_id is None:
                return "Not source-specific"
            return source_labels.get(src_id) or f"Source item #{src_id}"

        for src_id, bucket in sorted(
            by_source.items(),
            key=lambda pair: (pair[0] is None, _source_label(pair[0]).casefold(), pair[0] or 0),
        ):
            src_label = _source_label(src_id)
            src_cell = (
                f'<a href="/items/{src_id}">{_esc(src_label)}</a>'
                if src_id is not None
                else f"<strong>{_esc(src_label)}</strong>"
            )
            body += f"<tr><td>{src_cell}</td>{_render_agg_cells(bucket)}</tr>"
        body += "</tbody></table></div>"
    else:
        body += '<p class="meta">No source activity recorded for this filter.</p>'

    body += "<h3>By provider, model &amp; billing</h3>"
    if by_provider_model:
        body += (
            '<div class="pu-table-wrap"><table class="pu-table"><thead><tr>'
            "<th>Provider / model</th><th>Billing mode</th><th>Attempts</th>"
            "<th>Measured provider usage</th><th>Local estimate (unmeasured)</th>"
            "<th>Unknown attempts</th><th>Cost</th>"
            "</tr></thead><tbody>"
        )
        for (prov, mod, bill), bucket in sorted(by_provider_model.items()):
            bill_label = BILLING_LABELS.get(bill, bill)
            body += (
                f"<tr><td><strong>{_esc(prov)}</strong> / {_esc(mod)}</td>"
                f"<td>{_esc(bill_label)}</td>{_render_agg_cells(bucket)}</tr>"
            )
        body += "</tbody></table></div>"
    else:
        body += '<p class="meta">No provider or model usage recorded for this filter.</p>'

    body += "<h3>By time period (UTC day)</h3>"
    if by_day:
        body += (
            '<div class="pu-table-wrap"><table class="pu-table"><thead><tr>'
            "<th>UTC date</th><th>Attempts</th><th>Measured provider usage</th>"
            "<th>Local estimate (unmeasured)</th><th>Unknown attempts</th><th>Cost</th>"
            "</tr></thead><tbody>"
        )
        for day, bucket in sorted(by_day.items(), reverse=True):
            body += f"<tr><td><strong>{_esc(day)}</strong></td>{_render_agg_cells(bucket)}</tr>"
        body += "</tbody></table></div>"
    else:
        body += '<p class="meta">No time-period activity recorded for this filter.</p>'
    body += "</div>"

    # Durable attempt history card
    body += '<div class="pu-card"><h2>Attempt history</h2>'
    if filtered:
        body += (
            '<div class="pu-table-wrap"><table class="pu-table"><thead><tr>'
            "<th>Attempt</th><th>Started (UTC)</th><th>Task type</th><th>Source</th>"
            "<th>Provider / model</th><th>Billing</th><th>Status</th>"
            "<th>Usage &amp; provenance</th><th>Outcome</th>"
            "</tr></thead><tbody>"
        )
        for attempt in filtered[:100]:
            eff_status = attempt["effective_status"]
            src_cell = (
                f'<a href="/items/{attempt["item_id"]}">{_esc(attempt["source_label"] or f"Item #{attempt["item_id"]}")}</a>'
                if attempt["item_id"] is not None
                else "Not source-specific"
            )
            bill_short = {
                "chatgpt_plan": "ChatGPT plan",
                "separately_billed_api": "Separately billed API",
                "local_no_inference": "Local",
                "fixture": "Fixture",
            }.get(attempt["billing_mode"], attempt["billing_mode"])
            outcome_text = attempt["outcome"] or (
                _default_interrupted_outcome(attempt)
                if eff_status == "interrupted"
                else "In progress" if eff_status == "running" else "Completed"
            )
            body += (
                f'<tr><td><a href="/processing/attempts/{attempt["id"]}">#{attempt["id"]}</a></td>'
                f'<td>{_esc(attempt["started_at"])}<br><small>{_esc(_format_duration(attempt["started_at"], attempt["ended_at"], now_dt))}</small></td>'
                f'<td>{_esc(attempt["task_type"])}</td>'
                f"<td>{src_cell}</td>"
                f'<td>{_esc(attempt["provider"] or "local")} / {_esc(attempt["model"] or "none")}</td>'
                f"<td>{_esc(bill_short)}</td>"
                f"<td>{_esc(eff_status)}</td>"
                f"<td>{_esc(_usage_summary_text(attempt, eff_status))}</td>"
                f"<td>{_esc(outcome_text)}</td></tr>"
            )
        body += "</tbody></table></div>"
    else:
        body += '<p class="meta">No durable attempts have been recorded yet.</p>'
    body += "</div>"

    # Work backlog & existing queue controls card (preserves all /backlog controls & semantics)
    body += (
        '<div class="pu-card"><h2>Work backlog</h2>'
        "<p>Higher priority first, then manual captures, then oldest jobs.</p>"
        f'<p>{sum(job[5] for job in jobs_rows)} attempted · {sum(job[3] == "proposed" for job in jobs_rows)} completed</p>'
    )
    if not jobs_rows:
        body += '<p class="meta">No queued or historical ingestion jobs yet.</p>'
    attempts_by_job = {}
    for attempt in all_attempts:
        if attempt["job_id"] is not None:
            attempts_by_job.setdefault(attempt["job_id"], []).append(attempt)

    for jid, iid, url, status, created, attempts_count, retry, error, priority, lease, _, item_status, title in jobs_rows:
        resolved = status == "resolved" or source_links.is_resolved(connection, iid)
        decision = scheduling.eligibility(
            connection,
            jid,
            now_dt,
            snapshot=snapshot,
            job_row=(iid, status, retry, lease, attempts_count, error),
            resolved=resolved,
        )
        reason = decision[1]
        eligible = (
            "completed" if status == "proposed"
            else "resolved" if resolved
            else "running; lease until " + scheduling.format_time(decision[2], rt, tz=snapshot.tz)
            if decision[1].startswith("Running;") else scheduling.format_time(decision[2], rt, tz=snapshot.tz)
        )
        age = _format_duration(created, now_iso, now_dt)
        latest_link = ""
        job_attempts = attempts_by_job.get(jid) or []
        if job_attempts:
            latest = job_attempts[0]
            latest_link = f' · <a href="/processing/attempts/{latest["id"]}">Latest attempt #{latest["id"]}</a>'
        body += (
            f'<article class="pu-job"><h3><a href="/items/{iid}">{_esc(url or title)}</a></h3>'
            f'<p>State: {_esc(status)} · Queued since: {_esc(created)} (age {_esc(age)}){latest_link}</p>'
            f'<p>Attempts: {attempts_count} · Next eligible: {_esc(eligible)}</p>'
            f'<p>Pause reason: {_esc(reason)} · Lease: {_esc(lease or "none")}</p>'
            + (f'<p>Last observed issue: {_esc(redact_text(error))}</p>' if error else '')
            + f'<p>Priority: {priority}</p>'
            '<div class="pu-controls">'
            f'<form method="post" action="/jobs/{jid}/priority">'
            '<label>Priority (higher first)<input type="number" name="priority" min="-100" max="100" required></label>'
            "<button>Set priority</button></form>"
            + (f'<form method="post" action="/jobs/{jid}/retry"><button>Retry job</button></form>' if not resolved else '')
            + (f'<form method="post" action="/jobs/{jid}/process-now"><button>Process now</button></form>' if not resolved and status not in ('running', 'proposed') else '')
            + "</div></article>"
        )
    body += "</div></section>"
    return "Processing & usage", body

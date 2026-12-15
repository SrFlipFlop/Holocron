"""Public accounting API and private Processing & usage route."""
from datetime import datetime, timezone
from .activity_usage import (
    SCHEMA, ProviderResult, BILLING_LABELS, USAGE_ORIGIN_LABELS, initialize,
    observed_source_retry_at, redact_text, safe_error_code, extract_rate_limit_note,
    extract_responses_observation, local_estimate_observation, start_attempt,
    mark_inference_started, finish_attempt, record_attempt, _safe_float,
)
from .activity_views import _effective_status, _render_attempt_detail
from .activity_views import render as _render


def render(connection, path, *, now=None):
    return _render(connection, path, now=now or datetime.now(timezone.utc))

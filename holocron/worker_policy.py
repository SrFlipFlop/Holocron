"""Pure retry and failure decisions, independent of persistence and worker clocks."""

from dataclasses import dataclass
from datetime import timedelta, timezone
from email.utils import parsedate_to_datetime
import ssl
import urllib.error

from . import activity_usage as activity, public_fetch
from .acquisition_policy import HostApprovalRequiredError
from .analysis_provider import ProviderPause


@dataclass(frozen=True)
class FailureDecision:
    state: str
    reason: str
    retry_at: str | None
    source_retry_at: str | None
    provider_error: bool
    pause_reason: str | None
    observed_backoff: str | None
    error_code: str | None
    task_type: str
    provider: str | None
    model: str | None
    billing_mode: str
    observation: dict
    blocked_host: str | None = None
    blocked_host_reason: str | None = None
    blocked_host_approvable: bool = False
    blocked_size_limit: int | None = None
    blocked_size_declared: int | None = None


_FETCH_STAGE_LABELS = {
    public_fetch.FetchStage.ROBOTS: "Publisher robots.txt",
    public_fetch.FetchStage.ARTICLE: "Article fetch",
}

MIN_SOURCE_RETRY_DELAY = timedelta(seconds=60)
MAX_SOURCE_RETRY_DELAY = timedelta(days=7)
MAX_PROVIDER_RETRY_DELAY = timedelta(days=30)


def _observed_retry_at(headers, now, *, min_delay=None, max_delay=None):
    value = headers.get("Retry-After") if headers else None
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    if value.isascii() and value.isdigit():
        stripped = value.lstrip("0")
        if not stripped:
            return None
        try:
            seconds = int(stripped)
        except ValueError:
            return (now + max_delay).isoformat() if max_delay is not None else None
        if max_delay is not None and seconds > max_delay.total_seconds():
            instant = now + max_delay
        else:
            try:
                instant = now + timedelta(seconds=seconds)
            except OverflowError:
                return (now + max_delay).isoformat() if max_delay is not None else None
    else:
        try:
            instant = parsedate_to_datetime(value)
            if instant.tzinfo is None:
                return None
            instant = instant.astimezone(timezone.utc)
        except (ValueError, TypeError, OverflowError):
            return None
        if instant <= now:
            return None
    if min_delay is not None:
        instant = max(instant, now + min_delay)
    if max_delay is not None:
        instant = min(instant, now + max_delay)
    return instant.isoformat()


def classify_failure(error, *, stage, ended_dt, inferred_provider, model,
                     inferred_billing, observation):
    retry_at = (ended_dt + timedelta(minutes=15)).isoformat()
    state = "retry_at"
    reason = activity.redact_text(str(error), max_len=500) or type(error).__name__
    error_obs = getattr(error, "provider_observation", None)
    err_code = (error_obs or {}).get("error_code")
    pause_reason = None
    provider_error = stage == "inference" and (isinstance(error, ProviderPause) or
                     isinstance(error, urllib.error.HTTPError) and error.code in (401, 403, 429))
    if stage == "prepare":
        resource = getattr(error, "public_fetch_stage", None)
        if resource:
            label = _FETCH_STAGE_LABELS.get(
                resource,
                resource.value if isinstance(resource, public_fetch.FetchStage) else str(resource),
            )
            prefix = f"{label}: {type(error).__name__}: "
            guidance = ""
            if isinstance(error, urllib.error.HTTPError) and error.code in (401, 403):
                guidance = "; access denied; resolve publisher access before retrying."
            elif isinstance(error, urllib.error.HTTPError) and error.code == 429:
                guidance = "; wait/backoff before retrying."
            detail_budget = max(40, 300 - len(prefix) - len(guidance))
            detail = activity.redact_text(str(error), max_len=detail_budget) or ""
            if detail:
                reason = activity.redact_text(f"{prefix}{detail}{guidance}", max_len=500)
            elif guidance:
                reason = activity.redact_text(f"{label}: {type(error).__name__}{guidance}", max_len=500)
            else:
                reason = activity.redact_text(f"{label}: {type(error).__name__}", max_len=500)
        permanent = isinstance(error, (ValueError, ssl.SSLCertVerificationError)) or (
            isinstance(error, urllib.error.HTTPError)
            and 400 <= error.code < 500
            and error.code not in (408, 429)
        )
        state = "needs_owner_action" if permanent else "retry_at"
        if permanent:
            retry_at = None
    source_retry_at = None
    if stage == "prepare" and isinstance(error, urllib.error.HTTPError) and not permanent:
        source_retry_at = _observed_retry_at(
            error.headers,
            ended_dt,
            min_delay=MIN_SOURCE_RETRY_DELAY,
            max_delay=MAX_SOURCE_RETRY_DELAY,
        )
        retry_at = source_retry_at or retry_at
    if provider_error:
        state = "needs_owner_action"
        retry_at = None
        if isinstance(error, ProviderPause):
            reason = activity.redact_text(str(error), max_len=500) or "Provider pause; owner retry required."
        elif err_code == "subscription_sharing_usage_limit_exceeded":
            reason = (f"Provider HTTP {error.code} ({err_code}); check ChatGPT Settings -> Usage "
                      "and retry when eligible (reset time not supplied).")
        elif err_code == "subscription_sharing_user_not_eligible":
            reason = f"Provider HTTP {error.code} ({err_code}); ChatGPT plan usage is not eligible for this account."
        elif error.code in (401, 403):
            reason = f"Provider HTTP {error.code}; authentication/access failure. Reconnect or resolve eligibility, then Retry job."
        else:
            reason = f"Provider HTTP {error.code}; capacity unknown. Check ChatGPT Settings -> Usage; owner retry required unless reset supplied."
        retry_at = _observed_retry_at(
            getattr(error, "headers", None),
            ended_dt,
            max_delay=MAX_PROVIDER_RETRY_DELAY,
        )
        if retry_at:
            if error.code in (401, 403):
                state = "needs_owner_action"
                reason = f"Provider HTTP {error.code}; authentication/access failure. Reconnect or resolve eligibility, then Retry job; the observed reset is also enforced."
            elif err_code == "subscription_sharing_user_not_eligible":
                state = "needs_owner_action"
                reason = (f"Provider HTTP {error.code} ({err_code}); ChatGPT plan usage is not eligible for this account; "
                          "the observed reset is also enforced.")
            else:
                state = "retry_at"
                if err_code == "subscription_sharing_usage_limit_exceeded":
                    reason = f"Provider HTTP {error.code} ({err_code}); waiting for observed reset."
                else:
                    reason = f"Provider HTTP {error.code}; waiting for observed reset."
        pause_reason = reason
    elif stage == "inference" and isinstance(error, urllib.error.HTTPError) and 400 <= error.code < 500 and error.code not in (408, 429):
        state = "needs_owner_action"
        retry_at = None
        if err_code:
            reason = f"Provider HTTP {error.code} ({err_code}); resolve the model/request issue, then Retry job."
        else:
            reason = f"Provider HTTP {error.code}; resolve the model/request issue, then Retry job."
    elif stage == "inference" and isinstance(error, urllib.error.HTTPError) and error.code == 503:
        if err_code:
            reason = f"Provider HTTP 503 ({err_code}); scheduled bounded retry."
    observed_backoff = None
    if stage == "inference" and isinstance(error, urllib.error.HTTPError) and error.code == 503:
        observed_backoff = _observed_retry_at(
            error.headers,
            ended_dt,
            max_delay=MAX_PROVIDER_RETRY_DELAY,
        )
        if observed_backoff:
            state, retry_at = "retry_at", observed_backoff
            reason = "Provider HTTP 503; capacity unavailable; waiting for observed reset."
            pause_reason = reason
    if stage == "prepare":
        final_task = "source_acquisition"
        final_provider = None
        final_model = None
        final_billing = "local_no_inference"
        final_obs = {
            "usage_origin": "not_applicable",
            "usage_note": "Failed during source acquisition before inference.",
            "rate_limit_note": activity.extract_rate_limit_note(getattr(error, "headers", None)),
        }
    else:
        final_task = "source_analysis"
        final_provider = inferred_provider
        final_model = model
        final_billing = inferred_billing
        final_obs = error_obs or observation or {
            "provider": inferred_provider,
            "model": model,
            "billing_mode": inferred_billing,
            "usage_origin": "unavailable",
            "cost_origin": "not_applicable_plan" if inferred_billing == "chatgpt_plan" else "unavailable",
            "rate_limit_note": activity.extract_rate_limit_note(getattr(error, "headers", None)),
            "usage_note": "Attempt failed without provider-reported usage; consumption unknown.",
        }
    blocked_host = None
    blocked_host_reason = None
    blocked_host_approvable = False
    blocked_size_limit = None
    blocked_size_declared = None
    if stage == "prepare" and isinstance(error, HostApprovalRequiredError):
        blocked_host = error.host
        blocked_host_reason = error.reason_code
        blocked_host_approvable = bool(error.personal_approvable)
    if (
        stage == "prepare"
        and isinstance(error, public_fetch.SourceSizeLimitError)
        and getattr(error, "public_fetch_stage", None) != public_fetch.FetchStage.ROBOTS
    ):
        blocked_size_limit = error.limit_bytes
        blocked_size_declared = error.declared_bytes
    return FailureDecision(
        state=state, reason=reason, retry_at=retry_at, source_retry_at=source_retry_at,
        provider_error=provider_error, pause_reason=pause_reason, observed_backoff=observed_backoff,
        error_code=err_code, task_type=final_task, provider=final_provider, model=final_model,
        billing_mode=final_billing, observation=final_obs,
        blocked_host=blocked_host, blocked_host_reason=blocked_host_reason,
        blocked_host_approvable=blocked_host_approvable,
        blocked_size_limit=blocked_size_limit, blocked_size_declared=blocked_size_declared,
    )

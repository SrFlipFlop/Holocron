"""One durable source preparation and analysis job per invocation."""

import argparse
import hashlib
import ssl
import uuid
from email.utils import parsedate_to_datetime
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from functools import partial

from . import activity_usage as activity, public_fetch, social, source_versions
from .urls import canonical_url
from .db import connect, initialize
from .review import propose
from .preparation import prepare_source
from .worker_queue import claim_next
from .source_extraction import extract_document
from .analysis_provider import (
    ANALYSIS_OUTPUT_SCHEMA, ProviderPause, chatgpt_analysis,
    _extract_http_error_code, _validate,
)


def _read_public(url, max_bytes, *, html_only=True):
    return public_fetch.read_public_hop(url, max_bytes, html_only=html_only)


_DEFAULT_PUBLIC_READER = _read_public


def fetch_public_source(url, *, allowed_hosts=None):
    """Fetch approved public hosts, validating each hop and respecting published robots rules."""
    is_social = social.is_social_host(url)
    try:
        document = public_fetch.fetch_public_document(
            url,
            allowed_hosts=allowed_hosts,
            read_hop=None if _read_public is _DEFAULT_PUBLIC_READER else _read_public,
        )
    except urllib.error.HTTPError as exc:
        if is_social and exc.code in (401, 403, 404, 410) and getattr(exc, "public_fetch_stage", None) != public_fetch.FetchStage.ROBOTS:
            raise ValueError(
                f"{social.platform_name(url)} post is inaccessible (HTTP {exc.code}); "
                "use Link a direct source URL or Paste source text below to recover this capture."
            ) from None
        raise
    final_url = document["final_url"]
    raw = document["body"]
    if is_social or social.is_social_host(final_url):
        return social.inspect_social_document(url, final_url, raw)
    return extract_document(final_url, raw)


def _infer_provider_and_billing(analyzer, model, provider, billing_mode):
    target = getattr(analyzer, "func", analyzer)
    if provider is None:
        if target is chatgpt_analysis:
            provider = "chatgpt"
        elif model == "fixture":
            provider = "fixture"
        else:
            provider = "custom"
    if billing_mode is None:
        if provider == "chatgpt":
            billing_mode = "chatgpt_plan"
        elif provider == "fixture":
            billing_mode = "fixture"
        else:
            billing_mode = "unknown"
    return provider, billing_mode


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


def process_next(database, fetcher=fetch_public_source, analyzer=None, model="fixture", *, acquire_only=False, provider=None, billing_mode=None, app_managed=False, runtime_credentials=None):
    """Claim one waiting item, retain source, and commit its reviewable analysis."""
    initialize(Path(database))
    if runtime_credentials is not None and not app_managed:
        raise ValueError("Runtime credentials require app-managed admission.")
    if analyzer is None and not acquire_only and runtime_credentials is None:
        raise ValueError("Choose an enabled analyzer before processing.")
    inferred_provider, inferred_billing = (("chatgpt", "chatgpt_plan") if runtime_credentials is not None else
                                           _infer_provider_and_billing(analyzer, model, provider, billing_mode))
    started = datetime.now(timezone.utc)
    now = started.isoformat()
    lease_until = (started + timedelta(minutes=5)).isoformat()
    token = uuid.uuid4().hex
    admission_id = None
    with connect(database) as connection:
        claimed = claim_next(
            connection, started=started, token=token, lease_until=lease_until,
            acquire_only=acquire_only, app_managed=app_managed,
        )
        if claimed is None:
            return "idle"
    job_id, item_id, url = claimed.job_id, claimed.item_id, claimed.url
    refresh_requested, attempt_id = claimed.refresh_requested, claimed.attempt_id
    current = claimed.policy
    requested_depth = current["explanation_depth"]
    if runtime_credentials is not None:
        model = current["model"]
        fetcher = partial(fetch_public_source, allowed_hosts=frozenset(filter(None, current["allowed_hosts"].split(","))))
        analyzer = partial(chatgpt_analysis, credentials=runtime_credentials, model=model)
    stage = "prepare"
    version_id = None
    observation = None

    def release_reservation(connection):
        if admission_id is not None:
            connection.execute("DELETE FROM analysis_admissions WHERE id=?", (admission_id,))

    def owns(connection):
        return connection.execute("SELECT 1 FROM jobs WHERE id = ? AND status = 'running' "
                                  "AND claim_token = ? AND lease_until > ?",
                                  (job_id, token, datetime.now(timezone.utc).isoformat())).fetchone()

    try:
        with connect(database) as connection:
            source = prepare_source(connection, item_id, refresh_requested)
        if source is None:
            source = fetcher(url)
        resolution = source.get("resolution")
        if resolution == "resolved_link":
            with connect(database) as connection:
                connection.execute("BEGIN IMMEDIATE")
                if not owns(connection):
                    activity.finish_attempt(
                        connection, attempt_id, status="superseded",
                        outcome="Worker lease expired during social post resolution; work discarded.",
                        ended_at=datetime.now(timezone.utc), task_type="source_acquisition", stage="prepare",
                        provider=None, model=None, billing_mode="local_no_inference",
                        observation={"usage_origin": "not_applicable", "usage_note": "Superseded during social resolution."},
                    )
                    return "superseded"
                social.save_context(
                    connection,
                    item_id,
                    platform=source.get("platform") or social.platform_name(url),
                    author=source.get("author", ""),
                    title=source.get("title", ""),
                    commentary=source.get("commentary", ""),
                    commentary_coverage=source.get("commentary_coverage") or source.get("coverage"),
                    observed_at=now,
                    resolution_state="resolved_link",
                )
                target_id = social.link_social_resolution(
                    connection,
                    item_id,
                    source["target_url"],
                    now=now,
                    provenance="social post resolution",
                )
                activity.finish_attempt(
                    connection, attempt_id, status="resolved",
                    outcome=f"Resolved social post to underlying source item #{target_id}.",
                    ended_at=datetime.now(timezone.utc), task_type="source_acquisition", stage="prepare",
                    provider=None, model=None, billing_mode="local_no_inference",
                    observation={
                        "usage_origin": "not_applicable",
                        "usage_note": "Local social post resolution only; no inference call made.",
                    },
                )
            return "resolved"
        if resolution == "needs_selection":
            reason = (
                f"Multiple plausible source links ({len(source.get('candidates') or ())}) found in this post; "
                "choose one on the item page before analysis."
            )
            with connect(database) as connection:
                connection.execute("BEGIN IMMEDIATE")
                if not owns(connection):
                    activity.finish_attempt(
                        connection, attempt_id, status="superseded",
                        outcome="Worker lease expired during social post inspection; work discarded.",
                        ended_at=datetime.now(timezone.utc), task_type="source_acquisition", stage="prepare",
                        provider=None, model=None, billing_mode="local_no_inference",
                        observation={"usage_origin": "not_applicable", "usage_note": "Superseded during social inspection."},
                    )
                    return "superseded"
                social.save_context(
                    connection,
                    item_id,
                    platform=source.get("platform") or social.platform_name(url),
                    author=source.get("author", ""),
                    title=source.get("title", ""),
                    commentary=source.get("commentary", ""),
                    commentary_coverage=source.get("commentary_coverage") or source.get("coverage"),
                    observed_at=now,
                    resolution_state="needs_selection",
                    candidates=source.get("candidates") or (),
                )
                connection.execute(
                    "UPDATE jobs SET status = 'needs_owner_action', lease_until = NULL, claim_token = NULL, "
                    "last_error = ?, retry_at = NULL, refresh_requested = 0 WHERE id = ?",
                    (reason, job_id),
                )
                connection.execute("UPDATE source_items SET status = 'needs_owner_action' WHERE id = ?", (item_id,))
                activity.finish_attempt(
                    connection, attempt_id, status="needs_owner_action",
                    outcome=reason,
                    ended_at=datetime.now(timezone.utc), task_type="source_acquisition", stage="prepare",
                    provider=None, model=None, billing_mode="local_no_inference",
                    observation={
                        "usage_origin": "not_applicable",
                        "usage_note": "Multiple plausible source links retained for owner selection; no inference call made.",
                    },
                )
            return "needs_owner_action"
        if resolution is None and source.get("final_url"):
            final_identity = canonical_url(source["final_url"])
            if final_identity != url:
                with connect(database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if not owns(connection):
                        activity.finish_attempt(
                            connection, attempt_id, status="superseded",
                            outcome="Worker lease expired during redirect resolution; work discarded.",
                            ended_at=datetime.now(timezone.utc), task_type="source_acquisition", stage="prepare",
                            provider=None, model=None, billing_mode="local_no_inference",
                            observation={"usage_origin": "not_applicable", "usage_note": "Superseded during redirect resolution."},
                        )
                        return "superseded"
                    target_id = social.link_social_resolution(
                        connection,
                        item_id,
                        final_identity,
                        now=now,
                        relation="redirect_resolution",
                        provenance="redirect resolution",
                    )
                    activity.finish_attempt(
                        connection, attempt_id, status="resolved",
                        outcome=f"Resolved redirected URL to underlying source item #{target_id}.",
                        ended_at=datetime.now(timezone.utc), task_type="source_acquisition", stage="prepare",
                        provider=None, model=None, billing_mode="local_no_inference",
                        observation={
                            "usage_origin": "not_applicable",
                            "usage_note": "Local redirect convergence only; no inference call made.",
                        },
                    )
                return "resolved"
        def finish_acquire_only(connection, vid):
            completed = connection.execute(
                "SELECT 1 FROM analyses a JOIN proposals p ON p.analysis_id=a.id WHERE a.version_id=?",
                (vid,),
            ).fetchone()
            connection.execute(
                "UPDATE jobs SET status=?,refresh_requested=0,lease_until=NULL,claim_token=NULL,last_error=NULL WHERE id=?",
                ("proposed" if completed else "waiting", job_id),
            )
            connection.execute(
                "UPDATE source_items SET status=? WHERE id=?",
                ("proposed" if completed else "waiting_for_inference", item_id),
            )
            if completed:
                connection.execute("DELETE FROM process_now WHERE job_id = ?", (job_id,))
            activity.finish_attempt(
                connection, attempt_id,
                status="proposed" if completed else "acquired",
                outcome=(
                    "Unchanged source already analyzed; no inference call made."
                    if completed
                    else "Source acquired; waiting for inference."
                ),
                ended_at=datetime.now(timezone.utc), task_type="source_acquisition", stage="prepare",
                source_version_id=vid, provider=None, model=None, billing_mode="local_no_inference",
                observation={
                    "usage_origin": "not_applicable",
                    "usage_note": (
                        "Existing committed analysis preserved during acquisition; no inference call made."
                        if completed
                        else "Local source acquisition only; no inference call made."
                    ),
                },
            )
            return "proposed" if completed else "acquired"

        version_id = source.get("version_id")
        if version_id:
            passages = source["passages"]
        else:
            text = source["text"]
            if not isinstance(text, str) or not text.strip():
                raise ValueError("No source text was extracted.")
            passages = [part.strip() for part in text.split("\n") if part.strip()]
            if len(passages) > 80:
                passages = passages[:79] + ["\n".join(passages[79:])]
            fingerprint = hashlib.sha256(text.encode()).hexdigest()
            with connect(database) as connection:
                connection.execute("BEGIN IMMEDIATE")
                if not owns(connection):
                    activity.finish_attempt(
                        connection, attempt_id, status="superseded",
                        outcome="Worker lease expired during preparation; work discarded.",
                        ended_at=datetime.now(timezone.utc), task_type="source_acquisition", stage="prepare",
                        provider=None, model=None, billing_mode="local_no_inference",
                        observation={"usage_origin": "not_applicable", "usage_note": "Superseded before inference."},
                    )
                    return "superseded"
                if resolution == "standalone_post":
                    social.save_context(
                        connection,
                        item_id,
                        platform=source.get("platform") or social.platform_name(url),
                        author=source.get("author", ""),
                        title=source.get("title", ""),
                        commentary=source.get("commentary", text),
                        commentary_coverage=source.get("commentary_coverage") or source.get("coverage"),
                        observed_at=now,
                        resolution_state="standalone_post",
                    )
                coverage = source.get("coverage", "abstract-only" if source.get("extraction_version") == "arxiv-abstract-v1" else "excerpt")
                version_id = source_versions.retain_or_reuse_version(
                    connection, item_id,
                    content_fingerprint=fingerprint, title=source["title"], publisher=source["publisher"],
                    published_at=source.get("published_at"), observed_at=now,
                    extraction_version=source.get("extraction_version", "html-v1"), coverage=coverage,
                    provenance=source.get("provenance", "fetched"), passages=passages,
                )
                if acquire_only:
                    return finish_acquire_only(connection, version_id)
                connection.execute("UPDATE jobs SET refresh_requested = 0 WHERE id = ?", (job_id,))
                connection.execute("UPDATE source_items SET status = 'waiting_for_inference' WHERE id = ?", (item_id,))
        if acquire_only:
            with connect(database) as connection:
                connection.execute("BEGIN IMMEDIATE")
                if not owns(connection):
                    activity.finish_attempt(
                        connection, attempt_id, status="superseded",
                        outcome="Worker lease expired during acquisition; work discarded.",
                        ended_at=datetime.now(timezone.utc), task_type="source_acquisition", stage="prepare",
                        source_version_id=version_id, provider=None, model=None, billing_mode="local_no_inference",
                        observation={"usage_origin": "not_applicable", "usage_note": "Superseded during source acquisition."},
                    )
                    return "superseded"
                return finish_acquire_only(connection, version_id)
        payload = {"explanation_depth": requested_depth, "url": url, "title": source["title"], "publisher": source["publisher"],
                   "source_version": version_id,
                   "coverage": source.get("coverage", "abstract-only" if source.get("extraction_version") == "arxiv-abstract-v1" else "excerpt"),
                   "provenance": source.get("provenance", "fetched"),
                   "passages": [{"id": i, "text": p} for i, p in enumerate(passages, 1)]}
        with connect(database) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not owns(connection):
                activity.finish_attempt(
                    connection, attempt_id, status="superseded",
                    outcome="Worker lease expired before inference; work discarded.",
                    ended_at=datetime.now(timezone.utc), task_type="source_acquisition", stage="prepare",
                    source_version_id=version_id, provider=None, model=None, billing_mode="local_no_inference",
                    observation={"usage_origin": "not_applicable", "usage_note": "Superseded before inference."},
                )
                return "superseded"
            if connection.execute(
                "SELECT 1 FROM analyses a JOIN proposals p ON p.analysis_id = a.id WHERE a.version_id = ?",
                (version_id,),
            ).fetchone():
                connection.execute(
                    "UPDATE jobs SET status = 'proposed', refresh_requested = 0, lease_until = NULL, "
                    "claim_token = NULL, last_error = NULL, retry_at = NULL WHERE id = ?",
                    (job_id,),
                )
                connection.execute("UPDATE source_items SET status = 'proposed' WHERE id = ?", (item_id,))
                connection.execute("DELETE FROM process_now WHERE job_id = ?", (job_id,))
                activity.finish_attempt(
                    connection, attempt_id, status="proposed",
                    outcome="Reused existing committed analysis; no inference call made.",
                    ended_at=datetime.now(timezone.utc), task_type="source_acquisition", stage="prepare",
                    source_version_id=version_id, provider=None, model=None, billing_mode="local_no_inference",
                    observation={"usage_origin": "not_applicable", "usage_note": "Existing committed analysis reused; no inference call made."},
                )
                return "proposed"
            payload['existing_topics'] = [row[0] for row in connection.execute('SELECT topic FROM knowledge_pages ORDER BY topic LIMIT 100')]
            if app_managed and not acquire_only:
                admission_id = connection.execute(
                    "INSERT INTO analysis_admissions(job_id, admitted_at, claim_token) VALUES (?, ?, ?)",
                    (job_id, datetime.now(timezone.utc).isoformat(), token),
                ).lastrowid
                connection.execute("DELETE FROM process_now WHERE job_id = ?", (job_id,))
            connection.execute("UPDATE source_items SET status='analyzing' WHERE id=?", (item_id,))
            activity.mark_inference_started(
                connection, attempt_id, source_version_id=version_id,
                provider=inferred_provider, model=model, billing_mode=inferred_billing,
            )
        stage = "inference"
        result = analyzer(payload)
        observation = getattr(result, "provider_observation", None)
        if observation is None:
            observation = activity.local_estimate_observation(
                payload, result, provider=inferred_provider, model=model, billing_mode=inferred_billing,
            )
        _validate(result, len(passages))
        with connect(database) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not owns(connection):
                activity.finish_attempt(
                    connection, attempt_id, status="superseded",
                    outcome="Worker lease expired before commit; stale result discarded.",
                    ended_at=datetime.now(timezone.utc), source_version_id=version_id,
                    provider=inferred_provider, model=model, billing_mode=inferred_billing,
                    observation=observation,
                )
                return "superseded"
            inserted = connection.execute("INSERT OR IGNORE INTO analyses "
                               "(version_id, brief_summary, detailed_summary, model, prompt_version, created_at, explanation_depth) "
                               "VALUES (?, ?, ?, ?, 'analysis-v4', ?, ?)",
                               (version_id, result["brief_summary"], result["detailed_summary"],
                                model, now, requested_depth)).rowcount
            analysis_id = connection.execute("SELECT id FROM analyses WHERE version_id = ?", (version_id,)).fetchone()[0]
            if inserted:
                for ordinal, takeaway in enumerate(result["takeaways"], 1):
                    connection.execute("INSERT INTO takeaways (analysis_id, ordinal, kind, text) VALUES (?, ?, ?, ?)",
                                       (analysis_id, ordinal, takeaway["kind"], takeaway["text"]))
                for claim in result["claims"]:
                    passage_id = claim["passage_id"]
                    connection.execute("INSERT INTO claims (analysis_id, text, passage_ordinal, supported) VALUES (?, ?, ?, ?)",
                                       (analysis_id, claim["text"], passage_id, 1 <= passage_id <= len(passages)))
            propose(connection, analysis_id, version_id, result)
            connection.execute("DELETE FROM automatic_failures WHERE job_id=?", (job_id,))
            connection.execute("UPDATE jobs SET status = 'proposed', refresh_requested = 0, lease_until = NULL, claim_token = NULL, last_error = NULL, retry_at = NULL WHERE id = ?", (job_id,))
            connection.execute("UPDATE source_items SET status = 'proposed' WHERE id = ?", (item_id,))
            activity.finish_attempt(
                connection, attempt_id, status="proposed",
                outcome="Analysis committed and proposal queued.",
                ended_at=datetime.now(timezone.utc), source_version_id=version_id,
                provider=inferred_provider, model=model, billing_mode=inferred_billing,
                observation=observation,
            )
        return "proposed"
    except Exception as error:
        ended_dt = datetime.now(timezone.utc)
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
        with connect(database) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if getattr(error, "no_inference", False):
                release_reservation(connection)
            if not owns(connection):
                activity.finish_attempt(
                    connection, attempt_id, status="superseded", outcome=reason, ended_at=ended_dt,
                    task_type=final_task, stage="authenticate" if getattr(error, "no_inference", False) else stage, source_version_id=version_id,
                    provider=final_provider, model=final_model, billing_mode=final_billing,
                    observation=final_obs, retry_at=retry_at, observed_retry_at=source_retry_at,
                )
                return "superseded"
            if app_managed and stage == "inference" and not provider_error and not getattr(error, "no_inference", False) and state == "retry_at":
                connection.execute("INSERT INTO automatic_failures(job_id,failures) VALUES (?,1) ON CONFLICT(job_id) DO UPDATE SET failures=failures+1", (job_id,))
                failures = connection.execute("SELECT failures FROM automatic_failures WHERE job_id=?", (job_id,)).fetchone()[0]
                if failures >= 3:
                    state, retry_at = "needs_owner_action", None
                    reason = "Automatic retry limit reached (3 failed analysis admissions); capacity unknown. Resolve the provider/source issue, then Retry job."
                else:
                    reason += f" Automatic retry {failures}/3; next attempt after " + ("observed reset." if observed_backoff else "15 minutes.")
            if provider_error and (
                getattr(error, "code", None) in (401, 403)
                or getattr(error, "authentication_refused", False)
                or err_code == "subscription_sharing_user_not_eligible"
            ):
                connection.execute("INSERT OR REPLACE INTO provider_auth_pause(id,reason) VALUES (1,?)", (pause_reason or reason,))
            if provider_error or observed_backoff:
                connection.execute("INSERT OR REPLACE INTO provider_pause (id, reason, retry_at) VALUES (1, ?, ?)",
                                   (pause_reason or reason, observed_backoff or retry_at))
            connection.execute("UPDATE jobs SET status = ?, lease_until = NULL, claim_token = NULL, "
                               "last_error = ?, retry_at = ? WHERE id = ?", (state, reason, retry_at, job_id))
            connection.execute("UPDATE source_items SET status = ? WHERE id = ?", (state, item_id))
            activity.finish_attempt(
                connection, attempt_id, status=state, outcome=reason, ended_at=ended_dt,
                task_type=final_task, stage="authenticate" if getattr(error, "no_inference", False) else stage, source_version_id=version_id,
                provider=final_provider, model=final_model, billing_mode=final_billing,
                observation=final_obs, retry_at=retry_at, observed_retry_at=source_retry_at,
            )
        raise


def main():
    parser = argparse.ArgumentParser(description="Process one waiting Holocron source item")
    parser.add_argument("--database", type=Path, default=Path("data/holocron.sqlite3"))
    parser.add_argument("--provider", choices=["chatgpt"], required=True,
                        help="Explicitly authorize source text to be sent to this provider")
    parser.add_argument("--model", required=True, help="A model slug returned by chatgpt_auth models")
    parser.add_argument("--credentials", type=Path, default=Path("data/chatgpt-auth.json"))
    args = parser.parse_args()
    print(process_next(args.database, analyzer=partial(chatgpt_analysis, credentials=args.credentials, model=args.model),
                       model=args.model), flush=True)


if __name__ == "__main__":
    main()

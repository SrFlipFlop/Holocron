"""One durable source or topic job per invocation."""

import argparse
import hashlib
import uuid
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from functools import partial

from . import activity_usage as activity, compilation, consultation, duplicates, exercises, intermediary_document, public_fetch, social, source_links, source_versions
from .db import connect, initialize
from .preparation import prepare_source
from .urls import parse_arxiv_url
from .worker_queue import claim_next
from .worker_policy import (
    classify_failure, _observed_retry_at, MIN_SOURCE_RETRY_DELAY,
    MAX_SOURCE_RETRY_DELAY, MAX_PROVIDER_RETRY_DELAY,
)
from .worker_persistence import (
    Attempt, owns_lease, commit_analysis, commit_consultation, commit_draft, commit_exercise, record_failure, finish_acquisition, admit_inference,
)
from .source_extraction import ExtractionError, extract_document
from .worker_resolution import resolve_source
from .analysis_provider import (
    ANALYSIS_OUTPUT_SCHEMA, ProviderPause, chatgpt_analysis,
    _extract_http_error_code, _validate,
)
from .agy_provider import AgyConfig, agy_analysis


def _read_public(url, max_bytes, *, html_only=True):
    return public_fetch.read_public_hop(url, max_bytes, html_only=html_only)


_DEFAULT_PUBLIC_READER = _read_public


def _arxiv_fallback_reason(error):
    if getattr(error, "public_fetch_stage", None) == public_fetch.FetchStage.ROBOTS:
        return None
    if isinstance(error, urllib.error.HTTPError):
        return f"HTTP {error.code}" if error.code in (404, 410) else None
    if isinstance(error, public_fetch.NonHtmlSourceError):
        return "non-HTML response"
    if isinstance(error, public_fetch.SourceSizeLimitError):
        return "size limit exceeded"
    if isinstance(error, ExtractionError):
        return "insufficient extractable HTML"
    return None


def fetch_public_source(
    url,
    *,
    allowed_hosts=None,
    auto_approve=False,
    respect_robots=True,
    acquisition_scope=None,
    max_bytes_override=None,
    prefer_arxiv_html=None,
    skip_intermediary=False,
):
    """Fetch approved public hosts, validating each hop and respecting published robots rules."""
    is_social = social.is_social_host(url)
    read_hop = None if _read_public is _DEFAULT_PUBLIC_READER else _read_public

    def _fetch_and_extract(target_url):
        document = public_fetch.fetch_public_document(
            target_url,
            allowed_hosts=allowed_hosts,
            auto_approve=auto_approve,
            respect_robots=respect_robots,
            acquisition_scope=acquisition_scope,
            max_bytes_override=max_bytes_override,
            read_hop=read_hop,
        )
        final_url = document["final_url"]
        raw = document["body"]
        if is_social or social.is_social_host(final_url):
            return social.inspect_social_document(url, final_url, raw)
        if not skip_intermediary:
            intermediary = intermediary_document.inspect_intermediary_document(url, final_url, raw)
            if intermediary is not None:
                return intermediary
        extracted = extract_document(final_url, raw)
        extracted["outbound_links"] = intermediary_document.extract_public_outbound_links(final_url, raw)
        return extracted

    arxiv_ref = None if is_social else parse_arxiv_url(url)
    use_arxiv_preference = (
        prefer_arxiv_html
        if prefer_arxiv_html is not None
        else (acquisition_scope == "personal" or (arxiv_ref is not None and arxiv_ref.variant == "pdf"))
    )
    if arxiv_ref is not None and use_arxiv_preference:
        with public_fetch.shared_deadline(public_fetch.DEFAULT_TIMEOUT_SECONDS) as deadline:
            try:
                result = _fetch_and_extract(arxiv_ref.html_url)
            except (
                urllib.error.HTTPError,
                public_fetch.NonHtmlSourceError,
                public_fetch.SourceSizeLimitError,
                ExtractionError,
            ) as exc:
                reason = _arxiv_fallback_reason(exc)
                if reason is None:
                    raise
                public_fetch.remaining_timeout(deadline)
                result = _fetch_and_extract(arxiv_ref.abs_url)
                if result.get("coverage") != "truncated":
                    result["coverage"] = "abstract-only"
                result["provenance"] = source_versions.ARXIV_ABSTRACT_FALLBACK_PROVENANCE
                result["provenance_note"] = (
                    f"arXiv abstract fallback (HTML unavailable: {reason}); retained abstract from {result['final_url']}."
                )
                return result
            if result.get("coverage") == "abstract-only":
                result["provenance"] = source_versions.ARXIV_ABSTRACT_FALLBACK_PROVENANCE
                result["provenance_note"] = (
                    f"arXiv abstract fallback (HTML redirected to abstract); retained abstract from {result['final_url']}."
                )
            return result

    try:
        return _fetch_and_extract(url)
    except urllib.error.HTTPError as exc:
        if is_social and exc.code in (401, 403, 404, 410) and getattr(exc, "public_fetch_stage", None) != public_fetch.FetchStage.ROBOTS:
            raise ValueError(
                f"{social.platform_name(url)} post is inaccessible (HTTP {exc.code}); "
                "use Link a direct source URL or Paste source text below to recover this capture."
            ) from None
        raise


def _infer_provider_and_billing(analyzer, model, provider, billing_mode):
    target = getattr(analyzer, "func", analyzer)
    if provider is None:
        if target is chatgpt_analysis:
            provider = "chatgpt"
        elif target is agy_analysis:
            provider = "agy"
        elif model == "fixture":
            provider = "fixture"
        else:
            provider = "custom"
    if billing_mode is None:
        if provider == "chatgpt":
            billing_mode = "chatgpt_plan"
        elif provider == "agy":
            billing_mode = "antigravity_cli"
        elif provider == "fixture":
            billing_mode = "fixture"
        else:
            billing_mode = "unknown"
    return provider, billing_mode


def process_next(database, fetcher=fetch_public_source, analyzer=None, model="fixture", *, acquire_only=False, provider=None, billing_mode=None, app_managed=False, runtime_credentials=None, agy_config=None, cancel_event=None):
    """Claim one eligible source analysis or topic compilation."""
    initialize(Path(database))
    if runtime_credentials is not None and not app_managed:
        raise ValueError("Runtime credentials require app-managed admission.")
    if analyzer is None and not acquire_only and runtime_credentials is None and not app_managed:
        raise ValueError("Choose an enabled analyzer before processing.")
    inferred_provider, inferred_billing = (
        _infer_provider_and_billing(analyzer, model, provider, billing_mode)
        if analyzer is not None or not app_managed
        else ("chatgpt", "chatgpt_plan")
    )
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
    scope = claimed.acquisition_scope
    requested_depth = current["explanation_depth"]
    if app_managed and not acquire_only and analyzer is None:
        if current.get("provider") == "agy":
            inferred_provider = "agy"
            inferred_billing = "antigravity_cli"
            model = current["agy_model"]
            analyzer = partial(agy_analysis, model=model, config=agy_config or AgyConfig(), cancel_event=cancel_event)
        else:
            if runtime_credentials is None:
                raise ValueError("ChatGPT credentials are required for ChatGPT analysis.")
            inferred_provider = "chatgpt"
            inferred_billing = "chatgpt_plan"
            model = current["model"]
            analyzer = partial(chatgpt_analysis, credentials=runtime_credentials, model=model)
    if runtime_credentials is not None or (app_managed and fetcher is fetch_public_source):
        settings_hosts = frozenset(filter(None, current["allowed_hosts"].split(",")))
        if scope == "personal":
            personal_hosts = frozenset(
                entry["host"] for entry in (current.get("personal_approved_hosts") or ())
            )
            effective_hosts = settings_hosts | personal_hosts
            effective_auto_approve = bool(current["auto_approve_personal_links"])
            effective_respect_robots = bool(current["respect_personal_robots"])
        else:
            effective_hosts = settings_hosts
            effective_auto_approve = False
            effective_respect_robots = True
        fetcher = partial(
            fetch_public_source,
            allowed_hosts=effective_hosts,
            auto_approve=effective_auto_approve,
            respect_robots=effective_respect_robots,
            acquisition_scope=scope,
            max_bytes_override=claimed.max_bytes_override,
            prefer_arxiv_html=(scope == "personal"),
        )
    elif fetcher is fetch_public_source and scope == "personal":
        fetcher = partial(
            fetcher,
            prefer_arxiv_html=True,
            max_bytes_override=claimed.max_bytes_override,
        )
    elif claimed.max_bytes_override is not None and (
        fetcher is fetch_public_source or getattr(fetcher, "func", None) is fetch_public_source
    ):
        fetcher = partial(fetcher, max_bytes_override=claimed.max_bytes_override)
    stage = "prepare"
    version_id = None
    observation = None

    attempt = Attempt(job_id, item_id, attempt_id, token, inferred_provider, model, inferred_billing, claimed.consultation_id,
                      claimed.exercise_id)

    def clock():
        return datetime.now(timezone.utc)

    def owns(connection):
        return owns_lease(connection, attempt, clock())

    try:
        if claimed.topic is not None:
            with connect(database) as connection:
                payload = compilation.payload(connection, claimed.topic, claimed.inputs)
        elif claimed.consultation_id is not None:
            with connect(database) as connection:
                payload = consultation.payload(connection, claimed.consultation_id)
        elif claimed.exercise_id is not None:
            with connect(database) as connection:
                payload = exercises.payload(connection, claimed.exercise_id)
        else:
            with connect(database) as connection:
                source = prepare_source(connection, item_id, refresh_requested)
                item_ctx = social.get_context(connection, item_id) if source is None else None
            if source is None:
                skip_intermediary = bool(item_ctx and item_ctx.get("resolution_state") == "standalone_page")
                if skip_intermediary and (
                    fetcher is fetch_public_source or getattr(fetcher, "func", None) is fetch_public_source
                ):
                    source = fetcher(url, skip_intermediary=True)
                else:
                    source = fetcher(url)
            resolution = source.get("resolution")
            resolved = resolve_source(
                database, attempt, source, url=url, now=now, clock=clock, acquisition_scope=scope
            )
            if resolved is not None:
                return resolved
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
                        provenance_note=source.get("provenance_note", ""),
                        outbound_links=source.get("outbound_links") or (),
                    )
                    duplicates.record_identity_keys(
                        connection,
                        item_id,
                        version_id=version_id,
                        arxiv_id=source.get("arxiv_id"),
                        arxiv_version=source.get("arxiv_version"),
                        doi=source.get("doi"),
                        canonical_link=source.get("canonical_link"),
                        title=source.get("title"),
                        title_fingerprint=source.get("title_fingerprint"),
                        primary_outbound_url=source.get("primary_outbound_url"),
                        author=source.get("author"),
                    )
                    dup_outcome = duplicates.evaluate_duplicates(
                        connection,
                        item_id,
                        now=now,
                        exempt_item_id=item_id,
                    )
                    if dup_outcome is not None and dup_outcome.outcome == "auto_converged_self":
                        activity.finish_attempt(
                            connection, attempt_id, status="resolved",
                            outcome=(
                                f"Auto-converged duplicate onto source item #{dup_outcome.primary_id} "
                                f"({dup_outcome.reason})."
                            ),
                            ended_at=clock(), task_type="source_acquisition", stage="prepare",
                            source_version_id=version_id, provider=None, model=None, billing_mode="local_no_inference",
                            observation={
                                "usage_origin": "not_applicable",
                                "usage_note": "Auto-converged duplicate after acquisition; redundant analysis skipped.",
                            },
                        )
                        return "resolved"
                    if acquire_only:
                        return finish_acquisition(connection, attempt, version_id, clock=clock)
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
                    return finish_acquisition(connection, attempt, version_id, clock=clock)
            visible_outbound = list(source.get("outbound_links") or ())[:30]
            payload = {"explanation_depth": requested_depth, "url": url, "title": source["title"], "publisher": source["publisher"],
                       "source_version": version_id,
                       "coverage": source.get("coverage", "abstract-only" if source.get("extraction_version") == "arxiv-abstract-v1" else "excerpt"),
                       "provenance": source.get("provenance", "fetched"),
                       "passages": [{"id": i, "text": p} for i, p in enumerate(passages, 1)]}
            if visible_outbound:
                payload["outbound_links"] = visible_outbound
        outcome, admission_id = admit_inference(
            database, attempt, version_id=version_id, payload=payload,
            app_managed=app_managed, clock=clock, inputs=claimed.inputs,
        )
        if outcome is not None:
            return outcome
        stage = "inference"
        result = analyzer(payload)
        observation = getattr(result, "provider_observation", None)
        if observation is None:
            observation = activity.local_estimate_observation(
                payload, result, provider=inferred_provider, model=model, billing_mode=inferred_billing,
            )
        if claimed.topic is not None:
            claims = compilation.validate(result, payload, claimed.inputs)
            return commit_draft(database, attempt, claimed, claims, observation, clock)
        if claimed.consultation_id is not None:
            validated = consultation.validate(result, payload)
            return commit_consultation(database, attempt, validated, observation, clock)
        if claimed.exercise_id is not None:
            return commit_exercise(database, attempt, exercises.validate(result, payload), observation, clock)
        _validate(result, len(passages))
        validated_primary = intermediary_document.validate_primary_source_signal(
            result.get("primary_source"),
            page_url=url,
            outbound_links=payload.get("outbound_links") or (),
        )
        return commit_analysis(
            database, attempt, version_id=version_id, result=result, passage_count=len(passages),
            requested_depth=requested_depth, created_at=now, observation=observation, clock=clock,
            primary_source=validated_primary,
        )
    except Exception as error:
        ended_dt = datetime.now(timezone.utc)
        decision = classify_failure(
            error, stage=stage, ended_dt=ended_dt, inferred_provider=inferred_provider,
            model=model, inferred_billing=inferred_billing, observation=observation,
        )
        outcome = record_failure(
            database, attempt, decision, error=error, stage=stage, version_id=version_id,
            ended_dt=ended_dt, app_managed=app_managed, admission_id=admission_id, clock=clock,
        )
        if outcome == "superseded":
            return outcome
        raise


def main():
    parser = argparse.ArgumentParser(description="Process one waiting Holocron source item")
    parser.add_argument("--database", type=Path, default=Path("data/holocron.sqlite3"))
    parser.add_argument("--provider", choices=["chatgpt", "agy"], required=True,
                        help="Explicitly authorize source text to be sent to this provider")
    parser.add_argument("--model", required=True, help="A model slug returned by chatgpt_auth or agy_auth models")
    parser.add_argument("--credentials", type=Path, default=Path("data/chatgpt-auth.json"))
    parser.add_argument("--agy-home", type=Path, default=Path("data/agy-home"))
    args = parser.parse_args()
    if args.provider == "agy":
        analyzer = partial(agy_analysis, model=args.model, config=AgyConfig(agy_home=args.agy_home))
    else:
        analyzer = partial(chatgpt_analysis, credentials=args.credentials, model=args.model)
    print(process_next(args.database, analyzer=analyzer, model=args.model), flush=True)


if __name__ == "__main__":
    main()

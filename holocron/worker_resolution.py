"""Fenced social selection, intermediary discovery, and redirect convergence before source analysis."""

from urllib.parse import urlsplit

from . import activity_usage as activity, social, source_links
from .db import connect
from .urls import canonical_url, same_work_url
from .worker_persistence import owns_lease


def resolve_source(database, attempt, source, *, url, now, clock, acquisition_scope=None):
    """Return a terminal resolution status, or None when source preparation continues."""
    job_id, item_id, attempt_id = attempt.job_id, attempt.item_id, attempt.attempt_id
    resolution = source.get("resolution")
    if resolution == "resolved_link":
        with connect(database) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not owns_lease(connection, attempt, clock()):
                activity.finish_attempt(
                    connection, attempt_id, status="superseded",
                    outcome="Worker lease expired during social post resolution; work discarded.",
                    ended_at=clock(), task_type="source_acquisition", stage="prepare",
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
                context_kind="social",
            )
            target_id = social.link_social_resolution(
                connection,
                item_id,
                source["target_url"],
                now=now,
                provenance="social post resolution",
                acquisition_scope=acquisition_scope,
                max_hops=source_links.MAX_RESOLUTION_HOPS,
            )
            activity.finish_attempt(
                connection, attempt_id, status="resolved",
                outcome=f"Resolved social post to underlying source item #{target_id}.",
                ended_at=clock(), task_type="source_acquisition", stage="prepare",
                provider=None, model=None, billing_mode="local_no_inference",
                observation={
                    "usage_origin": "not_applicable",
                    "usage_note": "Local social post resolution only; no inference call made.",
                },
            )
        return "resolved"
    if resolution == "intermediary_resolved":
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
        with connect(database) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not owns_lease(connection, attempt, clock()):
                activity.finish_attempt(
                    connection, attempt_id, status="superseded",
                    outcome="Worker lease expired during intermediary resolution; work discarded.",
                    ended_at=clock(), task_type="source_acquisition", stage="prepare",
                    provider=None, model=None, billing_mode="local_no_inference",
                    observation={"usage_origin": "not_applicable", "usage_note": "Superseded during intermediary resolution."},
                )
                return "superseded"
            social.save_context(
                connection,
                item_id,
                platform=source.get("publisher") or host,
                author=source.get("author", ""),
                title=source.get("title", ""),
                commentary=source.get("excerpt", ""),
                commentary_coverage=source.get("excerpt_coverage"),
                observed_at=now,
                resolution_state="resolved_link",
                context_kind="intermediary",
                discovery_method=source.get("discovery_method", ""),
            )
            target_id = social.link_social_resolution(
                connection,
                item_id,
                source["target_url"],
                now=now,
                relation="intermediary_source_resolution",
                provenance="intermediary source resolution",
                acquisition_scope=acquisition_scope,
                max_hops=source_links.MAX_RESOLUTION_HOPS,
            )
            activity.finish_attempt(
                connection, attempt_id, status="resolved",
                outcome=f"Resolved intermediary summary page to original source item #{target_id}.",
                ended_at=clock(), task_type="source_acquisition", stage="prepare",
                provider=None, model=None, billing_mode="local_no_inference",
                observation={
                    "usage_origin": "not_applicable",
                    "usage_note": "Local intermediary source resolution only; no inference call made.",
                },
            )
        return "resolved"
    if resolution == "needs_selection":
        context_kind = source.get("context_kind") or "social"
        is_intermediary = context_kind == "intermediary"
        count = len(source.get("candidates") or ())
        reason = (
            f"Multiple plausible original source links ({count}) found on this intermediary page; "
            "choose one or analyze this page standalone."
            if is_intermediary
            else f"Multiple plausible source links ({count}) found in this post; "
                 "choose one on the item page before analysis."
        )
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
        with connect(database) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not owns_lease(connection, attempt, clock()):
                activity.finish_attempt(
                    connection, attempt_id, status="superseded",
                    outcome="Worker lease expired during source inspection; work discarded.",
                    ended_at=clock(), task_type="source_acquisition", stage="prepare",
                    provider=None, model=None, billing_mode="local_no_inference",
                    observation={"usage_origin": "not_applicable", "usage_note": "Superseded during source inspection."},
                )
                return "superseded"
            social.save_context(
                connection,
                item_id,
                platform=(source.get("publisher") or host) if is_intermediary else (source.get("platform") or social.platform_name(url)),
                author=source.get("author", ""),
                title=source.get("title", ""),
                commentary=source.get("excerpt") or source.get("commentary", ""),
                commentary_coverage=source.get("excerpt_coverage") or source.get("commentary_coverage") or source.get("coverage"),
                observed_at=now,
                resolution_state="needs_selection",
                candidates=source.get("candidates") or (),
                context_kind=context_kind,
                discovery_method=source.get("discovery_method", ""),
            )
            connection.execute(
                "UPDATE jobs SET status = 'needs_owner_action', lease_until = NULL, claim_token = NULL, "
                "last_error = ?, retry_at = NULL, refresh_requested = 0, "
                "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0, "
                "blocked_size_limit = NULL, blocked_size_declared = NULL WHERE id = ?",
                (reason, job_id),
            )
            connection.execute("UPDATE source_items SET status = 'needs_owner_action' WHERE id = ?", (item_id,))
            activity.finish_attempt(
                connection, attempt_id, status="needs_owner_action",
                outcome=reason,
                ended_at=clock(), task_type="source_acquisition", stage="prepare",
                provider=None, model=None, billing_mode="local_no_inference",
                observation={
                    "usage_origin": "not_applicable",
                    "usage_note": "Multiple plausible source links retained for owner selection; no inference call made.",
                },
            )
        return "needs_owner_action"
    if resolution is None and source.get("final_url"):
        if not same_work_url(url, source["final_url"]):
            final_identity = canonical_url(source["final_url"])
            with connect(database) as connection:
                connection.execute("BEGIN IMMEDIATE")
                if not owns_lease(connection, attempt, clock()):
                    activity.finish_attempt(
                        connection, attempt_id, status="superseded",
                        outcome="Worker lease expired during redirect resolution; work discarded.",
                        ended_at=clock(), task_type="source_acquisition", stage="prepare",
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
                    acquisition_scope=acquisition_scope,
                    max_hops=source_links.MAX_RESOLUTION_HOPS,
                )
                activity.finish_attempt(
                    connection, attempt_id, status="resolved",
                    outcome=f"Resolved redirected URL to underlying source item #{target_id}.",
                    ended_at=clock(), task_type="source_acquisition", stage="prepare",
                    provider=None, model=None, billing_mode="local_no_inference",
                    observation={
                        "usage_origin": "not_applicable",
                        "usage_note": "Local redirect convergence only; no inference call made.",
                    },
                )
            return "resolved"
    return None

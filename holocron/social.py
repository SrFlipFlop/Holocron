"""Public X and LinkedIn post inspection, discovery-context storage, and convergence."""
from .schema import SOCIAL_SCHEMA as SCHEMA, initialize_social as initialize

import json
import sqlite3

from . import acquisition_policy, source_links
from .urls import canonical_url

from .social_document import (
    MAX_CANDIDATES, SOCIAL_HOSTS, inspect_social_document,
    is_social_host, platform_name,
)


def save_context(
    connection,
    item_id,
    *,
    platform,
    author="",
    title="",
    commentary="",
    commentary_coverage=None,
    observed_at,
    resolution_state,
    candidates=(),
    context_kind="social",
    discovery_method="",
):
    """Durably upsert retained social/intermediary discovery context and any pending candidate links."""
    cleaned_candidates = [
        {"url": str(c["url"])[:2048], "label": str(c.get("label") or c["url"])[:200]}
        for c in list(candidates)[:MAX_CANDIDATES]
    ]
    raw_commentary = str(commentary)
    if commentary_coverage in ("full", "truncated", "excerpt", "abstract-only"):
        resolved_coverage = "truncated" if len(raw_commentary) > 40_000 else commentary_coverage
    elif len(raw_commentary) > 40_000:
        resolved_coverage = "truncated"
    else:
        resolved_coverage = "excerpt"
    kind = "intermediary" if context_kind == "intermediary" else "social"
    connection.execute(
        "INSERT INTO social_post_contexts "
        "(item_id, platform, author, title, commentary, commentary_coverage, observed_at, "
        "resolution_state, candidates_json, context_kind, discovery_method) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(item_id) DO UPDATE SET "
        "platform = excluded.platform, author = excluded.author, title = excluded.title, "
        "commentary = excluded.commentary, commentary_coverage = excluded.commentary_coverage, "
        "observed_at = excluded.observed_at, resolution_state = excluded.resolution_state, "
        "candidates_json = excluded.candidates_json, context_kind = excluded.context_kind, "
        "discovery_method = excluded.discovery_method",
        (
            item_id,
            str(platform)[:200],
            str(author)[:200],
            str(title)[:300],
            raw_commentary[:40_000],
            resolved_coverage,
            str(observed_at),
            str(resolution_state)[:40],
            json.dumps(cleaned_candidates, ensure_ascii=False),
            kind,
            str(discovery_method)[:80],
        ),
    )


def _row_to_context(row):
    try:
        candidates = json.loads(row[8] or "[]")
    except ValueError:
        candidates = []
    return {
        "item_id": row[0],
        "platform": row[1],
        "author": row[2],
        "title": row[3],
        "commentary": row[4],
        "commentary_coverage": row[5] or "excerpt",
        "observed_at": row[6],
        "resolution_state": row[7],
        "candidates": candidates,
        "context_kind": (row[9] if len(row) > 9 and row[9] else "social"),
        "discovery_method": (row[10] if len(row) > 10 and row[10] else ""),
    }


def get_context(connection, item_id):
    try:
        row = connection.execute(
            "SELECT item_id, platform, author, title, commentary, commentary_coverage, observed_at, "
            "resolution_state, candidates_json, context_kind, discovery_method "
            "FROM social_post_contexts WHERE item_id = ?",
            (item_id,),
        ).fetchone()
    except sqlite3.OperationalError:
        try:
            row = connection.execute(
                "SELECT item_id, platform, author, title, commentary, commentary_coverage, observed_at, "
                "resolution_state, candidates_json "
                "FROM social_post_contexts WHERE item_id = ?",
                (item_id,),
            ).fetchone()
        except sqlite3.OperationalError:
            return None
    return _row_to_context(row) if row else None


def linked_contexts(connection, origin_ids):
    ids = [int(i) for i in origin_ids]
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    try:
        rows = connection.execute(
            "SELECT item_id, platform, author, title, commentary, commentary_coverage, observed_at, "
            "resolution_state, candidates_json, context_kind, discovery_method "
            f"FROM social_post_contexts WHERE item_id IN ({placeholders})",
            ids,
        ).fetchall()
    except sqlite3.OperationalError:
        try:
            rows = connection.execute(
                "SELECT item_id, platform, author, title, commentary, commentary_coverage, observed_at, "
                "resolution_state, candidates_json "
                f"FROM social_post_contexts WHERE item_id IN ({placeholders})",
                ids,
            ).fetchall()
        except sqlite3.OperationalError:
            return {}
    return {row[0]: _row_to_context(row) for row in rows}


def link_social_resolution(
    connection,
    origin_item_id,
    target_url,
    *,
    now,
    relation="social_post_resolution",
    provenance="social post resolution",
    note="",
    propagate_process_now=False,
    acquisition_scope=None,
    max_hops=None,
):
    """Resolve an origin item onto a canonical underlying source item inside an active transaction."""
    if relation not in source_links.LINK_RELATIONS:
        raise ValueError("Unsupported source association relation.")
    canonical_url(target_url)
    origin = connection.execute(
        "SELECT i.id, i.canonical_url, j.acquisition_scope FROM source_items i "
        "LEFT JOIN jobs j ON j.item_id = i.id WHERE i.id = ?",
        (origin_item_id,),
    ).fetchone()
    if not origin:
        raise ValueError("Source item not found.")
    if acquisition_scope is None:
        acquisition_scope = origin[2] or "restricted"
    if acquisition_scope not in acquisition_policy.VALID_SCOPES:
        raise ValueError("Unsupported acquisition scope.")
    target_item_id, _ = source_links.ensure_source_item(
        connection, target_url, now=now, status="captured", match_work_identity=True
    )
    if target_item_id == origin_item_id:
        raise ValueError("Resolved target URL matches this capture's own URL.")
    target_item_id = source_links.record_resolution_link(
        connection,
        origin_item_id,
        target_item_id,
        relation=relation,
        note=note,
        now=now,
        max_hops=max_hops,
    )
    connection.execute(
        "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) VALUES (?, ?, ?, ?, ?)",
        (target_item_id, target_url, note, provenance, now),
    )
    source_links.ensure_acquisition_job(connection, target_item_id, acquisition_scope, now=now)
    connection.execute(
        "UPDATE source_items SET status = 'captured' WHERE id = ? AND status = 'discovered'",
        (target_item_id,),
    )
    had_process_now = source_links.finalize_resolved_origin(connection, origin_item_id, now=now)
    if propagate_process_now or had_process_now:
        target_job = connection.execute(
            "SELECT id, status FROM jobs WHERE item_id = ?",
            (target_item_id,),
        ).fetchone()
        if target_job and target_job[1] not in ("running", "proposed", "resolved"):
            connection.execute("INSERT OR IGNORE INTO process_now(job_id) VALUES (?)", (target_job[0],))
    return target_item_id


def _scope_label(item_id, post, article, coverage):
    scope = "Both" if post and article else "Post only" if post else "Article only"
    if item_id == post:
        return f"{scope} · Supplied post ({coverage})"
    return f"{scope} · Linked article · Discovery post ({coverage})"


def pasted_labels(connection, ids):
    """Fetch only labels for cards, including redirected article origins."""
    markers = ",".join("?" for _ in ids)
    rows = connection.execute(
        "SELECT id, post_id, article_id, coverage FROM pasted_posts "
        f"WHERE post_id IN ({markers}) OR article_id IN ({markers}) ORDER BY id",
        (*ids, *ids),
    )
    labels = {}
    for key, post, article, coverage in rows:
        for item in (post, article):
            if item in ids:
                labels[item] = (key, _scope_label(item, post, article, coverage))
    return labels


def pasted_contexts(connection, item_id, linked_origins):
    ids = [item_id, *(row[0] for row in linked_origins)]
    markers = ",".join("?" for _ in ids)
    rows = connection.execute(
        "SELECT post_id, article_id, permalink, title, attribution, commentary, coverage "
        f"FROM pasted_posts WHERE post_id=? OR article_id IN ({markers}) ORDER BY id DESC",
        (item_id, *ids),
    )
    return [dict(label=_scope_label(item_id, post, article, coverage), permalink=permalink,
                 title=title, attribution=author, commentary=text,
                 related_id=article if item_id == post else post)
            for post, article, permalink, title, author, text, coverage in rows]

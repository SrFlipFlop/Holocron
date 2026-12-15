"""Public X and LinkedIn post inspection, discovery-context storage, and convergence."""

import json
import sqlite3

from . import source_links
from .urls import canonical_url

from .social_document import (
    MAX_CANDIDATES, SOCIAL_HOSTS, inspect_social_document,
    is_social_host, platform_name,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS social_post_contexts (
    item_id INTEGER PRIMARY KEY REFERENCES source_items(id),
    platform TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    commentary TEXT NOT NULL DEFAULT '',
    commentary_coverage TEXT NOT NULL DEFAULT 'excerpt',
    observed_at TEXT NOT NULL,
    resolution_state TEXT NOT NULL,
    candidates_json TEXT NOT NULL DEFAULT '[]'
);
"""


def initialize(connection):
    """Ensure social_post_contexts exists and conservatively migrate legacy rows."""
    connection.executescript(SCHEMA)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(social_post_contexts)")}
    if "commentary_coverage" not in columns:
        started = not connection.in_transaction
        if started:
            connection.execute("BEGIN IMMEDIATE")
        else:
            connection.execute("SAVEPOINT social_commentary_coverage_migration")
        try:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(social_post_contexts)")}
            if "commentary_coverage" not in columns:
                connection.execute(
                    "ALTER TABLE social_post_contexts ADD COLUMN commentary_coverage TEXT NOT NULL DEFAULT 'excerpt'"
                )
                connection.execute(
                    "UPDATE social_post_contexts SET commentary_coverage = 'truncated' WHERE length(commentary) >= 40000"
                )
        except Exception:
            if started:
                connection.rollback()
            else:
                connection.execute("ROLLBACK TO SAVEPOINT social_commentary_coverage_migration")
                connection.execute("RELEASE SAVEPOINT social_commentary_coverage_migration")
            raise
        else:
            if started:
                connection.commit()
            else:
                connection.execute("RELEASE SAVEPOINT social_commentary_coverage_migration")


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
):
    """Durably upsert retained social post context and any pending candidate links."""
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
    connection.execute(
        "INSERT INTO social_post_contexts "
        "(item_id, platform, author, title, commentary, commentary_coverage, observed_at, resolution_state, candidates_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(item_id) DO UPDATE SET "
        "platform = excluded.platform, author = excluded.author, title = excluded.title, "
        "commentary = excluded.commentary, commentary_coverage = excluded.commentary_coverage, "
        "observed_at = excluded.observed_at, resolution_state = excluded.resolution_state, "
        "candidates_json = excluded.candidates_json",
        (
            item_id,
            str(platform)[:40],
            str(author)[:200],
            str(title)[:300],
            raw_commentary[:40_000],
            resolved_coverage,
            str(observed_at),
            str(resolution_state)[:40],
            json.dumps(cleaned_candidates, ensure_ascii=False),
        ),
    )


def get_context(connection, item_id):
    try:
        row = connection.execute(
            "SELECT item_id, platform, author, title, commentary, commentary_coverage, observed_at, "
            "resolution_state, candidates_json "
            "FROM social_post_contexts WHERE item_id = ?",
            (item_id,),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    if not row:
        return None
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
    }


def linked_contexts(connection, origin_ids):
    ids = [int(i) for i in origin_ids]
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    try:
        rows = connection.execute(
            "SELECT item_id, platform, author, title, commentary, commentary_coverage, observed_at, "
            "resolution_state, candidates_json "
            f"FROM social_post_contexts WHERE item_id IN ({placeholders})",
            ids,
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    result = {}
    for row in rows:
        try:
            candidates = json.loads(row[8] or "[]")
        except ValueError:
            candidates = []
        result[row[0]] = {
            "item_id": row[0],
            "platform": row[1],
            "author": row[2],
            "title": row[3],
            "commentary": row[4],
            "commentary_coverage": row[5] or "excerpt",
            "observed_at": row[6],
            "resolution_state": row[7],
            "candidates": candidates,
        }
    return result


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
):
    """Resolve an origin item onto a canonical underlying source item inside an active transaction."""
    if relation not in source_links.LINK_RELATIONS:
        raise ValueError("Unsupported source association relation.")
    target_identity = canonical_url(target_url)
    origin = connection.execute(
        "SELECT id, canonical_url FROM source_items WHERE id = ?",
        (origin_item_id,),
    ).fetchone()
    if not origin:
        raise ValueError("Source item not found.")
    if target_identity == origin[1]:
        raise ValueError("Resolved target URL matches this capture's own URL.")
    connection.execute(
        "INSERT OR IGNORE INTO source_items (canonical_url, original_url, created_at) VALUES (?, ?, ?)",
        (target_identity, target_url, now),
    )
    target_item_id = connection.execute(
        "SELECT id FROM source_items WHERE canonical_url = ?",
        (target_identity,),
    ).fetchone()[0]
    target_item_id = source_links.record_resolution_link(
        connection,
        origin_item_id,
        target_item_id,
        relation=relation,
        note=note,
        now=now,
    )
    connection.execute(
        "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) VALUES (?, ?, ?, ?, ?)",
        (target_item_id, target_url, note, provenance, now),
    )
    connection.execute(
        "INSERT OR IGNORE INTO jobs (item_id, created_at) VALUES (?, ?)",
        (target_item_id, now),
    )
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

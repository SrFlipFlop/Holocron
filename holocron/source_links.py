"""Read retained direct-source recovery, social-resolution, and redirect chains without rewriting their history."""

from .urls import canonical_url, normalize_doi, parse_arxiv_id, work_identity_for_url

LINK_RELATIONS = (
    "direct_source_recovery",
    "social_post_resolution",
    "redirect_resolution",
    "intermediary_source_resolution",
    "duplicate_convergence",
)
RELATIONS_SQL = (
    "('direct_source_recovery', 'social_post_resolution', "
    "'redirect_resolution', 'intermediary_source_resolution', 'duplicate_convergence')"
)
UNDONE_INTERMEDIARY_RELATION = "intermediary_resolution_undone"
UNDONE_DUPLICATE_RELATION = "duplicate_convergence_undone"
MAX_RESOLUTION_HOPS = 3
_REL_SQL = RELATIONS_SQL


def record_source_identifiers(connection, item_id, *, arxiv_id=None, arxiv_version=None, doi=None):
    """Fill missing normalized arXiv/DOI identifiers without overwriting existing values."""
    parsed_arxiv = parse_arxiv_id(arxiv_id) if arxiv_id else None
    norm_arxiv_id = parsed_arxiv[0] if parsed_arxiv else arxiv_id
    norm_arxiv_version = (parsed_arxiv[1] or arxiv_version) if parsed_arxiv else arxiv_version
    norm_doi = (normalize_doi(doi) or doi.strip().lower()) if isinstance(doi, str) and doi.strip() else None
    if not (norm_arxiv_id or norm_arxiv_version or norm_doi):
        return
    connection.execute(
        "UPDATE source_items SET "
        "arxiv_id = COALESCE(arxiv_id, ?), "
        "arxiv_version = COALESCE(arxiv_version, ?), "
        "doi = COALESCE(doi, ?) "
        "WHERE id = ?",
        (norm_arxiv_id, norm_arxiv_version, norm_doi, item_id),
    )


_NOT_ARXIV_DISCOVERY_SQL = (
    "NOT EXISTS ("
    "SELECT 1 FROM discoveries d "
    "JOIN discovery_sources ds ON ds.id = d.source_id "
    "WHERE d.item_id = i.id AND ds.kind = 'arxiv'"
    ")"
)


def find_source_item(connection, url, *, match_work_identity=True):
    """Locate an existing source item by canonical URL, then optionally by arXiv ID or DOI."""
    ident = work_identity_for_url(url)
    row = connection.execute(
        "SELECT id FROM source_items WHERE canonical_url = ?",
        (ident.canonical_url,),
    ).fetchone()
    if row is not None:
        return row[0]
    if not match_work_identity:
        return None
    if ident.arxiv_id:
        row = connection.execute(
            "SELECT i.id FROM source_items i "
            f"WHERE i.arxiv_id = ? AND i.status <> 'resolved' AND {_NOT_ARXIV_DISCOVERY_SQL} "
            "ORDER BY i.id ASC LIMIT 1",
            (ident.arxiv_id,),
        ).fetchone()
        if row is not None:
            return row[0]
    if ident.doi:
        row = connection.execute(
            "SELECT i.id FROM source_items i "
            f"WHERE i.doi = ? AND i.status <> 'resolved' AND {_NOT_ARXIV_DISCOVERY_SQL} "
            "ORDER BY i.id ASC LIMIT 1",
            (ident.doi,),
        ).fetchone()
        if row is not None:
            return row[0]
    return None


def ensure_source_item(connection, url, *, now, status='captured', match_work_identity=True):
    """Return (item_id, created), converging matching works when enabled."""
    ident = work_identity_for_url(url)
    existing_id = find_source_item(connection, url, match_work_identity=match_work_identity)
    if existing_id is not None:
        record_source_identifiers(
            connection,
            existing_id,
            arxiv_id=ident.arxiv_id,
            arxiv_version=ident.arxiv_version,
            doi=ident.doi,
        )
        return existing_id, False
    created = connection.execute(
        "INSERT OR IGNORE INTO source_items "
        "(canonical_url, original_url, status, created_at, arxiv_id, arxiv_version, doi) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ident.canonical_url, url, status, now, ident.arxiv_id, ident.arxiv_version, ident.doi),
    ).rowcount
    item_id = connection.execute(
        "SELECT id FROM source_items WHERE canonical_url = ?",
        (ident.canonical_url,),
    ).fetchone()[0]
    if not created:
        record_source_identifiers(
            connection,
            item_id,
            arxiv_id=ident.arxiv_id,
            arxiv_version=ident.arxiv_version,
            doi=ident.doi,
        )
    return item_id, bool(created)


def ensure_acquisition_job(connection, item_id, scope, *, now):
    """Within a write transaction, merge promotion or resolution into the strictest job scope."""
    job = connection.execute(
        "SELECT acquisition_scope, status, lease_until FROM jobs WHERE item_id=?", (item_id,),
    ).fetchone()
    if not job:
        connection.execute(
            "INSERT INTO jobs (item_id, created_at, acquisition_scope) VALUES (?, ?, ?)",
            (item_id, now, scope),
        )
        return
    current, status, lease_until = job
    if scope == "personal" or current == "discovery" or current == scope:
        return
    if status == "running" and lease_until and lease_until > now:
        raise ValueError("Source is currently processing. Try again after the active attempt finishes.")
    connection.execute(
        "UPDATE jobs SET acquisition_scope=?, blocked_host_approvable=0 WHERE item_id=?",
        (scope, item_id),
    )


def is_resolved(connection, item_id):
    return connection.execute(
        "SELECT 1 FROM source_items i WHERE i.id=? AND (i.status='resolved' OR EXISTS ("
        f"SELECT 1 FROM source_associations sa WHERE sa.origin_item_id=i.id "
        f"AND sa.relation IN {_REL_SQL}))", (item_id,),
    ).fetchone() is not None


def terminal_item(connection, item_id, *, forbidden=()):
    seen = set(forbidden)
    while True:
        if item_id in seen:
            raise ValueError("Direct source link would create a circular reference.")
        seen.add(item_id)
        link = connection.execute(
            f"SELECT target_item_id FROM source_associations WHERE origin_item_id=? "
            f"AND relation IN {_REL_SQL} ORDER BY id DESC LIMIT 1", (item_id,),
        ).fetchone()
        if not link:
            return item_id
        item_id = link[0]


def resolved_target(connection, item_id):
    target_id = terminal_item(connection, item_id)
    if target_id == item_id:
        return None
    return connection.execute(
        'SELECT i.id, COALESCE((SELECT title FROM source_versions WHERE item_id=i.id ORDER BY id DESC LIMIT 1),'
        '(SELECT title FROM discoveries WHERE item_id=i.id ORDER BY id LIMIT 1), i.original_url), i.status '
        'FROM source_items i WHERE i.id=?', (target_id,),
    ).fetchone()


def linked_origins(connection, item_id):
    # Traverse only each origin's latest link edge; UNION bounds malformed cycles.
    return connection.execute(
        "WITH RECURSIVE latest_edges AS ("
        "SELECT sa.id, sa.origin_item_id, sa.target_item_id, sa.note, sa.created_at "
        "FROM source_associations sa "
        f"WHERE sa.relation IN {_REL_SQL} "
        "AND sa.id=(SELECT MAX(latest.id) FROM source_associations latest "
        f"WHERE latest.origin_item_id=sa.origin_item_id AND latest.relation IN {_REL_SQL})"
        "), ancestors(id) AS ("
        "SELECT ? UNION "
        "SELECT le.origin_item_id FROM latest_edges le JOIN ancestors a ON le.target_item_id=a.id"
        ") "
        "SELECT le.origin_item_id, i.original_url, le.note, le.created_at FROM latest_edges le "
        "JOIN source_items i ON i.id=le.origin_item_id "
        "WHERE le.origin_item_id IN (SELECT id FROM ancestors WHERE id<>?) "
        "ORDER BY le.id", (item_id, item_id),
    ).fetchall()


def check_article_target(connection, article_id, target_id, permalink=""):
    """A redirect or recovery of an article cannot substitute the post that linked it."""
    target_url = connection.execute(
        "SELECT canonical_url FROM source_items WHERE id=?", (target_id,)
    ).fetchone()[0]
    rows = connection.execute(
        "WITH RECURSIVE origins(id) AS (SELECT ? UNION "
        "SELECT a.origin_item_id FROM source_associations a JOIN origins o ON a.target_item_id=o.id "
        f"WHERE a.relation IN {_REL_SQL}) "
        "SELECT post_id, permalink FROM pasted_posts WHERE article_id IN origins",
        (article_id,),
    )
    if ((permalink and canonical_url(permalink) == target_url)
            or any(post == target_id or (url and canonical_url(url) == target_url) for post, url in rows)):
        raise ValueError("This link leads back to the post. Choose a different article destination.")


def max_ancestor_depth(connection, item_id):
    """Return the maximum active hop distance from any root ancestor to item_id."""
    row = connection.execute(
        "WITH RECURSIVE latest_edges AS ("
        "SELECT sa.origin_item_id, sa.target_item_id "
        "FROM source_associations sa "
        f"WHERE sa.relation IN {_REL_SQL} "
        "AND sa.id=(SELECT MAX(latest.id) FROM source_associations latest "
        f"WHERE latest.origin_item_id=sa.origin_item_id AND latest.relation IN {_REL_SQL})"
        "), ancestors(id, depth) AS ("
        "SELECT ?, 0 UNION "
        "SELECT le.origin_item_id, a.depth + 1 FROM latest_edges le "
        "JOIN ancestors a ON le.target_item_id = a.id "
        "WHERE a.depth < 20"
        ") SELECT COALESCE(MAX(depth), 0) FROM ancestors",
        (item_id,),
    ).fetchone()
    return int(row[0] or 0) if row else 0


def origin_relations(connection, origin_ids):
    """Return the latest active resolution relation for each origin item ID."""
    ids = [int(i) for i in origin_ids]
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    rows = connection.execute(
        "SELECT sa.origin_item_id, sa.relation "
        "FROM source_associations sa "
        f"WHERE sa.origin_item_id IN ({placeholders}) AND sa.relation IN {_REL_SQL} "
        "AND sa.id=(SELECT MAX(latest.id) FROM source_associations latest "
        f"WHERE latest.origin_item_id=sa.origin_item_id AND latest.relation IN {_REL_SQL})",
        ids,
    ).fetchall()
    return {row[0]: row[1] for row in rows}


def active_origin_relation(connection, origin_item_id):
    """Return (target_item_id, relation) for origin's latest active resolution edge, or None."""
    row = connection.execute(
        "SELECT target_item_id, relation FROM source_associations "
        f"WHERE origin_item_id = ? AND relation IN {_REL_SQL} "
        "ORDER BY id DESC LIMIT 1",
        (origin_item_id,),
    ).fetchone()
    return (row[0], row[1]) if row else None


def record_resolution_link(connection, origin_item_id, target_item_id, *, relation, note, now, max_hops=None):
    """Record or validate an origin->target resolution link, preventing silent relinking to a different target."""
    if relation not in LINK_RELATIONS:
        raise ValueError("Unsupported source association relation.")
    target_item_id = terminal_item(connection, target_item_id, forbidden=(origin_item_id,))
    check_article_target(connection, origin_item_id, target_item_id)
    existing_link = connection.execute(
        "SELECT target_item_id FROM source_associations WHERE origin_item_id = ? "
        f"AND relation IN {_REL_SQL} ORDER BY id DESC LIMIT 1",
        (origin_item_id,),
    ).fetchone()
    if existing_link:
        if terminal_item(connection, existing_link[0]) != target_item_id:
            raise ValueError("This capture is already linked to a different direct source item.")
    else:
        if max_hops is not None and max_ancestor_depth(connection, origin_item_id) + 1 > max_hops:
            raise ValueError(
                f"Source resolution exceeded the maximum chain length of {max_hops} hops. "
                "Open guided recovery or link the original source directly."
            )
        connection.execute(
            "INSERT INTO source_associations (origin_item_id, target_item_id, relation, note, created_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(origin_item_id, target_item_id) DO UPDATE SET "
            "relation = excluded.relation, note = excluded.note, created_at = excluded.created_at",
            (origin_item_id, target_item_id, relation, note, now),
        )
    return target_item_id


def finalize_resolved_origin(connection, origin_item_id, *, now):
    """Finish a linked origin in the caller's transaction; return any consumed override.

    Callers retain responsibility for lease ownership/cycle checks and decide
    whether an automatic resolution should transfer process-now to its target.
    """
    had_process_now = bool(connection.execute(
        "DELETE FROM process_now WHERE job_id IN (SELECT id FROM jobs WHERE item_id = ?)",
        (origin_item_id,),
    ).rowcount)
    connection.execute(
        "DELETE FROM automatic_failures WHERE job_id IN (SELECT id FROM jobs WHERE item_id = ?)",
        (origin_item_id,),
    )
    connection.execute("UPDATE source_items SET status = 'resolved' WHERE id = ?", (origin_item_id,))
    connection.execute(
        "INSERT INTO jobs (item_id, status, created_at) VALUES (?, 'resolved', ?) "
        "ON CONFLICT(item_id) DO UPDATE SET status = 'resolved', lease_until = NULL, claim_token = NULL, "
        "retry_at = NULL, last_error = NULL, refresh_requested = 0, "
        "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0, "
        "blocked_size_limit = NULL, blocked_size_declared = NULL, next_max_bytes = NULL",
        (origin_item_id, now),
    )
    return had_process_now

"""Read retained direct-source recovery, social-resolution, and redirect chains without rewriting their history."""

LINK_RELATIONS = ("direct_source_recovery", "social_post_resolution", "redirect_resolution")
RELATIONS_SQL = "('direct_source_recovery', 'social_post_resolution', 'redirect_resolution')"
_REL_SQL = RELATIONS_SQL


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
    # UNION bounds traversal even if an old database contains a malformed cycle.
    return connection.execute(
        "WITH RECURSIVE ancestors(id) AS (SELECT ? UNION "
        "SELECT sa.origin_item_id FROM source_associations sa JOIN ancestors a ON sa.target_item_id=a.id "
        f"WHERE sa.relation IN {_REL_SQL}) "
        "SELECT sa.origin_item_id, i.original_url, sa.note, sa.created_at FROM source_associations sa "
        "JOIN source_items i ON i.id=sa.origin_item_id "
        "WHERE sa.origin_item_id IN (SELECT id FROM ancestors WHERE id<>?) "
        f"AND sa.relation IN {_REL_SQL} "
        "AND sa.id=(SELECT MAX(latest.id) FROM source_associations latest "
        f"WHERE latest.origin_item_id=sa.origin_item_id AND latest.relation IN {_REL_SQL}) "
        "ORDER BY sa.id", (item_id, item_id),
    ).fetchall()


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
        "retry_at = NULL, last_error = NULL, refresh_requested = 0",
        (origin_item_id, now),
    )
    return had_process_now

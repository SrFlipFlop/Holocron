"""Read retained direct-source recovery, social-resolution, and redirect chains without rewriting their history."""

LINK_RELATIONS = ("direct_source_recovery", "social_post_resolution", "redirect_resolution")
RELATIONS_SQL = "('direct_source_recovery', 'social_post_resolution', 'redirect_resolution')"
PAIR_RELATION = "social_post_reference"
_REL_SQL = RELATIONS_SQL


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


def record_resolution_link(connection, origin_item_id, target_item_id, *, relation, note, now):
    """Record or validate an origin->target resolution link, preventing silent relinking to a different target."""
    if relation not in LINK_RELATIONS:
        raise ValueError("Unsupported source association relation.")
    target_item_id = terminal_item(connection, target_item_id, forbidden=(origin_item_id,))
    existing_link = connection.execute(
        "SELECT target_item_id FROM source_associations WHERE origin_item_id = ? "
        f"AND relation IN {_REL_SQL} ORDER BY id DESC LIMIT 1",
        (origin_item_id,),
    ).fetchone()
    if existing_link:
        if terminal_item(connection, existing_link[0]) != target_item_id:
            raise ValueError("This capture is already linked to a different direct source item.")
    else:
        connection.execute(
            "INSERT INTO source_associations (origin_item_id, target_item_id, relation, note, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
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
        "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0",
        (origin_item_id, now),
    )
    return had_process_now


def record_reference_link(connection, post_item_id, article_item_id, *, note, now):
    """Record a non-resolving pair link between a pasted social post and its referenced article.

    Unlike LINK_RELATIONS, PAIR_RELATION keeps both items independently active so each
    retains its own source version, analysis, evidence passages, and citations.
    """
    article_item_id = terminal_item(connection, article_item_id, forbidden=(post_item_id,))
    if post_item_id == article_item_id:
        raise ValueError("Post and linked article must be separate source items.")
    existing = connection.execute(
        "SELECT relation FROM source_associations WHERE origin_item_id = ? AND target_item_id = ?",
        (post_item_id, article_item_id),
    ).fetchone()
    if existing:
        if existing[0] == PAIR_RELATION:
            return article_item_id
        raise ValueError("This post is already resolved to that article; choose article only or capture a new post.")
    connection.execute(
        "INSERT INTO source_associations (origin_item_id, target_item_id, relation, note, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (post_item_id, article_item_id, PAIR_RELATION, note, now),
    )
    return article_item_id


def paired_articles(connection, post_item_id):
    """Return distinct linked article items associated with a pasted social post."""
    return connection.execute(
        "SELECT i.id, COALESCE((SELECT title FROM source_versions WHERE item_id=i.id ORDER BY id DESC LIMIT 1),"
        "(SELECT title FROM discoveries WHERE item_id=i.id ORDER BY id LIMIT 1), i.original_url), "
        "i.status, i.original_url "
        "FROM source_associations sa "
        "JOIN source_items i ON i.id = sa.target_item_id "
        "WHERE sa.origin_item_id = ? AND sa.relation = ? "
        "ORDER BY sa.id",
        (post_item_id, PAIR_RELATION),
    ).fetchall()


def paired_posts(connection, article_item_id):
    """Return distinct pasted social posts paired with an article item."""
    return connection.execute(
        "SELECT i.id, COALESCE((SELECT title FROM source_versions WHERE item_id=i.id ORDER BY id DESC LIMIT 1),"
        "(SELECT title FROM discoveries WHERE item_id=i.id ORDER BY id LIMIT 1), i.original_url), "
        "i.status, i.original_url, "
        "(SELECT coverage FROM source_versions WHERE item_id=i.id ORDER BY id DESC LIMIT 1) "
        "FROM source_associations sa "
        "JOIN source_items i ON i.id = sa.origin_item_id "
        "WHERE sa.target_item_id = ? AND sa.relation = ? "
        "ORDER BY sa.id",
        (article_item_id, PAIR_RELATION),
    ).fetchall()


def paired_counts_map(connection, item_ids):
    """Batch fetch paired article/post counts for Ready cards."""
    ids = [int(i) for i in item_ids]
    if not ids:
        return {}, {}
    placeholders = ",".join("?" for _ in ids)
    articles_by_post = {}
    for origin_id, count in connection.execute(
        f"SELECT origin_item_id, COUNT(*) FROM source_associations "
        f"WHERE relation = ? AND origin_item_id IN ({placeholders}) GROUP BY origin_item_id",
        (PAIR_RELATION, *ids),
    ).fetchall():
        articles_by_post[origin_id] = count
    posts_by_article = {}
    paired_platforms = {}
    for target_id, count in connection.execute(
        f"SELECT target_item_id, COUNT(*) FROM source_associations "
        f"WHERE relation = ? AND target_item_id IN ({placeholders}) GROUP BY target_item_id",
        (PAIR_RELATION, *ids),
    ).fetchall():
        posts_by_article[target_id] = count
    if posts_by_article:
        for target_id, platform in connection.execute(
            f"SELECT sa.target_item_id, spc.platform FROM source_associations sa "
            f"JOIN social_post_contexts spc ON spc.item_id = sa.origin_item_id "
            f"WHERE sa.relation = ? AND sa.target_item_id IN ({placeholders}) "
            f"ORDER BY sa.id DESC",
            (PAIR_RELATION, *ids),
        ).fetchall():
            if platform and target_id not in paired_platforms:
                paired_platforms[target_id] = platform
    return articles_by_post, posts_by_article, paired_platforms

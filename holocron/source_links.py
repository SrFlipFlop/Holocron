"""Read retained direct-source recovery chains without rewriting their history."""


def is_resolved(connection, item_id):
    return connection.execute(
        "SELECT 1 FROM source_items i WHERE i.id=? AND (i.status='resolved' OR EXISTS ("
        "SELECT 1 FROM source_associations sa WHERE sa.origin_item_id=i.id "
        "AND sa.relation='direct_source_recovery'))", (item_id,),
    ).fetchone() is not None


def terminal_item(connection, item_id, *, forbidden=()):
    seen = set(forbidden)
    while True:
        if item_id in seen:
            raise ValueError("Direct source link would create a circular reference.")
        seen.add(item_id)
        link = connection.execute(
            "SELECT target_item_id FROM source_associations WHERE origin_item_id=? "
            "AND relation='direct_source_recovery' ORDER BY id DESC LIMIT 1", (item_id,),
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
        "WHERE sa.relation='direct_source_recovery') "
        "SELECT sa.origin_item_id, i.original_url, sa.note, sa.created_at FROM source_associations sa "
        "JOIN source_items i ON i.id=sa.origin_item_id "
        "WHERE sa.origin_item_id IN (SELECT id FROM ancestors WHERE id<>?) "
        "AND sa.relation='direct_source_recovery' "
        "AND sa.id=(SELECT MAX(latest.id) FROM source_associations latest "
        "WHERE latest.origin_item_id=sa.origin_item_id AND latest.relation='direct_source_recovery') "
        "ORDER BY sa.id", (item_id, item_id),
    ).fetchall()

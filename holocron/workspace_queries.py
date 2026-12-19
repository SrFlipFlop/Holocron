"""Batched source-library metadata and search queries."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from . import activity_queries, recovery, scheduling, social, source_links
from .redaction import redact_text
from .scheduling import JobState

LATEST_EDGE = (
    f'sa.relation IN {source_links.RELATIONS_SQL} AND sa.id=(SELECT MAX(id) '
    f'FROM source_associations WHERE origin_item_id=sa.origin_item_id AND relation IN {source_links.RELATIONS_SQL})'
)
LATEST_EDGES = 'SELECT origin_item_id,target_item_id FROM source_associations sa WHERE ' + LATEST_EDGE
ANCESTORS = (
    'WITH RECURSIVE latest_edges AS (' + LATEST_EDGES + '), '
    'ancestors(target,origin) AS (SELECT target_item_id,origin_item_id FROM latest_edges UNION '
    'SELECT a.target,e.origin_item_id FROM ancestors a JOIN latest_edges e ON e.target_item_id=a.origin) '
)
TITLE = ('COALESCE((SELECT title FROM source_versions WHERE item_id=i.id ORDER BY id DESC LIMIT 1),'
         '(SELECT title FROM discoveries WHERE item_id=i.id ORDER BY id LIMIT 1),i.original_url)')

_RESOLVED_SQL = (
    "(i.status = 'resolved' OR EXISTS("
    "SELECT 1 FROM source_associations sa WHERE sa.origin_item_id = i.id "
    f"AND sa.relation IN {source_links.RELATIONS_SQL}))"
)
_BLOCKED_SQL = (
    f"(NOT {_RESOLVED_SQL} AND ("
    "i.status IN ('needs_owner_action','retry_at') "
    "OR j.status IN ('needs_owner_action','retry_at') "
    "OR EXISTS(SELECT 1 FROM recovery_drafts rd WHERE rd.item_id = i.id AND rd.active = 1) "
    "OR EXISTS(SELECT 1 FROM social_post_contexts spc WHERE spc.item_id = i.id AND spc.resolution_state = 'needs_selection')"
    "))"
)
_READY_SQL = (
    f"(NOT {_RESOLVED_SQL} AND NOT {_BLOCKED_SQL} AND ("
    "i.status = 'proposed' OR j.status = 'proposed'"
    "))"
)
_WORKING_SQL = (
    f"(NOT {_RESOLVED_SQL} AND NOT {_BLOCKED_SQL} AND NOT {_READY_SQL} AND ("
    "i.status IN ('captured','preparing','waiting_for_inference','analyzing') "
    "OR j.status IN ('waiting','preparing','running')"
    "))"
)
_STATUS_SQL = {
    'blocked': _BLOCKED_SQL,
    'ready': _READY_SQL,
    'working': _WORKING_SQL,
}
_EFFECTIVE_TOPIC_SQL = (
    "COALESCE((SELECT topic FROM review_decisions WHERE proposal_id = p.id ORDER BY id DESC LIMIT 1), p.topic)"
)
_TOPIC_ITEMS_SQL = (
    f"SELECT {_EFFECTIVE_TOPIC_SQL} AS topic, v.item_id "
    "FROM proposals p JOIN analyses a ON a.id = p.analysis_id "
    "JOIN source_versions v ON v.id = a.version_id "
    "UNION "
    "SELECT kp.topic AS topic, sv.item_id "
    "FROM knowledge_pages kp "
    "JOIN page_versions pv ON pv.id = (SELECT id FROM page_versions WHERE page_id = kp.id ORDER BY id DESC LIMIT 1) "
    "JOIN json_each(pv.citations) c "
    "JOIN source_versions sv ON sv.id = json_extract(c.value, '$.version')"
)


def _usage_rollup(connection, now_iso):
    """Combine provider aggregate buckets while keeping measured, estimated, and unavailable separate."""
    buckets = activity_queries.aggregates(connection, None, None, now_iso, "provider")
    rollup = {
        "total_attempts": 0,
        "measured_attempts": 0,
        "estimated_attempts": 0,
        "unavailable_attempts": 0,
        "no_inference_attempts": 0,
        "partial_measured": 0,
        "in_qty": None,
        "in_known": 0,
        "out_qty": None,
        "out_known": 0,
        "tot_qty": None,
        "tot_known": 0,
        "est_in": None,
        "est_in_known": 0,
        "est_out": None,
        "est_out_known": 0,
        "units": set(),
        "est_units": set(),
        "billing_modes": set(),
    }
    for bucket in buckets.values():
        rollup["total_attempts"] += bucket["attempts"] or 0
        rollup["measured_attempts"] += bucket["measured_attempts"] or 0
        rollup["estimated_attempts"] += bucket["estimated_attempts"] or 0
        rollup["unavailable_attempts"] += bucket["unavailable_attempts"] or 0
        rollup["no_inference_attempts"] += bucket["no_inference_attempts"] or 0
        rollup["partial_measured"] += bucket["partial_measured"] or 0
        for qty_key, known_key in (
            ("in_qty", "in_known"),
            ("out_qty", "out_known"),
            ("tot_qty", "tot_known"),
            ("est_in", "est_in_known"),
            ("est_out", "est_out_known"),
        ):
            qty = bucket.get(qty_key)
            known = bucket.get(known_key) or 0
            if known and qty is not None:
                rollup[qty_key] = (rollup[qty_key] or 0) + qty
                rollup[known_key] += known
        rollup["units"].update(bucket["units"])
        rollup["est_units"].update(bucket["est_units"])
        rollup["billing_modes"].update(bucket["billing_modes"])
    rollup["units"] = sorted(rollup["units"])
    rollup["est_units"] = sorted(rollup["est_units"])
    rollup["billing_modes"] = sorted(rollup["billing_modes"])
    return rollup


def shell_summary(connection, *, now=None):
    """Return bounded aggregate counts, topics, and engine status for the workspace shell."""
    now_dt = now or datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    total_items, blocked_count, ready_count, working_count = connection.execute(
        f"SELECT COUNT(*), "
        f"COALESCE(SUM(CASE WHEN {_BLOCKED_SQL} THEN 1 ELSE 0 END), 0), "
        f"COALESCE(SUM(CASE WHEN {_READY_SQL} THEN 1 ELSE 0 END), 0), "
        f"COALESCE(SUM(CASE WHEN {_WORKING_SQL} THEN 1 ELSE 0 END), 0) "
        "FROM source_items i LEFT JOIN jobs j ON j.item_id = i.id"
    ).fetchone()
    waiting_count, running_count = connection.execute(
        "SELECT "
        "COALESCE(SUM(CASE WHEN status = 'waiting' THEN 1 ELSE 0 END), 0), "
        "COALESCE(SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END), 0) "
        "FROM jobs"
    ).fetchone()
    sources_count = connection.execute("SELECT COUNT(*) FROM discovery_sources").fetchone()[0]
    topic_rows = connection.execute(
        f"WITH topic_items(topic, item_id) AS ({_TOPIC_ITEMS_SQL}) "
        "SELECT topic, COUNT(DISTINCT item_id) FROM topic_items "
        "WHERE TRIM(topic) <> '' "
        "GROUP BY topic ORDER BY LOWER(topic), topic LIMIT 20"
    ).fetchall()
    snapshot = scheduling.load_snapshot(connection, now_dt)
    policy = snapshot.policy
    cutoff = (now_dt - timedelta(hours=24)).isoformat()
    admitted_24h = connection.execute(
        "SELECT COUNT(*) FROM analysis_admissions WHERE admitted_at > ?",
        (cutoff,),
    ).fetchone()[0]
    auth_pause = redact_text(snapshot.auth_pause) if snapshot.auth_pause else None
    provider_pause = (
        (redact_text(snapshot.provider_pause[0]), snapshot.provider_pause[1])
        if snapshot.provider_pause
        else None
    )
    last_error = redact_text(policy["last_analysis_error"]) if policy["last_analysis_error"] else None
    return {
        "total_items": total_items,
        "blocked_count": blocked_count,
        "ready_count": ready_count,
        "working_count": working_count,
        "waiting_count": waiting_count,
        "running_count": running_count,
        "sources_count": sources_count,
        "topics": [(topic, count) for topic, count in topic_rows],
        "analysis_enabled": bool(policy["analysis_enabled"]),
        "discovery_enabled": bool(policy["discovery_enabled"]),
        "auto_approve_personal_links": bool(policy["auto_approve_personal_links"]),
        "respect_personal_robots": bool(policy["respect_personal_robots"]),
        "explanation_depth": policy["explanation_depth"],
        "model": policy["model"],
        "plan_consented_at": policy["plan_consented_at"],
        "personal_approved_hosts": list(policy.get("personal_approved_hosts") or []),
        "workload_cap": policy["workload_cap"],
        "admitted_24h": admitted_24h,
        "has_pause": bool(snapshot.auth_pause or snapshot.provider_pause),
        "auth_pause": auth_pause,
        "provider_pause": provider_pause,
        "last_analysis_status": policy["last_analysis_status"],
        "last_analysis_at": policy["last_analysis_at"],
        "last_analysis_error": last_error,
        "usage": _usage_rollup(connection, now_iso),
    }


def matching_source_ids(connection, query, *, limit=None, offset=0):
    """Find source identities using retained explanations and attributed discovery context."""
    connection.create_function('casefold', 1, lambda value: (value or '').casefold(), deterministic=True)
    terms = [
        TITLE,
        '(SELECT group_concat(title || char(10) || COALESCE(a.brief_summary,\'\') || char(10) || COALESCE(a.detailed_summary,\'\'),char(10)) '
        'FROM source_versions v LEFT JOIN analyses a ON a.version_id=v.id WHERE v.item_id=i.id)',
        '(SELECT group_concat(t.text,char(10)) FROM takeaways t JOIN analyses a ON a.id=t.analysis_id JOIN source_versions v ON v.id=a.version_id WHERE v.item_id=i.id)',
        '(SELECT group_concat(c.text,char(10)) FROM claims c JOIN analyses a ON a.id=c.analysis_id JOIN source_versions v ON v.id=a.version_id WHERE v.item_id=i.id)',
        '(SELECT group_concat(COALESCE((SELECT topic FROM review_decisions WHERE proposal_id=p.id ORDER BY id DESC LIMIT 1),p.topic),char(10)) FROM proposals p JOIN analyses a ON a.id=p.analysis_id JOIN source_versions v ON v.id=a.version_id WHERE v.item_id=i.id)',
        '(SELECT group_concat(note,char(10)) FROM captures WHERE item_id=i.id OR item_id IN (SELECT origin FROM ancestors WHERE target=i.id))',
        '(SELECT group_concat(commentary,char(10)) FROM social_post_contexts WHERE item_id IN (SELECT origin FROM ancestors WHERE target=i.id))',
    ]
    tail, params = '', [query.casefold()] * len(terms)
    if limit is not None:
        tail = ' LIMIT ? OFFSET ?'
        params.extend((limit, offset))
    return [row[0] for row in connection.execute(
        ANCESTORS + 'SELECT i.id FROM source_items i WHERE ' +
        ' OR '.join('instr(casefold(' + term + '),?)>0' for term in terms) + ' ORDER BY i.id DESC' + tail,
        params,
    )]


def source_items(connection, *, item_ids=None, status_filter=None, topic_filter=None, limit=None, offset=0):
    clauses, params = [], []
    if item_ids is not None:
        if not item_ids:
            return []
        clauses.append('i.id IN (' + ','.join('?' for _ in item_ids) + ')')
        params.extend(item_ids)
    if status_filter in _STATUS_SQL:
        clauses.append(_STATUS_SQL[status_filter])
    if topic_filter:
        clauses.append(
            f'EXISTS(SELECT 1 FROM ({_TOPIC_ITEMS_SQL}) ti WHERE ti.item_id = i.id AND ti.topic = ?)'
        )
        params.append(topic_filter)
    where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
    tail = ' ORDER BY i.id DESC'
    if limit is not None:
        tail += ' LIMIT ? OFFSET ?'
        params.extend((limit, offset))
    rows = connection.execute(
        'SELECT i.id,' + TITLE + ',i.original_url,i.status,j.status,j.last_error,j.id,j.retry_at,j.lease_until,j.attempts '
        'FROM source_items i LEFT JOIN jobs j ON j.item_id=i.id' + where + tail, params,
    ).fetchall()
    if not rows:
        return []
    ids = {row[0] for row in rows}
    placeholders = ','.join('?' for _ in ids)
    # Walk only ancestors and successors of displayed sources. Keep the latest
    # edge check inside each indexed step rather than hydrating the whole graph.
    edges = dict(connection.execute(
        'WITH RECURSIVE ancestors(origin,target) AS ('
        'SELECT sa.origin_item_id,sa.target_item_id FROM source_associations sa WHERE ' + LATEST_EDGE +
        f' AND sa.target_item_id IN ({placeholders}) UNION '
        'SELECT sa.origin_item_id,sa.target_item_id FROM source_associations sa JOIN ancestors a '
        'ON sa.target_item_id=a.origin WHERE ' + LATEST_EDGE + '), '
        'successors(origin,target) AS ('
        'SELECT sa.origin_item_id,sa.target_item_id FROM source_associations sa WHERE ' + LATEST_EDGE +
        f' AND sa.origin_item_id IN ({placeholders}) UNION '
        'SELECT sa.origin_item_id,sa.target_item_id FROM source_associations sa JOIN successors s '
        'ON sa.origin_item_id=s.target WHERE ' + LATEST_EDGE + ') '
        'SELECT origin,target FROM ancestors UNION SELECT origin,target FROM successors',
        [*ids, *ids],
    ))
    reverse = defaultdict(list)
    for origin, target in edges.items():
        reverse[target].append(origin)
    origins = {}
    terminals = {}
    for item_id in ids:
        seen, pending = {item_id}, list(reverse[item_id])
        found = []
        while pending:
            origin = pending.pop()
            if origin in seen:
                continue
            seen.add(origin)
            found.append(origin)
            pending.extend(reverse[origin])
        origins[item_id] = sorted(found)
        seen, target = set(), item_id
        while target in edges:
            if target in seen:
                raise ValueError('Direct source link would create a circular reference.')
            seen.add(target)
            target = edges[target]
        if target != item_id:
            terminals[item_id] = target
    context_ids = ids.union(origin for values in origins.values() for origin in values)
    placeholders = ','.join('?' for _ in context_ids)
    notes = defaultdict(list)
    for item_id, note in connection.execute(
        f"SELECT item_id,note FROM captures WHERE item_id IN ({placeholders}) AND note<>'' ORDER BY id", tuple(context_ids),
    ):
        notes[item_id].append((note,))
    contexts = social.linked_contexts(connection, context_ids)
    draft_ids = recovery.draft_item_ids(connection, ids)
    targets = {}
    if terminals:
        placeholders = ','.join('?' for _ in set(terminals.values()))
        targets = {row[0]: row[:2] for row in connection.execute(
            f'SELECT i.id,{TITLE} FROM source_items i WHERE i.id IN ({placeholders})', tuple(set(terminals.values())),
        )}
    return [dict(
        id=i, title=t, original_url=url, status=status, job=job, job_id=jid, error=error,
        job_row=JobState(item_id=i, status=job, retry_at=retry, lease_until=lease, attempts=attempts, last_error=error), resolved=status == "resolved" or i in edges,
        resolved_target=targets.get(terminals.get(i)),
        needs_selection=bool(contexts.get(i, {}).get('resolution_state') == 'needs_selection' and contexts[i]['candidates']),
        has_recovery_draft=i in draft_ids,
        notes=notes[i], linked_notes=[note for origin in origins[i] for note in notes[origin]],
        linked_commentary=[contexts[origin]['commentary'] for origin in origins[i]
                           if origin in contexts and contexts[origin]['commentary']],
    ) for i,t,url,status,job,error,jid,retry,lease,attempts in rows]


def matching_page_ids(connection, query, *, limit, offset):
    """Search current pages with historical contribution titles and personal notes."""
    connection.create_function('casefold', 1, lambda value: (value or '').casefold(), deterministic=True)
    terms = [
        'p.topic', 'pv.body',
        '(SELECT group_concat(v.title,char(10)) FROM page_sources ps JOIN source_versions v ON v.id=ps.version_id WHERE ps.page_id=p.id)',
        '(SELECT group_concat(c.note,char(10)) FROM page_sources ps JOIN source_versions v ON v.id=ps.version_id JOIN captures c ON c.item_id=v.item_id WHERE ps.page_id=p.id)',
    ]
    return [row[0] for row in connection.execute(
        'WITH current_pages AS (SELECT p.id,p.topic,pv.body,pv.citations FROM knowledge_pages p '
        'JOIN page_versions pv ON pv.id=(SELECT id FROM page_versions WHERE page_id=p.id ORDER BY id DESC LIMIT 1)), '
        'page_sources(page_id,version_id) AS ('
        'SELECT pv.page_id,a.version_id FROM page_versions pv JOIN proposals p ON p.id=pv.proposal_id JOIN analyses a ON a.id=p.analysis_id '
        "UNION SELECT p.id,json_extract(c.value,'$.version') FROM current_pages p,json_each(p.citations) c) "
        'SELECT p.id FROM current_pages p JOIN current_pages pv ON pv.id=p.id WHERE ' +
        ' OR '.join('instr(casefold(' + term + '),?)>0' for term in terms) + ' ORDER BY p.topic LIMIT ? OFFSET ?',
        [query.casefold()] * len(terms) + [limit, offset],
    )]

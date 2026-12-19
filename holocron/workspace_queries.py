"""Batched source-library metadata and search queries."""
from collections import defaultdict
from . import recovery, social, source_links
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


def source_items(connection, *, item_ids=None, limit=None, offset=0):
    where, params = '', []
    if item_ids is not None:
        if not item_ids:
            return []
        where = ' WHERE i.id IN (' + ','.join('?' for _ in item_ids) + ')'
        params.extend(item_ids)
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

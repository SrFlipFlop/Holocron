"""One-hop, read-only relationships for private readers and local clients."""
from html import escape
from urllib.parse import urlencode


def _bound(limit):
    if type(limit) is not int or not 1 <= limit <= 30:
        raise ValueError('Choose a limit from 1 to 30.')
    return limit


def _validate_endpoint(item_id, topic):
    if topic is None:
        if type(item_id) is not int or not 1 <= item_id < 2**63:
            raise ValueError('Choose a positive source item ID.')
    elif item_id is not None or not isinstance(topic, str) or not topic.strip():
        raise ValueError('Choose one item or topic.')


def memberships(connection, *, item_id=None, topic=None, limit=10):
    """Return item → topic edges in stable order from either endpoint."""
    _validate_endpoint(item_id, topic)
    field, value = ('item_id', item_id) if topic is None else ('topic', topic)
    rows = connection.execute(f"""
        SELECT m.item_id, m.topic,
            CASE WHEN t.item_id IS NOT NULL THEN 'Owner grouping'
                 WHEN EXISTS (SELECT 1 FROM grouped_proposals g WHERE g.item_id=m.item_id
                              AND g.topic=m.topic AND g.status='correct') THEN 'Owner review'
                 WHEN EXISTS (SELECT 1 FROM grouped_proposals g WHERE g.item_id=m.item_id
                              AND g.topic=m.topic) THEN 'Analysis proposal'
                 ELSE 'Reviewed page' END
        FROM topic_memberships m LEFT JOIN topic_choices t ON t.item_id=m.item_id
        WHERE m.{field}=? ORDER BY m.item_id, m.topic LIMIT ?
    """, (value, _bound(limit)))
    return [dict(type='membership', item_id=item, topic=name, origin=origin)
            for item, name, origin in rows]


def suggestions(connection, item_id, *, limit=5):
    """Suggest each peer once, with one shared topic as the reason."""
    _validate_endpoint(item_id, None)
    rows = connection.execute("""
        SELECT peer.item_id, MIN(peer.topic),
               (SELECT title FROM source_versions WHERE item_id=peer.item_id ORDER BY id DESC LIMIT 1)
        FROM topic_memberships mine JOIN topic_memberships peer USING(topic)
        WHERE mine.item_id=? AND peer.item_id<>mine.item_id
        GROUP BY peer.item_id ORDER BY peer.item_id LIMIT ?
    """, (item_id, _bound(limit)))
    return [dict(type='suggestion', item_id=item_id, target_id=peer, title=title, topic=topic)
            for peer, topic, title in rows]


def reviewed_links(connection, *, item_id=None, topic=None, limit=10):
    """Source → reviewed claim, pinned to the current page revision and cited version."""
    _validate_endpoint(item_id, topic)
    field, value = ('v.item_id', item_id) if topic is None else ('COALESCE(t.topic,g.topic)', topic)
    rows = connection.execute(f"""
        SELECT v.item_id, g.id, pv.id, g.title, c.key, json_extract(c.value,'$.text'),
               v.id, p.id, v.coverage
        FROM grouped_pages g
        JOIN page_versions pv ON pv.id=(SELECT MAX(id) FROM page_versions WHERE page_id=g.id)
        JOIN json_each(pv.citations) c
        JOIN source_versions v ON v.id=json_extract(c.value,'$.version')
        LEFT JOIN topic_choices t ON t.item_id=v.item_id
        LEFT JOIN passages p ON p.version_id=v.id AND p.id=json_extract(c.value,'$.passage')
                              AND trim(p.text)<>''
        WHERE {field}=? ORDER BY pv.id DESC, c.key LIMIT ?
    """, (value, _bound(limit)))
    return [dict(type='supported' if passage else 'unavailable', item_id=item,
                 page_id=page, page_version_id=revision, title=title, claim_index=index,
                 claim=claim, version_id=version, passage_id=passage, coverage=coverage)
            for item, page, revision, title, index, claim, version, passage, coverage in rows]


def render(connection, **endpoint):
    lines = []
    for edge in memberships(connection, **endpoint):
        item, topic = edge['item_id'], edge['topic']
        source = f'<a href="/items/{item}">Source #{item}</a>' if 'topic' in endpoint else 'This source'
        url = '/topics?' + urlencode(dict(name=topic))
        target = escape(topic) if 'topic' in endpoint else f'<a href="{url}">{escape(topic)}</a>'
        lines.append(f'<p><strong>Topic membership</strong> · {edge["origin"]}<br>{source} → {target}</p>')
    for edge in reviewed_links(connection, **endpoint):
        item, version, passage = edge['item_id'], edge['version_id'], edge['passage_id']
        page = f'/pages/{edge["page_id"]}/versions/{edge["page_version_id"]}'
        source = f'<a href="/items/{item}">Source #{item}</a>' if 'topic' in endpoint else 'This source'
        if passage:
            evidence = (f'<a href="/sources/{version}#passage-{passage}">'
                        f'Version #{version}, passage #{passage} · {escape(edge["coverage"])}</a>'
                        ' · Support has not been independently verified.')
        else:
            evidence = f'Evidence unavailable for source version #{version}.'
        label = 'Source-supported claim' if passage else 'Reviewed citation'
        lines.append(f'<p><strong>{label}</strong> · {source} → '
                     f'<a href="{page}">Reviewed page: {escape(edge["title"])}</a>'
                     f'<br>{escape(edge["claim"])}<br>{evidence}</p>')
    if 'item_id' in endpoint:
        for edge in suggestions(connection, endpoint['item_id']):
            lines.append(f'<p><strong>Suggested reading</strong> · Shared topic: {escape(edge["topic"])}'
                         f'<br>This source → <a href="/items/{edge["target_id"]}">{escape(edge["title"])}</a>'
                         '<br>Shared membership alone implies no agreement.</p>')
    if not lines:
        return ''
    return '<section aria-label="Relationships"><h2>Relationships</h2>' + ''.join(lines) + '</section>'

"""Compile retained evidence independently of publication and owner text."""
from datetime import datetime, timezone
from html import escape
import json
from urllib.parse import urlencode
from . import comparison, source_links


def _versions(connection, topic):
    return connection.execute(
        "SELECT m.item_id, MAX(v.id) FROM topic_memberships m "
        "JOIN source_items i ON i.id=m.item_id "
        "JOIN source_versions v ON v.item_id=m.item_id JOIN analyses a ON a.version_id=v.id "
        "WHERE m.topic=? AND i.status<>'resolved' "
        "AND NOT EXISTS (SELECT 1 FROM source_associations sa "
        f"WHERE sa.origin_item_id=m.item_id AND sa.relation IN {source_links.RELATIONS_SQL}) "
        "GROUP BY m.item_id ORDER BY m.item_id LIMIT 30", (topic,)
    ).fetchall()


def inputs(connection, topic):
    versions = _versions(connection, topic)
    if len(versions) < 2:
        return None
    bases = connection.execute(
        "SELECT p.id, MAX(v.id) FROM grouped_pages p JOIN page_versions v ON v.page_id=p.id "
        "WHERE p.topic=? GROUP BY p.id ORDER BY p.id", (topic,)
    ).fetchall()
    return json.dumps([versions, bases])


def already_published(connection, topic, key):
    """Publication changes its own base revision without changing the evidence."""
    versions, bases = json.loads(key)
    if not bases:
        return False
    page, revision = max(bases, key=lambda pair: pair[1])
    row = connection.execute(
        "SELECT d.inputs FROM page_versions v JOIN topic_drafts d ON d.id=v.draft_id "
        "WHERE v.id=? AND (d.topic=? OR d.topic IN "
        "(SELECT original FROM topic_aliases WHERE topic=?))", (revision, topic, topic)).fetchone()
    if not row:
        return False
    old_versions, old_bases = json.loads(row[0])
    expected = dict(old_bases)
    expected[page] = revision
    return versions == old_versions and dict(bases) == expected


def current_draft(connection, topic, key):
    if not key:
        return None
    return connection.execute(
        "SELECT id, claims FROM topic_drafts WHERE (topic=? OR topic IN "
        "(SELECT original FROM topic_aliases WHERE topic=?)) AND inputs=? "
        "ORDER BY id DESC LIMIT 1", (topic, topic, key)).fetchone()


def _requested(connection, topic):
    return connection.execute(
        "SELECT 1 FROM jobs WHERE topic=? OR topic IN "
        "(SELECT original FROM topic_aliases WHERE topic=?) LIMIT 1", (topic, topic)).fetchone()


def refresh_analysis(connection, item, version):
    for topic, in connection.execute("SELECT topic FROM topic_memberships WHERE item_id=?", (item,)):
        if _requested(connection, topic):
            key = inputs(connection, topic)
            if key and any(v == version for _, v in json.loads(key)[0]):
                _schedule(connection, topic, key)


def snapshot(connection, topics):
    """Include unrequested destinations so a rename can carry the request forward."""
    return {topic: inputs(connection, topic) if _requested(connection, topic) else None
            for topic in sorted(topics)}


def refresh_changed(connection, before):
    for topic, key in snapshot(connection, before).items():
        if key != before[topic]:
            _schedule(connection, topic, key)


def queue(connection, topic):
    key = inputs(connection, topic)
    if not key:
        raise ValueError("Choose a topic with at least two analyzed items.")
    _schedule(connection, topic, key)
    return '/topics?' + urlencode(dict(name=topic))


def _schedule(connection, topic, key):
    # Keep running leases and historical attempt associations intact.
    connection.execute(
        "UPDATE jobs SET status='superseded' WHERE topic=? AND inputs IS NOT ? "
        "AND status IN ('waiting','retry_at','needs_owner_action')", (topic, key))
    connection.execute(
        "DELETE FROM process_now WHERE job_id IN (SELECT id FROM jobs WHERE topic=? AND status='superseded')",
        (topic,))
    if not key or already_published(connection, topic, key):
        return
    if not current_draft(connection, topic, key):
        cursor = connection.execute(
            "INSERT INTO jobs(task_type,topic,inputs,created_at) VALUES ('topic_compilation',?,?,?) "
            "ON CONFLICT(topic,inputs) DO UPDATE SET created_at=excluded.created_at, "
            "status='waiting', retry_at=NULL, last_error=NULL WHERE jobs.status='superseded'",
            (topic, key, datetime.now(timezone.utc).isoformat()))
        if cursor.rowcount:
            connection.execute("DELETE FROM automatic_failures WHERE job_id="
                               "(SELECT id FROM jobs WHERE topic=? AND inputs=?)", (topic, key))


def payload(connection, topic, key):
    versions, _ = json.loads(key)
    passages = []
    for _, version in versions:
        for pid, text, coverage in connection.execute(
            "SELECT p.id,p.text,v.coverage FROM passages p JOIN source_versions v ON v.id=p.version_id "
            "WHERE p.version_id=? ORDER BY ordinal", (version,)
        ):
            passages.append(dict(id=pid, version=version, text=text, coverage=coverage))
    return dict(task_type='topic_compilation', topic=topic, passages=passages)


def validate(result, evidence, key):
    claims = result.get('claims') if isinstance(result, dict) else None
    if not isinstance(claims, list) or not 1 <= len(claims) <= 30:
        raise ValueError('Draft requires cited claims.')
    passages = {p['id']: p for p in evidence['passages']}
    cited = []
    for claim in claims:
        pid = claim.get('passage_id') if isinstance(claim, dict) else None
        if type(pid) is not int or pid not in passages:
            raise ValueError('Missing or invalid passage citation.')
        text = claim.get('text')
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise ValueError('Invalid draft claim.')
        passage = passages[pid]
        cited.append((text, passage['version'], pid))
    if {v for _, v, _ in cited} != {v for _, v in json.loads(key)[0]}:
        raise ValueError('Draft must cite every contributing source.')
    return json.dumps(cited)


def _changes(connection, topic, key):
    previous = connection.execute(
        "SELECT inputs FROM topic_drafts WHERE (topic=? OR topic IN "
        "(SELECT original FROM topic_aliases WHERE topic=?)) AND inputs IS NOT ? "
        "ORDER BY id DESC LIMIT 1", (topic, topic, key)).fetchone()
    if not previous:
        return ''
    before = dict(json.loads(previous[0])[0])
    after = dict(json.loads(key)[0]) if key else dict(_versions(connection, topic))

    def link(version):
        title, = connection.execute("SELECT title FROM source_versions WHERE id=?", (version,)).fetchone()
        return f'<a href="/sources/{version}">{escape(title)} · version {version}</a>'

    changes = []
    for item in sorted(before.keys() | after.keys()):
        if item not in before:
            changes.append(f'Added {link(after[item])}')
        elif item not in after:
            changes.append(f'Removed {link(before[item])}')
        elif before[item] != after[item]:
            changes.append(f'Revised {link(after[item])}, previously {link(before[item])}')
    if not changes:
        return ''
    return '<h3>Evidence changes since the previous draft</h3><ul>' + ''.join(
        f'<li>{change}</li>' for change in changes) + '</ul>'


def panel(connection, topic):
    key = inputs(connection, topic)
    if not key:
        changes = _changes(connection, topic, key)
        return f'<section class="topic-card">{changes}</section>' if changes else ''
    if already_published(connection, topic, key):
        return '<p>Published draft covers the current evidence.</p>'
    draft = current_draft(connection, topic, key)
    body = '<section class="topic-card">'
    if connection.execute("SELECT 1 FROM topic_memberships WHERE topic=? LIMIT 1 OFFSET 30", (topic,)).fetchone():
        body += '<p>Comparison covers the first 30 analyzed items by item ID.</p>'
    body += _changes(connection, topic, key)
    if draft:
        body += '<h2>Generated draft · unpublished</h2>'
        body += comparison.render(connection, json.loads(draft[1]))
    else:
        job = connection.execute("SELECT status FROM jobs WHERE topic=? AND inputs=?", (topic, key)).fetchone()
        if job and job[0] != 'superseded':
            body += f'<p>Topic compilation · {escape(job[0])} · <a href="/processing">Processing &amp; usage</a></p>'
        else:
            body += ('<form method="post" action="/topics/compile">'
                     f'<input type="hidden" name="topic" value="{escape(topic)}">'
                     '<button class="btn primary">Compile cited draft</button></form>')
    return body + '</section>'

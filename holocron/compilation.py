"""Compile retained evidence independently of publication and owner text."""
from datetime import datetime, timezone
from html import escape
import json
from urllib.parse import urlencode


def inputs(connection, topic):
    versions = connection.execute(
        "SELECT m.item_id, MAX(v.id) FROM topic_memberships m "
        "JOIN source_versions v ON v.item_id=m.item_id JOIN analyses a ON a.version_id=v.id "
        "WHERE m.topic=? GROUP BY m.item_id ORDER BY m.item_id LIMIT 30", (topic,)
    ).fetchall()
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
        "WHERE v.id=? AND d.topic=?", (revision, topic)).fetchone()
    if not row:
        return False
    old_versions, old_bases = json.loads(row[0])
    expected = dict(old_bases)
    expected[page] = revision
    return versions == old_versions and dict(bases) == expected


def queue(connection, topic):
    key = inputs(connection, topic)
    if not key:
        raise ValueError("Choose a topic with at least two analyzed items.")
    # Keep running leases and historical attempt associations intact.
    connection.execute(
        "UPDATE jobs SET status='superseded' WHERE topic=? AND inputs<>? "
        "AND status IN ('waiting','retry_at','needs_owner_action')", (topic, key))
    connection.execute(
        "DELETE FROM process_now WHERE job_id IN (SELECT id FROM jobs WHERE topic=? AND status='superseded')",
        (topic,))
    if already_published(connection, topic, key):
        return '/topics?' + urlencode(dict(name=topic))
    if not connection.execute("SELECT 1 FROM topic_drafts WHERE topic=? AND inputs=?", (topic, key)).fetchone():
        cursor = connection.execute(
            "INSERT INTO jobs(task_type,topic,inputs,created_at) VALUES ('topic_compilation',?,?,?) "
            "ON CONFLICT(topic,inputs) DO UPDATE SET created_at=excluded.created_at, "
            "status='waiting', retry_at=NULL, last_error=NULL WHERE jobs.status='superseded'",
            (topic, key, datetime.now(timezone.utc).isoformat()))
        if cursor.rowcount:
            connection.execute("DELETE FROM automatic_failures WHERE job_id="
                               "(SELECT id FROM jobs WHERE topic=? AND inputs=?)", (topic, key))
    return '/topics?' + urlencode(dict(name=topic))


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


def panel(connection, topic):
    key = inputs(connection, topic)
    if not key:
        return ''
    if already_published(connection, topic, key):
        return '<p>Published draft covers the current evidence.</p>'
    draft = connection.execute("SELECT claims FROM topic_drafts WHERE topic=? AND inputs=?", (topic, key)).fetchone()
    body = '<section class="topic-card">'
    if connection.execute("SELECT 1 FROM topic_memberships WHERE topic=? LIMIT 1 OFFSET 30", (topic,)).fetchone():
        body += '<p>Comparison covers the first 30 analyzed items by item ID.</p>'
    if draft:
        body += '<h2>Generated draft · unpublished</h2>'
        for text, version, pid in json.loads(draft[0]):
            body += (f'<p>{escape(text)} <a href="/sources/{version}#passage-{pid}">'
                     f'Source version {version} · passage {pid}</a></p>')
    else:
        job = connection.execute("SELECT status FROM jobs WHERE topic=? AND inputs=?", (topic, key)).fetchone()
        if job and job[0] != 'superseded':
            body += f'<p>Topic compilation · {escape(job[0])} · <a href="/processing">Processing &amp; usage</a></p>'
        else:
            body += ('<form method="post" action="/topics/compile">'
                     f'<input type="hidden" name="topic" value="{escape(topic)}">'
                     '<button class="btn primary">Compile cited draft</button></form>')
    return body + '</section>'

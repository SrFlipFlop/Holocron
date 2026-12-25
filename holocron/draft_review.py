"""Owner review of immutable topic drafts."""
from datetime import datetime, timezone
import json
from html import escape
from urllib.parse import urlencode

from . import compilation


def _state(connection, draft):
    return connection.execute(
        "SELECT id,decision FROM draft_reviews WHERE draft_id=? ORDER BY id DESC LIMIT 1",
        (draft,)).fetchone() or (0, None)


def _published(connection, topic):
    return connection.execute(
        "SELECT p.id,p.title,v.id,v.body,v.citations,v.human_edited FROM grouped_pages p "
        "JOIN page_versions v ON v.id=(SELECT MAX(id) FROM page_versions WHERE page_id=p.id) "
        "WHERE p.topic=? ORDER BY p.title=? DESC,p.id", (topic, topic)).fetchall()


def panel(connection, topic):
    key = compilation.inputs(connection, topic)
    history = ''.join(
        f'<p>Draft #{draft} · {escape(decision)} · {escape(at)}</p>'
        for draft, decision, at in connection.execute(
            "SELECT d.id,r.decision,r.created_at FROM topic_drafts d JOIN draft_reviews r ON r.draft_id=d.id "
            "LEFT JOIN topic_aliases a ON a.original=d.topic WHERE COALESCE(a.topic,d.topic)=? ORDER BY r.id DESC",
            (topic,)))
    if history:
        history = '<details><summary>Draft review history</summary>' + history + '</details>'
    row = compilation.current_draft(connection, topic, key)
    if not row:
        return history
    revision, last = _state(connection, row[0])
    if last == 'reject':
        return '<p>Draft rejected.</p>' + history
    buttons = ''.join(f'<button class="btn" name="decision" value="{d}">{d.title()}</button>'
                      for d in ('accept', 'defer', 'reject'))
    pages = _published(connection, topic)
    comparison = '<h3>Currently published</h3>'
    for page, title, version, body, _, _ in pages:
        comparison += (f'<p><a href="/pages/{page}/versions/{version}">{escape(title)} · version #{version}</a></p>'
                       f'<pre>{escape(body)}</pre>')
    target = pages[0][1] if pages else topic
    comparison += (f'<p>Accept appends the draft to {escape(target)}. Correct publishes your edited claims '
                   'with their original citations. Prior text and corrections stay intact.</p>' if pages else
                   '<p>No published page yet. Accept publishes the draft. Correct publishes edited claims '
                   'with their original citations.</p>')
    form = ('<form method="post" action="/topics/review">'
            f'<input type="hidden" name="draft" value="{row[0]}">'
            f'<input type="hidden" name="revision" value="{revision}">')
    edits = ''.join(f'<label>Claim {i+1} · source #{version}, passage #{pid}'
                    f'<textarea name="claim_{i}" maxlength="4000" required>{escape(text)}</textarea></label>'
                    for i, (text, version, pid) in enumerate(json.loads(row[1])))
    return ('<section class="topic-card"><h2>Review draft</h2>' + comparison + form + buttons +
            '</form><details><summary>Edit claims before publishing</summary>' + form + edits +
            '<button class="btn" name="decision" value="correct">Correct</button></form></details>'
            + history + '</section>')


def decide(connection, fields):
    row = connection.execute(
        "SELECT d.id,COALESCE(a.topic,d.topic),d.inputs,d.claims "
        "FROM topic_drafts d LEFT JOIN topic_aliases a ON a.original=d.topic "
        "WHERE d.id=?", (fields.get('draft'),)).fetchone()
    if not row or row[2] != compilation.inputs(connection, row[1]):
        raise ValueError('Draft is stale. Review the current topic.')
    draft, topic, _, claims = row
    decision = fields.get('decision')
    revision, last = _state(connection, draft)
    if last not in (None, 'defer') or fields.get('revision') != str(revision):
        raise ValueError('Draft already reviewed. Reload the topic.')
    if decision not in ('accept', 'correct', 'defer', 'reject'):
        raise ValueError('Choose a decision.')
    citations = [dict(text=text, version=version, passage=pid) for text, version, pid in json.loads(claims)]
    at = datetime.now(timezone.utc).isoformat()
    connection.execute("INSERT INTO draft_reviews(draft_id,decision,created_at) VALUES (?,?,?)",
                       (draft, decision, at))
    if decision in ('defer', 'reject'):
        return '/topics?' + urlencode(dict(name=topic))
    corrected = decision == 'correct'
    if corrected:
        for i, citation in enumerate(citations):
            text = fields.get(f'claim_{i}', citation['text']).strip()
            if not text or len(text) > 4000:
                raise ValueError('Each corrected claim needs 1–4000 characters.')
            citation['text'] = text
    body = ('Owner correction:\n' if corrected else '') + '\n'.join(c['text'] for c in citations)
    pages = _published(connection, topic)
    if pages:
        page, _, _, prior, evidence, edited = pages[0]
        body = prior + '\n\n' + body
        citations = json.loads(evidence) + citations
    else:
        page = connection.execute("INSERT INTO knowledge_pages(topic) VALUES (?)", (topic,)).lastrowid
        edited = False
    connection.execute("INSERT INTO page_versions(page_id,body,citations,human_edited,draft_id,created_at) "
                       "VALUES (?,?,?,?,?,?)", (page, body, json.dumps(citations), corrected or edited, draft, at))
    return f'/pages/{page}'

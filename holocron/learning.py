"""Owner-controlled learning progress for a chosen subject (a topic or a source item).

Owner judgments (the current explored/understood/applied marks) live in
``learning_progress``; every change is also appended to ``learning_activity``.
Reading never writes either table. Practice features record their own activity
with ``record_activity`` and must never call ``set_progress`` on the owner's behalf.

Subject identity is stable across revised evidence: a source subject is its
source item (not a source version), and a topic subject is its name resolved
through ``topic_aliases``, so renames and merges keep their progress attached.
"""
from datetime import datetime, timezone
from html import escape
import re
from typing import NamedTuple
from urllib.parse import urlencode, urlsplit, parse_qs

from .pagination import PAGE_SIZE, navigation, page_number

STATES = ('explored', 'understood', 'applied')
LABELS = dict(explored='Explored', understood='Understood', applied='Applied')
HINTS = dict(explored='You have looked into this subject.',
             understood='You can explain it in your own words.',
             applied='You have used it in practice.')
MAX_TOPIC = 160
HISTORY_LIMIT = 20
EVENT_LABELS = dict(progress_marked='Marked', progress_cleared='Cleared',
                    recall_answered='Answered a recall prompt', recall_skipped='Skipped a recall prompt',
                    recall_flagged='Flagged a recall prompt as poor', recall_unflagged='Unflagged a recall prompt',
                    revisit_requested='Revisit requested', revisit_postponed='Revisit postponed',
                    revisit_dismissed='Revisit dismissed', exercise_requested='Exercise requested',
                    exercise_reflected='Exercise reflection saved', exercise_completed='Exercise marked done')


class Subject(NamedTuple):
    kind: str
    item_id: int | None
    topic: str | None

    @property
    def key(self):
        return f'source:{self.item_id}' if self.kind == 'source' else f'topic:{self.topic}'

    @property
    def ref(self):
        """The form value that ``parse_subject`` resolves back to this subject."""
        return str(self.item_id) if self.kind == 'source' else self.topic

    @property
    def href(self):
        if self.kind == 'source':
            return f'/learn/sources/{self.item_id}'
        return '/learn/topics?' + urlencode(dict(name=self.topic))


def _now():
    return datetime.now(timezone.utc).isoformat()


def resolve_topic(connection, name):
    """Return the current name for a topic, following owner renames and merges."""
    row = connection.execute('SELECT topic FROM topic_aliases WHERE original=?', (name,)).fetchone()
    return row[0] if row else name


def source_subject(connection, item_id):
    """Return the subject for an existing source item, or None."""
    if type(item_id) is not int or not 1 <= item_id < 2**63:
        return None
    if not connection.execute('SELECT 1 FROM source_items WHERE id=?', (item_id,)).fetchone():
        return None
    return Subject('source', item_id, None)


def topic_subject(connection, name):
    """Return the subject for a current topic (or one with recorded learning), or None."""
    if not isinstance(name, str):
        return None
    name = name.strip()
    if not name or len(name) > MAX_TOPIC or not name.isprintable():
        return None
    name = resolve_topic(connection, name)
    current = connection.execute(
        'SELECT 1 FROM topic_memberships WHERE topic=? UNION ALL SELECT 1 FROM grouped_pages WHERE topic=? '
        'UNION ALL SELECT 1 FROM learning_activity l LEFT JOIN topic_aliases a ON a.original=l.topic '
        "WHERE l.subject_kind='topic' AND COALESCE(a.topic,l.topic)=? LIMIT 1",
        (name, name, name)).fetchone()
    return Subject('topic', None, name) if current else None


def parse_subject(connection, kind, ref):
    """Resolve form input (kind + item id or topic name) to a subject or raise ValueError."""
    subject = None
    if kind == 'source' and isinstance(ref, str) and re.fullmatch(r'[1-9][0-9]{0,18}', ref):
        subject = source_subject(connection, int(ref))
    elif kind == 'topic':
        subject = topic_subject(connection, ref)
    if subject is None:
        raise ValueError('Choose an existing topic or source item.')
    return subject


def subject_filter(subject, alias='a', table='p'):
    """SQL predicate and parameters selecting rows of ``table`` that belong to a subject.

    Pair with ``alias_join(table, alias)`` so topic rows follow renames and merges.
    """
    if subject.kind == 'source':
        return f"{table}.subject_kind='source' AND {table}.item_id=?", (subject.item_id,)
    return (f"{table}.subject_kind='topic' AND COALESCE({alias}.topic,{table}.topic)=?", (subject.topic,))


def alias_join(table='p', alias='a'):
    return f' LEFT JOIN topic_aliases {alias} ON {alias}.original={table}.topic '


def progress(connection, subject):
    """Return {state: marked_at or None} for the owner's current judgments."""
    where, params = subject_filter(subject)
    marks = dict.fromkeys(STATES)
    for state, at in connection.execute(
            'SELECT p.state, MIN(p.marked_at) FROM learning_progress p' + alias_join() + 'WHERE ' + where
            + ' GROUP BY p.state', params):
        marks[state] = at
    return marks


def record_activity(connection, subject, event, *, state=None, now=None):
    """Append one activity event; history is never rewritten."""
    if not isinstance(event, str) or not re.fullmatch(r'[a-z_]{1,40}', event):
        raise ValueError('Invalid learning activity.')
    connection.execute(
        'INSERT INTO learning_activity (subject_kind,item_id,topic,event,state,created_at) VALUES (?,?,?,?,?,?)',
        (subject.kind, subject.item_id, subject.topic, event, state, now or _now()))


def set_progress(connection, subject, state, marked, *, now=None):
    """Mark or clear one state independently. Return True if the judgment changed."""
    if state not in STATES or type(marked) is not bool:
        raise ValueError('Choose explored, understood or applied.')
    current = progress(connection, subject)[state] is not None
    if current == marked:
        return False
    at = now or _now()
    if marked:
        connection.execute(
            'INSERT INTO learning_progress (subject_kind,item_id,topic,state,marked_at) VALUES (?,?,?,?,?)',
            (subject.kind, subject.item_id, subject.topic, state, at))
    else:
        where, params = subject_filter(subject)
        connection.execute(
            'DELETE FROM learning_progress WHERE id IN (SELECT p.id FROM learning_progress p' + alias_join()
            + 'WHERE ' + where + ' AND p.state=?)', params + (state,))
    record_activity(connection, subject, 'progress_marked' if marked else 'progress_cleared', state=state, now=at)
    return True


def history(connection, subject, *, limit=HISTORY_LIMIT):
    """Return the newest activity events for a subject."""
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError('Choose a limit from 1 to 200.')
    where, params = subject_filter(subject, table='l')
    rows = connection.execute(
        'SELECT l.id, l.event, l.state, l.created_at FROM learning_activity l' + alias_join('l')
        + 'WHERE ' + where + ' ORDER BY l.id DESC LIMIT ?', params + (limit,))
    return [dict(id=i, event=event, state=state, at=at) for i, event, state, at in rows]


def title(connection, subject):
    if subject.kind == 'topic':
        return subject.topic
    row = connection.execute(
        'SELECT v.title, s.original_url FROM source_items s LEFT JOIN source_versions v '
        'ON v.id=(SELECT MAX(id) FROM source_versions WHERE item_id=s.id) WHERE s.id=?',
        (subject.item_id,)).fetchone()
    return (row[0] or row[1]) if row else f'Source item #{subject.item_id}'


def subjects(connection, *, limit=PAGE_SIZE, offset=0):
    """Subjects with at least one current mark, most recently marked first."""
    rows = connection.execute(
        "SELECT 'source', p.item_id, NULL, MAX(p.marked_at) FROM learning_progress p "
        "WHERE p.subject_kind='source' GROUP BY p.item_id "
        "UNION ALL SELECT 'topic', NULL, COALESCE(a.topic,p.topic), MAX(p.marked_at) FROM learning_progress p"
        + alias_join() + "WHERE p.subject_kind='topic' GROUP BY COALESCE(a.topic,p.topic) "
        'ORDER BY 4 DESC, 1, 2, 3 LIMIT ? OFFSET ?', (limit, offset))
    return [Subject(kind, item, topic) for kind, item, topic, _ in rows]


def subject_inputs(subject):
    """Hidden form inputs identifying a subject for any /learn POST handler."""
    return (f'<input type="hidden" name="kind" value="{subject.kind}">'
            f'<input type="hidden" name="ref" value="{escape(subject.ref)}">')


def link(subject, label='Learning progress'):
    """An entry point other views can place next to a topic or source."""
    return f'<a class="btn sm learn-link" href="{escape(subject.href)}">{escape(label)}</a>'


def _badges(marks):
    return ''.join(
        f'<span class="pill {"ready" if marks[s] else "neutral"} learn-badge">'
        f'{LABELS[s]}{"" if marks[s] else " · not yet"}</span>' for s in STATES)


def _controls(subject, marks):
    cards = []
    for state in STATES:
        marked = marks[state] is not None
        status = f'Marked {escape(marks[state][:10])}' if marked else 'Not marked'
        action, label = ('clear', f'Clear {LABELS[state].lower()}') if marked else ('mark', f'Mark {LABELS[state].lower()}')
        cards.append(
            f'<article class="learn-state{" marked" if marked else ""}" data-state="{state}">'
            f'<h3>{LABELS[state]}</h3><p class="meta">{HINTS[state]}</p>'
            f'<p class="learn-status" aria-live="polite">{status}</p>'
            '<form method="post" action="/learn/progress">'
            + subject_inputs(subject)
            + f'<input type="hidden" name="state" value="{state}">'
            f'<button class="btn sm{"" if marked else " primary"}" name="value" value="{action}">{label}</button>'
            '</form></article>')
    return '<section class="learn-states" aria-label="Learning progress">' + ''.join(cards) + '</section>'


def _evidence(connection, subject):
    if subject.kind == 'source':
        version = connection.execute(
            'SELECT id, coverage FROM source_versions WHERE item_id=? ORDER BY id DESC LIMIT 1',
            (subject.item_id,)).fetchone()
        links = f'<a href="/items/{subject.item_id}">Open source item</a>'
        if version:
            links += (f' · <a href="/sources/{version[0]}">Latest retained version #{version[0]}</a>'
                      f' <span class="meta">({escape(version[1])})</span>')
        return links
    links = f'<a href="/topics?{escape(urlencode(dict(name=subject.topic)))}">Open topic index</a>'
    for pid, page_title in connection.execute(
            'SELECT id, title FROM grouped_pages WHERE topic=? ORDER BY id', (subject.topic,)):
        links += f' · <a href="/pages/{pid}">Knowledge page: {escape(page_title)}</a>'
    return links


def _history(connection, subject):
    events = history(connection, subject)
    if not events:
        return '<p class="meta">No learning activity yet.</p>'
    rows = ''.join(
        f'<li><span>{escape(EVENT_LABELS.get(e["event"], e["event"].replace("_", " ").capitalize()))}'
        f'{" " + LABELS[e["state"]].lower() if e["state"] in LABELS else ""}</span>'
        f' <span class="meta">{escape(e["at"])}</span></li>' for e in events)
    return f'<ol class="learn-history">{rows}</ol>'


def render_subject(connection, subject):
    """Subject page; practice features add sections between progress and history."""
    from . import exercises, recall, revisits  # practice features build on this module
    marks = progress(connection, subject)
    name = title(connection, subject)
    eyebrow = 'LEARNING · TOPIC' if subject.kind == 'topic' else 'LEARNING · SOURCE'
    body = (f'<div class="learn-wrap"><p class="eyebrow">{eyebrow}</p><h1>{escape(name)}</h1>'
            '<p class="lead">Your own judgment of progress. Reading or practice never changes it; '
            'only you mark or clear each state.</p>'
            f'<p class="learn-evidence">{_evidence(connection, subject)}</p>'
            + _controls(subject, marks)
            + recall.panel(connection, subject)
            + revisits.panel(connection, subject)
            + exercises.section(connection, subject)
            + '<h2>Activity history</h2>' + _history(connection, subject)
            + '<p><a href="/learn">All learning subjects</a> · <a href="/library">Search the library</a></p></div>')
    return f'Learning: {name}', body


def _render_index(connection, fields):
    from . import revisits
    current = page_number(fields)
    found = subjects(connection, limit=PAGE_SIZE + 1, offset=(current - 1) * PAGE_SIZE)
    cards = ''
    for subject in found[:PAGE_SIZE]:
        kind = 'TOPIC' if subject.kind == 'topic' else 'SOURCE'
        cards += (f'<article class="library-card learn-card"><p class="eyebrow">{kind}</p>'
                  f'<h2><a href="{escape(subject.href)}">{escape(title(connection, subject))}</a></h2>'
                  f'<p class="learn-badges">{_badges(progress(connection, subject))}</p></article>')
    if not cards:
        cards = ('<div class="empty"><h3>No learning progress yet.</h3>'
                 '<p>Search the library, open a topic or source, and mark what you have explored, '
                 'understood or applied.</p><a href="/library">Search the library</a></div>')
    else:
        cards = '<div class="library-grid">' + cards + '</div>'
    return 'Learning', ('<p class="eyebrow">TEACHER</p><h1>Learning progress</h1>'
                        '<p class="lead">Subjects you have marked. Choose new subjects from library search.</p>'
                        + (revisits.ready_section(connection) if current == 1 else '') + cards + navigation('/learn', fields, current, len(found) > PAGE_SIZE))


def render(connection, path):
    """Render GET /learn, /learn/sources/<id> and /learn/topics?name=…; None otherwise."""
    location = urlsplit(path)
    fields = parse_qs(location.query)
    if location.path == '/learn':
        return _render_index(connection, fields)
    match = re.fullmatch(r'/learn/sources/([1-9][0-9]{0,18})', location.path)
    if match:
        subject = source_subject(connection, int(match[1]))
    elif location.path == '/learn/topics':
        names = fields.get('name', [])
        subject = topic_subject(connection, names[0]) if len(names) == 1 else None
    else:
        return None
    return render_subject(connection, subject) if subject else None


def submit(connection, fields):
    """Apply one POST /learn/progress form under the caller's write transaction."""
    if set(fields) != {'kind', 'ref', 'state', 'value'} or fields['value'] not in ('mark', 'clear'):
        raise ValueError('Choose a subject, a state and mark or clear.')
    subject = parse_subject(connection, fields['kind'], fields['ref'])
    set_progress(connection, subject, fields['state'], fields['value'] == 'mark')
    return subject.href

"""Optional revisits of a learning subject, requested by the owner after practice.

A revisit is an invitation, never an obligation. The owner can request one only
after answering a recall prompt for the subject (``recall.last_practiced``), then
postpone or dismiss it. A subject has at most one revisit row (``learning_revisits``);
requesting again replaces its time, so reminders are never duplicated.

States are derived on read from the stored time and the owner's practice:
*scheduled* (its time has not arrived), *ready* (arrived, and no recall answered
since) or *completed* (a recall was answered at or after its time; it then simply
stops appearing). Nothing counts how long a revisit has been ready: after a long
absence the same revisits are shown, in the same order, capped at ``READY_LIMIT``
with a quiet note when more are waiting. Revisits never change progress marks;
request, postpone and dismiss are appended to the subject's activity history.
"""
from datetime import datetime, timedelta, timezone
from html import escape

from . import learning, recall

READY_LIMIT = 3
PRESETS = {'3d': (3, 'In 3 days'), '1w': (7, 'In 1 week'), '1m': (30, 'In 1 month')}
ACTIONS = ('request', 'postpone', 'dismiss')
BACK = {'learn': '/learn', 'home': '/'}


def _now():
    """Current UTC time at second precision, from the patchable learning clock."""
    return datetime.fromisoformat(learning._now()).astimezone(timezone.utc).replace(microsecond=0)


def _stamp(moment):
    return moment.isoformat(timespec='seconds')


def _practiced_since(alias):
    """SQL: a recall was answered for the revisit's subject at or after its time."""
    return ("EXISTS (SELECT 1 FROM recall_attempts r LEFT JOIN topic_aliases ra ON ra.original=r.topic "
            f"WHERE r.outcome='answered' AND r.subject_kind={alias}.kind AND r.created_at>={alias}.due_at "
            f"AND ((r.subject_kind='source' AND r.item_id={alias}.item_id) "
            f"OR (r.subject_kind='topic' AND COALESCE(ra.topic,r.topic)={alias}.topic)))")


# One open revisit per subject; a topic merge may join two rows, the earliest time wins.
_OPEN = ("WITH o AS (SELECT v.subject_kind AS kind, v.item_id AS item_id, "
         "CASE WHEN v.subject_kind='topic' THEN COALESCE(a.topic,v.topic) END AS topic, MIN(v.due_at) AS due_at "
         "FROM learning_revisits v LEFT JOIN topic_aliases a ON a.original=v.topic GROUP BY 1,2,3) ")


def revisit(connection, subject, *, now=None):
    """Return {'due_at', 'status': 'scheduled'|'ready'} for the subject's open revisit, or None."""
    now = now or _now()
    if subject.kind == 'source':
        where, params = "o.kind='source' AND o.item_id=?", (subject.item_id,)
    else:
        where, params = "o.kind='topic' AND o.topic=?", (subject.topic,)
    row = connection.execute(_OPEN + 'SELECT o.due_at, ' + _practiced_since('o') + ' FROM o WHERE ' + where,
                             params).fetchone()
    if row is None or row[1]:
        return None
    return dict(due_at=row[0], status='ready' if row[0] <= _stamp(now) else 'scheduled')


def ready(connection, *, now=None, limit=READY_LIMIT):
    """Ready revisits, earliest requested time first, capped; return (subjects, more_waiting)."""
    now = now or _now()
    rows = connection.execute(
        _OPEN + 'SELECT o.kind, o.item_id, o.topic FROM o WHERE o.due_at<=? AND NOT ' + _practiced_since('o')
        + ' ORDER BY o.due_at, o.kind, o.item_id, o.topic LIMIT ?', (_stamp(now), limit + 1)).fetchall()
    return [learning.Subject(*row) for row in rows[:limit]], len(rows) > limit


def _clear(connection, subject):
    where, params = learning._match(subject, table='v')
    connection.execute('DELETE FROM learning_revisits WHERE id IN (SELECT v.id FROM learning_revisits v'
                       + learning._join('v') + 'WHERE ' + where + ')', params)


def request(connection, subject, after, *, now=None):
    """Request (or re-time) the subject's revisit; requires an answered recall prompt."""
    if after not in PRESETS:
        raise ValueError('Choose when to revisit: in 3 days, 1 week or 1 month.')
    if recall.last_practiced(connection, subject) is None:
        raise ValueError('Answer a recall prompt for this subject before requesting a revisit.')
    now = now or _now()
    _clear(connection, subject)
    stamp = _stamp(now)
    connection.execute(
        'INSERT INTO learning_revisits (subject_kind,item_id,topic,due_at,requested_at,updated_at) '
        'VALUES (?,?,?,?,?,?)',
        (subject.kind, subject.item_id, subject.topic, _stamp(now + timedelta(days=PRESETS[after][0])), stamp, stamp))
    learning.record_activity(connection, subject, 'revisit_requested', now=stamp)


def postpone(connection, subject, after, *, now=None):
    """Move an open revisit later: the chosen interval from now, or from its time if that is later."""
    if after not in PRESETS:
        raise ValueError('Choose how long to postpone: 3 days, 1 week or 1 month.')
    now = now or _now()
    current = revisit(connection, subject, now=now)
    if current is None:
        raise ValueError('There is no open revisit to postpone for this subject.')
    base = max(now, datetime.fromisoformat(current['due_at']))
    where, params = learning._match(subject, table='v')
    connection.execute(
        'UPDATE learning_revisits SET due_at=?, updated_at=? WHERE id IN (SELECT v.id FROM learning_revisits v'
        + learning._join('v') + 'WHERE ' + where + ')',
        (_stamp(base + timedelta(days=PRESETS[after][0])), _stamp(now)) + params)
    learning.record_activity(connection, subject, 'revisit_postponed', now=_stamp(now))


def dismiss(connection, subject, *, now=None):
    """Remove the subject's open revisit. Return False (and record nothing) if there is none."""
    now = now or _now()
    if revisit(connection, subject, now=now) is None:
        return False
    _clear(connection, subject)
    learning.record_activity(connection, subject, 'revisit_dismissed', now=_stamp(now))
    return True


def submit(connection, fields):
    """Apply one POST /learn/revisits form under the caller's write transaction; return a redirect."""
    allowed = {'kind', 'ref', 'action', 'after', 'back'}
    if not {'kind', 'ref', 'action'} <= set(fields) <= allowed or fields['action'] not in ACTIONS:
        raise ValueError('Request, postpone or dismiss one revisit.')
    if fields.get('back', 'learn') not in BACK:
        raise ValueError('Request, postpone or dismiss one revisit.')
    subject = learning.parse_subject(connection, fields['kind'], fields['ref'])
    action = fields['action']
    if action == 'dismiss':
        if 'after' in fields:
            raise ValueError('Request, postpone or dismiss one revisit.')
        dismiss(connection, subject)
    else:
        (request if action == 'request' else postpone)(connection, subject, fields.get('after'))
    return BACK[fields['back']] if 'back' in fields else subject.href


def _hidden(subject, back=None):
    ref = str(subject.item_id) if subject.kind == 'source' else subject.topic
    return (f'<input type="hidden" name="kind" value="{subject.kind}">'
            f'<input type="hidden" name="ref" value="{escape(ref)}">'
            + (f'<input type="hidden" name="back" value="{back}">' if back else ''))


def _choices(subject, action, verb, back=None):
    buttons = ''.join(f'<button class="btn sm{" primary" if action == "request" else ""}" name="after" '
                      f'value="{key}">{escape(verb)} {label[3:].lower() if action == "postpone" else label.lower()}'
                      '</button>' for key, (_, label) in PRESETS.items())
    return (f'<form method="post" action="/learn/revisits" class="revisit-form">{_hidden(subject, back)}'
            f'<input type="hidden" name="action" value="{action}">{buttons}</form>')


def _dismiss(subject, back=None):
    return (f'<form method="post" action="/learn/revisits" class="revisit-form">{_hidden(subject, back)}'
            '<button class="btn sm" name="action" value="dismiss">Dismiss</button></form>')


def _when(stamp):
    return escape(stamp[:16].replace('T', ' '))


def panel(connection, subject):
    """The optional-revisit section on a learning subject page."""
    head = ('<section class="revisit-panel" aria-label="Optional revisit"><h2>Optional revisit</h2>'
            '<p class="meta">Choose to come back later if you like. Revisits never become overdue, '
            'never pile up and never change your progress marks.</p>')
    if recall.last_practiced(connection, subject) is None:
        return head + ('<p class="meta">A revisit can be requested after you answer a recall prompt '
                       'for this subject.</p></section>')
    current = revisit(connection, subject)
    if current is None:
        return head + '<p>Revisit this subject:</p>' + _choices(subject, 'request', 'Revisit') + '</section>'
    if current['status'] == 'ready':
        state = ('<p class="revisit-status">Ready to revisit whenever you like. '
                 f'<a href="{escape(recall.practice_url(subject))}">Practise recall</a></p>')
    else:
        state = f'<p class="revisit-status">Revisit requested for {_when(current["due_at"])} UTC.</p>'
    return (head + state + '<div class="revisit-actions">' + _choices(subject, 'postpone', 'Postpone')
            + _dismiss(subject) + '</div></section>')


def ready_section(connection, *, back='learn'):
    """A bounded selection of ready revisits for the learning index or the workspace home ('' if none)."""
    subjects, more = ready(connection)
    if not subjects:
        return ''
    cards = ''
    for subject in subjects:
        kind = 'TOPIC' if subject.kind == 'topic' else 'SOURCE'
        cards += (f'<article class="revisit-card"><p class="eyebrow">{kind}</p>'
                  f'<h3><a href="{escape(subject.href)}">{escape(learning.title(connection, subject))}</a></h3>'
                  '<div class="revisit-actions">'
                  f'<a class="btn sm primary" href="{escape(recall.practice_url(subject))}">Practise recall</a>'
                  f'<form method="post" action="/learn/revisits" class="revisit-form">{_hidden(subject, back)}'
                  '<input type="hidden" name="action" value="postpone">'
                  '<button class="btn sm" name="after" value="1w">Postpone a week</button></form>'
                  + _dismiss(subject, back) + '</div></article>')
    note = ('<p class="meta revisit-more">More revisits are waiting whenever you want them; '
            'they will appear here as you revisit, postpone or dismiss these.</p>' if more else '')
    return ('<section class="revisit-ready" aria-label="Ready to revisit"><h2>Ready to revisit</h2>'
            '<p class="meta">Revisits you asked for. Optional: take one, postpone it or let it go.</p>'
            f'<div class="revisit-grid">{cards}</div>{note}</section>')

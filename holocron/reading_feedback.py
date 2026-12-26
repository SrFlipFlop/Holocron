"""Owner feedback on reading selections: dismiss, restore and "more/less like this".

Feedback is explicit, local and reversible. Current state lives in ``reading_feedback`` (one row
per item: an optional reaction and an optional dismissal); every choice is also appended to
``reading_feedback_events`` as history. Feedback never changes source content, rating corrections
or priorities: it only adds named ranking components when a selection is built.

Influence model (deterministic, every effect visible as a component with its reasons):

* **Dismiss** removes an item from the selection it was in and keeps it out of every later
  selection until it is restored. Dismissal is "not this one", not a judgement: it adds no
  component to other items.
* **More like this / Less like this** on an item adds ``±SELF_WEIGHT`` to that item, and to every
  *other* candidate a bounded ``similar`` component: ``±PUBLISHER_WEIGHT`` for each rated item from
  the same publisher plus ``±PRIORITY_WEIGHT`` for each rated item matching at least one of the same
  active priorities, summed and capped at ``±SIMILAR_CAP``.
* Clearing a reaction or restoring a dismissal deletes the state, so the next ranking is exactly
  what it would have been without that feedback.

Only the ``PROFILE_LIMIT`` most recent reactions are considered, so ranking cost stays bounded.
"""
from datetime import datetime, timezone
from html import escape
import re

SELF_WEIGHT = 1.0
PUBLISHER_WEIGHT = 0.3
PRIORITY_WEIGHT = 0.2
SIMILAR_CAP = 0.6
PROFILE_LIMIT = 100
LIST_LIMIT = 50

REACTIONS = {'more': 'more like this', 'less': 'less like this'}
_PRIORITY_HREF = re.compile(r'/priorities#priority-(\d+)')


def _stamp(now=None):
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()


def _esc(value):
    return escape(str(value), quote=True)


# ---- State ---------------------------------------------------------------------------------------

def state(connection, item_ids):
    """Return {item_id: {'reaction', 'reacted_at', 'dismissed_at'}} for items with feedback."""
    item_ids = list(item_ids)
    found = {}
    for start in range(0, len(item_ids), 500):
        chunk = item_ids[start:start + 500]
        for item_id, reaction, reacted_at, dismissed_at in connection.execute(
                'SELECT item_id, reaction, reacted_at, dismissed_at FROM reading_feedback '
                f"WHERE item_id IN ({','.join('?' * len(chunk))})", chunk):
            found[item_id] = dict(reaction=reaction, reacted_at=reacted_at, dismissed_at=dismissed_at)
    return found


def _log(connection, item_id, action, selection_id, now):
    connection.execute('INSERT INTO reading_feedback_events(item_id, action, selection_id, created_at) '
                       'VALUES (?,?,?,?)', (item_id, action, selection_id, _stamp(now)))


def _clear(connection, item_id, column):
    """Clear the reaction or the dismissal; a row left with neither is deleted."""
    other = 'dismissed_at' if column == 'reaction' else 'reaction'
    connection.execute(f'DELETE FROM reading_feedback WHERE item_id=? AND {other} IS NULL', (item_id,))
    stamp = ', reacted_at=NULL' if column == 'reaction' else ''
    connection.execute(f'UPDATE reading_feedback SET {column}=NULL{stamp} WHERE item_id=?', (item_id,))


def react(connection, item_id, reaction, *, selection_id=None, now=None):
    """Set (``'more'``/``'less'``) or clear (``None``) the owner's reaction to an item."""
    if reaction is not None and reaction not in REACTIONS:
        raise ValueError('Choose more like this, less like this or clear.')
    if reaction is None:
        _clear(connection, item_id, 'reaction')
    else:
        connection.execute(
            'INSERT INTO reading_feedback(item_id, reaction, reacted_at) VALUES (?,?,?) '
            'ON CONFLICT(item_id) DO UPDATE SET reaction=excluded.reaction, reacted_at=excluded.reacted_at',
            (item_id, reaction, _stamp(now)))
    _log(connection, item_id, reaction or 'clear', selection_id, now)


def dismiss(connection, item_id, *, selection_id=None, now=None):
    connection.execute(
        'INSERT INTO reading_feedback(item_id, dismissed_at) VALUES (?,?) '
        'ON CONFLICT(item_id) DO UPDATE SET dismissed_at=COALESCE(dismissed_at, excluded.dismissed_at)',
        (item_id, _stamp(now)))
    _log(connection, item_id, 'dismiss', selection_id, now)


def restore(connection, item_id, *, now=None):
    if not (state(connection, [item_id]).get(item_id) or {}).get('dismissed_at'):
        raise ValueError('That item is not dismissed.')
    _clear(connection, item_id, 'dismissed_at')
    _log(connection, item_id, 'restore', None, now)


def history(connection, item_id=None, *, limit=LIST_LIMIT):
    """Return recent feedback events, newest first."""
    where, args = ('WHERE item_id=? ', [item_id]) if item_id is not None else ('', [])
    return [dict(id=row[0], item_id=row[1], action=row[2], selection_id=row[3], created_at=row[4])
            for row in connection.execute(
                'SELECT id, item_id, action, selection_id, created_at FROM reading_feedback_events '
                f'{where}ORDER BY id DESC LIMIT ?', [*args, limit])]


# ---- Influence on ranking ------------------------------------------------------------------------

def reacted_ids(connection, *, limit=PROFILE_LIMIT):
    """Item ids of the most recent reactions (bounded), most recent first."""
    return [row[0] for row in connection.execute(
        'SELECT item_id FROM reading_feedback WHERE reaction IS NOT NULL ORDER BY reacted_at DESC, item_id DESC '
        'LIMIT ?', (limit,))]


def matched_priorities(rating):
    """Return {priority_id: label} for the active priorities an item's alignment evidence matched."""
    if not rating:
        return {}
    found = {}
    for entry in rating['dimensions']['alignment']['evidence']:
        match = _PRIORITY_HREF.fullmatch(str(entry.get('href', '')))
        if match:
            found[int(match[1])] = str(entry.get('text', '')).split(' — ', 1)[0]
    return found


def _publisher_key(publisher):
    return ' '.join((publisher or '').split()).casefold()


def profile(connection, item_ids, rated):
    """Describe reacted items for ``components``: title, publisher, matched priorities and sign.

    ``rated`` maps item ids to ``ratings.effective_many`` results and must cover ``item_ids``.
    """
    if not item_ids:
        return []
    reactions = state(connection, item_ids)
    marks = ','.join('?' * len(item_ids))
    meta = {row[0]: (row[1], row[2]) for row in connection.execute(
        'SELECT v.item_id, v.title, v.publisher FROM source_versions v '
        f'WHERE v.id IN (SELECT MAX(id) FROM source_versions WHERE item_id IN ({marks}) GROUP BY item_id)',
        item_ids)}
    entries = []
    for item_id in sorted(item_ids):
        reaction = (reactions.get(item_id) or {}).get('reaction')
        if reaction not in REACTIONS:
            continue
        title, publisher = meta.get(item_id, (None, None))
        entries.append(dict(item_id=item_id, reaction=reaction, sign=1 if reaction == 'more' else -1,
                            title=title or f'Source item #{item_id}', publisher=publisher or '',
                            priorities=matched_priorities(rated.get(item_id))))
    return entries


def components(item_id, publisher, rating, entries):
    """Feedback ranking components for one candidate; empty when no feedback applies.

    Each component is ``{key, label, value, reasons}`` so the page can show why it applies.
    """
    result = []
    own = next((e for e in entries if e['item_id'] == item_id), None)
    if own:
        value = own['sign'] * SELF_WEIGHT
        result.append(dict(key='feedback', label='Your feedback on this item', value=value,
                           reasons=[f'You marked this item {REACTIONS[own["reaction"]]} ({value:+.2f}).']))
    mine = matched_priorities(rating)
    key = _publisher_key(publisher)
    total, reasons = 0.0, []
    for entry in entries:
        if entry['item_id'] == item_id:
            continue
        verdict = REACTIONS[entry['reaction']]
        if key and _publisher_key(entry['publisher']) == key:
            effect = entry['sign'] * PUBLISHER_WEIGHT
            total += effect
            reasons.append(f'You marked “{entry["title"]}”, also from {" ".join(entry["publisher"].split())}, '
                           f'{verdict} ({effect:+.2f}).')
        shared = sorted(set(mine) & set(entry['priorities']))
        if shared:
            effect = entry['sign'] * PRIORITY_WEIGHT
            total += effect
            names = '; '.join(mine[p] for p in shared)
            reasons.append(f'You marked “{entry["title"]}”, which also matches {names}, {verdict} ({effect:+.2f}).')
    if reasons:
        value = max(-SIMILAR_CAP, min(SIMILAR_CAP, round(total, 6)))
        if value != round(total, 6):
            reasons.append(f'Similar-item feedback is capped at ±{SIMILAR_CAP:.2f}.')
        result.append(dict(key='similar', label='Feedback on similar items', value=value, reasons=reasons))
    return result


# ---- Page section --------------------------------------------------------------------------------

def _titles(connection, item_ids):
    if not item_ids:
        return {}
    marks = ','.join('?' * len(item_ids))
    return {row[0]: row[1] for row in connection.execute(
        'SELECT v.item_id, v.title FROM source_versions v '
        f'WHERE v.id IN (SELECT MAX(id) FROM source_versions WHERE item_id IN ({marks}) GROUP BY item_id)',
        item_ids)}


def explanation():
    """The "How your feedback is used" text shown on the reading page."""
    return [
        'Dismiss takes an item out of today\u2019s selection at once; the time it frees goes to the next best '
        'unread item that fits. Dismissed items are never suggested again until you restore them, and '
        'dismissing does not change how other items rank.',
        f'More like this adds {SELF_WEIGHT:+.1f} to that item\u2019s score; less like this adds {-SELF_WEIGHT:+.1f}. '
        f'Other items from the same publisher get {PUBLISHER_WEIGHT:+.1f} or {-PUBLISHER_WEIGHT:+.1f} per marked '
        f'item, and items matching the same priorities {PRIORITY_WEIGHT:+.1f} or {-PRIORITY_WEIGHT:+.1f}, capped at '
        f'±{SIMILAR_CAP:.1f} in total. Each effect appears under the item with its reason.',
        'Marks are saved at once and shape the next selection: tomorrow, after a budget change, or when you '
        'choose Rebuild. They never change source content, your rating corrections or your priorities.',
        'Clear a mark or restore an item to undo it completely: rankings return to exactly what they were.',
    ]


def render_section(connection):
    """List dismissed items (with Restore) and marked items (with Clear) for the reading page."""
    dismissed = connection.execute(
        'SELECT item_id, dismissed_at FROM reading_feedback WHERE dismissed_at IS NOT NULL '
        'ORDER BY dismissed_at DESC, item_id DESC LIMIT ?', (LIST_LIMIT,)).fetchall()
    marked = connection.execute(
        'SELECT item_id, reaction, reacted_at FROM reading_feedback WHERE reaction IS NOT NULL '
        'ORDER BY reacted_at DESC, item_id DESC LIMIT ?', (LIST_LIMIT,)).fetchall()
    titles = _titles(connection, list({row[0] for row in dismissed} | {row[0] for row in marked}))

    def name(item_id):
        return f'<a href="/items/{item_id}">{_esc(titles.get(item_id) or f"Source item #{item_id}")}</a>'

    rows = ''.join(
        f'<li id="reading-dismissed-{item_id}">{name(item_id)} <span class="meta">dismissed '
        f'{_esc(at[:10])}</span><form method="post" action="/reading/items/{item_id}/restore">'
        '<button class="btn ghost sm" type="submit">Restore</button></form></li>' for item_id, at in dismissed)
    dismissed_html = (f'<ul class="reading-feedback-list">{rows}</ul>' if rows
                      else '<p class="meta">No dismissed items.</p>')
    rows = ''.join(
        f'<li id="reading-marked-{item_id}">{name(item_id)} <span class="meta">{_esc(REACTIONS[reaction])} · '
        f'{_esc(at[:10])}</span><form method="post" action="/reading/items/{item_id}/rate">'
        '<input type="hidden" name="reaction" value="clear">'
        '<button class="btn ghost sm" type="submit">Clear</button></form></li>' for item_id, reaction, at in marked)
    marked_html = (f'<ul class="reading-feedback-list">{rows}</ul>' if rows
                   else '<p class="meta">No items marked more or less like this.</p>')
    how = ''.join(f'<li>{_esc(line)}</li>' for line in explanation())
    return ('<section class="reading-card" id="reading-feedback"><h2>How your feedback is used</h2>'
            f'<ul class="meta">{how}</ul><div class="reading-feedback-grid">'
            f'<section><h3>Dismissed</h3>{dismissed_html}</section>'
            f'<section><h3>Marked more or less like this</h3>{marked_html}</section></div></section>')

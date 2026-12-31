"""Time-bounded reading selections: a short, explained choice of what to read now.

A *reading selection* picks unread retained source items whose estimated reading
time fits the owner's time budget (default 15 minutes, stored in
``runtime_settings.reading_budget_minutes``). Every selected item explains:

* estimated reading time — retained word count at ``WORDS_PER_MINUTE``; an
  estimate from partial coverage (truncated, excerpt, abstract-only, owner-supplied)
  says so, because the original is probably longer;
* relevance — the item's rating (``ratings.effective_many``), naming the
  dimensions and active priorities that drove it and flagging incomplete ratings;
* the benefit of opening the original — honest about whether the retained copy is
  partial or already complete.

Selections are persisted and stable for one *period*: the owner's local calendar
day in the scheduling timezone. Reloading shows the same selection; a new day,
a budget change or an explicit refresh builds a fresh one. A new selection is
bounded by the budget like any other: there is no backlog of missed days. Each build
ranks at most ``CANDIDATE_LIMIT`` candidates: mostly the most recently retained, plus a daily
rotating share of older unread items (never-suggested first), so the bounded rating cost does
not starve older material. Identical
retained content under several items is suggested once, and not at all once a copy
was opened or dismissed.

An item counts as *opened* once the owner uses **Open** (reader) or **Mark read**
on it in a selection; ``reading_selection_items.opened_at`` records it and opened
items are never suggested again. The plain link to the original cannot be
observed and does not count. Everything is computed locally; nothing is sent to a
provider and no jobs are scheduled.

Owner feedback (``reading_feedback``) adds named ranking components and excludes dismissed
items. Dismissing an item removes it from today's selection at once and marks the selection
``refill_pending``; the next view fills the freed time with the next best fitting items without
reshuffling the rest. Reactions and restores apply from the next build (new day, budget change or
Rebuild), so a reload never reshuffles because of them.
"""
from datetime import date, datetime, timezone
from html import escape
import json
import math
import re
import sqlite3
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import priorities, ratings, reading_feedback as feedback, source_links

WORDS_PER_MINUTE = 230
DEFAULT_BUDGET = 15
MIN_BUDGET = 5
MAX_BUDGET = 240
CANDIDATE_LIMIT = 200   # unread items considered per build: mostly recent, a quarter rotating older ones
MAX_ITEMS = 12          # a selection stays short even with a generous budget
WORD_LIMIT = 200_000    # stop counting words in absurdly long retained texts

# Ranking weights; see ``score``.
ALIGNMENT_WEIGHT = 0.5
MISSING_PENALTY = 0.25
REPEAT_PENALTY = 0.75

COVERAGE_LABELS = {'full': 'full text', 'truncated': 'truncated text', 'abstract-only': 'abstract only',
                   'excerpt': 'excerpt', 'owner-supplied': 'owner-supplied text'}
_FIGURES = re.compile(r'\b(?:fig(?:ure)?s?\.?|tables?|equations?|diagrams?|charts?)\s*\(?\d', re.IGNORECASE)
_CODE = re.compile(r'```|^\s*(?:def|class|import|function|const|let|var|#include)\b|\$ \w', re.MULTILINE)


def _now():
    return datetime.now(timezone.utc)


def _stamp(now):
    return now.astimezone(timezone.utc).isoformat()


# ---- Settings ------------------------------------------------------------------------------------

def budget(connection):
    """Return the owner's reading budget in minutes."""
    row = connection.execute('SELECT reading_budget_minutes FROM runtime_settings WHERE id=1').fetchone()
    value = row[0] if row else DEFAULT_BUDGET
    return value if isinstance(value, int) and MIN_BUDGET <= value <= MAX_BUDGET else DEFAULT_BUDGET


def set_budget(connection, minutes):
    """Store a new budget; the current selection is rebuilt the next time it is viewed.

    Both ``POST /reading/budget`` and the ``/settings`` form (``reading_budget_minutes``) land here.
    """
    if type(minutes) is not int or not MIN_BUDGET <= minutes <= MAX_BUDGET:
        raise ValueError(f'Choose a reading time from {MIN_BUDGET} to {MAX_BUDGET} minutes.')
    connection.execute('UPDATE runtime_settings SET reading_budget_minutes=? WHERE id=1', (minutes,))


def parse_budget(raw):
    """Parse a submitted budget (whole minutes, ``MIN_BUDGET``–``MAX_BUDGET``) or raise ValueError."""
    raw = raw.strip() if isinstance(raw, str) else ''
    if not re.fullmatch(r'\d{1,3}', raw) or not MIN_BUDGET <= int(raw) <= MAX_BUDGET:
        raise ValueError(f'Choose a reading time from {MIN_BUDGET} to {MAX_BUDGET} minutes.')
    return int(raw)


def period(connection, now=None):
    """Return the selection period: the owner's local date (scheduling timezone) as YYYY-MM-DD."""
    row = connection.execute('SELECT timezone FROM runtime_settings WHERE id=1').fetchone()
    try:
        zone = ZoneInfo(row[0]) if row and row[0] else timezone.utc
    except (ZoneInfoNotFoundError, ValueError):
        zone = timezone.utc
    return (now or _now()).astimezone(zone).date().isoformat()


# ---- Candidates ----------------------------------------------------------------------------------

def estimate(words, coverage):
    """Return (minutes, partial) for a retained text: at least one minute, rounded up."""
    return max(1, math.ceil(words / WORDS_PER_MINUTE)), coverage != 'full'


def _rotate(rows, count, turn):
    """Return ``count`` rows starting at a window that advances by ``count`` each turn, wrapping around."""
    if len(rows) <= count:
        return list(rows)
    start = (turn * count) % len(rows)
    return rows[start:start + count] + rows[:max(0, start + count - len(rows))]


def _bounded(rows, limit, current_period):
    """Bound eligible rows (newest first) to ``limit`` before any rating work, fairly.

    ``limit - limit // 4`` slots go to the most recently retained items; the remaining quarter rotates
    through older unread items, one window per day (the period's day number picks the window), so every
    older item is considered within ``ceil(older / slots)`` days. Older items never suggested before fill
    those slots first; ones suggested on an earlier day only fill what is left. Each element of ``rows``
    ends with that flag; it ignores today's selections, so the window stays the same all day (refills
    and rebuilds see the same candidates).
    """
    if len(rows) <= limit:
        return rows
    older_slots = limit // 4
    recent, rest = rows[:limit - older_slots], rows[limit - older_slots:]
    turn = date.fromisoformat(current_period).toordinal()
    fresh = sorted((row for row in rest if not row[-1]), key=lambda row: row[2])
    seen = sorted((row for row in rest if row[-1]), key=lambda row: row[2])
    picked = _rotate(fresh, older_slots, turn)
    picked += _rotate(seen, older_slots - len(picked), turn)
    return recent + sorted(picked, key=lambda row: -row[2])


def candidates(connection, current_period, *, limit=None):
    """Unread, readable items: latest retained version with text, not resolved, never opened or dismissed.

    Bounded to ``limit`` (default ``CANDIDATE_LIMIT``) items before any rating work, because rating
    refreshes are the expensive step: mostly the most recently retained, plus a daily rotating share of
    older unread items so they are not starved (see ``_bounded``).
    """
    limit = CANDIDATE_LIMIT if limit is None else limit
    rows = connection.execute(
        'SELECT i.id, i.original_url, v.id, v.title, v.publisher, v.coverage, v.content_fingerprint, '
        'EXISTS (SELECT 1 FROM reading_selection_items r JOIN reading_selections s ON s.id=r.selection_id '
        'WHERE r.item_id=i.id AND s.period<?) '
        'FROM source_items i JOIN source_versions v '
        'ON v.id=(SELECT MAX(id) FROM source_versions WHERE item_id=i.id) '
        "WHERE i.status<>'resolved' "
        'AND NOT EXISTS (SELECT 1 FROM source_associations sa WHERE sa.origin_item_id=i.id '
        f'AND sa.relation IN {source_links.RELATIONS_SQL}) '
        'AND NOT EXISTS (SELECT 1 FROM reading_selection_items r WHERE r.item_id=i.id AND r.opened_at IS NOT NULL) '
        'AND NOT EXISTS (SELECT 1 FROM reading_feedback f WHERE f.item_id=i.id AND f.dismissed_at IS NOT NULL) '
        'AND EXISTS (SELECT 1 FROM passages p WHERE p.version_id=v.id AND trim(p.text)<>\'\') '
        'ORDER BY v.id DESC', (current_period,)).fetchall()
    # A copy of something already opened or dismissed (same retained content under another item) is not new.
    done = {row[0] for row in connection.execute(
        'SELECT DISTINCT content_fingerprint FROM source_versions WHERE content_fingerprint IS NOT NULL AND item_id IN '
        '(SELECT item_id FROM reading_selection_items WHERE opened_at IS NOT NULL '
        'UNION SELECT item_id FROM reading_feedback WHERE dismissed_at IS NOT NULL)')}
    rows = _bounded([row for row in rows if row[6] is None or row[6] not in done], limit, current_period)
    found = {}
    for item_id, url, version_id, title, publisher, coverage, content, _ in rows:
        found[item_id] = dict(item_id=item_id, url=url, version_id=version_id, title=title or f'Source item #{item_id}',
                              publisher=publisher or '', coverage=coverage or 'excerpt', content=content, words=0,
                              figures=False, code=False, discussion='', repeat=False)
    if not found:
        return []
    ids = list(found)
    marks = ','.join('?' * len(ids))
    versions = {c['version_id']: c for c in found.values()}
    vmarks = ','.join('?' * len(versions))
    for version_id, text in connection.execute(
            f'SELECT version_id, text FROM passages WHERE version_id IN ({vmarks}) ORDER BY version_id, ordinal',
            list(versions)):
        record = versions[version_id]
        if record['words'] >= WORD_LIMIT:
            continue
        text = text or ''
        record['words'] += len(text.split())
        record['figures'] = record['figures'] or bool(_FIGURES.search(text))
        record['code'] = record['code'] or bool(_CODE.search(text))
    for target, platform in connection.execute(
            'SELECT sa.target_item_id, s.platform FROM source_associations sa '
            "JOIN social_post_contexts s ON s.item_id=sa.origin_item_id AND s.context_kind='social' "
            f'WHERE sa.target_item_id IN ({marks}) ORDER BY sa.id', ids):
        found[target]['discussion'] = found[target]['discussion'] or (platform or 'social')
    for (item_id,) in connection.execute(
            'SELECT DISTINCT r.item_id FROM reading_selection_items r JOIN reading_selections s ON s.id=r.selection_id '
            f'WHERE s.period<? AND r.item_id IN ({marks})', [current_period, *ids]):
        found[item_id]['repeat'] = True
    return list(found.values())


# ---- Ranking -------------------------------------------------------------------------------------

def score(rating, *, repeat=False, feedback_components=()):
    """Rank one candidate. Returns ``{'total', 'components'}``; components are ``{key, label, value}``.

    * ``average``    — the visible rating average (0 when no dimension has a value);
    * ``alignment``  — ``ALIGNMENT_WEIGHT`` × (alignment − 3): priorities matter for "what to read now";
    * ``incomplete`` — −``MISSING_PENALTY`` per missing dimension, so thin evidence ranks lower;
    * ``repeat``     — −``REPEAT_PENALTY`` when an earlier period suggested it and it was not opened,
                       so returning brings a fresh mix instead of the same leftovers;
    * ``feedback`` / ``similar`` — owner feedback (``reading_feedback.components``), appended only when
                       it applies, each with the reasons it carries.
    """
    dims = rating['dimensions'] if rating else {}
    alignment = (dims.get('alignment') or {}).get('effective')
    missing = len(rating['missing']) if rating else len(ratings.DIMENSIONS)
    components = [
        dict(key='average', label='Rating average', value=float(rating['average'] or 0) if rating else 0.0),
        dict(key='alignment', label='Priority alignment',
             value=ALIGNMENT_WEIGHT * (alignment - 3) if alignment is not None else 0.0),
        dict(key='incomplete', label='Missing rating dimensions', value=-MISSING_PENALTY * missing),
        dict(key='repeat', label='Suggested on an earlier day, not opened', value=-REPEAT_PENALTY if repeat else 0.0),
        *feedback_components,
    ]
    return dict(total=round(sum(c['value'] for c in components), 3), components=components)


def distinct(ranked, seen=()):
    """Keep only the best-ranked copy of identical retained content (and none already in ``seen``)."""
    seen, kept = set(seen), []
    for candidate in ranked:
        content = candidate.get('content')
        if content is not None:
            if content in seen:
                continue
            seen.add(content)
        kept.append(candidate)
    return kept


def choose(ranked, budget_minutes, *, max_items=MAX_ITEMS):
    """Greedily fill the budget from best-ranked candidates (each needs ``minutes``).

    Never exceeds the budget, with one documented exception: when *no* candidate fits,
    the single best-ranked one is offered with ``over_budget`` set and an explicit note.
    Returns ``(picked, total, skipped_long, over_budget)``.
    """
    picked, total, skipped_long = [], 0, 0
    for candidate in ranked:
        if len(picked) >= max_items:
            break
        if total + candidate['minutes'] <= budget_minutes:
            picked.append(candidate)
            total += candidate['minutes']
        else:
            skipped_long += 1
    if not picked and ranked:
        return [ranked[0]], ranked[0]['minutes'], len(ranked) - 1, True
    return picked, total, skipped_long, False


# ---- Explanations --------------------------------------------------------------------------------

def _time_text(candidate):
    words = f'{candidate["words"]:,} retained word{"s" if candidate["words"] != 1 else ""}'
    text = f'About {candidate["minutes"]} min at {WORDS_PER_MINUTE} words per minute ({words}).'
    if candidate['partial']:
        text += (f' Estimated from partial coverage ({COVERAGE_LABELS.get(candidate["coverage"], candidate["coverage"])}'
                 '): the original is probably longer.')
    return text


def _relevance(rating):
    if rating is None or rating['average'] is None:
        return ['No rating dimension has a value yet, so this ranks on reading time alone.'], \
            'Incomplete rating: every dimension is missing.'
    dims = rating['dimensions']
    lines = [f'Rating average {rating["average"]:.1f} / 5 from {rating["available"]} of {rating["total"]} dimensions.']
    strong = [f'{ratings.LABELS[d].lower()} {dims[d]["effective"]}/5'
              + (' (your correction)' if dims[d]['source'] == 'owner' else '')
              for d in ratings.DIMENSIONS if (dims[d]['effective'] or 0) >= 4]
    if strong:
        lines.append('Driven by ' + ', '.join(strong) + '.')
    alignment = dims['alignment']
    matched = [entry['text'].split(' — ', 1)[0] for entry in alignment['evidence']
               if str(entry.get('href', '')).startswith('/priorities#priority-')]
    if matched and alignment['effective'] is not None and alignment['effective'] > 1:
        lines.append('Matches your priorities: ' + '; '.join(matched) + '.')
    elif alignment['effective'] is None:
        lines.append('Alignment not counted: ' + alignment['reason'])
    incomplete = '' if rating['complete'] else (
        'Incomplete rating: missing ' + ', '.join(ratings.LABELS[d].lower() for d in rating['missing']) + '.')
    return lines, incomplete


def _original(candidate):
    coverage = candidate['coverage']
    reasons = {
        'truncated': 'Holocron kept a truncated copy; the original has the rest of the text.',
        'abstract-only': 'Only the abstract is retained; the original has the full work.',
        'excerpt': 'Only an excerpt is retained; the original has the complete text.',
        'owner-supplied': 'You supplied this text; the original may differ or contain more.',
    }
    lines = [reasons.get(coverage) or 'The retained text is complete, so the original adds little beyond layout and images.']
    if candidate['figures']:
        lines.append('The text refers to figures, tables or equations that are only visible in the original.')
    if candidate['code']:
        lines.append('It includes code; the original keeps its formatting.')
    if candidate['discussion']:
        lines.append(f'You found it through a {candidate["discussion"]} post; any discussion stays with that post.')
    return lines


def explain(candidate, rating):
    relevance, incomplete = _relevance(rating)
    return dict(title=candidate['title'], publisher=candidate['publisher'], coverage=candidate['coverage'],
                url=candidate['url'], time=_time_text(candidate), relevance=relevance, incomplete=incomplete,
                original=_original(candidate))


# ---- Persisted selections ------------------------------------------------------------------------

def rank(connection, current_period):
    """Rank every candidate for a period, best first. Returns ``(ranked, rated)``.

    Each ranked candidate carries ``minutes``, ``partial`` and ``rank_score``; ``rated`` maps item
    ids (candidates and reacted items) to ``ratings.effective_many`` results.
    """
    pool = candidates(connection, current_period)
    reacted = feedback.reacted_ids(connection) if pool else []
    ids = list(dict.fromkeys([c['item_id'] for c in pool] + reacted))
    rated = ratings.effective_many(connection, ids) if ids else {}
    entries = feedback.profile(connection, reacted, rated)
    for candidate in pool:
        rating = rated.get(candidate['item_id'])
        candidate['minutes'], candidate['partial'] = estimate(candidate['words'], candidate['coverage'])
        candidate['rank_score'] = score(rating, repeat=candidate['repeat'], feedback_components=feedback.components(
            candidate['item_id'], candidate['publisher'], rating, entries))
    pool.sort(key=lambda c: (-c['rank_score']['total'], -c['item_id']))
    return pool, rated


def _entry(candidate, rated, rank_number, over_budget=False):
    return dict(item_id=candidate['item_id'], rank=rank_number, minutes=candidate['minutes'],
                words=candidate['words'], partial=candidate['partial'], over_budget=over_budget,
                score=candidate['rank_score']['total'], components=candidate['rank_score']['components'],
                explanation=explain(candidate, rated.get(candidate['item_id'])), opened_at=None)


def build(connection, now=None):
    """Compute (not store) a selection for the current period and budget."""
    now = now or _now()
    current = period(connection, now)
    minutes_budget = budget(connection)
    ranked, rated = rank(connection, current)
    ranked = distinct(ranked)
    picked, total, skipped_long, over = choose(ranked, minutes_budget)
    notes = _notes(connection, budget_minutes=minutes_budget, available=len(ranked), chosen=len(picked),
                   total=total, skipped_long=skipped_long, over=over)
    items = [_entry(candidate, rated, number, over and number == 1) for number, candidate in enumerate(picked, 1)]
    return dict(period=current, budget=minutes_budget, total=total, candidate_count=len(ranked), notes=notes,
                items=items, created_at=_stamp(now))


def _notes(connection, *, budget_minutes, available, chosen, total, skipped_long, over):
    """Explain a selection: ``available`` candidates, ``chosen`` of them in it, ``total`` minutes.

    Shared by new selections and refills so the stored notes always describe what is shown.
    """
    notes = []
    if not available:
        notes.append(_empty_reason(connection))
    elif over:
        notes.append(f'Nothing unread fits in {budget_minutes} minutes. The best match is offered anyway and is '
                     'marked as longer than your budget; read part of it now or come back with more time.')
    else:
        if skipped_long:
            notes.append(f'{skipped_long} other unread item{"s were" if skipped_long != 1 else " was"} longer than '
                         'the time left and stayed out of this selection.')
        if chosen == available and total < budget_minutes:
            notes.append(f'Only {total} minute{"s" if total != 1 else ""} of unread material is available, so this '
                         f'selection is shorter than your {budget_minutes}-minute budget rather than padded.')
    if available and not priorities.active(connection):
        notes.append('No active priorities yet, so relevance relies on quality, novelty and usefulness. '
                     'Add priorities to steer selections.')
    return notes


def _empty_reason(connection):
    retained = connection.execute(
        "SELECT COUNT(DISTINCT v.item_id) FROM source_versions v JOIN source_items i ON i.id=v.item_id "
        "WHERE i.status<>'resolved'").fetchone()[0]
    if not retained:
        return ('Nothing is retained in your library yet. Capture links from Home; items appear here once their text '
                'is retained.')
    return ('Everything retained has already been opened or dismissed from a selection. New captures will appear '
            'here once their text is retained.')


def _load(connection, row):
    selection_id, current, budget_minutes, total, count, notes, created_at, refill = row
    items = []
    for (item_id, rank, minutes, words, partial, over, value, components, explanation,
         opened_at) in connection.execute(
            'SELECT item_id, rank, minutes, words, partial, over_budget, score, components_json, explanation_json, '
            'opened_at FROM reading_selection_items WHERE selection_id=? ORDER BY rank', (selection_id,)):
        items.append(dict(item_id=item_id, rank=rank, minutes=minutes, words=words, partial=bool(partial),
                          over_budget=bool(over), score=value, components=json.loads(components),
                          explanation=json.loads(explanation), opened_at=opened_at))
    return dict(id=selection_id, period=current, budget=budget_minutes, total=total, candidate_count=count,
                notes=json.loads(notes), items=items, created_at=created_at, refill_pending=bool(refill))


_SELECT = ('SELECT id, period, budget_minutes, total_minutes, candidate_count, notes_json, created_at, '
           'refill_pending FROM reading_selections ')


def stored_current(connection):
    """Return the latest unsuperseded selection, whatever its period, or None."""
    row = connection.execute(_SELECT + 'WHERE superseded_at IS NULL ORDER BY id DESC LIMIT 1').fetchone()
    return _load(connection, row) if row else None


def get(connection, selection_id):
    row = connection.execute(_SELECT + 'WHERE id=?', (selection_id,)).fetchone()
    return _load(connection, row) if row else None


def _insert_items(connection, selection_id, items):
    connection.executemany(
        'INSERT INTO reading_selection_items(selection_id, item_id, rank, minutes, words, partial, over_budget, '
        'score, components_json, explanation_json) VALUES (?,?,?,?,?,?,?,?,?,?)',
        [(selection_id, i['item_id'], i['rank'], i['minutes'], i['words'], int(i['partial']), int(i['over_budget']),
          i['score'], json.dumps(i['components']), json.dumps(i['explanation'])) for i in items])


def _store(connection, selection, now):
    stamp = _stamp(now)
    connection.execute('UPDATE reading_selections SET superseded_at=? WHERE superseded_at IS NULL', (stamp,))
    selection_id = connection.execute(
        'INSERT INTO reading_selections(period, budget_minutes, total_minutes, candidate_count, notes_json, '
        'created_at) VALUES (?,?,?,?,?,?)',
        (selection['period'], selection['budget'], selection['total'], selection['candidate_count'],
         json.dumps(selection['notes']), selection['created_at'])).lastrowid
    _insert_items(connection, selection_id, selection['items'])
    return selection_id


def current(connection, now=None):
    """Return the stable selection for this period, building and storing one when needed.

    A stored selection is reused while its period and budget match, so reloading never
    reshuffles; only an *empty* stored selection is rebuilt once material arrives. A busy or
    read-only database still returns the computed selection.
    """
    now = now or _now()
    existing = stored_current(connection)
    fresh = (existing and existing['period'] == period(connection, now)
             and existing['budget'] == budget(connection))
    if fresh and existing['refill_pending']:
        return _refill(connection, existing, now)
    if fresh and existing['items']:
        return existing
    selection = build(connection, now)
    if fresh and not selection['items']:
        return existing   # still nothing to suggest: keep the stored empty selection instead of adding rows

    def work():
        latest = stored_current(connection)
        if (latest and latest['id'] != (existing or {}).get('id')
                and latest['period'] == selection['period'] and latest['budget'] == selection['budget']):
            return latest   # another request stored this period's selection first
        return get(connection, _store(connection, selection, now))

    return _locked(connection, work, selection)


def _locked(connection, work, fallback):
    """Run ``work()`` in a short write transaction; a busy database returns ``fallback``."""
    nested = connection.in_transaction
    try:
        connection.execute('SAVEPOINT reading_write' if nested else 'BEGIN IMMEDIATE')
    except sqlite3.OperationalError:
        return fallback
    try:
        result = work()
        connection.execute('RELEASE SAVEPOINT reading_write' if nested else 'COMMIT')
        return result
    except sqlite3.OperationalError:
        if nested:
            connection.execute('ROLLBACK TO SAVEPOINT reading_write')
            connection.execute('RELEASE SAVEPOINT reading_write')
        elif connection.in_transaction:
            connection.rollback()
        return fallback


def _refill(connection, existing, now):
    """Fill time freed by dismissals with the next best fitting items; keep the rest as it was.

    Ranking runs before the write lock. Only when every item was dismissed may a single longer
    item be offered, exactly as for a new selection.
    """
    ranked, rated = rank(connection, existing['period'])

    def work():
        latest = stored_current(connection)
        if latest is None or latest['id'] != existing['id'] or not latest['refill_pending']:
            return latest or existing
        kept = {i['item_id'] for i in latest['items']}
        marks = feedback.state(connection, [c['item_id'] for c in ranked])   # dismissed since ranking
        pool = distinct([c for c in ranked if c['item_id'] not in kept
                         and not (marks.get(c['item_id']) or {}).get('dismissed_at')],
                        seen={c['content'] for c in ranked if c['item_id'] in kept and c['content'] is not None})
        used = sum(i['minutes'] for i in latest['items'])
        if latest['items']:
            picked, added, skipped_long, over = choose(pool, latest['budget'] - used,
                                                       max_items=MAX_ITEMS - len(latest['items']))
            if over:
                picked, added, skipped_long, over = [], 0, len(pool), False
        else:
            picked, added, skipped_long, over = choose(pool, latest['budget'])
        start = max((i['rank'] for i in latest['items']), default=0)
        _insert_items(connection, latest['id'], [_entry(c, rated, start + n, over and not latest['items'] and n == 1)
                                                for n, c in enumerate(picked, 1)])
        # Kept items (opened ones included) were candidates when the selection was built, so they count.
        kept_count = len(latest['items'])
        notes = _notes(connection, budget_minutes=latest['budget'], available=kept_count + len(pool),
                       chosen=kept_count + len(picked), total=used + added, skipped_long=skipped_long, over=over)
        connection.execute('UPDATE reading_selections SET total_minutes=?, candidate_count=?, notes_json=?, '
                           'refill_pending=0 WHERE id=?',
                           (used + added, kept_count + len(pool), json.dumps(notes), latest['id']))
        return get(connection, latest['id'])

    return _locked(connection, work, existing)


def dismiss_item(connection, item_id, now=None):
    """Dismiss an unopened item from the current selection; its time is refilled on the next view."""
    selection = stored_current(connection)
    item = next((i for i in (selection or {}).get('items', ()) if i['item_id'] == item_id), None)
    if item is None:
        raise ValueError('That item is not in your current reading selection.')
    if item['opened_at']:
        raise ValueError('You already opened that item; it will not be suggested again.')
    selection_id = selection['id']
    connection.execute('DELETE FROM reading_selection_items WHERE selection_id=? AND item_id=?',
                       (selection_id, item_id))
    # Close the rank gap in two steps so UNIQUE(selection_id, rank) holds throughout.
    connection.execute('UPDATE reading_selection_items SET rank=rank+1000000 WHERE selection_id=? AND rank>?',
                       (selection_id, item['rank']))
    connection.execute('UPDATE reading_selection_items SET rank=rank-1000001 WHERE selection_id=? AND rank>1000000',
                       (selection_id,))
    connection.execute('UPDATE reading_selections SET total_minutes=MAX(0, total_minutes-?), refill_pending=1 '
                       'WHERE id=?', (item['minutes'], selection_id))
    feedback.dismiss(connection, item_id, selection_id=selection_id, now=now)


def react_item(connection, item_id, reaction, now=None):
    """Set or clear a reaction on an item in the current selection or one that already has feedback."""
    selection = stored_current(connection)
    in_selection = item_id in {i['item_id'] for i in (selection or {}).get('items', ())}
    known = feedback.state(connection, [item_id]).get(item_id)
    if not in_selection and not known:
        raise ValueError('That item is not in your current reading selection.')
    if reaction is None and not (known or {}).get('reaction'):
        raise ValueError('That item has no feedback to clear.')
    feedback.react(connection, item_id, reaction, selection_id=selection['id'] if in_selection else None, now=now)


def supersede(connection, now=None):
    """Retire the current selection so the next view builds a fresh one from current material."""
    connection.execute('UPDATE reading_selections SET superseded_at=? WHERE superseded_at IS NULL',
                       (_stamp(now or _now()),))


def mark_opened(connection, item_id, now=None):
    """Record that the owner opened an item from the current selection (first time only)."""
    selection = stored_current(connection)
    if selection is None or item_id not in {i['item_id'] for i in selection['items']}:
        raise ValueError('That item is not in your current reading selection.')
    connection.execute('UPDATE reading_selection_items SET opened_at=COALESCE(opened_at, ?) '
                       'WHERE selection_id=? AND item_id=?', (_stamp(now or _now()), selection['id'], item_id))


def summary(connection, now=None):
    """Cheap home-screen summary of today's stored selection, without building one."""
    selection = stored_current(connection)
    if selection and selection['period'] == period(connection, now) and selection['budget'] == budget(connection):
        unread = [i for i in selection['items'] if not i['opened_at']]
        return dict(ready=True, count=len(unread), minutes=sum(i['minutes'] for i in unread),
                    budget=selection['budget'])
    return dict(ready=False, budget=budget(connection))


# ---- HTTP ----------------------------------------------------------------------------------------

_POST_ROUTE = re.compile(r'/reading/(budget|refresh|items/(\d{1,19})/(open|read|rate|dismiss|restore))')


def match_post(path):
    """Return (action, item_id or None) for a reading POST path, else None."""
    match = _POST_ROUTE.fullmatch(path)
    if not match:
        return None
    if match[2] is None:
        return match[1], None
    item_id = int(match[2])
    return (match[3], item_id) if 0 < item_id < 2**63 else None


def handle_post(connection, route, fields):
    """Apply one reading form under the caller's write transaction and return the redirect."""
    action, item_id = route
    if any(len(values) != 1 for values in fields.values()):
        raise ValueError('Submit each field once.')
    values = {key: value[0] for key, value in fields.items()}
    if action == 'budget':
        if set(values) != {'minutes'}:
            raise ValueError(f'Choose a reading time from {MIN_BUDGET} to {MAX_BUDGET} minutes.')
        set_budget(connection, parse_budget(values['minutes']))   # the next view rebuilds: the budget changed
        return '/reading'
    if action == 'rate':
        reaction = values.get('reaction', '')
        if set(values) != {'reaction'} or reaction not in ('more', 'less', 'clear'):
            raise ValueError('Choose more like this, less like this or clear.')
        react_item(connection, item_id, None if reaction == 'clear' else reaction, _now())
        return f'/reading#reading-item-{item_id}'
    if values:
        raise ValueError('Submit the form without extra fields.')
    if action == 'dismiss':
        dismiss_item(connection, item_id, _now())  # the next view fills the freed time
        return '/reading#reading-feedback'
    if action == 'restore':
        feedback.restore(connection, item_id, now=_now())
        return '/reading#reading-feedback'
    if action == 'refresh':
        supersede(connection)              # keep the write lock short; the next view rebuilds
        return '/reading'
    mark_opened(connection, item_id)
    return f'/items/{item_id}' if action == 'open' else f'/reading#reading-item-{item_id}'


def _esc(value):
    return escape(str(value), quote=True)


def _safe_url(url):
    try:
        parts = urlsplit(url or '')
    except ValueError:
        return None
    return url if parts.scheme in ('http', 'https') and parts.netloc else None


def _component(component):
    reasons = ''.join(f'<li>{_esc(reason)}</li>' for reason in component.get('reasons') or ())
    return (f'<li>{_esc(component["label"])}: {component["value"]:+.2f}'
            + (f'<ul>{reasons}</ul>' if reasons else '') + '</li>')


def _feedback_controls(item, mark):
    item_id = item['item_id']
    reaction = (mark or {}).get('reaction')
    applied = [c for c in item['components'] if c.get('key') in ('feedback', 'similar')]
    effect = ''
    if applied:
        reasons = ''.join(f'<li>{_esc(r)}</li>' for c in applied for r in c.get('reasons') or ())
        effect = f'<div class="reading-feedback-effect"><h3>Your feedback in this ranking</h3><ul>{reasons}</ul></div>'
    own_applied = next((c for c in applied if c['key'] == 'feedback'), None)
    status = ''
    if reaction:
        verdict = feedback.REACTIONS[reaction]
        expected = feedback.SELF_WEIGHT if reaction == 'more' else -feedback.SELF_WEIGHT
        later = '' if own_applied and own_applied['value'] == expected else ' It shapes your next selection.'
        status = f'<p class="reading-mark">You marked this {_esc(verdict)}.{later}</p>'
    elif own_applied:
        status = '<p class="reading-mark">You cleared your mark; your next selection ranks without it.</p>'

    def button(value, label):
        pressed = 'true' if reaction == value else 'false'
        return (f'<form method="post" action="/reading/items/{item_id}/rate">'
                f'<input type="hidden" name="reaction" value="{value}">'
                f'<button class="btn ghost sm" type="submit" aria-pressed="{pressed}">{label}</button></form>')

    controls = button('more', 'More like this') + button('less', 'Less like this')
    if reaction:
        controls += button('clear', 'Clear mark')
    if not item['opened_at']:
        controls += (f'<form method="post" action="/reading/items/{item_id}/dismiss">'
                     '<button class="btn ghost sm" type="submit">Dismiss</button></form>')
    return effect + status + f'<div class="reading-feedback">{controls}</div>'


def _item_card(item, mark=None):
    info = item['explanation']
    item_id = item['item_id']
    opened = item['opened_at']
    flag = ('<p class="reading-over"><strong>Longer than your budget.</strong> Nothing shorter was available; '
            'read part of it now or save it for a longer session.</p>' if item['over_budget'] else '')
    state = (f'<span class="reading-opened">Opened {_esc(opened[:10])}</span>' if opened else '')
    relevance = ''.join(f'<li>{_esc(line)}</li>' for line in info['relevance'])
    incomplete = f'<p class="rating-incomplete">{_esc(info["incomplete"])}</p>' if info['incomplete'] else ''
    original = ''.join(f'<li>{_esc(line)}</li>' for line in info['original'])
    url = _safe_url(info.get('url'))
    original_link = (f'<a class="btn ghost sm" href="{_esc(url)}" rel="noopener noreferrer" target="_blank">'
                     'Open original</a>' if url else '')
    components = ''.join(_component(c) for c in item['components'])
    publisher = f' · {_esc(info["publisher"])}' if info.get('publisher') else ''
    actions = (
        f'<form method="post" action="/reading/items/{item_id}/open"><button class="btn primary sm" type="submit">'
        'Open</button></form>'
        + (f'<form method="post" action="/reading/items/{item_id}/read"><button class="btn ghost sm" type="submit">'
           'Mark read</button></form>' if not opened else '')
        + original_link)
    return (
        f'<li class="reading-item{" reading-done" if opened else ""}" id="reading-item-{item_id}">'
        f'<div class="reading-head"><span class="reading-rank">{item["rank"]}</span>'
        f'<h2><a href="/items/{item_id}">{_esc(info["title"])}</a></h2>'
        f'<span class="reading-minutes">{item["minutes"]} min{"*" if item["partial"] else ""}</span>{state}</div>'
        f'<p class="meta">{_esc(COVERAGE_LABELS.get(info["coverage"], info["coverage"]))}{publisher}</p>{flag}'
        f'<div class="reading-why"><section><h3>Time</h3><p>{_esc(info["time"])}</p></section>'
        f'<section><h3>Why it is relevant</h3><ul>{relevance}</ul>{incomplete}</section>'
        f'<section><h3>Opening the original</h3><ul>{original}</ul></section></div>'
        f'<details class="reading-score"><summary>How it ranked: score {item["score"]:+.2f}</summary>'
        f'<ul>{components}</ul></details>'
        f'<div class="reading-actions">{actions}</div>{_feedback_controls(item, mark)}</li>')


def render_page(connection, *, now=None, error=None, draft_budget=None):
    selection = current(connection, now)
    unread = [i for i in selection['items'] if not i['opened_at']]
    alert = f'<p class="warning" role="alert">{_esc(error)}</p>' if error else ''
    minutes_value = draft_budget if draft_budget is not None else selection['budget']
    count = len(selection['items'])
    if count:
        headline = (f'{count} item{"s" if count != 1 else ""} · {selection["total"]} of {selection["budget"]} minutes'
                    + (f' · {len(unread)} not opened yet' if len(unread) != count else ''))
    else:
        headline = 'Nothing to suggest right now'
    notes = ''.join(f'<p class="reading-note">{_esc(note)}</p>' for note in selection['notes'])
    marks = feedback.state(connection, [i['item_id'] for i in selection['items']])
    items = ''.join(_item_card(item, marks.get(item['item_id'])) for item in selection['items'])
    listing = f'<ol class="reading-list">{items}</ol>' if items else ''
    body = (
        alert + '<div class="reading-wrap">'
        '<section class="reading-card"><p class="eyebrow">PRIVATE · READ NOW</p><h1>Reading selection</h1>'
        f'<p class="reading-headline"><strong>{_esc(headline)}</strong></p>'
        f'<p class="meta">Chosen for {_esc(selection["period"])} from {selection["candidate_count"]} unread retained '
        'item' + ('s' if selection['candidate_count'] != 1 else '') + '. It stays the same when you reload today; '
        'tomorrow brings a fresh, equally short selection, never a backlog.</p>'
        '<form class="reading-budget" method="post" action="/reading/budget">'
        '<label for="reading-minutes">Time budget (minutes)</label>'
        f'<input id="reading-minutes" name="minutes" type="number" inputmode="numeric" min="{MIN_BUDGET}" '
        f'max="{MAX_BUDGET}" step="1" required value="{_esc(minutes_value)}">'
        '<button class="btn sm" type="submit">Save budget</button></form>'
        '<form method="post" action="/reading/refresh"><button class="btn ghost sm" type="submit">'
        'Rebuild with current material</button></form>'
        + notes + '</section>' + listing
        + '<section class="reading-card"><h2>How selections work</h2><ul class="meta">'
        f'<li>Reading time is the retained word count at {WORDS_PER_MINUTE} words per minute. Times marked * come from '
        'partial coverage, so the original is probably longer.</li>'
        '<li>Items fill your budget best rating first and never exceed it. Only when nothing fits is a single longer '
        'item offered, marked as longer than your budget.</li>'
        '<li>Relevance comes from item ratings and your active priorities, computed on this device. Nothing is sent '
        'to a provider.</li>'
        '<li><strong>Open</strong> or <strong>Mark read</strong> records the item as opened and it is not suggested '
        'again. The external <em>Open original</em> link is not tracked.</li>'
        '</ul><p class="meta"><a href="/priorities">Edit priorities</a></p></section>'
        + feedback.render_section(connection) + '</div>')
    return 'Reading selection', body


def render(connection, path):
    """Render GET /reading; return None for unrelated routes."""
    if urlsplit(path).path != '/reading':
        return None
    return render_page(connection)


def render_error(connection, route, fields, error):
    action, _ = route
    draft = (fields.get('minutes') or [''])[0][:10] if action == 'budget' else None
    return render_page(connection, error=error, draft_budget=draft)


def home_card(connection):
    """Small Home entry point to the selection; reads only what is already stored."""
    info = summary(connection)
    if info['ready'] and info['count']:
        text = (f'{info["count"]} item{"s" if info["count"] != 1 else ""} · about {info["minutes"]} min '
                'left in today\u2019s selection')
    elif info['ready']:
        text = 'Today\u2019s selection is done or empty.'
    else:
        text = f'Pick what to read in your {info["budget"]}-minute budget.'
    return (f'<section class="reading-home"><a class="btn sm" href="/reading">Reading selection</a> '
            f'<span class="meta">{_esc(text)}</span></section>')

"""Explainable item ratings with independently stored owner corrections.

Four dimensions share one 1–5 scale (5 is best):

* quality     — how much of the existing analysis is backed by retained passages;
* novelty     — how different the item is from *other retained library material*
                (never a claim about worldwide originality);
* alignment   — overlap with the owner's active priorities;
* usefulness  — practical value suggested by the analysis' takeaways.

Everything is computed locally and deterministically from SQLite: no provider is
called, so neither priorities nor private notes leave the device. Capture notes
are never read. Quality and usefulness need an existing analysis; when analysis is
off they are reported as missing rather than zero.

Generated assessments and owner corrections live in separate tables. A
recalculation rewrites only ``rating_assessments``; ``rating_corrections`` is
changed only by the owner and can be cleared to fall back to the generated value.

Recalculation is lazy: every read goes through ``refresh``, which compares a
fingerprint of the rating inputs (retained versions, passages, analyses, source
links, resolved captures and active priorities) with the one stored beside each
generated row, and recomputes stale items before returning. Changing a priority
or the library therefore updates ratings the next time they are viewed.

Later curator features use ``effective`` / ``effective_many``.
"""
from collections import Counter, OrderedDict
from datetime import datetime, timezone
import hashlib
import heapq
from html import escape
import json
import re
import sqlite3
import threading
from urllib.parse import urlsplit
import zlib

from . import priorities, source_links

DIMENSIONS = ('quality', 'novelty', 'alignment', 'usefulness')
LABELS = {'quality': 'Quality', 'novelty': 'Library novelty', 'alignment': 'Alignment',
          'usefulness': 'Usefulness'}
QUESTIONS = {
    'quality': 'Are the analysis claims backed by retained passages?',
    'novelty': 'How different is it from the rest of your retained library?',
    'alignment': 'How closely does it match your active priorities?',
    'usefulness': 'Does the analysis suggest practical takeaways?',
}
SCALE = (1, 5)
MAX_NOTE = 500
ALGORITHM = 'ratings-v1'
TEXT_LIMIT = 30_000
MAX_COMPARED = 5_000
NEAR_IDENTICAL = 0.8
OVERLAP = 0.15
EXACT_LIMIT = 100   # compare every pair up to this many retained items; beyond it, shortlist by sketch
SKETCH_SIZE = 64
SHORTLIST = 25

_STOPWORDS = frozenset("""
a about above after again against all also am an and any are as at be because been before being below between
both but by can could did do does doing down during each few for from further had has have having he her here
hers herself him himself his how however i if in into is it its itself just like may me might more most must my
myself new no nor not now of off on once only or other our ours ourselves out over own same she should so some
such than that the their theirs them themselves then there these they this those through to too under until up
upon us use used using very was we were what when where which while who whom why will with within without would
you your yours yourself yourselves one two many much via per vs etc
""".split())
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)?")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _stem(word):
    word = word.replace('’', "'")
    if word.endswith("'s"):
        word = word[:-2]
    word = word.replace("'", '')
    if len(word) > 4 and word.endswith('ies'):
        return word[:-3] + 'y'
    if len(word) > 3 and word.endswith('s') and not word.endswith(('ss', 'us', 'is')):
        return word[:-1]
    return word


def terms(text):
    """Return the normalized content words of ``text`` as a frozenset."""
    found = set()
    for word in _WORD.findall((text or '')[:TEXT_LIMIT].casefold()):
        word = _stem(word)
        if len(word) >= 3 and word not in _STOPWORDS:
            found.add(word)
    return frozenset(found)


def _norm(text):
    return ' '.join((text or '').split()).casefold()


def _jaccard(left, right):
    if not left or not right:
        return 0.0
    shared = len(left & right)
    return shared / (len(left) + len(right) - shared)


# Retained versions and their passages are immutable, so term sets are cached per database and version.
_TERM_CACHE = OrderedDict()
_TERM_CACHE_LOCK = threading.Lock()
_TERM_CACHE_SIZE = 8192


def _database_key(connection):
    row = connection.execute('PRAGMA database_list').fetchone()
    return row[2] if row and row[2] else f'memory:{id(connection)}'


def _sketch(found):
    """Bottom-k sketch of stable term hashes, used to shortlist similar items in large libraries."""
    return frozenset(heapq.nsmallest(SKETCH_SIZE, (zlib.crc32(term.encode()) for term in found)))


def _version_terms(connection, versions):
    """Return {version_id: (terms, sketch)} for (version_id, title) pairs, reading uncached passages once."""
    key = _database_key(connection)
    result, missing = {}, {}
    with _TERM_CACHE_LOCK:
        for version_id, title in versions:
            cached = _TERM_CACHE.get((key, version_id))
            if cached is None:
                missing[version_id] = title
            else:
                _TERM_CACHE.move_to_end((key, version_id))
                result[version_id] = cached
    if missing:
        texts = {version_id: [title or ''] for version_id, title in missing.items()}
        ids = list(missing)
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            rows = connection.execute(
                f"SELECT version_id, text FROM passages WHERE version_id IN ({','.join('?' * len(chunk))}) "
                'ORDER BY version_id, ordinal', chunk)
            for version_id, text in rows:
                parts = texts[version_id]
                if sum(len(part) for part in parts) < TEXT_LIMIT:
                    parts.append(text or '')
        with _TERM_CACHE_LOCK:
            for version_id, parts in texts.items():
                found = terms('\n'.join(parts))
                value = (found, _sketch(found))
                result[version_id] = value
                _TERM_CACHE[(key, version_id)] = value
            while len(_TERM_CACHE) > _TERM_CACHE_SIZE:
                _TERM_CACHE.popitem(last=False)
    return result


# ---- Library snapshot --------------------------------------------------------------------------

def fingerprint(connection):
    """Fingerprint every input that can change a generated rating."""
    parts = [ALGORITHM]
    for sql in (
        'SELECT COUNT(*), COALESCE(MAX(id), 0) FROM source_versions',
        'SELECT COUNT(*), COALESCE(MAX(id), 0) FROM passages',
        'SELECT COUNT(*), COALESCE(MAX(id), 0) FROM analyses',
        f'SELECT COUNT(*), COALESCE(MAX(id), 0) FROM source_associations WHERE relation IN {source_links.RELATIONS_SQL}',
        "SELECT COUNT(*), COALESCE(SUM(id), 0) FROM source_items WHERE status='resolved'",
    ):
        parts.append(list(connection.execute(sql).fetchone()))
    parts.append([[p['id'], p['updated_at']] for p in priorities.active(connection)])
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


class _Library:
    """Everything an assessment compares against, loaded once per refresh."""

    def __init__(self, connection, item_ids):
        rows = connection.execute(
            'SELECT v.item_id, v.id, v.title, v.content_fingerprint, v.coverage, i.status '
            'FROM source_versions v JOIN source_items i ON i.id=v.item_id '
            'WHERE v.id=(SELECT MAX(id) FROM source_versions WHERE item_id=v.item_id) '
            'ORDER BY v.id DESC').fetchall()
        wanted = set(item_ids)
        self.latest = {}
        compared = []
        for item_id, version_id, title, content, coverage, status in rows:
            record = dict(item_id=item_id, version_id=version_id, title=title or f'Source item #{item_id}',
                          content=content, coverage=coverage, status=status)
            if item_id in wanted:
                self.latest[item_id] = record
            if status != 'resolved' and len(compared) < MAX_COMPARED:
                compared.append(record)
        self.compared = compared
        needed = {r['version_id']: r['title'] for r in compared}
        needed.update({r['version_id']: r['title'] for r in self.latest.values()})
        cached = _version_terms(connection, list(needed.items()))
        self.terms = {version_id: value[0] for version_id, value in cached.items()}
        self.compared = [r for r in compared if self.terms.get(r['version_id'])]
        self.sketches, self.postings, self.by_content = {}, {}, {}
        if len(self.compared) > EXACT_LIMIT:
            self.sketches = {version_id: value[1] for version_id, value in cached.items()}
            for record in self.compared:
                for value in self.sketches[record['version_id']]:
                    self.postings.setdefault(value, []).append(record)
                if record['content']:
                    self.by_content.setdefault(record['content'], []).append(record)
        self.links = {}
        for origin, target in connection.execute(
            f'SELECT origin_item_id, target_item_id FROM source_associations WHERE relation IN {source_links.RELATIONS_SQL}'
        ):
            self.links.setdefault(origin, set()).add(target)
            self.links.setdefault(target, set()).add(origin)
        self.priorities = [
            dict(p, title_terms=terms(p['title']), description_terms=terms(p['description']))
            for p in priorities.active(connection)]
        self.analyses = self._load_analyses(connection, list(needed))
        self.quality_baseline, self.usefulness_baseline = self._baselines(
            [r['version_id'] for r in self.compared])

    def shortlist(self, record, excluded):
        """Return the retained items worth an exact comparison with ``record``."""
        if not self.sketches:
            return [r for r in self.compared if r['item_id'] not in excluded]
        shared = Counter()
        records = {}
        for value in self.sketches[record['version_id']]:
            for other in self.postings.get(value, ()):
                shared[other['item_id']] += 1
                records[other['item_id']] = other
        for other in self.by_content.get(record['content'], ()) if record['content'] else ():
            shared[other['item_id']] += SKETCH_SIZE
            records[other['item_id']] = other
        ranked = sorted((i for i in shared if i not in excluded), key=lambda i: (-shared[i], i))
        return [records[i] for i in ranked[:SHORTLIST]]

    @staticmethod
    def _load_analyses(connection, version_ids):
        analyses = {}
        for start in range(0, len(version_ids), 500):
            chunk = version_ids[start:start + 500]
            marks = ','.join('?' * len(chunk))
            for aid, version_id, brief in connection.execute(
                    f'SELECT id, version_id, brief_summary FROM analyses WHERE version_id IN ({marks})', chunk):
                analyses[version_id] = dict(id=aid, brief=brief or '', claims={}, takeaways={})
            for version_id, text, supported in connection.execute(
                    'SELECT a.version_id, c.text, c.supported AND p.id IS NOT NULL AND trim(p.text)<>\'\' '
                    'FROM claims c JOIN analyses a ON a.id=c.analysis_id '
                    'LEFT JOIN passages p ON p.version_id=a.version_id AND p.ordinal=c.passage_ordinal '
                    f'WHERE a.version_id IN ({marks}) ORDER BY c.id', chunk):
                key = _norm(text)
                if key:
                    claims = analyses[version_id]['claims']
                    claims[key] = claims.get(key, False) or bool(supported)
            for version_id, kind, text in connection.execute(
                    'SELECT a.version_id, t.kind, t.text FROM takeaways t JOIN analyses a ON a.id=t.analysis_id '
                    f'WHERE a.version_id IN ({marks}) ORDER BY t.ordinal, t.id', chunk):
                key = _norm(text)
                if key and key not in analyses[version_id]['takeaways']:
                    analyses[version_id]['takeaways'][key] = ((kind or 'claim').strip().lower(), text.strip())
        return analyses

    def _baselines(self, version_ids):
        ratios, applications = [], []
        for analysis in (self.analyses[v] for v in version_ids if v in self.analyses):
            if analysis['claims']:
                ratios.append(sum(analysis['claims'].values()) / len(analysis['claims']))
            applications.append(sum(1 for kind, _ in analysis['takeaways'].values() if kind == 'application'))
        ratios.sort()
        median = ratios[len(ratios) // 2] if ratios else None
        mean = sum(applications) / len(applications) if applications else None
        return (median, len(ratios)), (mean, len(applications))


# ---- Assessments --------------------------------------------------------------------------------

def _missing(reason, evidence=()):
    return dict(score=None, reason=reason, evidence=list(evidence))


def _band(value, cuts):
    """Return 5..1 for the first cut that ``value`` reaches, from the highest cut down."""
    for score, cut in zip((5, 4, 3, 2), cuts):
        if value >= cut:
            return score
    return 1


def _quality(library, record):
    if record is None:
        return _missing('No retained content yet, so there is nothing to assess.')
    analysis = library.analyses.get(record['version_id'])
    if analysis is None:
        return _missing('No analysis output yet. Quality is judged from claims checked against retained '
                        'passages; enable analysis to generate them.')
    claims = analysis['claims']
    if not claims:
        return dict(score=2, reason='The analysis extracted no claims to check against the source.',
                    evidence=[dict(text='0 distinct claims')])
    supported = sum(claims.values())
    ratio = supported / len(claims)
    score = _band(ratio, (0.9, 0.7, 0.5, 0.25))
    reason = f'{supported} of {len(claims)} distinct claims cite a retained passage.'
    if record['coverage'] != 'full' and score > 4:
        score = 4
        reason += f' Capped at 4 because only {record["coverage"]} content is retained.'
    evidence = [dict(text=f'Support ratio {ratio:.0%} on {record["coverage"]} coverage',
                     href=f'/sources/{record["version_id"]}')]
    median, count = library.quality_baseline
    if median is not None and count > 1:
        evidence.append(dict(text=f'Library median support ratio: {median:.0%} across {count} analysed items'))
    return dict(score=score, reason=reason, evidence=evidence)


def _usefulness(library, record):
    if record is None:
        return _missing('No retained content yet, so there is nothing to assess.')
    analysis = library.analyses.get(record['version_id'])
    if analysis is None:
        return _missing('No analysis output yet. Usefulness is judged from typed takeaways; enable analysis '
                        'to generate them.')
    takeaways = list(analysis['takeaways'].values())
    applications = [text for kind, text in takeaways if kind == 'application']
    if not takeaways:
        return dict(score=1, reason='The analysis produced no takeaways.', evidence=[dict(text='0 takeaways')])
    score = min(5, 2 + min(2, len(applications)) + (1 if len(takeaways) >= 3 else 0))
    reason = (f'{len(takeaways)} distinct takeaways, {len(applications)} of them proposed applications.')
    evidence = [dict(text=f'Application: {text}') for text in applications[:3]]
    mean, count = library.usefulness_baseline
    if mean is not None and count > 1:
        evidence.append(dict(text=f'Library average: {mean:.1f} applications per analysed item ({count} items)'))
    return dict(score=score, reason=reason, evidence=evidence)


def _novelty(library, record):
    if record is None:
        return _missing('No retained content yet, so there is nothing to compare.')
    mine = library.terms.get(record['version_id'])
    if not mine:
        return _missing('The retained version has no comparable text.')
    excluded = library.links.get(record['item_id'], set()) | {record['item_id']}
    compared = sum(1 for r in library.compared if r['item_id'] not in excluded)
    if not compared:
        return _missing('Nothing else is retained in your library to compare with yet.')
    scored = []
    for other in library.shortlist(record, excluded):
        if record['content'] and other['content'] == record['content']:
            similarity = 1.0
        else:
            similarity = _jaccard(mine, library.terms[other['version_id']])
        scored.append((similarity, other))
    scored.sort(key=lambda pair: (-pair[0], pair[1]['item_id']))
    # Group near-identical retained items so duplicate copies are cited and counted once.
    groups = []
    for similarity, other in scored[:50]:
        if similarity < OVERLAP and groups:
            break
        for group in groups:
            lead = group['lead']
            if ((lead['content'] and lead['content'] == other['content'])
                    or _jaccard(library.terms[lead['version_id']], library.terms[other['version_id']])
                    >= NEAR_IDENTICAL):
                group['copies'].append(other)
                break
        else:
            groups.append(dict(lead=other, similarity=similarity, copies=[]))
    top = groups[0]['similarity'] if groups else 0.0
    overlapping = [g for g in groups if g['similarity'] >= OVERLAP]
    score = 6 - _band(top, (NEAR_IDENTICAL, 0.5, 0.3, OVERLAP))
    if top >= NEAR_IDENTICAL:
        reason = f'Near-identical to retained material already in your library ({top:.0%} word overlap).'
    else:
        reason = (f'Closest retained item has {top:.0%} word overlap (shared content words out of both items\' '
                  'combined vocabulary); '
                  f'compared with {compared} other retained item{"s" if compared != 1 else ""}.')
    if len(overlapping) >= 3 and 1 < score:
        score -= 1
        reason += f' Lowered by 1 because {len(overlapping)} distinct retained items cover similar ground.'
    elif overlapping:
        reason += (f' {len(overlapping)} distinct retained item{"s" if len(overlapping) != 1 else ""} '
                   'overlap noticeably; near-identical copies count once.')
    reason += ' Compared only with your retained library, not the wider world.'
    evidence = []
    for group in groups[:3]:
        lead = group['lead']
        entry = dict(text=f'{lead["title"]} — {group["similarity"]:.0%} overlap', href=f'/items/{lead["item_id"]}')
        if group['copies']:
            entry['copies'] = [dict(text=c['title'], href=f'/items/{c["item_id"]}') for c in group['copies'][:5]]
        evidence.append(entry)
    return dict(score=score, reason=reason, evidence=evidence)


def _alignment(library, record):
    if not library.priorities:
        return _missing('No active priorities. Add interests, projects, goals or questions in Priorities to '
                        'rate alignment.', [dict(text='Open Priorities', href='/priorities')])
    if record is None:
        return _missing('No retained content yet, so there is nothing to compare with your priorities.')
    mine = set(library.terms.get(record['version_id'], ()))
    analysis = library.analyses.get(record['version_id'])
    if analysis:
        mine |= terms(analysis['brief'] + ' ' + ' '.join(text for _, text in analysis['takeaways'].values()))
    if not mine:
        return _missing('The retained version has no comparable text.')
    matches = []
    for priority in library.priorities:
        title_terms, description_terms = priority['title_terms'], priority['description_terms']
        if not title_terms and not description_terms:
            continue
        title_hit = title_terms & mine
        description_hit = description_terms & mine
        title_cover = len(title_hit) / len(title_terms) if title_terms else len(description_hit) / len(description_terms)
        description_cover = len(description_hit) / len(description_terms) if description_terms else title_cover
        strength = 0.7 * title_cover + 0.3 * description_cover
        if strength > 0:
            matches.append((strength, priority, sorted(title_hit | description_hit)))
    matches.sort(key=lambda m: (-m[0], m[1]['id']))
    total = len(library.priorities)
    if not matches:
        return dict(score=1, reason=f'Shares no key words with any of your {total} active priorities.',
                    evidence=[dict(text='Open Priorities', href='/priorities')])
    best = matches[0][0]
    score = _band(best, (0.75, 0.5, 0.25, 0.0000001))
    reason = (f'Matches {len(matches)} of {total} active priorit{"ies" if total != 1 else "y"}; '
              f'strongest match covers {best:.0%} of its key words.')
    evidence = [
        dict(text=f'{priorities.KIND_LABELS[p["kind"]]}: {p["title"]} — {strength:.0%} · shared words: '
                  f'{", ".join(words[:8])}', href=f'/priorities#priority-{p["id"]}')
        for strength, p, words in matches[:3]]
    return dict(score=score, reason=reason, evidence=evidence)


_ASSESSORS = {'quality': _quality, 'novelty': _novelty, 'alignment': _alignment, 'usefulness': _usefulness}


def assess(connection, item_ids):
    """Compute generated assessments without writing: {item_id: {dimension: {score, reason, evidence}}}."""
    item_ids = [_validate_item(item_id) for item_id in item_ids]
    library = _Library(connection, item_ids)
    return {item_id: {dim: _ASSESSORS[dim](library, library.latest.get(item_id)) for dim in DIMENSIONS}
            for item_id in item_ids}


# ---- Storage -----------------------------------------------------------------------------------

def _validate_item(item_id):
    if type(item_id) is not int or not 1 <= item_id < 2**63:
        raise ValueError('Choose an existing source item.')
    return item_id


def _validate_dimension(dimension):
    if dimension not in DIMENSIONS:
        raise ValueError('Choose quality, library novelty, alignment or usefulness.')
    return dimension


def _existing_items(connection, item_ids):
    found = set()
    for start in range(0, len(item_ids), 500):
        chunk = item_ids[start:start + 500]
        found.update(row[0] for row in connection.execute(
            f"SELECT id FROM source_items WHERE id IN ({','.join('?' * len(chunk))})", chunk))
    return found


def refresh(connection, item_ids, *, now=None):
    """Recompute stale generated rows for the given items; never touches owner corrections.

    Returns {item_id: generated} for the items, read back from storage when fresh. Storage failures
    (for example a busy database) still return the freshly computed values.
    """
    item_ids = list(dict.fromkeys(_validate_item(i) for i in item_ids))
    existing = _existing_items(connection, item_ids)
    item_ids = [i for i in item_ids if i in existing]
    if not item_ids:
        return {}
    current = fingerprint(connection)
    stored = _load_generated(connection, item_ids)
    stale = [i for i in item_ids
             if set(stored.get(i, {})) != set(DIMENSIONS)
             or any(row['fingerprint'] != current for row in stored[i].values())]
    if stale:
        computed = assess(connection, stale)
        stamp = now or _now()
        rows = [(item_id, dim, value['score'], value['reason'], json.dumps(value['evidence']), current, stamp)
                for item_id, values in computed.items() for dim, value in values.items()]
        _write(connection, 'INSERT INTO rating_assessments(item_id, dimension, score, reason, evidence_json, '
                           'fingerprint, computed_at) VALUES (?,?,?,?,?,?,?) '
                           'ON CONFLICT(item_id, dimension) DO UPDATE SET score=excluded.score, '
                           'reason=excluded.reason, evidence_json=excluded.evidence_json, '
                           'fingerprint=excluded.fingerprint, computed_at=excluded.computed_at', rows)
        for item_id, values in computed.items():
            stored[item_id] = {dim: dict(value, fingerprint=current, computed_at=stamp)
                               for dim, value in values.items()}
    return {i: stored[i] for i in item_ids}


def _write(connection, sql, rows):
    """Store generated rows; a busy or read-only database leaves the caller's view computed but unsaved."""
    savepoint = connection.in_transaction
    started = False
    try:
        connection.execute('SAVEPOINT rating_refresh' if savepoint else 'BEGIN IMMEDIATE')
        started = True
        connection.executemany(sql, rows)
        connection.execute('RELEASE SAVEPOINT rating_refresh' if savepoint else 'COMMIT')
    except sqlite3.OperationalError:
        if savepoint and started:
            connection.execute('ROLLBACK TO SAVEPOINT rating_refresh')
            connection.execute('RELEASE SAVEPOINT rating_refresh')
        elif not savepoint and connection.in_transaction:
            connection.rollback()


def _load_generated(connection, item_ids):
    stored = {}
    for start in range(0, len(item_ids), 500):
        chunk = item_ids[start:start + 500]
        rows = connection.execute(
            'SELECT item_id, dimension, score, reason, evidence_json, fingerprint, computed_at '
            f"FROM rating_assessments WHERE item_id IN ({','.join('?' * len(chunk))})", chunk)
        for item_id, dim, score, reason, evidence, fp, computed_at in rows:
            stored.setdefault(item_id, {})[dim] = dict(
                score=score, reason=reason, evidence=json.loads(evidence), fingerprint=fp, computed_at=computed_at)
    return stored


def corrections(connection, item_ids):
    result = {}
    item_ids = list(item_ids)
    for start in range(0, len(item_ids), 500):
        chunk = item_ids[start:start + 500]
        rows = connection.execute(
            'SELECT item_id, dimension, score, note, corrected_at FROM rating_corrections '
            f"WHERE item_id IN ({','.join('?' * len(chunk))})", chunk)
        for item_id, dim, score, note, at in rows:
            result.setdefault(item_id, {})[dim] = dict(score=score, note=note, corrected_at=at)
    return result


def correct(connection, item_id, dimension, score, note='', *, now=None):
    """Store the owner's correction for one dimension; generated values are left untouched."""
    _validate_item(item_id)
    _validate_dimension(dimension)
    if type(score) is not int or not SCALE[0] <= score <= SCALE[1]:
        raise ValueError('Choose a rating from 1 to 5.')
    if not isinstance(note, str):
        raise ValueError(f'Keep the note under {MAX_NOTE} characters.')
    note = ' '.join(note.split())
    if len(note) > MAX_NOTE or not note.isprintable():
        raise ValueError(f'Keep the note under {MAX_NOTE} printable characters.')
    if not _existing_items(connection, [item_id]):
        raise ValueError('Choose an existing source item.')
    connection.execute(
        'INSERT INTO rating_corrections(item_id, dimension, score, note, corrected_at) VALUES (?,?,?,?,?) '
        'ON CONFLICT(item_id, dimension) DO UPDATE SET score=excluded.score, note=excluded.note, '
        'corrected_at=excluded.corrected_at', (item_id, dimension, score, note, now or _now()))


def clear_correction(connection, item_id, dimension):
    """Remove the owner's correction so the generated value applies again."""
    _validate_item(item_id)
    _validate_dimension(dimension)
    connection.execute('DELETE FROM rating_corrections WHERE item_id=? AND dimension=?', (item_id, dimension))


# ---- Effective ratings: the query API for reading selections and feedback ------------------------

def effective_many(connection, item_ids, *, refresh_stale=True):
    """Return {item_id: rating} for existing items.

    Each rating is ``{'item_id', 'dimensions', 'average', 'available', 'total', 'complete', 'missing'}``.
    ``dimensions[dim]`` holds ``generated`` (score or None), ``reason``, ``evidence``, ``correction``
    (score or None), ``note``, ``effective`` (correction, else generated, else None) and ``source``
    (``'owner'``, ``'generated'`` or ``'missing'``). ``average`` is the mean of available effective
    values rounded to one decimal, or None when no dimension is available.
    """
    item_ids = list(dict.fromkeys(_validate_item(i) for i in item_ids))
    if refresh_stale:
        generated = refresh(connection, item_ids)
    else:
        existing = _existing_items(connection, item_ids)
        generated = {i: v for i, v in _load_generated(connection, item_ids).items() if i in existing}
        generated.update({i: {} for i in existing if i not in generated})
    owner = corrections(connection, list(generated))
    result = {}
    for item_id in item_ids:
        if item_id not in generated:
            continue
        dims = {}
        for dim in DIMENSIONS:
            gen = generated[item_id].get(dim) or _missing('Not calculated yet.')
            fix = owner.get(item_id, {}).get(dim)
            value = fix['score'] if fix else gen['score']
            dims[dim] = dict(generated=gen['score'], reason=gen['reason'], evidence=gen['evidence'],
                             correction=fix['score'] if fix else None, note=fix['note'] if fix else '',
                             corrected_at=fix['corrected_at'] if fix else None, effective=value,
                             source='owner' if fix else 'generated' if value is not None else 'missing')
        values = [d['effective'] for d in dims.values() if d['effective'] is not None]
        result[item_id] = dict(
            item_id=item_id, dimensions=dims, available=len(values), total=len(DIMENSIONS),
            complete=len(values) == len(DIMENSIONS),
            missing=[dim for dim in DIMENSIONS if dims[dim]['effective'] is None],
            average=round(sum(values) / len(values), 1) if values else None)
    return result


def effective(connection, item_id, *, refresh_stale=True):
    """Return the effective rating for one item, or None when it does not exist."""
    return effective_many(connection, [item_id], refresh_stale=refresh_stale).get(item_id)


# ---- HTTP --------------------------------------------------------------------------------------

_POST_ROUTE = re.compile(r'/items/(\d{1,19})/ratings/(quality|novelty|alignment|usefulness)(/clear)?')


def match_post(path):
    """Return (item_id, dimension, action) for a ratings POST path, else None."""
    match = _POST_ROUTE.fullmatch(path)
    if not match or not 0 < int(match[1]) < 2**63:
        return None
    return int(match[1]), match[2], 'clear' if match[3] else 'correct'


def handle_post(connection, route, fields):
    """Apply one correction form under the caller's write transaction and return the redirect."""
    item_id, dimension, action = route
    if any(len(values) != 1 for values in fields.values()):
        raise ValueError('Submit each field once.')
    values = {key: value[0] for key, value in fields.items()}
    if not _existing_items(connection, [item_id]):
        raise ValueError('Choose an existing source item.')
    if action == 'clear':
        if values:
            raise ValueError('Submit the clear form.')
        clear_correction(connection, item_id, dimension)
    else:
        if not {'score'} <= set(values) <= {'score', 'note'}:
            raise ValueError('Choose a rating from 1 to 5.')
        raw = values['score']
        if not re.fullmatch(r'[1-5]', raw):
            raise ValueError('Choose a rating from 1 to 5.')
        correct(connection, item_id, dimension, int(raw), values.get('note', ''))
    return f'/items/{item_id}#rating-{dimension}'


def json_payload(connection, item_id, *, dimension=None):
    """Return a JSON-serializable effective vs. generated ratings payload for one item."""
    rating = effective(connection, item_id)
    if rating is None:
        return None
    return {
        'ok': True,
        'item_id': item_id,
        'dimension': dimension,
        'average': rating['average'],
        'available': rating['available'],
        'total': rating['total'],
        'complete': rating['complete'],
        'missing': list(rating['missing']),
        'dimensions': {
            dim: {
                'label': LABELS[dim],
                'generated': data['generated'],
                'correction': data['correction'],
                'effective': data['effective'],
                'source': data['source'],
                'is_corrected': data['source'] == 'owner',
                'note': data['note'],
                'reason': data['reason'],
                'save_url': f'/items/{item_id}/ratings/{dim}',
                'clear_url': f'/items/{item_id}/ratings/{dim}/clear',
            }
            for dim, data in rating['dimensions'].items()
        },
    }


def render_infobox_ratings(connection, item_id):
    """Render compact sticky-infobox rating sliders with JSON save-on-change and HTML fallback."""
    rating = effective(connection, item_id)
    if rating is None:
        return ''
    if rating['average'] is None:
        avg_text = '—'
        avg_meta = 'No scores yet'
    else:
        avg_text = f'{rating["average"]:.1f} / 5'
        avg_meta = f'{rating["available"]} of {rating["total"]} dims'
    rows = []
    for dim in DIMENSIONS:
        data = rating['dimensions'][dim]
        state = data['source']
        eff = data['effective']
        gen = data['generated']
        slider_val = str(eff) if eff is not None else '3'
        score_text = f'{eff} / 5' if eff is not None else '—'
        if state == 'owner':
            badge_cls = 'is-owner'
            badge_text = 'Override'
            hint_text = f'Generated: {gen} / 5' if gen is not None else 'Generated: Missing'
            clear_hidden = ''
        elif state == 'generated':
            badge_cls = 'is-generated'
            badge_text = 'Generated'
            hint_text = f'Auto · {eff} / 5'
            clear_hidden = ' hidden'
        else:
            badge_cls = 'is-missing'
            badge_text = 'Missing'
            hint_text = 'Unrated · drag to set'
            clear_hidden = ' hidden'
        rows.append(
            f'<div class="wr-rating-row" data-wr-rating-row="{dim}" data-wr-source="{state}">'
            '<div class="wr-rating-top">'
            f'<label class="wr-rating-label" for="wr-slider-{dim}">{LABELS[dim]}</label>'
            f'<span class="wr-rating-score" data-wr-score="{dim}">{_esc(score_text)}</span>'
            '</div>'
            f'<form class="wr-rating-form" method="post" action="/items/{item_id}/ratings/{dim}" '
            f'data-rating-slider-form="{dim}">'
            f'<input class="wr-rating-slider" id="wr-slider-{dim}" name="score" type="range" '
            f'min="{SCALE[0]}" max="{SCALE[1]}" step="1" value="{slider_val}" '
            f'data-default-value="{slider_val}" aria-label="{LABELS[dim]} rating (1 to 5)">'
            '<button class="btn ghost sm wr-rating-save-btn" type="submit">Save</button>'
            '</form>'
            '<div class="wr-rating-meta">'
            f'<span class="wr-rating-badge {badge_cls}" data-wr-badge="{dim}">{badge_text}</span>'
            f'<span class="wr-rating-hint" data-wr-hint="{dim}">{_esc(hint_text)}</span>'
            f'<form class="wr-rating-clear-form" method="post" action="/items/{item_id}/ratings/{dim}/clear" '
            f'data-rating-clear-form="{dim}"{clear_hidden}>'
            '<button class="wr-rating-clear-btn" type="submit">Clear correction</button>'
            '</form>'
            '</div>'
            '</div>'
        )
    return (
        '<section class="wr-infobox-ratings" data-wr-infobox-ratings aria-label="Item ratings">'
        '<div class="wr-infobox-ratings-head">'
        '<h3>Ratings</h3>'
        f'<span class="wr-rating-avg"><strong data-wr-avg>{_esc(avg_text)}</strong> '
        f'<small data-wr-avg-meta>{_esc(avg_meta)}</small></span>'
        '</div>'
        '<p class="wr-rating-status" data-wr-rating-status role="status" aria-live="polite" hidden></p>'
        + ''.join(rows)
        + '<p class="wr-rating-foot"><a href="#ratings">Explain scores &amp; add notes ↓</a></p>'
        '</section>'
    )




def _esc(value):
    return escape(str(value), quote=True)


def _score(value):
    return f'{value} / 5' if value is not None else 'Missing'


def _evidence(entries):
    if not entries:
        return ''
    items = []
    for entry in entries:
        text = _esc(entry.get('text', ''))
        href = entry.get('href')
        line = f'<a href="{_esc(href)}">{text}</a>' if href else text
        copies = entry.get('copies') or []
        if copies:
            links = ', '.join(f'<a href="{_esc(c["href"])}">{_esc(c["text"])}</a>' for c in copies)
            line += f'<br><small>Near-identical copies counted once: {links}</small>'
        items.append(f'<li>{line}</li>')
    return '<ul class="rating-evidence">' + ''.join(items) + '</ul>'


def _dimension(item_id, dim, data, draft=None):
    state = data['source']
    if state == 'owner':
        effect = (f'In effect: your correction · generated value {_score(data["generated"])}')
    elif state == 'generated':
        effect = 'In effect: generated value'
    else:
        effect = 'Missing: not counted in the average'
    note = f'<p class="meta">Your note: {_esc(data["note"])}</p>' if data['note'] else ''
    chosen = (draft or {}).get('score') or (str(data['correction']) if data['correction'] else '')
    options = '<option value="">Choose…</option>' + ''.join(
        f'<option value="{n}"{" selected" if chosen == str(n) else ""}>{n}</option>' for n in range(1, 6))
    note_value = (draft or {}).get('note', data['note'])
    button = 'Update correction' if state == 'owner' else 'Save correction'
    clear = (f'<form method="post" action="/items/{item_id}/ratings/{dim}/clear">'
             '<button class="btn ghost sm" type="submit">Clear correction</button></form>'
             if state == 'owner' else '')
    return (
        f'<article class="rating-dim{" rating-missing" if state == "missing" else ""}" id="rating-{dim}">'
        f'<h3><span>{LABELS[dim]}</span><span class="rating-value">{_score(data["effective"])}</span></h3>'
        f'<p class="meta">{QUESTIONS[dim]}</p>'
        f'<p class="rating-source"><strong>{effect}</strong></p>'
        f'<p>{_esc(data["reason"])}</p>' + _evidence(data['evidence']) + note
        + f'<form class="rating-form" method="post" action="/items/{item_id}/ratings/{dim}">'
        f'<label for="rating-{dim}-score">Your rating</label>'
        f'<select id="rating-{dim}-score" name="score" required>{options}</select>'
        f'<label for="rating-{dim}-note">Note (optional, stays private)</label>'
        f'<input id="rating-{dim}-note" name="note" maxlength="{MAX_NOTE}" value="{_esc(note_value)}">'
        f'<div class="rating-actions"><button class="btn sm" type="submit">{button}</button></div></form>'
        f'<div class="rating-actions">{clear}</div></article>'
    )


def render_section(connection, item_id, *, draft=None):
    """Render the ratings panel for one item ('' when the item does not exist)."""
    rating = effective(connection, item_id)
    if rating is None:
        return ''
    if rating['average'] is None:
        average = ('<p class="rating-average rating-incomplete"><strong>Average: not available</strong> · '
                   'no dimension has a value yet</p>')
    else:
        flag = '' if rating['complete'] else (
            ' · <span class="rating-incomplete">Incomplete: missing '
            + ', '.join(LABELS[d].lower() for d in rating['missing']) + '</span>')
        average = (f'<p class="rating-average"><strong>Average {rating["average"]:.1f} / 5</strong> · '
                   f'from {rating["available"]} of {rating["total"]} dimensions{flag}</p>')
    dims = ''.join(_dimension(item_id, dim, rating['dimensions'][dim],
                              draft if draft and draft.get('dimension') == dim else None)
                   for dim in DIMENSIONS)
    return (
        '<section class="rating-card" id="ratings" aria-labelledby="ratings-title">'
        '<h2 id="ratings-title">Ratings</h2>' + average
        + '<p class="meta">Common scale 1–5 (5 is best). Missing dimensions are shown as missing, not zero, and '
        'are left out of the average. Ratings are computed on this device from your retained library, active '
        'priorities and existing analysis output; nothing is sent to a provider and capture notes are not used. '
        'Library novelty compares only with your retained library, never the wider world. Ratings recalculate '
        'when your library or priorities change; your corrections are kept until you clear them.</p>'
        f'<div class="rating-grid">{dims}</div></section>'
    )


def render(connection, path):
    """Render GET /items/<id>/ratings; return None for unrelated routes."""
    match = re.fullmatch(r'/items/(\d{1,19})/ratings', urlsplit(path).path)
    if not match or not 0 < int(match[1]) < 2**63:
        return None
    return _page(connection, int(match[1]))


def _page(connection, item_id, draft=None, error=None):
    section = render_section(connection, item_id, draft=draft)
    if not section:
        return None
    title = connection.execute(
        'SELECT title FROM source_versions WHERE item_id=? ORDER BY id DESC LIMIT 1', (item_id,)).fetchone()
    name = title[0] if title else f'Source item #{item_id}'
    alert = f'<p class="warning" role="alert">{_esc(error)}</p>' if error else ''
    body = (alert + f'<p class="meta"><a href="/items/{item_id}">← Back to {_esc(name)}</a></p>' + section)
    return 'Ratings', body


def render_error(connection, route, fields, error):
    """Re-render the ratings page with the owner's input kept and the error announced."""
    item_id, dimension, _ = route
    draft = {'dimension': dimension, 'score': (fields.get('score') or [''])[0],
             'note': (fields.get('note') or [''])[0]}
    rendered = _page(connection, item_id, draft=draft, error=error)
    if rendered is None:
        return 'Ratings', f'<p class="warning" role="alert">{_esc(error)}</p>'
    return rendered

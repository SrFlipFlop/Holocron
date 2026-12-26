"""Recall practice against reviewed claims and their retained cited passages.

Prompts are derived deterministically (no model call) from the claims of the
current revision of each published knowledge page whose cited passage is still
retained and non-empty. A claim without such support never becomes a prompt.

A prompt's identity is its evidence: page, cited source version, cited passage
and claim text. A page revision that keeps the citation keeps the prompt (and a
flag on it); a corrected claim or a citation of a newer source version is a new
prompt. Each attempt pins the exact page revision and claim index it was taken
from, so its guidance always links to immutable evidence versions and can say
when that evidence is no longer current.

Answers are private: they are stored only in ``recall_attempts`` and shown only
on the owner's own guidance page. They are never sent to a provider, indexed by
Library search, exposed through MCP or used as consultation evidence.
Practice never changes the owner's progress marks; it only appends activity.
"""
from html import escape
import re
from urllib.parse import urlencode, urlsplit, parse_qs

from . import learning

MAX_ANSWER = 4000
MAX_CANDIDATES = 1000
RECENT_ATTEMPTS = 5
ACTIONS = ('answer', 'skip', 'flag', 'unflag')
EVENTS = dict(answer='recall_answered', skip='recall_skipped', flag='recall_flagged', unflag='recall_unflagged')
_ID = r'[1-9][0-9]{0,18}'


def practice_url(subject):
    return '/learn/recall?' + urlencode(dict(kind=subject.kind, ref=subject.ref))


def _cue(claim):
    words = claim.split()
    return ' '.join(words[:3]) + ' …' if len(words) >= 8 else None


def prompt_text(page_title, source_title):
    """The deterministic question shown before any guidance is revealed."""
    return (f'What claim does the reviewed knowledge page “{page_title}” draw from “{source_title}”? '
            'Recall it in your own words.')


def candidates(connection, subject):
    """Supported prompts for a subject from current page revisions, in stable order.

    Mirrors ``relationships.reviewed_links`` for subject membership but keeps
    only claims whose cited passage is retained and non-empty.
    """
    if subject.kind == 'source':
        field, value = 'v.item_id', subject.item_id
    else:
        field, value = 'COALESCE(t.topic,g.topic)', subject.topic
    rows = connection.execute(f"""
        SELECT g.id, pv.id, g.title, c.key, json_extract(c.value,'$.text'), v.id, v.item_id,
               v.title, v.coverage, p.id, p.text
        FROM grouped_pages g
        JOIN page_versions pv ON pv.id=(SELECT MAX(id) FROM page_versions WHERE page_id=g.id)
        JOIN json_each(pv.citations) c
        JOIN source_versions v ON v.id=json_extract(c.value,'$.version')
        LEFT JOIN topic_choices t ON t.item_id=v.item_id
        JOIN passages p ON p.version_id=v.id AND p.id=json_extract(c.value,'$.passage')
        WHERE {field}=? AND c.type='object' AND json_type(c.value,'$.text')='text'
          AND trim(json_extract(c.value,'$.text'))<>'' AND trim(p.text)<>''
        ORDER BY pv.id DESC, c.key LIMIT ?
    """, (value, MAX_CANDIDATES))
    found, seen = [], set()
    for page, revision, page_title, key, claim, version, item, source_title, coverage, passage, text in rows:
        identity = (page, version, passage, claim)
        if identity in seen:
            continue
        seen.add(identity)
        found.append(dict(page_id=page, page_version_id=revision, page_title=page_title, claim_key=key,
                          claim=claim, version_id=version, item_id=item, source_title=source_title,
                          coverage=coverage, passage_id=passage, passage=text,
                          prompt=prompt_text(page_title, source_title), cue=_cue(claim)))
    return found


def _prompt_row(connection, candidate):
    return connection.execute(
        'SELECT id, flagged_at FROM recall_prompts WHERE page_id=? AND version_id=? AND passage_id=? AND claim=?',
        (candidate['page_id'], candidate['version_id'], candidate['passage_id'], candidate['claim'])).fetchone()


def _last_attempts(connection, subject):
    where, params = learning.subject_filter(subject, table='r')
    return dict(connection.execute(
        'SELECT r.prompt_id, MAX(r.id) FROM recall_attempts r' + learning.alias_join('r')
        + 'WHERE ' + where + ' GROUP BY r.prompt_id', params))


def _with_prompts(connection, found):
    """Pair each candidate with its stored (prompt id, flagged_at), or (None, None)."""
    pages = sorted({c['page_id'] for c in found})
    prompts = {}
    if pages:
        prompts = {tuple(row[:4]): row[4:] for row in connection.execute(
            'SELECT page_id, version_id, passage_id, claim, id, flagged_at FROM recall_prompts WHERE page_id IN ('
            + ','.join('?' for _ in pages) + ')', pages)}
    return [(candidate, *prompts.get(
        (candidate['page_id'], candidate['version_id'], candidate['passage_id'], candidate['claim']), (None, None)))
        for candidate in found]


def available(connection, subject):
    """Unflagged supported prompts, never-tried first, then least recently tried."""
    last = _last_attempts(connection, subject)
    offered = [(last.get(prompt_id, 0), order, candidate) for order, (candidate, prompt_id, flagged)
               in enumerate(_with_prompts(connection, candidates(connection, subject))) if not flagged]
    return [candidate for *_, candidate in sorted(offered, key=lambda entry: entry[:2])]


def flagged(connection, subject):
    """Supported prompts of this subject that the owner flagged as poor, in stable order."""
    return [candidate for candidate, _, flagged_at in _with_prompts(connection, candidates(connection, subject))
            if flagged_at]


def _now():
    return learning._now()


def _store_prompt(connection, candidate, now):
    connection.execute(
        'INSERT OR IGNORE INTO recall_prompts (page_id,version_id,passage_id,claim,prompt,created_at) '
        'VALUES (?,?,?,?,?,?)',
        (candidate['page_id'], candidate['version_id'], candidate['passage_id'], candidate['claim'],
         candidate['prompt'], now))
    return _prompt_row(connection, candidate)[0]


def _attempted_candidate(connection, subject, page_version, claim_key):
    """The evidence behind an earlier attempt of this subject, for (un)flagging after revision."""
    where, params = learning.subject_filter(subject, table='r')
    row = connection.execute(
        'SELECT r.prompt_id FROM recall_attempts r' + learning.alias_join('r') + 'WHERE ' + where
        + ' AND r.page_version_id=? AND r.claim_key=? ORDER BY r.id DESC LIMIT 1',
        params + (page_version, claim_key)).fetchone()
    return row[0] if row else None


def submit(connection, fields):
    """Apply one POST /learn/recall form under the caller's write transaction; return a redirect."""
    required = {'kind', 'ref', 'page_version', 'claim', 'action'}
    if not required <= set(fields) <= required | {'answer'} or fields['action'] not in ACTIONS:
        raise ValueError('Answer, skip, flag or unflag one recall prompt.')
    subject = learning.parse_subject(connection, fields['kind'], fields['ref'])
    if not (re.fullmatch(_ID, fields['page_version']) and re.fullmatch(r'0|[1-9][0-9]{0,5}', fields['claim'])):
        raise ValueError('Choose a recall prompt for this subject.')
    page_version, claim_key, action = int(fields['page_version']), int(fields['claim']), fields['action']
    if page_version >= 2**63:
        raise ValueError('Choose a recall prompt for this subject.')
    now = _now()
    candidate = next((c for c in candidates(connection, subject)
                      if c['page_version_id'] == page_version and c['claim_key'] == claim_key), None)
    if action == 'unflag':
        # Never stores a prompt: one that was never flagged has nothing to unflag.
        row = _prompt_row(connection, candidate) if candidate else None
        prompt_id = row[0] if row else _attempted_candidate(connection, subject, page_version, claim_key)
        if prompt_id is None and candidate is None:
            raise ValueError('This prompt is not supported by retained evidence for this subject.')
        if prompt_id is not None and connection.execute(
                'UPDATE recall_prompts SET flagged_at=NULL WHERE id=? AND flagged_at IS NOT NULL',
                (prompt_id,)).rowcount:
            learning.record_activity(connection, subject, EVENTS[action], now=now)
        return subject.href
    if action == 'flag' and candidate is None:
        prompt_id = _attempted_candidate(connection, subject, page_version, claim_key)
        if prompt_id is None:
            raise ValueError('This prompt is not supported by retained evidence for this subject.')
    elif candidate is None:
        raise ValueError('This prompt is not supported by current retained evidence for this subject. '
                         'Its evidence may have been revised; take the next prompt.')
    else:
        prompt_id = _store_prompt(connection, candidate, now)
    if action == 'flag':
        if connection.execute('UPDATE recall_prompts SET flagged_at=? WHERE id=? AND flagged_at IS NULL',
                              (now, prompt_id)).rowcount:
            learning.record_activity(connection, subject, EVENTS[action], now=now)
        return practice_url(subject)
    flagged = connection.execute('SELECT flagged_at FROM recall_prompts WHERE id=?', (prompt_id,)).fetchone()[0]
    if flagged:
        raise ValueError('You flagged this prompt as poor; take the next prompt.')
    answer = None
    if action == 'answer':
        # Browsers submit textarea line breaks as CRLF; count and store them once, like reflections.
        answer = fields.get('answer', '').replace('\r\n', '\n').strip()
        if not answer or len(answer) > MAX_ANSWER or not (answer.replace('\n', '').replace('\r', '')
                                                         .replace('\t', '').isprintable()):
            raise ValueError(f'Write an answer of 1–{MAX_ANSWER} characters before revealing guidance.')
    cursor = connection.execute(
        'INSERT INTO recall_attempts (prompt_id,page_version_id,claim_key,subject_kind,item_id,topic,outcome,answer,'
        'created_at) VALUES (?,?,?,?,?,?,?,?,?)',
        (prompt_id, page_version, claim_key, subject.kind, subject.item_id, subject.topic,
         'answered' if answer is not None else 'skipped', answer, now))
    learning.record_activity(connection, subject, EVENTS[action], now=now)
    return f'/learn/recall/{cursor.lastrowid}' if answer is not None else practice_url(subject)


def last_practiced(connection, subject):
    """When the owner last answered a recall prompt for this subject (None if never).

    Later features (optional revisits after practice) build on this.
    """
    where, params = learning.subject_filter(subject, table='r')
    return connection.execute(
        "SELECT MAX(r.created_at) FROM recall_attempts r" + learning.alias_join('r')
        + "WHERE " + where + " AND r.outcome='answered'", params).fetchone()[0]


def _attempt(connection, attempt_id):
    row = connection.execute(
        "SELECT r.id, r.subject_kind, r.item_id, COALESCE(a.topic,r.topic), r.page_version_id, r.claim_key, "
        "r.answer, r.created_at, q.prompt, q.page_id, q.version_id, q.passage_id, q.claim, q.flagged_at "
        "FROM recall_attempts r JOIN recall_prompts q ON q.id=r.prompt_id"
        + learning.alias_join('r') + "WHERE r.id=? AND r.outcome='answered'", (attempt_id,)).fetchone()
    if not row:
        return None
    keys = ('id', 'kind', 'item_id', 'topic', 'page_version_id', 'claim_key', 'answer', 'at', 'prompt',
            'page_id', 'version_id', 'passage_id', 'claim', 'flagged_at')
    attempt = dict(zip(keys, row))
    attempt['subject'] = learning.Subject(attempt['kind'], attempt['item_id'],
                                          attempt['topic'] if attempt['kind'] == 'topic' else None)
    return attempt


def revision_notes(connection, evidence):
    """Explain when the evidence a prompt was built from is no longer the current version."""
    notes = []
    latest_page = connection.execute('SELECT MAX(id) FROM page_versions WHERE page_id=?',
                                     (evidence['page_id'],)).fetchone()[0]
    if latest_page != evidence['page_version_id']:
        still_cited = connection.execute(
            "SELECT 1 FROM page_versions pv JOIN json_each(pv.citations) c WHERE pv.id=? "
            "AND json_extract(c.value,'$.text')=? AND json_extract(c.value,'$.version')=? "
            "AND json_extract(c.value,'$.passage')=?",
            (latest_page, evidence['claim'], evidence['version_id'], evidence['passage_id'])).fetchone()
        notes.append(f'The knowledge page has been revised since (now revision #{latest_page}); '
                     + ('the current revision still cites this claim.' if still_cited else
                        'the current revision no longer cites this claim as it was.'))
    latest_source = connection.execute(
        'SELECT MAX(id) FROM source_versions WHERE item_id=(SELECT item_id FROM source_versions WHERE id=?)',
        (evidence['version_id'],)).fetchone()[0]
    if latest_source != evidence['version_id']:
        notes.append(f'A newer source version #{latest_source} has been retained since; this prompt still '
                     f'uses version #{evidence["version_id"]}.')
    return notes


def _notes_html(notes):
    if not notes:
        return ''
    return ('<div class="recall-revised" role="note"><strong>Evidence revised.</strong>'
            + ''.join(f'<p>{escape(note)}</p>' for note in notes)
            + '<p class="meta">The links below keep pointing to the exact versions this prompt used.</p></div>')


def _hidden(subject, candidate):
    return (learning.subject_inputs(subject)
            + f'<input type="hidden" name="page_version" value="{candidate["page_version_id"]}">'
            f'<input type="hidden" name="claim" value="{candidate["claim_key"]}">')


def _unsupported(subject):
    return ('<div class="empty recall-empty"><h3>No supported recall prompts.</h3>'
            '<p>Prompts come only from reviewed knowledge-page claims whose cited passage is retained. '
            'Publish a reviewed page that cites this subject to practise recall. '
            'Prompts you flagged as poor are not offered again until you unflag them on the subject page.</p>'
            f'<a href="{escape(subject.href)}">Back to the subject</a></div>')


def _unflag_form(subject, evidence):
    return ('<form method="post" action="/learn/recall" class="recall-unflag">' + _hidden(subject, evidence)
            + '<button class="btn sm" name="action" value="unflag">Unflag</button></form>')


def panel(connection, subject):
    """The recall section on a learning subject page (between progress and history)."""
    count = len(available(connection, subject))
    if count:
        offer = (f'<p>{count} supported prompt{"s" if count != 1 else ""} from reviewed claims.</p>'
                 f'<p><a class="btn primary" href="{escape(practice_url(subject))}">Practise recall</a></p>')
    else:
        offer = ('<p class="meta">No supported prompts: recall needs reviewed knowledge-page claims '
                 'whose cited passage is retained.</p>')
    where, params = learning.subject_filter(subject, table='r')
    recent = connection.execute(
        "SELECT r.id, r.created_at FROM recall_attempts r" + learning.alias_join('r') + "WHERE " + where
        + " AND r.outcome='answered' ORDER BY r.id DESC LIMIT ?", params + (RECENT_ATTEMPTS,)).fetchall()
    answers = ''
    if recent:
        answers = ('<h3>Your recent answers</h3><ul class="recall-recent">' + ''.join(
            f'<li><a href="/learn/recall/{i}">Compare answer from {escape(at[:16].replace("T", " "))}</a></li>'
            for i, at in recent) + '</ul>')
    poor = flagged(connection, subject)
    unflag = ''
    if poor:
        unflag = ('<h3>Prompts you flagged as poor</h3><p class="meta">They are not offered until you unflag '
                  'them.</p><ul class="recall-flagged">' + ''.join(
                      f'<li><span>{escape(c["prompt"])}</span>{_unflag_form(subject, c)}</li>' for c in poor)
                  + '</ul>')
    return ('<section class="recall-panel" aria-label="Recall practice"><h2>Recall practice</h2>'
            '<p class="meta">Answer before seeing guidance, then compare with the cited passage. '
            'Answers stay private and never change your progress marks.</p>' + offer + answers + unflag
            + '</section>')


def _render_prompt(connection, subject, chosen=None, draft=''):
    name = learning.title(connection, subject)
    head = (f'<div class="learn-wrap recall-wrap"><p class="eyebrow">RECALL PRACTICE</p><h1>{escape(name)}</h1>')
    offered = available(connection, subject)
    if not offered:
        return f'Recall: {name}', head + _unsupported(subject) + '</div>'
    candidate = chosen or offered[0]
    cue = f'<p class="recall-cue meta">Cue: {escape(candidate["cue"])}</p>' if candidate['cue'] else ''
    body = (head + '<p class="lead">Write your answer first. Guidance and the cited passage appear only after '
            'you submit. Your answer stays private and does not change your progress marks.</p>'
            + _notes_html(revision_notes(connection, candidate))
            + '<article class="recall-card">'
            f'<p class="recall-prompt">{escape(candidate["prompt"])}</p>{cue}'
            f'<p class="meta">{len(offered)} supported prompt{"s" if len(offered) != 1 else ""} available.</p>'
            '<form method="post" action="/learn/recall" class="recall-form">' + _hidden(subject, candidate)
            + '<label for="recall-answer">Your answer (private)</label>'
            f'<textarea id="recall-answer" name="answer" rows="6" maxlength="{MAX_ANSWER}" required>{escape(draft)}</textarea>'
            '<div class="recall-actions">'
            '<button class="btn primary" name="action" value="answer">Reveal guidance</button>'
            '<button class="btn" name="action" value="skip" formnovalidate>Skip</button>'
            '<button class="btn" name="action" value="flag" formnovalidate>Flag as poor prompt</button>'
            '</div></form></article>'
            f'<p><a href="{escape(subject.href)}">Back to the subject</a></p></div>')
    return f'Recall: {name}', body


def _render_attempt(connection, attempt):
    subject = attempt['subject']
    name = learning.title(connection, subject)
    passage = connection.execute('SELECT text FROM passages WHERE id=?', (attempt['passage_id'],)).fetchone()
    source = connection.execute('SELECT coverage FROM source_versions WHERE id=?',
                                (attempt['version_id'],)).fetchone()
    page_href = f'/pages/{attempt["page_id"]}/versions/{attempt["page_version_id"]}'
    passage_href = f'/sources/{attempt["version_id"]}#passage-{attempt["passage_id"]}'
    if attempt['flagged_at']:
        flag = ('<p class="meta">You flagged this prompt as poor; it will not be offered again until you '
                'unflag it.</p>' + _unflag_form(subject, attempt))
    else:
        flag = ('<form method="post" action="/learn/recall">' + _hidden(subject, attempt)
                + '<button class="btn sm" name="action" value="flag">Flag as poor prompt</button></form>')
    body = (f'<div class="learn-wrap recall-wrap"><p class="eyebrow">RECALL PRACTICE · GUIDANCE</p>'
            f'<h1>{escape(name)}</h1>'
            '<p class="lead">Compare your answer with the reviewed claim and its cited passage. '
            'Holocron does not grade answers, and practice never changes your progress marks.</p>'
            + _notes_html(revision_notes(connection, attempt))
            + '<div class="recall-compare">'
            f'<article class="recall-card"><h2>Prompt</h2><p class="recall-prompt">{escape(attempt["prompt"])}</p>'
            f'<h3>Your answer (private)</h3><p class="recall-answer">{escape(attempt["answer"])}</p>'
            f'<p class="meta">Answered {escape(attempt["at"][:16].replace("T", " "))}</p></article>'
            '<article class="recall-card recall-guidance"><h2>Guidance</h2>'
            f'<h3>Reviewed claim</h3><p>{escape(attempt["claim"])}</p>'
            f'<h3>Cited passage</h3><blockquote>{escape(passage[0] if passage else "")}</blockquote>'
            f'<p><a href="{passage_href}">Source version #{attempt["version_id"]}, passage #{attempt["passage_id"]}'
            f'{" · " + escape(source[0]) if source else ""}</a>'
            f' · <a href="{page_href}">Reviewed page revision #{attempt["page_version_id"]}</a></p>'
            '<p class="meta">Support has not been independently verified.</p></article></div>'
            f'<div class="recall-actions">{flag}'
            f'<a class="btn sm primary" href="{escape(practice_url(subject))}">Next prompt</a>'
            f'<a class="btn sm" href="{escape(subject.href)}">Back to the subject</a></div></div>')
    return f'Recall guidance: {name}', body


def render(connection, path):
    """Render GET /learn/recall?kind=&ref= and /learn/recall/<attempt>; None otherwise."""
    location = urlsplit(path)
    match = re.fullmatch(rf'/learn/recall/({_ID})', location.path)
    if match:
        attempt = _attempt(connection, int(match[1])) if int(match[1]) < 2**63 else None
        return _render_attempt(connection, attempt) if attempt else None
    if location.path != '/learn/recall':
        return None
    fields = parse_qs(location.query)
    if set(fields) != {'kind', 'ref'} or any(len(v) != 1 for v in fields.values()):
        return None
    try:
        subject = learning.parse_subject(connection, fields['kind'][0], fields['ref'][0])
    except ValueError:
        return None
    return _render_prompt(connection, subject)


def render_error(connection, fields, error):
    """Re-render a rejected answer's prompt with the typed text kept (never stored); None otherwise."""
    values = {key: (fields.get(key) or [''])[0] for key in ('kind', 'ref', 'page_version', 'claim', 'action', 'answer')}
    if values['action'] != 'answer':
        return None
    try:
        subject = learning.parse_subject(connection, values['kind'], values['ref'])
    except ValueError:
        return None
    candidate = next((c for c in available(connection, subject)
                      if str(c['page_version_id']) == values['page_version'] and str(c['claim_key']) == values['claim']),
                     None)
    if candidate is None:
        return None
    draft = ''.join(c for c in values['answer'].replace('\r\n', '\n') if c.isprintable() or c in '\n\t')
    title, body = _render_prompt(connection, subject, candidate, draft)
    return title, f'<p class="warning" role="alert">{escape(str(error))}</p>' + body

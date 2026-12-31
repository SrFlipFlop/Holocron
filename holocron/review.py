"""Durable, explicitly reviewed, additive topic-page publication."""
from .schema import REVIEW_SCHEMA as SCHEMA
import difflib
import html
import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from . import compilation, source_versions


def current(connection, topic):
    return connection.execute('SELECT v.id, v.body, v.citations, v.human_edited, p.id FROM knowledge_pages p '
                              'JOIN page_versions v ON v.page_id=p.id WHERE p.topic=? ORDER BY v.id DESC LIMIT 1',
                              (topic,)).fetchone()


def propose(connection, analysis_id, version_id, result):
    topic = result.get('topic') or 'General knowledge'
    body = result.get('page_change') or '\n'.join(c['text'] for c in result['claims']) or result['brief_summary']
    if not isinstance(topic, str) or not topic.strip() or len(topic) > 160:
        raise ValueError('Topic must be 1–160 characters.')
    if not isinstance(body, str) or not body.strip() or len(body) > 12000:
        raise ValueError('Page change must be 1–12000 characters.')
    evidence = []
    findings = []
    for claim in result['claims']:
        passage = connection.execute('SELECT id, text FROM passages WHERE version_id=? AND ordinal=?',
                                     (version_id, claim['passage_id'])).fetchone()
        evidence.append({'text': claim['text'], 'version': version_id,
                         'passage': passage[0] if passage else None})
        if not passage:
            findings.append('Missing passage: claim cannot be published with supported evidence.')
        elif claim['text'].strip().rstrip('.') not in passage[1]:
            findings.append('Possible mismatched passage: wording differs; compare claim with retained passage.')
    if body.strip() != '\n'.join(c['text'] for c in evidence).strip():
        findings.append('Uncited draft prose is excluded from publication. Only retained claims publish; explicit owner text is labeled separately.')
    before = current(connection, topic.strip())
    if before:
        findings.append('Possible conflicting claims: compare prior evidence with this source; both will be retained.')
        if before[3]:
            findings.append('Threatened human edits: prior human correction is protected and will be retained.')
    if connection.execute('SELECT COUNT(*) FROM source_versions WHERE item_id=(SELECT item_id FROM source_versions WHERE id=?)',
                          (version_id,)).fetchone()[0] > 1:
        findings.append('Revised source: earlier source versions remain retained; compare the changed evidence.')
    cov_row = connection.execute('SELECT coverage FROM source_versions WHERE id=?', (version_id,)).fetchone()
    version_coverage = cov_row[0] if cov_row else None
    if version_coverage == 'truncated':
        findings.append(
            'Partial coverage (truncated): extracted text was capped at the 40,000-character extraction limit; '
            'this proposal reflects only the retained portion, not the complete source.'
        )
    findings.append('Mechanical evidence check only. Semantic support and source truth require owner review.')
    connection.execute('INSERT OR IGNORE INTO proposals (analysis_id,topic,body,base_version,claims,findings) VALUES (?,?,?,?,?,?)',
                       (analysis_id, topic.strip(), body, before[0] if before else None,
                        json.dumps(evidence), json.dumps(findings)))


def decide(connection, proposal_id, fields):
    row = connection.execute('SELECT topic,body,claims,findings,status,base_version FROM proposals WHERE id=?', (proposal_id,)).fetchone()
    if not row:
        raise ValueError('Proposal not found.')
    topic, body, citations, findings, status, base = row
    decision = fields.get('decision', '')
    if decision not in ('accept', 'correct', 'reject', 'defer'):
        raise ValueError('Choose accept, correct, reject, or defer.')
    if status in ('accept', 'correct', 'reject'):
        raise ValueError('This proposal already has a final decision.')
    draft_body = body
    corrected_citations = json.loads(citations)
    if decision == 'correct':
        topic = fields.get('topic', topic).strip()
        body = fields.get('body', body).strip()
        corrected_citations = [dict(c, text=fields.get(f'claim_{i}', c['text']).strip())
                               for i, c in enumerate(corrected_citations)
                               if fields.get(f'claim_{i}', c['text']).strip()]
        if any(len(c['text']) > 12000 for c in corrected_citations):
            raise ValueError('Corrected claim is too long.')
    if not topic or len(topic) > 160 or len(body) > 12000 or (decision != 'correct' and not body):
        raise ValueError('Enter a topic (up to 160 characters) and change (up to 12000).')
    # A renamed or merged topic keeps publishing to its existing page.
    page_topic = connection.execute('SELECT title FROM grouped_pages WHERE topic=? ORDER BY title=? DESC, id LIMIT 1',
                                    (topic, topic)).fetchone()
    page_topic = page_topic[0] if page_topic else topic
    before = current(connection, page_topic)
    observed = json.loads(findings)
    if (before[0] if before else None) != base:
        observed.append('Page changed since proposal: prior versions and human edits will be retained.')
    if decision in ('accept', 'correct'):
        owner_text = body if decision == 'correct' and body != draft_body.strip() else ''
        cited_text = '\n'.join(c['text'] for c in corrected_citations)
        body = cited_text + ('\n\nOwner contribution (uncited):\n' + owner_text if owner_text else '')
        if not body.strip():
            raise ValueError('No cited claims remain. Enter an explicit owner contribution or reject the proposal.')
        if any(c['passage'] is None for c in corrected_citations):
            raise ValueError('Missing passage: reject or defer this proposal; unsupported claims cannot be published.')
        if len(observed) > 1 and fields.get('acknowledge') != 'yes':
            raise ValueError('Read the verifier findings and acknowledge the evidence concerns before publishing.')
        original, = connection.execute(
            "SELECT topic FROM grouped_proposals WHERE id=?", (proposal_id,)).fetchone()
        alias = connection.execute("SELECT topic FROM topic_aliases WHERE original=?", (topic,)).fetchone()
        prior_inputs = compilation.snapshot(connection, {original, alias[0] if alias else topic})
        connection.execute('INSERT OR IGNORE INTO knowledge_pages (topic) VALUES (?)', (page_topic,))
        page_id = connection.execute('SELECT id FROM knowledge_pages WHERE topic=?', (page_topic,)).fetchone()[0]
        all_citations = (json.loads(before[2]) if before else []) + corrected_citations
        connection.execute('INSERT INTO page_versions (page_id,body,citations,human_edited,proposal_id,created_at) VALUES (?,?,?,?,?,?)',
                           (page_id, (before[1] + '\n\n' if before else '') + ('Owner correction:\n' if decision == 'correct' else '') + body, json.dumps(all_citations),
                            decision == 'correct' or bool(before and before[3]), proposal_id, datetime.now(timezone.utc).isoformat()))
    connection.execute('INSERT INTO review_decisions (proposal_id,decision,topic,body,findings,citations,created_at) VALUES (?,?,?,?,?,?,?)',
                       (proposal_id, decision, topic, body, json.dumps(observed), json.dumps(corrected_citations), datetime.now(timezone.utc).isoformat()))
    connection.execute('UPDATE proposals SET status=? WHERE id=?', (decision, proposal_id))
    if decision in ('accept', 'correct'):
        compilation.refresh_changed(connection, prior_inputs)
    return '/proposals/' + str(proposal_id)


def render(connection, path):
    esc = html.escape
    location = urlsplit(path)
    path = location.path
    parts = path.strip('/').split('/')
    if len(parts) == 2 and parts[0] == 'analyses' and parts[1].isdigit():
        aid = int(parts[1])
        row = connection.execute('SELECT a.brief_summary,a.detailed_summary,v.id,v.item_id,v.title '
                                 'FROM analyses a JOIN source_versions v ON v.id=a.version_id WHERE a.id=?', (aid,)).fetchone()
        if not row:
            return None
        brief, detailed, version_id, item_id, title = row
        takeaways = connection.execute('SELECT kind,text FROM takeaways WHERE analysis_id=? ORDER BY ordinal', (aid,)).fetchall()
        return (f'<h2>Analysis #{aid}: {esc(title)}</h2><p><a href="/items/{item_id}">Current source item and capture history</a> · '
                f'<a href="/sources/{version_id}">Retained source version #{version_id}</a></p>'
                f'<h3>Brief summary</h3><p>{esc(brief)}</p><h3>Detailed summary</h3><p>{esc(detailed)}</p><h3>Takeaways</h3><ul>' +
                ''.join(f'<li>{esc(kind)}: {esc(text)}</li>' for kind,text in takeaways) + '</ul>')
    if path == '/search':
        query = parse_qs(location.query).get('q', [''])[0].strip()
        body = ('<h2>Find knowledge pages</h2><form method="get" action="/search">'
                '<label for="query">Topic or source title</label>'
                f'<input id="query" type="search" name="q" value="{esc(query, quote=True)}">'
                '<button>Search</button></form>')
        results = []
        for page_id, topic in connection.execute('SELECT id,topic FROM knowledge_pages ORDER BY topic'):
            titles = set()
            versions = connection.execute('SELECT citations FROM page_versions WHERE page_id=?', (page_id,)).fetchall()
            for (citations,) in versions:
                for citation in json.loads(citations):
                    source = connection.execute('SELECT title FROM source_versions WHERE id=?', (citation['version'],)).fetchone()
                    if source:
                        titles.add(source[0])
            if not query or any(query.casefold() in text.casefold() for text in [topic, *titles]):
                results.append(f'<li><a href="/pages/{page_id}">{esc(topic)}</a><p>{esc(" · ".join(sorted(titles)))}</p></li>')
        return body + ('<ul>' + ''.join(results) + '</ul>' if results else '<p>No published pages found.</p>')
    if path == '/review':
        rows = connection.execute('SELECT id,topic,status FROM proposals ORDER BY id DESC').fetchall()
        return '<h2>Review proposals</h2>' + ''.join(f'<p><a href="/proposals/{pid}">{esc(topic)}</a> · {esc(status)}</p>' for pid, topic, status in rows)
    if len(parts) == 2 and parts[0] == 'sources' and parts[1].isdigit():
        version_id = int(parts[1])
        row = connection.execute('SELECT v.title,i.original_url,v.item_id,v.coverage,v.provenance,v.provenance_note FROM source_versions v JOIN source_items i ON i.id=v.item_id WHERE v.id=?', (version_id,)).fetchone()
        if not row:
            return None
        versions = connection.execute('SELECT id FROM source_versions WHERE item_id=? ORDER BY id', (row[2],)).fetchall()
        passages = connection.execute('SELECT id,text FROM passages WHERE version_id=? ORDER BY ordinal', (version_id,)).fetchall()
        origin_link = f'<a href="{esc(row[1], quote=True)}">Original source</a>' if row[1].startswith(('http://', 'https://')) else '<p>Origin: Owner-supplied standalone text (no external URL)</p>'
        origin_prefix = (
            'Origin: Owner-supplied source text · ' if row[4] == 'owner-supplied'
            else f'Origin: {esc(row[5] or source_versions.ARXIV_ABSTRACT_FALLBACK_LABEL)} · '
            if row[4] == source_versions.ARXIV_ABSTRACT_FALLBACK_PROVENANCE
            else ''
        )
        if row[3] == 'truncated':
            cov_line = (
                'Coverage: truncated (capped at the 40,000-character extraction limit). '
                'Partial analysis: evidence and explanations apply only to the retained first '
                '40,000 extracted characters; omitted text was not retained or analyzed.'
            )
        elif row[3] in ('excerpt', 'abstract-only'):
            cov_line = (
                f'Coverage: {esc(row[3])}. Partial analysis: evidence and explanations apply only '
                'to retained material, not the complete source.'
            )
        else:
            cov_line = f'Coverage: {esc(row[3])}. Evidence and explanations apply only to retained material.'
        return (f'<h2>Source version #{version_id}: {esc(row[0])}</h2><p><a href="/items/{row[2]}">Source item, summaries and capture history</a></p>{origin_link}<p>{origin_prefix}{cov_line}</p><h3>Source versions</h3>' +
                ''.join(f'<a href="/sources/{v[0]}">Version #{v[0]}</a> ' for v in versions) +
                ''.join(f'<p id="passage-{pid}">{esc(text)}</p>' for pid, text in passages))
    if len(parts) in (2, 4) and parts[0] == 'pages' and parts[1].isdigit():
        page_id = int(parts[1])
        if len(parts) == 4 and (parts[2] != 'versions' or not parts[3].isdigit()):
            return None
        rows = connection.execute('SELECT v.id,v.body,v.citations,p.topic FROM page_versions v JOIN knowledge_pages p ON p.id=v.page_id WHERE p.id=? ORDER BY v.id DESC', (page_id,)).fetchall()
        version = next((r for r in rows if len(parts) == 2 or r[0] == int(parts[3])), None)
        if not version:
            return None
        citations = json.loads(version[2])
        evidence_state = ('Retained citations are available for inspection. Semantic support has not been verified; '
                          'citations do not establish source truth or support every sentence in this page.' if citations else
                          'Insufficient evidence: No retained citations. Treat this page as an owner contribution, not a verified source claim.')
        body = f'<h2>{esc(version[3])}</h2><p>Page version #{version[0]}</p><p><strong>{evidence_state}</strong></p><pre>{esc(version[1])}</pre><h3>Cited claims</h3>'
        for c in citations:
            body += f'<p>{esc(c["text"])} · <a href="/sources/{c["version"]}#passage-{c["passage"]}">Source version #{c["version"]}, passage #{c["passage"]}</a></p>'
        return body + '<h3>Previous versions</h3>' + ''.join(f'<a href="/pages/{page_id}/versions/{v[0]}">Version #{v[0]}</a> ' for v in rows)
    if len(parts) == 2 and parts[0] == 'proposals' and parts[1].isdigit():
        pid = int(parts[1])
        row = connection.execute('SELECT topic,body,claims,findings,status,analysis_id,base_version FROM proposals WHERE id=?', (pid,)).fetchone()
        if not row:
            return None
        topic, draft, citations, findings, status, aid, base = row
        before = current(connection, topic)
        checks = json.loads(findings)
        if (before[0] if before else None) != base:
            checks.append('Page changed since proposal: inspect current evidence and protected human edits before publishing.')
        base_row = connection.execute('SELECT body FROM page_versions WHERE id=?', (base,)).fetchone()
        old = base_row[0] if base_row else ''
        supported_draft = '\n'.join(c['text'] for c in json.loads(citations))
        diff = '\n'.join(difflib.unified_diff(old.splitlines(), (old + '\n\n' + supported_draft).strip().splitlines(), fromfile='Published page', tofile='Proposed page', lineterm=''))
        item = connection.execute('SELECT v.item_id FROM analyses a JOIN source_versions v ON v.id=a.version_id WHERE a.id=?', (aid,)).fetchone()[0]
        body = f'<p><a href="/analyses/{aid}">Source version summaries and takeaways</a> · <a href="/items/{item}">Current source item</a></p><h2>Topic proposal: {esc(topic)}</h2><p>Status: {esc(status)}</p><h3>Proposed diff</h3><pre>{esc(diff)}</pre><h3>Verifier findings</h3>'
        body += ''.join(f'<p>{esc(f)}</p>' for f in checks)
        if draft.strip() != supported_draft.strip():
            body += '<h3>Model prose (excluded from publication)</h3><pre>' + esc(draft) + '</pre>'
        body += '<h3>Cited claims</h3>'
        for c in json.loads(citations):
            body += f'<p>{esc(c["text"])} · <a href="/sources/{c["version"]}#passage-{c["passage"]}">Source version #{c["version"]}, passage #{c["passage"]}</a></p>'
        for c in json.loads(citations):
            passage = connection.execute('SELECT text FROM passages WHERE id=? AND version_id=?', (c['passage'], c['version'])).fetchone()
            body += '<blockquote>' + esc(passage[0] if passage else 'Missing retained passage') + '</blockquote>'
        if before:
            body += '<h3>Current page and prior evidence</h3>' + f'<pre>{esc(before[1])}</pre>'
            for c in json.loads(before[2]):
                body += f'<p>{esc(c["text"])} · <a href="/sources/{c["version"]}#passage-{c["passage"]}">Prior source version #{c["version"]}</a></p>'
        correction_inputs = ''.join(f'<label>Claim {i + 1} (correct wording; clear to omit)<textarea name="claim_{i}" maxlength="12000">{esc(c["text"])}</textarea></label>' for i,c in enumerate(json.loads(citations)))
        body += (f'<form method="post" action="/proposals/{pid}/review"><label>Topic (for correction)<input name="topic" maxlength="160" value="{esc(topic, quote=True)}"></label>'
                 f'<label>Owner contribution (for correction; changed text is uncited and labeled separately; publication includes only retained claims plus this explicit contribution)<textarea name="body" maxlength="12000">{esc(draft)}</textarea></label>'
                 + correction_inputs + '<label><input type="checkbox" name="acknowledge" value="yes">I reviewed the evidence concerns and prior human edits.</label>' +
                 ''.join(f'<button name="decision" value="{d}">{d.capitalize()}</button>' for d in ('accept', 'correct', 'reject', 'defer')) + '</form>')
        decisions = connection.execute('SELECT decision,topic,body,findings,citations,created_at FROM review_decisions WHERE proposal_id=? ORDER BY id', (pid,)).fetchall()
        for d, t, b, fs, cs, at in decisions:
            body += f'<h3>Reviewed example: {esc(d)}</h3><p>{esc(at)} · {esc(t)}</p><pre>{esc(b)}</pre><p>{esc(fs)}</p><p>Reviewed citations: {esc(cs)}</p>'
        if before:
            body += f'<p><a href="/pages/{before[4]}">Published page</a></p>'
        return body
    return None

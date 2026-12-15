"""Read-only workspace over retained source items and reviewed knowledge."""
import html
import json
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from . import activity, social, source_links


def _esc(value):
    return html.escape(str(value), quote=True)


def page(title, body, active=''):
    """Wrap server-rendered content in the private Holocron workspace."""
    active = active or {'Knowledge map': '/', 'Source inbox': '/inbox', 'Knowledge library': '/library',
                        'Work backlog': '/backlog', 'Processing & usage': '/backlog',
                        'Settings': '/settings'}.get(title, '')
    navigation = [('/', '◇', 'Map'), ('/inbox', '▤', 'Inbox'), ('/review', '⌕', 'Review'),
                  ('/library', '▥', 'Library'), ('/sources', '⌁', 'Sources'),
                  ('/backlog', '◷', 'Processing & usage'), ('/settings', '⚙', 'Settings')]
    links = ''.join(f'<a href="{path}"{(" aria-current=\"page\"" if active == path else "")}>'
                    f'<span aria-hidden="true">{icon}</span>{label}</a>' for path, icon, label in navigation)
    css = Path(__file__).with_name('workspace.css').read_text(encoding='utf-8')
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{_esc(title)} · Holocron</title><style>{css}</style></head><body>'
            '<a class="skip-link" href="#content">Skip to content</a><div class="workspace">'
            '<aside class="sidebar"><a class="brand" href="/"><span class="brand-mark" aria-hidden="true">◇</span>'
            '<span>Holocron<small>A LIVING KNOWLEDGE ARCHIVE</small></span></a>'
            f'<nav aria-label="Workspace">{links}</nav><p class="sidebar-note">Private knowledge.<br>Retained evidence.<br>Your review.</p></aside>'
            '<div class="workspace-content"><header class="toolbar">'
            f'<span>Workspace <span aria-hidden="true">/</span> <strong>{_esc(title)}</strong></span>'
            '<form method="get" action="/library" role="search"><label class="visually-hidden" for="global-search">Search knowledge</label>'
            '<input id="global-search" type="search" name="q" placeholder="Search knowledge…"></form></header>'
            f'<main id="content">{body}</main></div></div></body></html>')


def _capture(expanded=False):
    return (f'<details class="capture-panel"{" open" if expanded else ""}><summary>Capture a link or batch</summary>'
            '<form method="post" action="/capture"><label for="url">Public URL or multiline batch (one URL per line; all valid entries are saved without interest filtering)</label>'
            '<textarea id="url" name="url" required rows="3" placeholder="https://publisher.example/article&#10;https://arxiv.org/abs/2612.02443v1"></textarea>'
            '<label for="note">Private note (optional — stored separately and never sent for analysis)</label><textarea id="note" name="note" maxlength="4096" rows="2"></textarea>'
            '<button type="submit">Capture link(s)</button></form></details>')


def _text_capture():
    return ('<details class="capture-panel text-capture-panel"><summary>Paste source text (standalone post or excerpt)</summary>'
            '<p class="meta">Pasted source text is retained with owner-supplied provenance and sent to the configured analysis model when analysis runs. '
            'Private notes stay separate and are never sent for analysis.</p>'
            '<form method="post" action="/capture/text">'
            '<label for="text-title">Title or post heading (optional)</label>'
            '<input id="text-title" name="title" type="text" maxlength="300" placeholder="Standalone post or note title">'
            '<label for="text-url">Reference URL (optional — leave blank for a standalone post without a link)</label>'
            '<input id="text-url" name="url" type="url" maxlength="2048" placeholder="https://social.example/post">'
            '<label for="text-attribution">Author or source attribution (optional — leave blank rather than guessing)</label>'
            '<input id="text-attribution" name="attribution" type="text" maxlength="200" placeholder="Author name or platform">'
            '<label for="text-coverage">Coverage of pasted text</label>'
            '<select id="text-coverage" name="coverage" required>'
            '<option value="full">full — complete standalone post or source</option>'
            '<option value="excerpt" selected>excerpt — partial text or selected passages</option>'
            '<option value="abstract-only">abstract-only — abstract only</option></select>'
            '<label for="text-source">Source text to retain and analyze (sent to model; separate from private notes)</label>'
            '<textarea id="text-source" name="source_text" required rows="6" maxlength="40000" placeholder="Paste the source text or standalone post here…"></textarea>'
            '<label for="text-note">Private note (optional — stored separately and never sent for analysis)</label>'
            '<textarea id="text-note" name="note" maxlength="4096" rows="2"></textarea>'
            '<button type="submit">Retain pasted source text for analysis</button></form></details>')


def _batch_report(connection, batch_id):
    row = connection.execute('SELECT id, note, created_at FROM capture_batches WHERE id=?', (batch_id,)).fetchone()
    if not row:
        return ''
    bid, note, created_at = row
    entries = connection.execute(
        'SELECT ordinal, submitted_url, outcome, item_id, error FROM capture_batch_entries WHERE batch_id=? ORDER BY ordinal',
        (bid,),
    ).fetchall()
    saved = sum(1 for _, _, o, _, _ in entries if o == 'saved')
    duplicates = sum(1 for _, _, o, _, _ in entries if o == 'duplicate')
    invalid = sum(1 for _, _, o, _, _ in entries if o == 'invalid')
    body = (f'<section class="capture-panel" aria-label="Batch capture summary"><h2>Batch capture summary · Batch #{bid}</h2>'
            f'<p class="meta">Submitted {_esc(created_at)} · {saved} saved · {duplicates} duplicate · {invalid} invalid</p>')
    if note:
        body += f'<p class="personal-note"><span>Batch note</span> {_esc(note)}</p>'
    body += '<ol>'
    for _ordinal, submitted_url, outcome, item_id, error in entries:
        label = {'saved': 'Saved', 'duplicate': 'Duplicate · capture context added', 'invalid': 'Invalid · not saved'}.get(outcome, outcome)
        if item_id is not None:
            body += f'<li><strong>{_esc(label)}</strong> · <a href="/items/{item_id}">{_esc(submitted_url)}</a></li>'
        else:
            body += (f'<li><strong class="warning">{_esc(label)}</strong> · {_esc(submitted_url)}'
                     f'<br><span class="warning">{_esc(error)}</span></li>')
    return body + '</ol></section>'


def _recent_batches(connection):
    rows = connection.execute(
        'SELECT b.id, b.created_at, '
        "SUM(CASE WHEN e.outcome='saved' THEN 1 ELSE 0 END), "
        "SUM(CASE WHEN e.outcome='duplicate' THEN 1 ELSE 0 END), "
        "SUM(CASE WHEN e.outcome='invalid' THEN 1 ELSE 0 END) "
        'FROM capture_batches b LEFT JOIN capture_batch_entries e ON e.batch_id=b.id '
        'GROUP BY b.id ORDER BY b.id DESC LIMIT 5'
    ).fetchall()
    if not rows:
        return ''
    items = ''.join(
        f'<li><a href="/inbox?batch={bid}">Batch #{bid}</a> · {_esc(at)} · '
        f'{saved or 0} saved, {dups or 0} duplicate, {inv or 0} invalid</li>'
        for bid, at, saved, dups, inv in rows
    )
    return f'<details><summary>Recent batch captures ({len(rows)})</summary><ul>{items}</ul></details>'


def _items(connection):
    rows = connection.execute(
        'SELECT i.id, COALESCE((SELECT title FROM source_versions WHERE item_id=i.id ORDER BY id DESC LIMIT 1),'
        '(SELECT title FROM discoveries WHERE item_id=i.id ORDER BY id LIMIT 1),i.original_url),i.original_url,i.status,'
        'j.status,j.last_error,j.id FROM source_items i LEFT JOIN jobs j ON j.item_id=i.id ORDER BY i.id DESC').fetchall()
    result = []
    for i, t, original_url, s, j, e, jid in rows:
        resolved = source_links.resolved_target(connection, i)
        target = resolved[:2] if resolved else None
        linked_notes = []
        linked_commentary = []
        origins = source_links.linked_origins(connection, i)
        origin_social = social.linked_contexts(connection, [o[0] for o in origins]) if origins else {}
        for origin_id, _url, _note, _at in origins:
            linked_notes.extend(connection.execute(
                "SELECT note FROM captures WHERE item_id=? AND note<>'' ORDER BY id", (origin_id,),
            ).fetchall())
            ctx = origin_social.get(origin_id)
            if ctx and ctx['commentary']:
                linked_commentary.append(ctx['commentary'])
        ctx_self = social.get_context(connection, i)
        result.append(dict(
            id=i, title=t, original_url=original_url, status=s, job=j, job_id=jid, error=e,
            resolved_target=target,
            needs_selection=bool(ctx_self and ctx_self['resolution_state'] == 'needs_selection' and ctx_self['candidates']),
            notes=connection.execute("SELECT note FROM captures WHERE item_id=? AND note<>'' ORDER BY id", (i,)).fetchall(),
            linked_notes=linked_notes,
            linked_commentary=linked_commentary,
        ))
    return result


def _source_list(items):
    if not items:
        return '<div class="empty"><h3>No source items yet.</h3><p>Capture a public link or register a source to begin collecting.</p></div>'
    body = '<div class="source-list">'
    for item in items:
        state = {'preparing': 'Acquiring', 'analyzing': 'Analyzing', 'proposed': 'Analyzed',
                 'needs_owner_action': 'Blocked', 'retry_at': 'Blocked · waiting to retry',
                 'resolved': 'Resolved'}.get(
                     item['status'], item['status'].replace('_', ' ').capitalize())
        work = {'waiting': 'Waiting for analysis', 'waiting_for_inference': 'Waiting for inference',
                'preparing': 'Preparing retained source', 'running': 'Analysis in progress',
                'proposed': 'Analysis complete', 'needs_owner_action': 'Owner action needed',
                'resolved': 'Linked to direct source'}.get(
                    item['job'], (item['job'] or 'Not queued for analysis').replace('_', ' '))
        if item['job'] == 'running' and item['status'] in ('preparing', 'analyzing'):
            work = state
        body += (f'<article class="source-row"><span class="source-glyph" aria-hidden="true">▤</span><div>'
                 f'<h3><a href="/items/{item["id"]}">{_esc(item["title"])}</a></h3>'
                 f'<p class="meta">{_esc(state)} · {_esc(work)}</p>')
        if item.get('eligibility'):
            body += '<p class="meta">' + _esc(item['eligibility']) + '</p>'
        if item['error']:
            issue = activity.redact_text(item['error'])
            if issue:
                body += f'<p class="warning">Worker issue: {_esc(issue)}</p>'
        if item.get('resolved_target'):
            tid, ttitle = item['resolved_target']
            body += f'<p class="meta">Resolved to direct source: <a href="/items/{tid}">{_esc(ttitle)}</a></p>'
        else:
            blocked = item['status'] in ('needs_owner_action', 'retry_at') or item['job'] in ('needs_owner_action', 'retry_at')
            unsupported_social = social.is_social_host(item.get('original_url')) and item['status'] != 'proposed'
            if item.get('needs_selection'):
                body += (f'<p class="meta">Action needed: '
                         f'<a href="/items/{item["id"]}#select-source">Choose underlying source link</a> · '
                         f'<a href="/items/{item["id"]}#recover-link">Add direct source link</a> · '
                         f'<a href="/items/{item["id"]}#recover-text">Paste source text</a></p>')
            elif blocked or unsupported_social:
                body += (f'<p class="meta">Recovery actions: '
                         f'<a href="/items/{item["id"]}#recover-link">Add direct source link</a> · '
                         f'<a href="/items/{item["id"]}#recover-text">Paste source text</a></p>')
        body += ''.join(f'<p class="personal-note"><span>Your note</span> {_esc(note)}</p>' for (note,) in item['notes'])
        body += '</div></article>'
    return body + '</div>'


def _proposals(connection):
    rows = connection.execute(
        'SELECT p.id,p.topic,p.status,p.claims,v.item_id,v.title,'
        '(SELECT topic FROM review_decisions WHERE proposal_id=p.id ORDER BY id DESC LIMIT 1),'
        '(SELECT citations FROM review_decisions WHERE proposal_id=p.id ORDER BY id DESC LIMIT 1) '
        'FROM proposals p JOIN analyses a ON a.id=p.analysis_id JOIN source_versions v ON v.id=a.version_id '
        'ORDER BY p.id DESC').fetchall()
    return [dict(id=pid, topic=reviewed_topic or topic, status=status, citations=json.loads(reviewed_claims or claims),
                 item_id=iid, title=title) for pid, topic, status, claims, iid, title, reviewed_topic, reviewed_claims in rows]


def _pages(connection):
    return [dict(id=pid, topic=topic, body=body, citations=json.loads(citations), at=at)
            for pid, topic, body, citations, at in connection.execute(
                'SELECT p.id,p.topic,v.body,v.citations,v.created_at FROM knowledge_pages p JOIN page_versions v '
                'ON v.id=(SELECT id FROM page_versions WHERE page_id=p.id ORDER BY id DESC LIMIT 1) ORDER BY p.topic')]


def _topic_url(topic):
    return '/topics?' + urlencode({'name': topic})


def _topic_cards(proposals, pages, overview=False):
    topics = sorted({p['topic'] for p in proposals + pages}, key=str.casefold)
    if not topics:
        return ('<div class="empty"><h3>Your map starts with a source.</h3>'
                '<p>Topic memberships appear when analysis proposes a topic. Review a proposal to publish knowledge.</p></div>')
    body = ''
    if overview:
        body = ('<section class="membership-map" aria-label="Archive topic membership map">'
                '<div class="map-hub"><svg viewBox="0 0 64 64" fill="none" aria-hidden="true">'
                '<path d="M32 5 56 18v28L32 59 8 46V18Z" stroke="currentColor"/>'
                '<path d="m8 18 24 14 24-14M32 32v27M20 12v13l24 14v13M44 12v13L20 39v13" stroke="currentColor" opacity=".55"/>'
                '<path d="m32 22 9 5v10l-9 5-9-5V27Z" fill="currentColor" opacity=".6"/></svg>'
                '<div><p class="eyebrow">YOUR ARCHIVE</p><strong>Holocron</strong>'
                f'<span>{len(topics)} topics connected by membership</span></div></div>'
                '<p class="map-legend">Archive → topics → source evidence</p>')
    body += '<div class="topic-map">'
    for topic in topics:
        related = [p for p in proposals if p['topic'] == topic]
        published = [p for p in pages if p['topic'] == topic]
        pending = sum(p['status'] in ('pending', 'defer') for p in related)
        body += (f'<article class="topic-card"><p class="eyebrow">TOPIC MEMBERSHIP</p>'
                 f'<h3><a href="{_esc(_topic_url(topic))}">{_esc(topic)}</a></h3>'
                 f'<p class="meta">{len({p["item_id"] for p in related})} source items · {pending} awaiting review · '
                 f'{len(published)} published pages</p></article>')
    return body + '</div>' + ('</section>' if overview else '')


def _page_cards(pages):
    if not pages:
        return ('<div class="empty"><h3>No published knowledge pages yet.</h3>'
                '<p>Accept or correct a source-backed proposal to create a knowledge page.</p>'
                '<a href="/review">Review proposals →</a></div>')
    body = '<div class="library-grid">'
    for page_record in pages:
        body += (f'<article class="library-card"><p class="eyebrow">REVIEWED KNOWLEDGE</p>'
                 f'<h2><a href="/pages/{page_record["id"]}">{_esc(page_record["topic"])}</a></h2>'
                 f'<p>{_esc(page_record["body"][:280])}{"…" if len(page_record["body"]) > 280 else ""}</p>'
                 f'<p class="meta">Updated {_esc(page_record["at"])} · {len(page_record["citations"])} citations</p>'
                 f'<a href="{_esc(_topic_url(page_record["topic"]))}">Open topic index →</a></article>')
    return body + '</div>'


def _topic(connection, name, proposals, pages, items):
    related = [p for p in proposals if p['topic'] == name]
    published = [p for p in pages if p['topic'] == name]
    item_ids = {p['item_id'] for p in related}
    # Publications can cite evidence from prior sources as well as their latest proposal.
    for page_record in published:
        for citation in page_record['citations']:
            row = connection.execute('SELECT item_id FROM source_versions WHERE id=?', (citation['version'],)).fetchone()
            if row:
                item_ids.add(row[0])
    body = (f'<p class="eyebrow">TOPIC INDEX</p><h1>{_esc(name)}</h1>'
            '<p class="lead">Published knowledge, proposed changes, and their retained source evidence.</p>'
            '<p><a href="/topics">All topics</a> · <a href="/">Knowledge map</a></p>'
            '<h2>Knowledge pages</h2>' + _page_cards(published) + '<h2>Proposals and reviews</h2>')
    if not related:
        body += '<p class="meta">No proposals assigned to this topic.</p>'
    for proposal in related:
        body += (f'<article class="proposal-card"><h3><a href="/proposals/{proposal["id"]}">{_esc(proposal["title"])}</a></h3>'
                 f'<p class="meta">Proposal #{proposal["id"]} · {_esc(proposal["status"])}</p></article>')
    body += '<h2>Claims and review history</h2><p class="meta">Source-relative statements, including unpublished drafts. Evidence links do not establish publisher correctness.</p>'
    citations = [(proposal, citation) for proposal in related for citation in proposal['citations']]
    if not citations:
        body += '<p class="meta">No claims recorded for this topic.</p>'
    for proposal, citation in citations:
        review_state = {'accept': 'Accepted by owner', 'correct': 'Corrected by owner',
                        'reject': 'Rejected model draft', 'defer': 'Deferred model draft',
                        'pending': 'Unreviewed model draft'}.get(proposal['status'], proposal['status'])
        passage = connection.execute('SELECT 1 FROM passages WHERE id=? AND version_id=?',
                                     (citation.get('passage'), citation['version'])).fetchone()
        link = (f'<a href="/sources/{citation["version"]}#passage-{citation["passage"]}">'
                f'Source version #{citation["version"]}, passage #{citation["passage"]}</a>' if passage else
                '<span class="warning">Missing citation: retained passage unavailable.</span>')
        body += (f'<blockquote><p>{_esc(citation["text"])}</p><footer>'
                 f'{_esc(review_state)} · <a href="/proposals/{proposal["id"]}">Proposal #{proposal["id"]}</a><br>'
                 f'<a href="/items/{proposal["item_id"]}">Source item: {_esc(proposal["title"])}</a> · '
                 f'{link}</footer></blockquote>')
    body += '<h2>Source items and personal notes</h2>' + _source_list([i for i in items if i['id'] in item_ids])
    return name, body


def render(connection, path):
    """Return (title, body) for workspace routes; other readers return None."""
    location = urlsplit(path)
    if location.path not in ('/', '/inbox', '/topics', '/library', '/search'):
        return None
    proposals, pages, items = _proposals(connection), _pages(connection), _items(connection)
    fields = parse_qs(location.query)
    if location.path == '/topics':
        name = fields.get('name', [''])[0].strip()
        if name:
            return _topic(connection, name, proposals, pages, items)
        return 'Topic index', '<p class="eyebrow">CONNECTED BY SUBJECT</p><h1>Topic index</h1>' + _topic_cards(proposals, pages)
    if location.path in ('/library', '/search'):
        query = fields.get('q', [''])[0].strip()
        if not query:
            selected = list(pages)
            source_results = list(items)
        else:
            query_cf = query.casefold()
            selected = []
            for page_record in pages:
                # A reviewed owner contribution keeps its source context even when
                # unsupported claims were cleared. Include every published contribution,
                # without turning those contextual sources into supporting citations.
                contributions = connection.execute(
                    'SELECT v.item_id,v.title FROM page_versions pv '
                    'JOIN proposals p ON p.id=pv.proposal_id '
                    'JOIN analyses a ON a.id=p.analysis_id '
                    'JOIN source_versions v ON v.id=a.version_id WHERE pv.page_id=?',
                    (page_record['id'],)).fetchall()
                evidence_items = {item_id for item_id, _ in contributions}
                titles = [title for _, title in contributions]
                for citation in page_record['citations']:
                    source = connection.execute('SELECT item_id,title FROM source_versions WHERE id=?',
                                                (citation['version'],)).fetchone()
                    if source:
                        evidence_items.add(source[0])
                        titles.append(source[1])
                notes = [note for item in items if item['id'] in evidence_items for (note,) in item['notes']]
                searchable = [page_record['topic'], page_record['body'], *titles, *notes]
                if any(query_cf in text.casefold() for text in searchable):
                    selected.append(page_record)
            source_results = []
            for item in items:
                explanations = connection.execute(
                    'SELECT v.title,a.brief_summary,a.detailed_summary FROM source_versions v '
                    'LEFT JOIN analyses a ON a.version_id=v.id WHERE v.item_id=?', (item['id'],)).fetchall()
                takeaways = connection.execute(
                    'SELECT t.text FROM takeaways t JOIN analyses a ON a.id=t.analysis_id '
                    'JOIN source_versions v ON v.id=a.version_id WHERE v.item_id=? '
                    'UNION ALL SELECT c.text FROM claims c JOIN analyses a ON a.id=c.analysis_id '
                    'JOIN source_versions v ON v.id=a.version_id WHERE v.item_id=?', (item['id'], item['id'])).fetchall()
                searchable = ([item['title']] + [text for row in explanations for text in row if text] +
                              [t[0] for t in takeaways] + [p['topic'] for p in proposals if p['item_id'] == item['id']] +
                              [note for (note,) in item['notes']] + [note for (note,) in item.get('linked_notes', [])] +
                              list(item.get('linked_commentary', [])))
                if any(query_cf in text.casefold() for text in searchable):
                    source_results.append(item)
        search = ('<form method="get" action="/library" class="library-search">'
                  '<label for="library-query">Topic, source title, retained explanation, claim, or personal note</label>'
                  f'<input id="library-query" type="search" name="q" value="{_esc(query)}">'
                  '<button type="submit">Search library</button></form>')
        results = (_page_cards(selected) if selected or not query else
                   '<div class="empty"><h3>No matching knowledge pages.</h3>'
                   '<p>No published pages found. Try a topic, source title, or words from a personal note.</p><a href="/library">Show all pages</a></div>')
        results = '<h2>Source library</h2><p>Retained sources and explanations; no page publication required.</p>' + _source_list(source_results) + '<h2>Knowledge pages</h2>' + results
        return 'Knowledge library', ('<p class="eyebrow">SOURCES AND REVIEWED KNOWLEDGE</p><h1>Your library</h1>'
                                     '<p class="lead">Sources, retained explanations and reviewed knowledge, organized by topic.</p>'
                                     + search + results)
    from . import scheduling
    snapshot = scheduling.load_snapshot(connection)
    for item in items:
        if item['job_id'] is not None:
            item['eligibility'] = scheduling.description(connection, item['job_id'], snapshot=snapshot)
    title = 'Knowledge map' if location.path == '/' else 'Source inbox'
    heading = 'Your knowledge map' if location.path == '/' else 'Your reading queue'
    waiting = connection.execute("SELECT COUNT(*) FROM jobs WHERE status='waiting'").fetchone()[0]
    body = (f'<p class="eyebrow">COLLECT → UNDERSTAND → CONNECT</p><h1>{heading}</h1>'
            '<p class="lead">Capture what matters. Connect it through retained evidence and your review.</p>'
            + _capture(expanded=location.path == '/inbox') + f'<p class="meta">{waiting} waiting {"job" if waiting == 1 else "jobs"} · '
            '<a href="/backlog">View work backlog</a></p>')
    if location.path == '/inbox':
        body += _text_capture()
        batch_param = fields.get('batch', [''])[0].strip()
        if batch_param.isdigit():
            body += _batch_report(connection, int(batch_param))
        body += _recent_batches(connection)
    if not snapshot.policy['analysis_enabled']:
        body += ('<p class="warning"><strong>Background analysis is paused.</strong> '
                 'Links and notes are saved. Queued background work will resume when analysis is enabled. '
                 'An active analysis may finish. '
                 '<a href="/settings">Enable analysis in Settings</a>.</p>')
    if location.path == '/':
        body += ('<h2>Topics in your archive</h2><p class="meta">Membership comes from proposed topics and your corrections.</p>'
                 + _topic_cards(proposals, pages, overview=True))
    return title, body + '<h2>Source items</h2>' + _source_list(items)

"""Retained source reading and explicit owner review, without browser mutations."""
import difflib
import html
import json
from urllib.parse import urlsplit

from . import activity, explanation_depth, discovery, kev, recovery, review, social, source_links, scheduling
from .redaction import redact_text

CSS = '''<style>
.hr-reader{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:22px;align-items:start;max-width:1320px;margin:auto}.hr-reader *{box-sizing:border-box}.hr-paper{grid-column:1;grid-row:1;background:#f0eee6;color:#263733;padding:clamp(24px,4vw,55px);border-radius:6px;min-width:0}.hr-paper a{color:#355e47}.hr-paper h1{font:400 clamp(29px,3vw,43px)/1.18 Georgia,serif;letter-spacing:-1px;margin:20px 0}.hr-kicker{font-size:11px;letter-spacing:1.6px;text-transform:uppercase;color:#637368}.hr-byline{color:#68756d;font-size:13px}.hr-paper h2,.hr-paper h3{margin-top:30px;font-weight:550}.hr-paper p,.hr-paper li{line-height:1.8}.hr-paper .hr-brief{font-size:18px;white-space:pre-line}.hr-reader pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;line-height:1.8}.hr-reader blockquote{margin:18px 0;padding:16px 20px;border-left:2px solid #9aab8f;background:#e6e8dd;white-space:pre-line;line-height:1.8}.hr-side{grid-column:2;grid-row:1;min-width:0;background:var(--panel,#192823);border:1px solid var(--line,#344b40);border-radius:5px;padding:22px;color:var(--ink,#e2e8e1)}.hr-side p{font-size:13px;line-height:1.7}.hr-side h2{font-size:20px;margin-top:8px}.hr-side h3{font-size:15px}.hr-side a{color:var(--accent,#a4d6b7)}.hr-side label{display:block;margin:14px 0;font-size:13px;line-height:1.6}.hr-side input:not([type=checkbox]),.hr-side textarea{display:block;width:100%;max-width:100%;box-sizing:border-box;background:#101d18;color:#e3e8df;border:1px solid #52685b;border-radius:3px;padding:10px;font:inherit}.hr-side textarea{min-height:100px}.hr-side input[type=checkbox]{width:auto;margin-right:8px}.hr-decisions{display:grid;grid-template-columns:1fr 1fr;gap:8px}.hr-decisions button,.hr-side button{min-height:44px;background:#24372f;color:#d4e4d7;border:1px solid #52715e;border-radius:3px;padding:8px 12px;cursor:pointer}.hr-decisions button[value=accept]{background:#a4d6b7;color:#193426}.hr-reader summary{cursor:pointer;min-height:44px;padding:12px 0}.hr-reader a,.hr-reader summary,.hr-reader button{touch-action:manipulation}.hr-reader :focus-visible{outline:2px solid #569273;outline-offset:3px}.hr-reader a{overflow-wrap:anywhere}.hr-note{border-left:2px solid #bba97e;padding-left:20px}.hr-notice{border:1px solid #bcad80;padding:14px;line-height:1.6}.hr-history{border-top:1px solid #ccd3c4;margin-top:30px;padding-top:12px}.hr-takeaways{padding-left:22px}.hr-takeaways li{padding:14px 0;border-bottom:1px solid #d5d9cd}.hr-type{display:block;text-transform:uppercase;font-size:11px;letter-spacing:1px;color:#687b68}.hr-ancillary{max-width:1000px}.hr-ancillary pre{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.7}.hr-ancillary blockquote{border-left:2px solid var(--accent,#a4d6b7);padding-left:18px}.hr-ancillary p[id]{scroll-margin-top:24px;padding:18px;border:1px solid var(--line,#344b40);line-height:1.8}.hr-ancillary :target{outline:2px solid var(--gold,#c3b38b)}
@media(max-width:800px){.hr-reader{grid-template-columns:minmax(0,1fr);gap:0}.hr-side{grid-column:1;grid-row:1;border-radius:5px 5px 0 0}.hr-paper{grid-column:1;grid-row:2;border-radius:0 0 5px 5px}.hr-decisions{grid-template-columns:repeat(4,minmax(0,1fr))}.hr-decisions button{padding:8px 4px;font-size:12px}.hr-paper h1{font-size:30px}}
</style>'''


def esc(value):
    return html.escape(str(value), quote=True)


def _citation(c):
    if c['passage'] is None:
        return '<strong>Unsupported: passage missing</strong>'
    return (f'<a href="/sources/{c["version"]}#passage-{c["passage"]}">'
            f'Source version #{c["version"]}, passage #{c["passage"]}</a>')


def _analysis(connection, aid, version_id):
    analysis = connection.execute('SELECT brief_summary,detailed_summary,explanation_depth FROM analyses WHERE id=?', (aid,)).fetchone()
    brief, detailed, depth = analysis
    label = explanation_depth.PROFILES[depth][0] if depth in explanation_depth.PROFILES else 'Unknown (legacy analysis)'
    body = f'<p class="hr-byline">Requested explanation depth: {esc(label)}</p>'
    body += f'<h2>Brief summary</h2><p class="hr-brief">{esc(brief)}</p>'
    body += '<h2>Takeaways</h2><ol class="hr-takeaways">'
    for kind, text in connection.execute('SELECT kind,text FROM takeaways WHERE analysis_id=? ORDER BY ordinal', (aid,)):
        body += f'<li><span class="hr-type">{esc(kind)}</span>{esc(text)}</li>'
    body += '</ol><details><summary>Detailed summary</summary><pre>' + esc(detailed) + '</pre></details>'
    body += '<h2>Claims and source passages</h2>'
    for text, passage_id, passage in connection.execute(
            'SELECT c.text,p.id,p.text FROM claims c LEFT JOIN passages p ON p.version_id=? '
            'AND p.ordinal=c.passage_ordinal WHERE c.analysis_id=? ORDER BY c.id', (version_id, aid)):
        body += f'<p>{esc(text)} · {_citation({"version": version_id, "passage": passage_id})}</p>'
        if passage is not None:
            body += f'<blockquote id="passage-{passage_id}">{esc(passage)}</blockquote>'
    return body


def _reader(connection, item_id, analysis_id=None):
    item = connection.execute('SELECT original_url,status,created_at FROM source_items WHERE id=?', (item_id,)).fetchone()
    if not item:
        return None
    if analysis_id is None:
        version = connection.execute('SELECT id,title,publisher,published_at,observed_at FROM source_versions WHERE item_id=? ORDER BY id DESC LIMIT 1', (item_id,)).fetchone()
        analysis = connection.execute('SELECT id FROM analyses WHERE version_id=?', (version[0],)).fetchone() if version else None
        aid = analysis[0] if analysis else None
    else:
        version = connection.execute('SELECT v.id,v.title,v.publisher,v.published_at,v.observed_at FROM source_versions v JOIN analyses a ON a.version_id=v.id WHERE a.id=?', (analysis_id,)).fetchone()
        aid = analysis_id
    title = version[1] if version else connection.execute('SELECT title FROM discoveries WHERE item_id=? ORDER BY id DESC LIMIT 1', (item_id,)).fetchone()
    if not isinstance(title, str):
        title = title[0] if title else item[0]
    resolved_target = source_links.resolved_target(connection, item_id) if analysis_id is None else None
    linked_origins = source_links.linked_origins(connection, item_id) if analysis_id is None else []
    social_context = social.get_context(connection, item_id) if analysis_id is None else None
    origin_social = social.linked_contexts(connection, [o[0] for o in linked_origins]) if linked_origins else {}
    body = f'<div class="hr-kicker">Source reader · {"Historical analysis" if analysis_id else "Retained source item"}</div><h1>{esc(title)}</h1>'
    if version:
        body += (f'<p class="hr-byline">{esc(version[2])} · {esc(version[3] or "Publication date not retained")}<br>'
                 f'Observed {esc(version[4])} · <a href="/sources/{version[0]}">Retained source version #{version[0]}</a></p>')
    if item[0].startswith(('http://', 'https://')):
        body += f'<p><a href="{esc(item[0])}">Read original source ↗</a></p>'
    else:
        body += '<p class="hr-byline">Origin: Owner-supplied standalone text (no external URL)</p>'
    if analysis_id:
        body += f'<p><a href="/items/{item_id}">Current source item and capture history</a></p>'
    if resolved_target:
        tid, ttitle, tstatus = resolved_target
        tstate = {'captured': 'Saved', 'preparing': 'Acquiring', 'waiting_for_inference': 'Waiting for inference',
                  'analyzing': 'Analyzing', 'proposed': 'Analyzed', 'needs_owner_action': 'Blocked',
                  'retry_at': 'Blocked · waiting to retry'}.get(tstatus, tstatus.replace('_', ' ').capitalize())
        body += (f'<div class="hr-notice"><h2>Resolved to direct source</h2>'
                 f'<p>This capture is linked to <a href="/items/{tid}">{esc(ttitle)}</a> ({esc(tstate)}). '
                 'Your original encounter and personal notes remain retained here and on the linked source item.</p></div>')
    latest_provenance = None
    if version:
        coverage, latest_provenance = connection.execute('SELECT coverage, provenance FROM source_versions WHERE id=?', (version[0],)).fetchone()
        origin_label = (
            'Origin: Owner-supplied source text · ' if latest_provenance == 'owner-supplied'
            else 'Origin: Accessible social post · ' if latest_provenance == 'fetched-social-post'
            else ''
        )
        body += f'<p class="hr-notice">{origin_label}Coverage: {esc(coverage)}. Explanations apply only to retained material; partial evidence is not a complete-paper analysis.</p>'
        body += '<details open><summary>Retained readable content</summary>'
        for pid, text in connection.execute('SELECT id,text FROM passages WHERE version_id=? ORDER BY ordinal', (version[0],)):
            body += f'<p id="retained-passage-{pid}">{esc(text)} <a href="/sources/{version[0]}#passage-{pid}">Exact passage</a></p>'
        body += '</details>'
    if social_context and social_context['commentary'] and latest_provenance != 'fetched-social-post':
        who = (
            f"{social_context['author']} on {social_context['platform']}"
            if social_context['author']
            else f"{social_context['platform']} post"
        )
        cov_note = (
            ' Retained post text is truncated at 40,000 characters.'
            if social_context.get('commentary_coverage') == 'truncated'
            else ''
        )
        body += (
            f'<section class="hr-history"><h2>Discovery post commentary · attributed to {esc(who)}</h2>'
            f'<p class="hr-byline">Attributed to the social post; separate from underlying source claims.{cov_note}</p>'
            f'<blockquote>{esc(social_context["commentary"])}</blockquote></section>'
        )
    if aid:
        body += _analysis(connection, aid, version[0])
    elif not resolved_target and not (social_context and social_context['resolution_state'] == 'needs_selection'):
        body += '<div class="hr-notice"><h2>Waiting for analysis</h2><p>No summary or takeaways have been generated for this retained item.</p></div>'
    if (
        analysis_id is None
        and not resolved_target
        and social_context
        and social_context['resolution_state'] == 'needs_selection'
        and social_context['candidates']
    ):
        options_html = ''
        for idx, cand in enumerate(social_context['candidates'], 1):
            curl = cand['url']
            clabel = cand.get('label') or curl
            options_html += (
                f'<label><input type="radio" name="url" value="{esc(curl)}"{" required" if idx == 1 else ""}> '
                f'<strong>{esc(clabel)}</strong><br><small>{esc(curl)}</small></label>'
            )
        standalone_form = ''
        if len((social_context.get('commentary') or '').strip()) >= 80:
            standalone_form = (
                f'<form method="post" action="/items/{item_id}/select-source">'
                '<input type="hidden" name="mode" value="standalone">'
                '<button type="submit">Analyze this standalone post instead</button></form>'
            )
        body += (
            '<section id="select-source" class="hr-notice" aria-label="Choose underlying source">'
            '<h2>Choose underlying source</h2>'
            '<p>Multiple plausible source links were found in this post. Choose one to acquire and analyze; '
            'Holocron does not automatically crawl every linked page.</p>'
            f'<p><a href="/items/{item_id}/recover">Open guided recovery (link from comments or paste text) →</a></p>'
            f'<form method="post" action="/items/{item_id}/select-source">'
            f'{options_html}'
            '<label for="select-source-note">Private note (optional — never sent for analysis)</label>'
            '<textarea id="select-source-note" name="note" maxlength="4096" rows="2"></textarea>'
            '<button type="submit">Analyze selected source</button></form>'
            f'{standalone_form}</section>'
        )
    elif not aid and not resolved_target and latest_provenance != 'owner-supplied' and social.is_social_host(item[0]):
        body += (
            '<p class="hr-notice">This social link is saved. Holocron resolves publicly accessible X and LinkedIn posts '
            'when their host is approved in <a href="/settings">Settings</a> and permitted by robots rules; '
            'if access is blocked or login-gated, use the direct-source-link or pasted-text recovery actions below.</p>'
        )
    job = connection.execute('SELECT status,last_error,id,retry_at FROM jobs WHERE item_id=?', (item_id,)).fetchone()
    if analysis_id is None and not resolved_target:
        failure = recovery.explain_acquisition_failure(
            connection,
            item_id,
            item_row=(item[0], item[1]),
            job_row=(job[0], job[1], job[3]) if job else None,
        )
        draft = recovery.get_draft(connection, item_id)
        blocked = item[1] in ('needs_owner_action', 'retry_at') or bool(job and job[0] in ('needs_owner_action', 'retry_at'))
        unsupported = social.is_social_host(item[0])
        prominent = (
            bool(draft)
            or bool(failure and failure['is_acquisition_failure'])
            or blocked
            or (unsupported and not aid and latest_provenance not in ('owner-supplied', 'fetched-social-post'))
        )
        guide_cta_label = 'Continue guided recovery draft →' if draft else 'Open guided recovery →'
        guide_summary = ''
        approve_box = ''
        host_approval = failure.get('host_approval') if failure else None
        if host_approval and host_approval.get('approvable'):
            approve_box = (
                f'<section id="approve-host">'
                f'<h3>Approve exact host for personal captures</h3>'
                f'<p><strong>Host:</strong> {esc(host_approval["host"])} · '
                f'<strong>Reason:</strong> {esc(host_approval["reason"])}</p>'
                f'<p>{esc(host_approval["retention_notice"])}</p>'
                f'<form method="post" action="/hosts/approve">'
                f'<input type="hidden" name="host" value="{esc(host_approval["host"])}">'
                f'<input type="hidden" name="item_id" value="{item_id}">'
                f'<button type="submit">Approve host</button>'
                f'</form></section>'
            )
        if failure and failure['is_acquisition_failure']:
            guide_summary = (
                f'<p><strong>Failed stage:</strong> {esc(failure["stage"])} · '
                f'<strong>Reason:</strong> {esc(failure["category"])}. {esc(failure["action_summary"])}</p>'
            )
        elif draft:
            guide_summary = (
                f'<p><strong>Unfinished recovery draft saved locally</strong> ({esc(draft["updated_at"])}). '
                'Continue editing, review, or discard without queuing work until you confirm.</p>'
            )
        else:
            guide_summary = (
                '<p>Use guided recovery to open the original page in your browser, save an automatic local draft '
                'with a chosen URL and/or pasted text, and review everything before queuing analysis.</p>'
            )
        guide_box = (
            f'{approve_box}'
            f'<section id="guided-recovery"><h3>Guided manual recovery</h3>'
            f'{guide_summary}'
            f'<p><a href="/items/{item_id}/recover"><strong>{guide_cta_label}</strong></a></p></section>'
        )
        link_form = (
            f'<section id="recover-link"><h3>Link a direct source URL</h3>'
            f'<p>Attach the direct public article or paper URL while retaining this original capture and your notes.</p>'
            f'<form method="post" action="/items/{item_id}/recover/link">'
            '<label for="recover-url">Direct public source URL</label>'
            '<input id="recover-url" name="url" type="url" required maxlength="2048" placeholder="https://publisher.example/article">'
            '<label for="recover-link-note">Private note (optional — never sent for analysis)</label>'
            '<textarea id="recover-link-note" name="note" maxlength="4096" rows="2"></textarea>'
            '<button type="submit">Link direct source</button></form></section>'
        )
        text_form = (
            f'<section id="recover-text"><h3>Paste source text</h3>'
            '<p>Supply source text or a standalone post explicitly. Only the source text below is retained as source content and sent to the configured analysis model; '
            'your private notes remain separate and are never sent for analysis.</p>'
            f'<form method="post" action="/items/{item_id}/recover/text">'
            '<label for="recover-text-title">Title or post heading (optional)</label>'
            '<input id="recover-text-title" name="title" type="text" maxlength="300" placeholder="Leave blank to keep current title">'
            '<label for="recover-text-attribution">Author or source attribution (optional — leave blank rather than guessing)</label>'
            '<input id="recover-text-attribution" name="attribution" type="text" maxlength="200" placeholder="Author name or platform">'
            '<label for="recover-text-coverage">Coverage of pasted text</label>'
            '<select id="recover-text-coverage" name="coverage" required>'
            '<option value="full">full — complete standalone post or source</option>'
            '<option value="excerpt" selected>excerpt — partial text or selected passages</option>'
            '<option value="abstract-only">abstract-only — abstract only</option></select>'
            '<label for="recover-source-text">Source text to retain and analyze (sent to model; separate from private notes)</label>'
            '<textarea id="recover-source-text" name="source_text" required rows="6" maxlength="40000" placeholder="Paste the source text here…"></textarea>'
            '<label for="recover-text-note">Private note (optional — stored separately and never sent for analysis)</label>'
            '<textarea id="recover-text-note" name="note" maxlength="4096" rows="2"></textarea>'
            '<button type="submit">Retain pasted source text for analysis</button></form></section>'
        )
        recovery_forms = guide_box + link_form + text_form
        if prominent:
            body += f'<section class="hr-notice" aria-label="Recovery actions"><h2>Unblock this capture</h2>{recovery_forms}</section>'
        elif not aid or latest_provenance == 'owner-supplied':
            body += f'<details class="hr-history"><summary>Recovery actions: guided recovery, direct source link, or pasted text</summary>{recovery_forms}</details>'
    # Capture notes belong to the item; historical analyses intentionally retain their own source context.
    if analysis_id is None:
        body += '<section class="hr-note"><h2>Personal notes · yours</h2>'
        captures = connection.execute('SELECT original_url,note,provenance,captured_at FROM captures WHERE item_id=? ORDER BY id', (item_id,)).fetchall()
        notes = [(note, None) for _, note, _, _ in captures if note]
        origin_labels = {}
        for origin_id, origin_url, _assoc_note, _assoc_at in linked_origins:
            label = origin_url
            if not label:
                origin_version = connection.execute(
                    'SELECT title FROM source_versions WHERE item_id=? ORDER BY id DESC LIMIT 1', (origin_id,),
                ).fetchone()
                label = (origin_version[0] if origin_version else '') or f'Source item #{origin_id}'
            origin_labels[origin_id] = label
            for (onote,) in connection.execute("SELECT note FROM captures WHERE item_id=? AND note<>'' ORDER BY id", (origin_id,)):
                notes.append((onote, (origin_id, label)))
        if notes:
            for note, origin_ref in notes:
                if origin_ref:
                    body += f'<p>{esc(note)} <small>(from linked encounter <a href="/items/{origin_ref[0]}">{esc(origin_ref[1])}</a>)</small></p>'
                else:
                    body += f'<p>{esc(note)}</p>'
        else:
            body += '<p>No personal note retained.</p>'
        body += '</section>'
        if linked_origins:
            body += '<section class="hr-history"><h2>Discovery &amp; linked encounters</h2><ol>'
            for origin_id, origin_url, assoc_note, assoc_at in linked_origins:
                origin_caps = connection.execute(
                    'SELECT original_url,note,provenance,captured_at FROM captures WHERE item_id=? ORDER BY id',
                    (origin_id,),
                ).fetchall()
                link_label = f'Source item #{origin_id}' if origin_url else origin_labels[origin_id]
                body += (f'<li><strong>Linked encounter</strong> · <a href="/items/{origin_id}">{esc(link_label)}</a> · '
                         f'linked {esc(assoc_at)}')
                if origin_url.startswith(('http://', 'https://')):
                    body += f'<br><a href="{esc(origin_url)}">{esc(origin_url)}</a>'
                if assoc_note:
                    body += f'<p>Recovery note: {esc(assoc_note)}</p>'
                ctx = origin_social.get(origin_id)
                if ctx and ctx['commentary']:
                    who = (
                        f"{ctx['author']} on {ctx['platform']}"
                        if ctx['author']
                        else f"{ctx['platform']} post"
                    )
                    body += (
                        f'<p><strong>Post commentary</strong> (attributed to {esc(who)} — '
                        'separate from underlying source claims):</p>'
                        f'<blockquote>{esc(ctx["commentary"])}</blockquote>'
                    )
                for ourl, onote, oprov, oat in origin_caps:
                    body += f'<p>{esc(oprov[:1].upper() + oprov[1:])} · {esc(oat)} · {esc(ourl)}'
                    if onote:
                        body += f' — Note: {esc(onote)}'
                    body += '</p>'
                body += '</li>'
            body += '</ol></section>'
        body += '<details class="hr-history"><summary>Capture history</summary><ol>'
        for url, note, provenance, at in captures:
            body += f'<li><strong>{esc(provenance[:1].upper() + provenance[1:])}</strong> · {esc(at)}'
            if url:
                if url.startswith(('http://', 'https://')):
                    body += f'<br><a href="{esc(url)}">{esc(url)}</a>'
                else:
                    body += f'<br>{esc(url)}'
            body += f'<p>Note: {esc(note)}</p></li>' if note else '</li>'
        body += '</ol></details>'
        body += discovery.item_metadata(connection, item_id) + kev.item_metadata(connection, item_id)
    state = {'captured': 'Saved · Captured', 'preparing': 'Acquiring', 'waiting_for_inference': 'Waiting for inference',
             'analyzing': 'Analyzing', 'proposed': 'Analyzed', 'needs_owner_action': 'Blocked',
             'retry_at': 'Blocked · waiting to retry', 'resolved': 'Resolved · linked to direct source'}.get(item[1], item[1].title())
    side = f'<div class="hr-kicker">Your workbench</div><h2>Source item #{item_id}</h2><p>Status: {esc(state)} · Captured {esc(item[2])}</p>'
    if resolved_target:
        tid, ttitle, _ = resolved_target
        side += f'<p>Direct source: <a href="/items/{tid}">{esc(ttitle)}</a></p>'
    if job:
        snapshot = scheduling.load_snapshot(connection)
        side += '<p class="hr-notice">' + esc(scheduling.description(connection, job[2], snapshot=snapshot)) + '</p>'
        if job[0] not in ('running', 'proposed', 'resolved') and not resolved_target:
            side += f'<form method="post" action="/jobs/{job[2]}/process-now"><button>Process now</button></form>'
        paused = job[0] in ('waiting', 'running') and not snapshot.policy['analysis_enabled']
        work = ('Waiting for analysis' if job[0] == 'waiting' else 'Analyzed' if job[0] == 'proposed' else
                'Resolved' if job[0] == 'resolved' else
                esc(state) if item[1] in ('preparing', 'waiting_for_inference', 'analyzing', 'needs_owner_action', 'retry_at') else esc(job[0].capitalize()))
        side += f'<p>Work: {work}</p>'
        if paused:
            pause_heading = 'Background analysis is paused.' if job[0] == 'running' else 'Analysis is paused.'
            side += (f'<p class="hr-notice"><strong>{pause_heading}</strong> '
                     'This source item and your notes are saved. Queued work will resume when analysis is enabled. '
                     'An active analysis may finish. '
                     '<a href="/settings">Enable analysis in Settings</a>.</p>')
        if job[1]:
            issue = redact_text(job[1])
            if issue:
                side += f'<p>Worker issue: {esc(issue)}</p>'
        if job[0] in ('retry_at', 'needs_owner_action') and not resolved_target:
            side += ('<p>Check <a href="/settings">Settings</a> and <a href="/backlog">Work backlog</a> to resolve access or provider issues.</p>'
                     f'<form method="post" action="/jobs/{job[2]}/retry"><button>Retry job</button></form>')
        if not aid and not resolved_target:
            if snapshot.auth_pause:
                side += (
                    f'<p class="hr-notice">Provider authentication pause: {esc(snapshot.auth_pause)}. '
                    'Owner action required (reconnect or resolve eligibility, then Retry job).</p>'
                )
            if snapshot.provider_pause:
                pause_reason, pause_retry_at = snapshot.provider_pause
                side += (
                    f'<p class="hr-notice">Provider pause: {esc(pause_reason)}. '
                    f'Observed provider reset: {esc(pause_retry_at or "not supplied; owner retry required")}.</p>'
                )
    proposals = connection.execute('SELECT p.id,p.status FROM proposals p JOIN analyses a ON a.id=p.analysis_id JOIN source_versions v ON v.id=a.version_id WHERE v.item_id=? ' + ('AND a.id=? ' if analysis_id else '') + 'ORDER BY p.id DESC', (item_id, aid) if analysis_id else (item_id,)).fetchall()
    side += '<h3>Page proposals</h3>' + (''.join(f'<p><a href="/proposals/{pid}">Review proposal #{pid}</a> · {esc(state)}</p>' for pid, state in proposals) or '<p>No proposal is ready for review.</p>')
    side += '<details><summary>Source and analysis history</summary>'
    for vid, label, old_aid in connection.execute('SELECT v.id,v.title,a.id FROM source_versions v LEFT JOIN analyses a ON a.version_id=v.id WHERE v.item_id=? AND (? IS NULL OR v.id=?) ORDER BY v.id DESC', (item_id, version[0] if analysis_id else None, version[0] if analysis_id else None)):
        side += f'<p><a href="/sources/{vid}">Source version #{vid}: {esc(label)}</a>'
        if old_aid:
            side += f' · <a href="/analyses/{old_aid}">Analysis #{old_aid}</a>'
        side += '</p>'
    side += '</details>'
    if analysis_id is None and not resolved_target and latest_provenance != 'owner-supplied' and item[0].startswith(('http://', 'https://')):
        side += f'<form method="post" action="/items/{item_id}/refresh"><button>Check source revision</button></form>'
    return title, CSS + f'<div class="hr-reader"><article class="hr-paper">{body}</article><aside class="hr-side" aria-label="Source review and history">{side}</aside></div>'


def _proposal(connection, pid):
    row = connection.execute('SELECT topic,body,claims,findings,status,analysis_id,base_version FROM proposals WHERE id=?', (pid,)).fetchone()
    if not row:
        return None
    topic, draft, raw_claims, raw_findings, status, aid, base = row
    proposed_topic = topic
    decision = connection.execute(
        'SELECT topic,findings FROM review_decisions WHERE proposal_id=? ORDER BY id DESC LIMIT 1',
        (pid,)).fetchone()
    if decision:
        topic = decision[0]
    claims = json.loads(raw_claims)
    final = status not in ('pending', 'defer')
    findings = json.loads(decision[1] if final and decision else raw_findings)
    before = review.current(connection, topic)
    if not final and (before[0] if before else None) != base:
        findings.append('Page changed since proposal: inspect current evidence and protected human edits before publishing.')
    context = connection.execute('SELECT v.id,v.item_id,v.title,v.publisher,v.published_at FROM analyses a JOIN source_versions v ON v.id=a.version_id WHERE a.id=?', (aid,)).fetchone()
    vid, item_id, title, publisher, published = context
    side = f'<div class="hr-kicker">Your review</div><h2>{esc(topic)}</h2><p>Status: {esc(status)}</p>'
    side += '<p>Inspect the findings before deciding; mechanical checks do not establish semantic support.</p>'
    side += f'<details><summary>Verifier findings · {len(findings)}</summary>' + ''.join(f'<p>{esc(finding)}</p>' for finding in findings) + '</details>'
    if status in ('pending', 'defer'):
        side += f'<form method="post" action="/proposals/{pid}/review">'
        side += '<label><input type="checkbox" name="acknowledge" value="yes">I reviewed the evidence concerns and prior human edits.</label>'
        side += '<div class="hr-decisions">' + ''.join(f'<button type="submit" name="decision" value="{d}">{d.capitalize()}</button>' for d in ('accept', 'correct', 'reject', 'defer')) + '</div>'
        side += '<details><summary>Correct topic, claims or owner contribution</summary><p>Correct publishes retained claims with your wording. Clear a claim to omit it. Changed owner text is labeled as an uncited contribution.</p>'
        side += f'<label>Topic (for correction)<input name="topic" maxlength="160" value="{esc(topic)}"></label>'
        for i, claim in enumerate(claims):
            side += f'<label>Claim {i + 1} (correct wording; clear to omit)<textarea name="claim_{i}" maxlength="12000">{esc(claim["text"])}</textarea></label>'
        side += f'<label>Owner contribution (for correction; changed text is uncited and labeled separately)<textarea name="body" maxlength="12000">{esc(draft)}</textarea></label></details></form>'
    else:
        side += '<p>This proposal has a final decision. Its source evidence and decision history remain available.</p>'
    side += f'<p><a href="/analyses/{aid}">Source version summaries and takeaways</a></p><p><a href="/items/{item_id}">Current source item</a></p>'
    published_page = connection.execute('SELECT page_id FROM page_versions WHERE proposal_id=?', (pid,)).fetchone()
    if published_page or before:
        side += f'<p><a href="/pages/{published_page[0] if published_page else before[4]}">Published page</a></p>'
    body = f'<div class="hr-kicker">Retained source · Proposal #{pid}</div><h1>{esc(title)}</h1><p class="hr-byline">{esc(publisher)} · {esc(published or "Publication date not retained")}</p>'
    body += f'<h2>Original proposed topic: {esc(proposed_topic)}</h2><p>When you accept, only retained cited claims are published. Explicit owner contributions remain separately labeled.</p>'
    old_row = connection.execute('SELECT body FROM page_versions WHERE id=?', (base,)).fetchone()
    old = old_row[0] if old_row else ''
    supported = '\n'.join(c['text'] for c in claims)
    diff = '\n'.join(difflib.unified_diff(old.splitlines(), (old + '\n\n' + supported).strip().splitlines(), fromfile='Published page', tofile='Proposed page', lineterm=''))
    body += f'<h3>Proposed diff</h3><pre>{esc(diff)}</pre>'
    if draft.strip() != supported.strip():
        body += f'<details><summary>Model prose (excluded from publication)</summary><pre>{esc(draft)}</pre></details>'
    body += '<section id="proposal-evidence"><h3>Cited claims</h3>'
    for c in claims:
        passage = connection.execute('SELECT text FROM passages WHERE id=? AND version_id=?', (c['passage'], c['version'])).fetchone()
        body += f'<p>{esc(c["text"])} · {_citation(c)}</p><blockquote>{esc(passage[0] if passage else "Missing retained passage")}</blockquote>'
    body += '</section>'
    if before:
        body += '<details><summary>Current page and prior evidence</summary>' + f'<pre>{esc(before[1])}</pre>'
        for c in json.loads(before[2]):
            body += f'<p>{esc(c["text"])} · {_citation(c)}</p>'
        body += '</details>'
    for decision, corrected_topic, text, checks, citations, at in connection.execute('SELECT decision,topic,body,findings,citations,created_at FROM review_decisions WHERE proposal_id=? ORDER BY id', (pid,)):
        body += f'<section class="hr-history"><h3>Reviewed example: {esc(decision)}</h3><p>{esc(at)} · {esc(corrected_topic)}</p><pre>{esc(text)}</pre>'
        for check in json.loads(checks):
            body += f'<p>{esc(check)}</p>'
        body += '<h4>Reviewed citations</h4>'
        for c in json.loads(citations):
            body += f'<p>{esc(c["text"])} · {_citation(c)}</p>'
        body += '</section>'
    return 'Review: ' + topic, CSS + f'<div class="hr-reader"><aside class="hr-side" aria-label="Review decision">{side}</aside><article class="hr-paper">{body}</article></div>'


def _knowledge_page(connection, parts):
    if len(parts) not in (2, 4) or (len(parts) == 4 and (parts[2] != 'versions' or not parts[3].isdigit())):
        return None
    page_id = int(parts[1])
    versions = connection.execute('SELECT v.id,v.body,v.citations,p.topic,v.created_at,v.human_edited,v.proposal_id FROM page_versions v JOIN knowledge_pages p ON p.id=v.page_id WHERE p.id=? ORDER BY v.id DESC', (page_id,)).fetchall()
    version = next((v for v in versions if len(parts) == 2 or v[0] == int(parts[3])), None)
    if version is None:
        return None
    vid, text, raw_citations, topic, at, human_edited, proposal_id = version
    citations = json.loads(raw_citations)
    notice = ('Retained citations are available for inspection. Semantic support has not been verified; citations do not establish source truth or support every sentence in this page.' if citations else
              'Insufficient evidence: No retained citations. Treat this page as an owner contribution, not a verified source claim.')
    body = f'<div class="hr-kicker">Knowledge page · Reviewed synthesis</div><h1>{esc(topic)}</h1><p class="hr-byline">Page version #{vid} · {esc(at)}</p><p class="hr-notice">{notice}</p><pre>{esc(text)}</pre><h2>Cited claims</h2>'
    for c in citations:
        body += f'<p>{esc(c["text"])} · {_citation(c)}</p>'
    side = '<div class="hr-kicker">Page history and evidence</div><h2>Read back the sources</h2>'
    if human_edited:
        side += '<p>Human edits are retained in this version. Later publication preserves prior corrections.</p>'
    side += f'<p><a href="/proposals/{proposal_id}">Review decision for this version</a></p>'
    side += f'<p><a href="/pages/{page_id}">Current page</a></p><h3>Previous versions</h3>'
    for previous in versions:
        side += f'<p><a href="/pages/{page_id}/versions/{previous[0]}">Version #{previous[0]}</a> · {esc(previous[4])}</p>'
    side += '<details><summary>Retained source context</summary>'
    for source_id in dict.fromkeys(c['version'] for c in citations):
        source = connection.execute('SELECT title,publisher FROM source_versions WHERE id=?', (source_id,)).fetchone()
        if source:
            side += f'<p><a href="/sources/{source_id}">{esc(source[0])}</a><br>{esc(source[1])} · Source version #{source_id}</p>'
        else:
            side += f'<p>Missing retained source version #{source_id}</p>'
    side += '</details>'
    return topic, CSS + f'<div class="hr-reader"><article class="hr-paper">{body}</article><aside class="hr-side" aria-label="Knowledge page history">{side}</aside></div>'


def _review_queue(connection):
    rows = connection.execute('SELECT p.id,COALESCE((SELECT topic FROM review_decisions WHERE proposal_id=p.id ORDER BY id DESC LIMIT 1),p.topic),p.status,v.title,v.publisher FROM proposals p JOIN analyses a ON a.id=p.analysis_id JOIN source_versions v ON v.id=a.version_id ORDER BY CASE WHEN p.status IN ("pending","defer") THEN 0 ELSE 1 END,p.id DESC').fetchall()
    body = '<div class="hr-kicker">Your workbench</div><h1>Review proposals</h1><p>Compare retained evidence before publishing a change to knowledge.</p>'
    if not rows:
        body += '<p>No proposals yet. Capture a source or promote a discovered item for analysis.</p><p><a href="/inbox">Open inbox</a></p>'
    for pid, topic, status, title, publisher in rows:
        body += f'<section class="hr-history"><span class="hr-type">{esc(status)}</span><h2><a href="/proposals/{pid}">{esc(topic)}</a></h2><p>{esc(title)} · {esc(publisher)}</p><a href="/proposals/{pid}">Review proposal #{pid}</a></section>'
    return 'Review proposals', CSS + '<article class="hr-paper hr-ancillary">' + body + '</article>'


def render(connection, path):
    """Return a title and body for a retained reading route, or None."""
    route = urlsplit(path).path
    parts = route.strip('/').split('/')
    if route == '/review':
        return _review_queue(connection)
    if parts[0] == 'pages' and len(parts) >= 2 and parts[1].isdigit():
        return _knowledge_page(connection, parts)
    if len(parts) == 2 and parts[1].isdigit():
        if parts[0] == 'proposals':
            return _proposal(connection, int(parts[1]))
        if parts[0] == 'items':
            return _reader(connection, int(parts[1]))
        if parts[0] == 'analyses':
            item = connection.execute('SELECT v.item_id FROM source_versions v JOIN analyses a ON a.version_id=v.id WHERE a.id=?', (int(parts[1]),)).fetchone()
            return _reader(connection, item[0], int(parts[1])) if item else None
    if parts[0] == 'sources' and len(parts) == 2 and parts[1].isdigit():
        body = review.render(connection, path)
        if body:
            title = connection.execute('SELECT title FROM source_versions WHERE id=?', (int(parts[1]),)).fetchone()[0]
            return title, CSS + '<article class="hr-ancillary">' + body + '</article>'
    return None

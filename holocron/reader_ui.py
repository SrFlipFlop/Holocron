"""Retained source reading and explicit owner review, without browser mutations."""
import difflib
import html
import json
from urllib.parse import urlencode, urlsplit

from . import duplicates, ratings, relationships
from . import activity, acquisition_policy, explanation_depth, discovery, kev, recovery, recovery_ui, review, social, source_links, source_versions, scheduling, workspace_queries
from .redaction import redact_text

CSS = ''


def esc(value):
    return html.escape(str(value), quote=True)


def _citation(c):
    if c['passage'] is None:
        return '<strong>Unsupported: passage missing</strong>'
    return (f'<a href="/sources/{c["version"]}#passage-{c["passage"]}">'
            f'Source version #{c["version"]}, passage #{c["passage"]}</a>')


def _coverage_explanation(coverage):
    if coverage == 'truncated':
        return (
            'Coverage: truncated (capped at the 40,000-character extraction limit). '
            'Partial analysis: summaries, takeaways, and claims cover only the retained first '
            '40,000 extracted characters; omitted text was not retained or analyzed.'
        )
    if coverage in ('excerpt', 'abstract-only'):
        return (
            f'Coverage: {coverage}. Partial analysis: explanations apply only to retained material, '
            'not the complete source.'
        )
    if coverage == 'full':
        return 'Coverage: full. Explanations apply only to retained material.'
    return f'Coverage: {coverage}. Explanations apply only to retained material.'


def _coverage_note(coverage, provenance=None, provenance_note=""):
    prefix = ""
    if provenance == source_versions.ARXIV_ABSTRACT_FALLBACK_PROVENANCE:
        prefix = (provenance_note.strip() or f"{source_versions.ARXIV_ABSTRACT_FALLBACK_LABEL}.") + " "
    if coverage == 'truncated':
        return (
            prefix + 'Truncated at the 40,000-character extraction limit. Partial analysis: '
            'explanations cover only the retained first 40,000 extracted characters.'
        )
    if coverage in ('excerpt', 'abstract-only'):
        return (
            prefix + f'Coverage: {coverage}. Partial analysis: explanations apply only to retained '
            'material, not the complete source.'
        )
    return prefix.strip()


def _analysis(connection, aid, version_id, coverage=None):
    analysis = connection.execute('SELECT brief_summary,detailed_summary,explanation_depth FROM analyses WHERE id=?', (aid,)).fetchone()
    brief, detailed, depth = analysis
    label = explanation_depth.reader_label(depth)
    body = f'<section class="wr-section" id="overview"><h2>Overview</h2>'
    body += f'<p class="wr-depth-pill">Requested explanation depth: {esc(label)}</p>'
    if coverage and coverage != 'full':
        body += f'<div class="wr-coverage-warning" role="note"><strong>Coverage boundary</strong> · {esc(_coverage_explanation(coverage))}</div>'
    elif coverage == 'full':
        body += f'<p class="wr-coverage-full">{esc(_coverage_explanation(coverage))}</p>'
    body += f'<h3>Brief summary</h3><p class="hr-brief">{esc(brief)}</p></section>'

    takeaway_rows = connection.execute('SELECT kind,text FROM takeaways WHERE analysis_id=? ORDER BY ordinal', (aid,)).fetchall()
    body += '<section class="wr-section" id="takeaways"><h2>Takeaways</h2>'
    if takeaway_rows:
        body += '<ol class="wr-takeaways">'
        for kind, text in takeaway_rows:
            norm_kind = (kind or 'claim').strip().lower()
            kind_cls = norm_kind if norm_kind in ('claim', 'interpretation', 'application') else 'claim'
            body += (
                f'<li class="wr-takeaway-item is-{kind_cls}">'
                f'<span class="wr-takeaway-kind is-{kind_cls}">{esc(kind)}</span>'
                f'{esc(text)}</li>'
            )
        body += '</ol>'
    else:
        body += '<p class="muted">No takeaways recorded for this analysis.</p>'
    body += '</section>'

    body += (
        '<section class="wr-section" id="detailed-explanation"><h2>Detailed explanation</h2>'
        f'<p class="wr-depth-pill">Depth: {esc(label)}</p>'
        '<details class="wr-detail-box" open data-details-key="detailed-summary">'
        '<summary>Detailed summary</summary>'
        f'<pre>{esc(detailed)}</pre></details></section>'
    )

    claim_rows = connection.execute(
        'SELECT c.text,c.supported,p.id,p.text FROM claims c LEFT JOIN passages p ON p.version_id=? '
        'AND p.ordinal=c.passage_ordinal WHERE c.analysis_id=? ORDER BY c.id',
        (version_id, aid),
    ).fetchall()
    body += '<section class="wr-section" id="claims-citations"><h2>Claims and source passages</h2>'
    if claim_rows:
        passage_order = {}
        evidence_entries = []
        claims_html = []
        for claim_idx, (text, supported, passage_id, passage) in enumerate(claim_rows, 1):
            claim_dom_id = f'claim-{claim_idx}'
            has_passage = passage_id is not None and bool((passage or '').strip())
            is_supported = bool(supported) and has_passage
            cite_html = ''
            if has_passage:
                if passage_id not in passage_order:
                    cite_num = len(evidence_entries) + 1
                    passage_order[passage_id] = (cite_num, claim_dom_id)
                    evidence_entries.append((cite_num, passage_id, passage, claim_dom_id))
                cite_num, _ = passage_order[passage_id]
                cite_html = (
                    f'<a class="wr-cite" href="#passage-{passage_id}" data-cite-return="{claim_dom_id}" '
                    f'aria-label="Jump to citation {cite_num}">[{cite_num}]</a> '
                    f'<a class="wr-claim-source-link" href="/sources/{version_id}#passage-{passage_id}">'
                    f'Source version #{version_id}, passage #{passage_id}</a>'
                )
            if is_supported:
                claims_html.append(
                    f'<li class="wr-claim-item" id="{claim_dom_id}">'
                    f'{esc(text)} {cite_html}</li>'
                )
            elif has_passage:
                claims_html.append(
                    f'<li class="wr-claim-item is-unsupported" id="{claim_dom_id}">'
                    f'{esc(text)} '
                    '<span class="wr-unsupported-badge" role="note">Unsupported</span> '
                    '<strong class="warning">Unsupported: marked unsupported</strong> '
                    f'{cite_html}</li>'
                )
            else:
                claims_html.append(
                    f'<li class="wr-claim-item is-unsupported" id="{claim_dom_id}">'
                    f'{esc(text)} '
                    '<span class="wr-unsupported-badge" role="note">Unsupported</span> '
                    '<strong class="warning">Unsupported: passage missing</strong></li>'
                )
        body += '<ol class="wr-claims-list">' + ''.join(claims_html) + '</ol>'
        if evidence_entries:
            body += '<h3 class="wr-evidence-heading">Evidence passages</h3><ol class="wr-evidence-list">'
            for cite_num, passage_id, passage, origin_claim_id in evidence_entries:
                body += (
                    f'<li class="wr-passage-card" id="passage-{passage_id}" data-passage-id="{passage_id}">'
                    '<div class="wr-passage-meta">'
                    f'<span class="wr-passage-num">[{cite_num}] Passage #{passage_id}</span>'
                    f'<a href="/sources/{version_id}#passage-{passage_id}">Inspect in source version #{version_id} ↗</a>'
                    '</div>'
                    f'<blockquote class="wr-passage-text">{esc(passage)}</blockquote>'
                    '<div class="wr-passage-actions">'
                    f'<a class="wr-return-claim" href="#{origin_claim_id}" data-return-claim="{origin_claim_id}">'
                    '↩ Return to claim</a>'
                    '</div></li>'
                )
            body += '</ol>'
    else:
        body += '<p class="muted">No claims extracted for this analysis.</p>'
    body += '</section>'
    return body


def _render_see_also(connection, item_id):
    """Render the Wiki Prism See Also section from relationships with Suggested/Supported badges."""
    mem_edges = relationships.memberships(connection, item_id=item_id)
    rev_edges = relationships.reviewed_links(connection, item_id=item_id)
    sug_edges = relationships.suggestions(connection, item_id)
    if not (mem_edges or rev_edges or sug_edges):
        return ''
    items_html = []
    for edge in mem_edges:
        topic = edge['topic']
        url = '/topics?' + urlencode({'name': topic})
        items_html.append(
            '<li class="wr-see-also-item">'
            '<div class="wr-see-also-head">'
            '<span class="wr-rel-badge is-topic">Topic</span>'
            f'<strong>Topic membership</strong> · <span class="muted">{esc(edge["origin"])}</span>'
            '</div>'
            f'<span>This source → <a href="{url}">{esc(topic)}</a></span></li>'
        )
    for edge in rev_edges:
        version_id, passage_id = edge['version_id'], edge['passage_id']
        page_url = f'/pages/{edge["page_id"]}/versions/{edge["page_version_id"]}'
        if passage_id:
            badge = '<span class="wr-rel-badge is-supported">Source-supported</span>'
            label = 'Source-supported claim'
            evidence = (
                f'<a href="/sources/{version_id}#passage-{passage_id}">'
                f'Version #{version_id}, passage #{passage_id} · {esc(edge["coverage"])}</a>'
                ' · Support has not been independently verified.'
            )
        else:
            badge = '<span class="wr-rel-badge is-unavailable">Citation</span>'
            label = 'Reviewed citation'
            evidence = f'Evidence unavailable for source version #{version_id}.'
        items_html.append(
            '<li class="wr-see-also-item">'
            f'<div class="wr-see-also-head">{badge}<strong>{label}</strong> · '
            f'<a href="{page_url}">Reviewed page: {esc(edge["title"])}</a></div>'
            f'<span>{esc(edge["claim"])}</span>'
            f'<small class="muted">{evidence}</small></li>'
        )
    for edge in sug_edges:
        items_html.append(
            '<li class="wr-see-also-item">'
            '<div class="wr-see-also-head">'
            '<span class="wr-rel-badge is-suggested">Suggested</span>'
            f'<strong>Suggested reading</strong> · <span class="muted">Shared topic: {esc(edge["topic"])}</span>'
            '</div>'
            f'<span>This source → <a href="/items/{edge["target_id"]}">{esc(edge["title"])}</a></span>'
            '<small class="muted">Shared membership alone implies no agreement.</small></li>'
        )
    return (
        '<section class="wr-section" id="see-also" aria-label="See also and relationships">'
        '<h2>See also</h2>'
        '<ul class="wr-see-also-list">' + ''.join(items_html) + '</ul></section>'
    )


def _toc_links_html(has_see_also, has_ratings):
    entries = [
        ('#overview', 'Overview'),
        ('#takeaways', 'Takeaways'),
        ('#detailed-explanation', 'Detailed Explanation'),
        ('#claims-citations', 'Claims & Citations'),
        ('#original-source', 'Original Source'),
    ]
    if has_see_also:
        entries.append(('#see-also', 'See Also'))
    entries.append(('#personal-note', 'Personal Note'))
    if has_ratings:
        entries.append(('#ratings', 'Ratings'))
    return '<ul class="wr-toc-list">' + ''.join(
        f'<li><a class="wr-toc-link" href="{href}">{esc(label)}</a></li>'
        for href, label in entries
    ) + '</ul>'


def _item_topic_label(connection, item_id, version_id):
    row = connection.execute(
        'SELECT topic FROM topic_memberships WHERE item_id=? ORDER BY topic LIMIT 1',
        (item_id,),
    ).fetchone()
    if row and row[0]:
        return row[0].strip()
    if version_id is not None:
        kp_row = connection.execute(
            'SELECT kp.topic FROM grouped_pages kp '
            'JOIN page_versions pv ON pv.id=(SELECT id FROM page_versions WHERE page_id=kp.id ORDER BY id DESC LIMIT 1) '
            "JOIN json_each(pv.citations) c WHERE json_extract(c.value,'$.version')=? "
            'ORDER BY pv.id DESC LIMIT 1',
            (version_id,),
        ).fetchone()
        if kp_row and kp_row[0]:
            return kp_row[0].strip()
    return ''


def _primary_source_suggestion(connection, analysis_id):
    """Return validated primary-source metadata dict for an analysis, or None."""
    if analysis_id is None:
        return None
    row = connection.execute('SELECT primary_source_json FROM analyses WHERE id=?', (analysis_id,)).fetchone()
    if not row or not row[0]:
        return None
    try:
        parsed = json.loads(row[0])
    except ValueError:
        return None
    if isinstance(parsed, dict) and parsed.get('url'):
        return parsed
    return None


def _reader(
    connection,
    item_id,
    analysis_id=None,
    *,
    smart_error=None,
    smart_form_values=None,
    smart_revision=None,
):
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
    active_rel = source_links.active_origin_relation(connection, item_id) if analysis_id is None else None
    linked_origins = source_links.linked_origins(connection, item_id) if analysis_id is None else []
    social_context = social.get_context(connection, item_id) if analysis_id is None else None
    origin_social = social.linked_contexts(connection, [o[0] for o in linked_origins]) if linked_origins else {}
    origin_rels = source_links.origin_relations(connection, [o[0] for o in linked_origins]) if linked_origins else {}
    live_item = analysis_id is None
    state = {'captured': 'Saved · Captured', 'preparing': 'Acquiring', 'waiting_for_inference': 'Waiting for inference',
             'analyzing': 'Analyzing', 'proposed': 'Analyzed', 'needs_owner_action': 'Blocked',
             'retry_at': 'Blocked · waiting to retry', 'resolved': 'Resolved · linked to direct source'}.get(item[1], item[1].title())

    latest_coverage = None
    latest_provenance = None
    latest_provenance_note = ''
    passages_rows = []
    char_count = 0
    if version:
        latest_coverage, latest_provenance, latest_provenance_note = connection.execute(
            'SELECT coverage, provenance, provenance_note FROM source_versions WHERE id=?', (version[0],)
        ).fetchone()
        passages_rows = connection.execute(
            'SELECT id,text FROM passages WHERE version_id=? ORDER BY ordinal',
            (version[0],),
        ).fetchall()
        char_count = sum(len(ptext or '') for _, ptext in passages_rows)
    read_time = workspace_queries.estimate_read_time(char_count)
    host = workspace_queries.extract_host(item[0])
    topic_label = _item_topic_label(connection, item_id, version[0] if version else None)
    depth_label = ''
    if aid:
        drow = connection.execute('SELECT explanation_depth FROM analyses WHERE id=?', (aid,)).fetchone()
        if drow:
            depth_label = explanation_depth.reader_label(drow[0])

    # Top utility bar above the 3-column layout
    status_pill_cls = (
        'ready' if item[1] == 'proposed'
        else 'blocked' if item[1] in ('needs_owner_action', 'retry_at')
        else 'neutral' if item[1] == 'resolved'
        else 'working'
    )
    top_bar = (
        '<div class="wr-bar">'
        '<div class="wr-bar-left">'
        '<a class="wr-back" href="/library">← Library</a>'
        f'<span class="pill {status_pill_cls}">{esc(state)}</span>'
        + (f'<span class="wr-bar-meta">{esc(read_time)} read</span>' if read_time and aid else '')
        + (f'<span class="wr-bar-meta">· {esc(host)}</span>' if host else '')
        + '</div>'
        '<div class="wr-bar-right">'
        + (f'<a class="btn ghost sm" href="/learn/sources/{item_id}">Learning progress</a>' if analysis_id is None else '')
        + (f'<a class="btn sm" href="{esc(item[0])}">Read original source ↗</a>' if acquisition_policy.is_download_url(item[0]) else '')
        + '</div></div>'
    )

    # Header block (grid-area: header, live region item-header)
    header_html = f'<header class="wr-header"{" data-live-region=\"item-header\"" if live_item else ""}>'
    header_html += f'<div class="hr-kicker">Source reader · {"Historical analysis" if analysis_id else "Retained source item"}</div>'
    header_html += f'<h1>{esc(title)}</h1>'
    if version:
        header_html += (
            f'<p class="hr-byline">{esc(version[2])} · {esc(version[3] or "Publication date not retained")}<br>'
            f'Observed {esc(version[4])} · <a href="/sources/{version[0]}">Retained source version #{version[0]}</a></p>'
        )
    if not acquisition_policy.is_download_url(item[0]):
        header_html += '<p class="hr-byline">Origin: Owner-supplied standalone text (no external URL)</p>'
    if analysis_id:
        header_html += f'<p><a href="/items/{item_id}">Current source item and capture history</a></p>'
    if analysis_id is None:
        for record in social.pasted_contexts(connection, item_id, linked_origins):
            related = record["related_id"]
            link = f'<a href="/items/{related}">Open related source item</a>' if related else ""
            header_html += (
                f'<details><summary>{esc(record["label"])}</summary>{link}'
                f'<p>{esc(record["title"])} · {esc(record["attribution"])} · '
                f'{esc(record["permalink"])}</p><blockquote>{esc(record["commentary"])}</blockquote>'
                '</details>'
            )
    if resolved_target:
        tid, ttitle, tstatus = resolved_target
        tstate = {'captured': 'Saved', 'preparing': 'Acquiring', 'waiting_for_inference': 'Waiting for inference',
                  'analyzing': 'Analyzing', 'proposed': 'Analyzed', 'needs_owner_action': 'Blocked',
                  'retry_at': 'Blocked · waiting to retry'}.get(tstatus, tstatus.replace('_', ' ').capitalize())
        if active_rel and active_rel[1] == 'duplicate_convergence':
            dup_conv = duplicates.convergence_for_secondary(connection, item_id)
            reason = dup_conv['reason'] if dup_conv else 'Merged duplicate'
            mode = dup_conv['mode'] if dup_conv else 'manual'
            header_html += (
                f'<div class="dup-banner" role="status">'
                f'<h2>Converged with #{tid}</h2>'
                f'<p>Converged ({esc(mode)}) with <a href="/items/{tid}">#{tid} {esc(ttitle)}</a> ({esc(tstate)}). '
                f'{esc(reason)}. Your original captures, versions, and personal notes remain retained here and on the primary item.</p>'
                f'<form class="dup-inline-form" method="post" action="/items/{item_id}/split">'
                f'<input type="hidden" name="return_to" value="/items/{item_id}">'
                '<button type="submit" class="btn sm">Undo / Split</button></form></div>'
            )
        else:
            undo_form = ''
            if active_rel and active_rel[1] == 'intermediary_source_resolution':
                undo_form = (
                    f'<form method="post" action="/items/{item_id}/undo-intermediary">'
                    '<button type="submit">Analyze this intermediary page separately</button></form>'
                )
            header_html += (
                f'<div class="hr-notice"><h2>Resolved to direct source</h2>'
                f'<p>This capture is linked to <a href="/items/{tid}">{esc(ttitle)}</a> ({esc(tstate)}). '
                'Your original encounter and personal notes remain retained here and on the linked source item.</p>'
                f'{undo_form}</div>'
            )
    if analysis_id is None:
        header_html += duplicates.render_item_banners(connection, item_id)
    header_html += '</header>'

    # Central reading column (grid-area: article)
    body = '<div data-live-region="item-content">' if live_item else ''
    if aid:
        body += _analysis(connection, aid, version[0], coverage=latest_coverage)
    elif not resolved_target and not (social_context and social_context['resolution_state'] == 'needs_selection'):
        body += '<section class="wr-section" id="overview"><h2>Overview</h2><div class="hr-notice"><h3>Waiting for analysis</h3><p>No summary or takeaways have been generated for this retained item.</p></div></section>'
        if latest_coverage and latest_coverage != 'full':
            body += f'<div class="wr-coverage-warning" role="note"><strong>Coverage boundary</strong> · {esc(_coverage_explanation(latest_coverage))}</div>'

    # Original Source & Discovery context section
    body += '<section class="wr-section" id="original-source"><h2>Original source</h2>'
    if version:
        origin_label = (
            'Origin: Owner-supplied source text · ' if latest_provenance == 'owner-supplied'
            else 'Origin: Accessible social post · ' if latest_provenance == 'fetched-social-post'
            else f'Origin: {esc(latest_provenance_note or source_versions.ARXIV_ABSTRACT_FALLBACK_LABEL)} · '
            if latest_provenance == source_versions.ARXIV_ABSTRACT_FALLBACK_PROVENANCE
            else ''
        )
        cov_cls = 'wr-coverage-warning' if latest_coverage and latest_coverage != 'full' else 'wr-coverage-full'
        body += f'<div class="{cov_cls}">{origin_label}{esc(_coverage_explanation(latest_coverage))}</div>'
        body += '<div class="wr-source-card">'
        body += (
            f'<p><strong>{esc(version[2])}</strong> · {esc(version[3] or "Publication date not retained")}<br>'
            f'<small class="muted">Observed {esc(version[4])} · '
            f'<a href="/sources/{version[0]}">Retained source version #{version[0]}</a></small></p>'
        )
        if acquisition_policy.is_download_url(item[0]):
            body += f'<p><a href="{esc(item[0])}">{esc(item[0])}</a></p>'
        body += '<details data-details-key="retained-content"><summary>Retained readable content</summary>'
        for pid, text in passages_rows:
            body += f'<p id="retained-passage-{pid}">{esc(text)} <a href="/sources/{version[0]}#passage-{pid}">Exact passage</a></p>'
        body += '</details></div>'
    else:
        body += '<div class="wr-source-card">'
        if acquisition_policy.is_download_url(item[0]):
            body += f'<p>Captured link: <a href="{esc(item[0])}">{esc(item[0])}</a></p>'
        else:
            body += '<p class="muted">Owner-supplied standalone text (no external URL).</p>'
        body += '</div>'

    if social_context and social_context['commentary'] and latest_provenance != 'fetched-social-post':
        is_intermediary_ctx = social_context.get('context_kind') == 'intermediary'
        if not is_intermediary_ctx or latest_provenance is None:
            cov_note = (
                ' Retained text is truncated at 40,000 characters.'
                if social_context.get('commentary_coverage') == 'truncated'
                else ''
            )
            if is_intermediary_ctx:
                site = social_context.get('platform') or 'intermediary page'
                body += (
                    f'<section class="wr-discovery-card"><h3>Discovery context · intermediary summary from {esc(site)}</h3>'
                    f'<p class="hr-byline">Attributed to the intermediary page; separate from underlying source claims.{cov_note}</p>'
                    f'<blockquote>{esc(social_context["commentary"])}</blockquote></section>'
                )
            else:
                who = (
                    f"{social_context['author']} on {social_context['platform']}"
                    if social_context['author']
                    else f"{social_context['platform']} post"
                )
                body += (
                    f'<section class="wr-discovery-card"><h3>Discovery post commentary · attributed to {esc(who)}</h3>'
                    f'<p class="hr-byline">Attributed to the social post; separate from underlying source claims.{cov_note}</p>'
                    f'<blockquote>{esc(social_context["commentary"])}</blockquote></section>'
                )
    if aid and analysis_id is None and not resolved_target:
        ps_info = _primary_source_suggestion(connection, aid)
        if ps_info:
            conf_label = str(ps_info.get('confidence') or 'medium').capitalize()
            body += (
                '<section id="primary-source-suggestion" class="wr-discovery-card" aria-label="Original source detected">'
                '<h3>Original source detected</h3>'
                f'<p>This page appears to summarize <a href="{esc(ps_info["url"])}">{esc(ps_info["url"])}</a> '
                f'(confidence: {esc(conf_label)}). {esc(ps_info.get("reason") or "")}</p>'
                f'<form method="post" action="/items/{item_id}/follow-primary-source">'
                '<button type="submit">Follow original source &amp; converge</button></form></section>'
            )
    body += '</section>'

    if live_item:
        body += '</div><div data-live-region="item-recovery">'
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
        is_intermediary = social_context.get('context_kind') == 'intermediary'
        standalone_form = ''
        if len((social_context.get('commentary') or '').strip()) >= 80:
            standalone_label = (
                'Keep &amp; analyze this page as standalone'
                if is_intermediary
                else 'Analyze this standalone post instead'
            )
            standalone_form = (
                f'<form method="post" action="/items/{item_id}/select-source">'
                '<input type="hidden" name="mode" value="standalone">'
                f'<button type="submit">{standalone_label}</button></form>'
            )
        intro_text = (
            'Multiple plausible original source links were found on this intermediary page. '
            'Choose one to acquire and analyze, or keep and analyze this page standalone.'
            if is_intermediary
            else 'Multiple plausible source links were found in this post. Choose one to acquire and analyze; '
                 'Holocron does not automatically crawl every linked page.'
        )
        body += (
            '<section id="select-source" class="hr-notice" aria-label="Choose underlying source">'
            '<h2>Choose underlying source</h2>'
            f'<p>{intro_text}</p>'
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
    job = connection.execute('SELECT status,last_error,id,retry_at,next_max_bytes FROM jobs WHERE item_id=?', (item_id,)).fetchone()
    if analysis_id is None and not resolved_target and job and job[4] is not None and job[0] in ('waiting', 'retry_at'):
        queued_limit = int(job[4])
        body += (
            '<div class="hr-notice"><strong>One-time larger download queued</strong> · '
            f'The next download attempt for this item only is approved up to {queued_limit:,} bytes (4 MiB). '
            'Ordinary limits apply to future attempts and other items; extracted text remains capped at '
            '40,000 characters.</div>'
        )
    if analysis_id is None and not resolved_target:
        host_approval = acquisition_policy.blocked_host_summary(connection, item_id)
        failure = recovery.explain_acquisition_failure(
            connection,
            item_id,
            item_row=(item[0], item[1]),
            job_row=(job[0], job[1], job[3]) if job else None,
            host_approval_override=host_approval,
        )
        draft = recovery.get_draft(connection, item_id)
        blocked = item[1] in ('needs_owner_action', 'retry_at') or bool(job and job[0] in ('needs_owner_action', 'retry_at'))
        unsupported = social.is_social_host(item[0])
        prominent = (
            bool(smart_error)
            or bool(draft)
            or bool(failure and failure['is_acquisition_failure'])
            or (unsupported and not aid and latest_provenance not in ('owner-supplied', 'fetched-social-post'))
        )
        if blocked and not failure['is_acquisition_failure'] and not (draft or smart_error):
            body += '<p>' + esc(workspace_queries.analysis_failure_summary(job[0] if job else None)) + '</p>'
        elif prominent or not aid or latest_provenance == 'owner-supplied':
            smart_card = recovery_ui.render_smart_unblock_card(
                connection,
                item_id,
                item_row=(item[0], item[1]),
                display_title=title,
                failure=failure,
                host_approval=host_approval,
                draft=draft,
                context='item',
                form_values=smart_form_values,
                error=smart_error,
                revision_override=smart_revision,
                include_script=True,
            )
            if prominent:
                body += smart_card
            else:
                body += f'<details class="hr-history" data-details-key="manual-recovery"><summary>Manual recovery: link direct source or paste text</summary>{smart_card}</details>'

    see_also_html = ''
    # Capture notes belong to the item; historical analyses intentionally retain their own source context.
    if analysis_id is None:
        body += '</div><section class="wr-section" id="personal-note"><div data-live-region="item-notes">'
        body += '<div class="wr-note-box"><span class="wr-local-badge">Local only · excluded from AI and search</span>'
        body += '<h2>Personal notes · yours</h2>'
        captures = connection.execute('SELECT original_url,note,provenance,captured_at FROM captures WHERE item_id=? ORDER BY id', (item_id,)).fetchall()
        notes: list[tuple[str, tuple[int, str] | None]] = [(note, None) for _, note, _, _ in captures if note]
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
        body += '</div>'
        if linked_origins:
            body += '<section class="wr-discovery-card"><h3>Discovery &amp; linked encounters</h3><ol>'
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
                origin_rel = origin_rels.get(origin_id)
                if origin_rel == 'duplicate_convergence':
                    origin_ver = connection.execute(
                        'SELECT title FROM source_versions WHERE item_id=? ORDER BY id DESC LIMIT 1',
                        (origin_id,),
                    ).fetchone()
                    origin_title = (origin_ver[0] if origin_ver else '') or origin_labels[origin_id]
                    body += (
                        f'<p><strong>Converged duplicate</strong> · {esc(origin_title)} '
                        f'· converged {esc(assoc_at)}<br>'
                        '<small>Retained as discovery context; all captures, versions, and personal notes are preserved.</small></p>'
                        f'<form class="dup-inline-form" method="post" action="/items/{origin_id}/split">'
                        f'<input type="hidden" name="return_to" value="/items/{item_id}">'
                        '<button type="submit" class="btn sm">Undo / Split</button></form>'
                    )
                elif ctx and ctx.get('context_kind') == 'intermediary':
                    site_label = ctx.get('platform') or origin_url
                    title_label = ctx.get('title') or link_label
                    body += (
                        f'<p><strong>Intermediary discovery context</strong> · {esc(title_label)} '
                        f'({esc(site_label)}) · observed {esc(ctx.get("observed_at") or assoc_at)}<br>'
                        '<small>Attributed to the intermediary page — separate from underlying source claims.</small></p>'
                    )
                    if ctx.get('commentary'):
                        body += f'<blockquote>{esc(ctx["commentary"])}</blockquote>'
                    if origin_rel == 'intermediary_source_resolution':
                        body += (
                            f'<form method="post" action="/items/{origin_id}/undo-intermediary">'
                            '<button type="submit">Analyze this intermediary page separately</button></form>'
                        )
                elif ctx and ctx['commentary']:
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
        body += '<details class="hr-history" data-details-key="capture-history"><summary>Capture history</summary><ol>'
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
        body += '</div>'
        # Keep the local note form outside data-live-region="item-notes" so #84 live updates never wipe unsaved edits.
        body += (
            f'<form class="wr-note-form" id="personal-note-form" method="post" action="/items/{item_id}/notes">'
            '<label for="personal-note-input">Add a personal note (stays on this device)</label>'
            '<textarea id="personal-note-input" name="note" maxlength="4096" rows="3" '
            'placeholder="Your own observation, question, or proposed application…"></textarea>'
            '<div class="wr-note-form-foot">'
            '<small class="muted">Never sent to inference and never included in /search.json.</small>'
            '<button class="btn sm" type="submit">Save note</button>'
            '</div></form></section>'
        )
        see_also_html = _render_see_also(connection, item_id)
        body += f'<div data-live-region="item-relationships">{see_also_html}</div>'
        body += f'<section class="wr-section" data-live-region="item-ratings">{ratings.render_section(connection, item_id)}</section>'

    # Right Sticky Infobox (grid-area: infobox, live region item-side)
    rating_summary = ratings.effective(connection, item_id) if analysis_id is None else None
    avg_display = (
        f'{rating_summary["average"]:.1f} / 5'
        if rating_summary and rating_summary['average'] is not None
        else 'Unrated'
    )
    info_rows = [('Status', state)]
    if topic_label:
        info_rows.append(('Topic', topic_label))
    if host:
        info_rows.append(('Source', host))
    if latest_coverage:
        info_rows.append(('Coverage', latest_coverage.replace('-', ' ').capitalize()))
    if char_count:
        info_rows.append(('Length', f'{read_time} ({char_count:,} chars)' if read_time else f'{char_count:,} chars'))
    if depth_label:
        info_rows.append(('Depth', depth_label))
    if version and version[3]:
        info_rows.append(('Published', version[3]))
    if version and version[4]:
        info_rows.append(('Observed', version[4][:10]))
    info_rows.append(('Captured', item[2][:10] if isinstance(item[2], str) else str(item[2])))
    if analysis_id is None:
        info_rows.append(('Rating', avg_display))

    side = '<div class="wr-infobox-title">Source Infobox</div>'
    side += '<dl class="wr-info-list">' + ''.join(
        f'<div class="wr-info-row"><dt>{esc(k)}</dt><dd>{esc(v)}</dd></div>'
        for k, v in info_rows
    ) + '</dl>'
    if analysis_id is None:
        side += ratings.render_infobox_ratings(connection, item_id)
    side += '<div class="wr-workbench">'
    side += f'<div class="hr-kicker">Your workbench</div><h3>Source item #{item_id}</h3>'
    side += f'<p class="wr-workbench-status">Status: {esc(state)} · Captured {esc(item[2])}</p>'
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
    side += f'<p><a class="btn sm learn-link" href="/learn/sources/{item_id}">Learning progress</a></p>'
    side += '<h3>Page proposals</h3>' + (''.join(f'<p><a href="/proposals/{pid}">Review proposal #{pid}</a> · {esc(pstate)}</p>' for pid, pstate in proposals) or '<p>No proposal is ready for review.</p>')
    side += '<details data-details-key="source-history"><summary>Source and analysis history</summary>'
    for vid, label, old_aid in connection.execute('SELECT v.id,v.title,a.id FROM source_versions v LEFT JOIN analyses a ON a.version_id=v.id WHERE v.item_id=? AND (? IS NULL OR v.id=?) ORDER BY v.id DESC', (item_id, version[0] if analysis_id else None, version[0] if analysis_id else None)):
        side += f'<p><a href="/sources/{vid}">Source version #{vid}: {esc(label)}</a>'
        if old_aid:
            side += f' · <a href="/analyses/{old_aid}">Analysis #{old_aid}</a>'
        side += '</p>'
    side += '</details>'
    if analysis_id is None and not resolved_target and latest_provenance != 'owner-supplied' and acquisition_policy.is_download_url(item[0]):
        side += f'<form method="post" action="/items/{item_id}/refresh"><button>Check source revision</button></form>'
    side += '</div>'

    toc_links = _toc_links_html(has_see_also=bool(see_also_html), has_ratings=(analysis_id is None))
    desktop_toc = f'<nav class="wr-toc" aria-label="Contents"><div class="wr-toc-title">Contents</div>{toc_links}</nav>'
    mob_toc = f'<details class="wr-mob-toc" data-details-key="reader-mob-toc"><summary>Contents</summary>{toc_links}</details>'
    side_attr = ' data-live-region="item-side"' if live_item else ''
    reader_script_tag = '<script src="/assets/workspace-reader.js" defer></script>'
    return (
        title,
        CSS
        + f'<div class="wr-shell" data-wr-reader>'
        + top_bar
        + f'<div class="hr-reader wr-grid">'
        + header_html
        + desktop_toc
        + mob_toc
        + f'<aside class="hr-side wr-infobox"{side_attr} aria-label="Source infobox and review">{side}</aside>'
        + f'<article class="hr-paper wr-article">{body}</article>'
        + '</div></div>'
        + reader_script_tag,
    )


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
    context = connection.execute('SELECT v.id,v.item_id,v.title,v.publisher,v.published_at,v.coverage FROM analyses a JOIN source_versions v ON v.id=a.version_id WHERE a.id=?', (aid,)).fetchone()
    vid, item_id, title, publisher, published, version_coverage = context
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
    if version_coverage:
        body += f'<p class="hr-notice">{esc(_coverage_explanation(version_coverage))}</p>'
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
    versions = connection.execute('SELECT v.id,v.body,v.citations,p.topic,v.created_at,v.human_edited,v.proposal_id,v.draft_id FROM page_versions v JOIN knowledge_pages p ON p.id=v.page_id WHERE p.id=? ORDER BY v.id DESC', (page_id,)).fetchall()
    version = next((v for v in versions if len(parts) == 2 or v[0] == int(parts[3])), None)
    if version is None:
        return None
    vid, text, raw_citations, topic, at, human_edited, proposal_id, draft_id = version
    citations = json.loads(raw_citations)
    notice = ('Retained citations are available for inspection. Semantic support has not been verified; citations do not establish source truth or support every sentence in this page.' if citations else
              'Insufficient evidence: No retained citations. Treat this page as an owner contribution, not a verified source claim.')
    body = f'<div class="hr-kicker">Knowledge page · Reviewed synthesis</div><h1>{esc(topic)}</h1><p class="hr-byline">Page version #{vid} · {esc(at)}</p><p class="hr-notice">{notice}</p><pre>{esc(text)}</pre><h2>Cited claims</h2>'
    for c in citations:
        body += f'<p>{esc(c["text"])} · {_citation(c)}</p>'
    side = '<div class="hr-kicker">Page history and evidence</div><h2>Read back the sources</h2>'
    if human_edited:
        side += '<p>Human edits are retained in this version. Later publication preserves prior corrections.</p>'
    if draft_id:
        for (decision,) in connection.execute("SELECT decision FROM draft_reviews WHERE draft_id=? ORDER BY id", (draft_id,)):
            side += f'<p>Draft #{draft_id} · {esc(decision)}</p>'
    else:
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
    body += duplicates.render_pending_section(connection, return_to='/review')
    if not rows:
        body += '<p>No proposals yet. Capture a source or promote a discovered item for analysis.</p><p><a href="/inbox">Open inbox</a></p>'
    for pid, topic, status, title, publisher in rows:
        body += f'<section class="hr-history"><span class="hr-type">{esc(status)}</span><h2><a href="/proposals/{pid}">{esc(topic)}</a></h2><p>{esc(title)} · {esc(publisher)}</p><a href="/proposals/{pid}">Review proposal #{pid}</a></section>'
    return 'Review proposals', CSS + '<article class="hr-paper hr-ancillary">' + body + '</article>'


_COVERAGE_LABELS = {
    'full': 'Full',
    'truncated': 'Truncated',
    'abstract-only': 'Abstract only',
    'excerpt': 'Excerpt',
}
_TAKEAWAY_LABELS = {
    'claim': 'Claim',
    'interpretation': 'Interpretation',
    'application': 'Application',
}


def _norm_text(value):
    return ' '.join((value or '').split()).casefold()


def reader_payload(connection, item_id):
    """Return a structured JSON-ready dict for the authenticated Slide-Over Reader."""
    item = connection.execute(
        'SELECT original_url,status,created_at FROM source_items WHERE id=?',
        (item_id,),
    ).fetchone()
    if not item:
        return None
    original_url, item_status, created_at = item
    job = connection.execute(
        'SELECT j.status,j.last_error,j.blocked_host,j.blocked_host_reason,'
        f'{workspace_queries.ANALYSIS_FAILURE_SQL},'
        'j.blocked_size_limit,j.blocked_size_declared,j.next_max_bytes,j.attempts '
        'FROM jobs j JOIN source_items i ON i.id=j.item_id WHERE j.item_id=?',
        (item_id,),
    ).fetchone()
    job_status = job[0] if job else None
    job_error = job[1] if job else ''
    blocked_host = job[2] if job else None
    blocked_host_reason = job[3] if job else None
    blocked_size_limit = job[5] if job else None
    blocked_size_declared = job[6] if job else None
    next_max_bytes = int(job[7]) if job and job[7] is not None else None
    job_attempts = int(job[8] or 0) if job else 0
    approval = acquisition_policy.blocked_host_summary(connection, item_id) if blocked_host else None
    blocked_host_approvable = approval is not None and approval["approvable"] is True
    larger_download = acquisition_policy.describe_size_limit_block(
        limit_bytes=blocked_size_limit,
        declared_bytes=blocked_size_declared,
        job_status=job_status,
        attempts=job_attempts,
        original_url=original_url,
        resolved=item_status == 'resolved',
        next_max_bytes=next_max_bytes,
    )

    version = connection.execute(
        'SELECT id,title,publisher,published_at,observed_at,coverage,provenance,provenance_note '
        'FROM source_versions WHERE item_id=? ORDER BY id DESC LIMIT 1',
        (item_id,),
    ).fetchone()
    title = version[1] if version else None
    if not title:
        disc = connection.execute(
            'SELECT title FROM discoveries WHERE item_id=? ORDER BY id DESC LIMIT 1',
            (item_id,),
        ).fetchone()
        title = (disc[0] if disc and disc[0] else original_url)

    resolved_target_row = source_links.resolved_target(connection, item_id)
    resolved_target = (
        {'id': resolved_target_row[0], 'title': resolved_target_row[1], 'url': f'/items/{resolved_target_row[0]}'}
        if resolved_target_row
        else None
    )
    linked_origins = source_links.linked_origins(connection, item_id)
    social_context = social.get_context(connection, item_id)
    draft_ids = recovery.draft_item_ids(connection, {item_id})
    has_recovery_draft = item_id in draft_ids
    needs_selection = bool(
        social_context
        and social_context['resolution_state'] == 'needs_selection'
        and social_context['candidates']
    )

    host = workspace_queries.extract_host(original_url)
    item_summary = {
        'id': item_id,
        'original_url': original_url,
        'host': host,
        'status': item_status,
        'job': job_status,
        'analysis_failure': bool(job and job[4]),
        'error': job_error,
        'blocked_host': blocked_host,
        'blocked_host_reason': blocked_host_reason,
        'blocked_host_approvable': blocked_host_approvable,
        'blocked_size_limit': blocked_size_limit,
        'blocked_size_declared': blocked_size_declared,
        'next_max_bytes': next_max_bytes,
        'resolved': item_status == 'resolved' or resolved_target is not None,
        'has_recovery_draft': has_recovery_draft,
        'needs_selection': needs_selection,
    }
    status_key, status_label = workspace_queries.card_status(item_summary)

    passages = []
    char_count = 0
    version_id = None
    publisher = ''
    published_at = None
    observed_at = None
    coverage = None
    coverage_label = ''
    provenance = None
    provenance_note = ''
    if version:
        version_id, _, publisher, published_at, observed_at, coverage, provenance, provenance_note = version
        coverage_label = _COVERAGE_LABELS.get(coverage, (coverage or '').replace('-', ' ').capitalize())
        for pid, ordinal, ptext in connection.execute(
            'SELECT id,ordinal,text FROM passages WHERE version_id=? ORDER BY ordinal',
            (version_id,),
        ):
            char_count += len(ptext or '')
            passages.append({
                'id': pid,
                'ordinal': ordinal,
                'text': ptext,
                'url': f'/sources/{version_id}#passage-{pid}',
            })

    read_time = workspace_queries.estimate_read_time(char_count)
    analysis = (
        connection.execute(
            'SELECT id,brief_summary,detailed_summary,explanation_depth FROM analyses WHERE version_id=?',
            (version_id,),
        ).fetchone()
        if version_id is not None
        else None
    )
    aid = analysis[0] if analysis else None
    brief_summary = ''
    detailed_summary = ''
    depth_label = ''
    takeaways = []
    claims = []
    topic = ''
    proposal_url = None

    if analysis:
        aid, brief_summary, detailed_summary, depth = analysis
        depth_label = explanation_depth.reader_label(depth)
        raw_claims = connection.execute(
            'SELECT c.text,p.id,p.text FROM claims c LEFT JOIN passages p ON p.version_id=? '
            'AND p.ordinal=c.passage_ordinal WHERE c.analysis_id=? ORDER BY c.id',
            (version_id, aid),
        ).fetchall()
        claim_passage_by_text = {}
        for ctext, pid, ptext in raw_claims:
            purl = f'/sources/{version_id}#passage-{pid}' if pid is not None else None
            claims.append({
                'text': ctext,
                'passage_id': pid,
                'passage_text': ptext,
                'passage_url': purl,
            })
            if ptext and _norm_text(ctext) not in claim_passage_by_text:
                claim_passage_by_text[_norm_text(ctext)] = (pid, ptext, purl)

        for kind, ttext in connection.execute(
            'SELECT kind,text FROM takeaways WHERE analysis_id=? ORDER BY ordinal',
            (aid,),
        ):
            norm_kind = (kind or 'claim').strip().lower()
            matched = claim_passage_by_text.get(_norm_text(ttext))
            takeaways.append({
                'kind': norm_kind,
                'kind_label': _TAKEAWAY_LABELS.get(norm_kind, norm_kind.capitalize()),
                'text': ttext,
                'passage_id': matched[0] if matched else None,
                'passage_text': matched[1] if matched else '',
                'passage_url': matched[2] if matched else None,
            })

        proposal = connection.execute(
            'SELECT p.id,p.topic '
            'FROM grouped_proposals p WHERE p.analysis_id=? ORDER BY p.id DESC LIMIT 1',
            (aid,),
        ).fetchone()
        if proposal:
            proposal_url = f'/proposals/{proposal[0]}'
            topic = (proposal[1] or '').strip()

    if not topic and version_id is not None:
        kp_row = connection.execute(
            'SELECT kp.topic FROM grouped_pages kp '
            'JOIN page_versions pv ON pv.id=(SELECT id FROM page_versions WHERE page_id=kp.id ORDER BY id DESC LIMIT 1) '
            "JOIN json_each(pv.citations) c WHERE json_extract(c.value,'$.version')=? "
            'ORDER BY pv.id DESC LIMIT 1',
            (version_id,),
        ).fetchone()
        if kp_row and kp_row[0]:
            topic = kp_row[0].strip()

    personal_notes = []
    for (note_text,) in connection.execute(
        "SELECT note FROM captures WHERE item_id=? AND note<>'' ORDER BY id",
        (item_id,),
    ):
        personal_notes.append({'text': note_text, 'origin_id': None, 'origin_label': None})
    discovery_contexts = []
    if linked_origins:
        origin_ids = [row[0] for row in linked_origins]
        origin_social = social.linked_contexts(connection, origin_ids)
        origin_rels = source_links.origin_relations(connection, origin_ids)
        for origin_id, origin_url, _assoc_note, assoc_at in linked_origins:
            ctx = origin_social.get(origin_id)
            if not ctx:
                continue
            discovery_contexts.append({
                'origin_id': origin_id,
                'origin_url': origin_url if acquisition_policy.is_download_url(origin_url) else '',
                'context_kind': ctx.get('context_kind') or 'social',
                'title': ctx.get('title') or '',
                'platform': ctx.get('platform') or '',
                'author': ctx.get('author') or '',
                'observed_at': ctx.get('observed_at') or assoc_at,
                'excerpt': ctx.get('commentary') or '',
                'undo_url': (
                    f'/items/{origin_id}/undo-intermediary'
                    if origin_rels.get(origin_id) == 'intermediary_source_resolution'
                    else None
                ),
            })
        for origin_id, onote, label in connection.execute(
            "SELECT c.item_id, c.note, COALESCE(NULLIF(i.original_url, ''), "
            "(SELECT title FROM source_versions WHERE item_id=c.item_id ORDER BY id DESC LIMIT 1)) "
            "FROM captures c JOIN source_items i ON i.id=c.item_id "
            "JOIN json_each(?) origins ON origins.value=c.item_id "
            "WHERE c.note<>'' ORDER BY origins.key, c.id",
            (json.dumps(origin_ids),),
        ):
            personal_notes.append({
                'text': onote, 'origin_id': origin_id, 'origin_label': label or f'Source item #{origin_id}',
            })
    active_rel = source_links.active_origin_relation(connection, item_id)
    undo_intermediary_url = (
        f'/items/{item_id}/undo-intermediary'
        if active_rel and active_rel[1] == 'intermediary_source_resolution'
        else None
    )
    primary_source_suggestion = None
    if aid is not None and resolved_target is None:
        parsed_ps = _primary_source_suggestion(connection, aid)
        if parsed_ps:
            primary_source_suggestion = {
                'url': parsed_ps['url'],
                'confidence': parsed_ps.get('confidence') or 'medium',
                'reason': parsed_ps.get('reason') or '',
                'follow_url': f'/items/{item_id}/follow-primary-source',
            }

    return {
        'id': item_id,
        'item_url': f'/items/{item_id}',
        'recover_url': f'/items/{item_id}/recover',
        'status': status_key,
        'status_label': status_label,
        'title': title,
        'original_url': original_url if acquisition_policy.is_download_url(original_url) else '',
        'host': host,
        'publisher': publisher,
        'published_at': published_at,
        'observed_at': observed_at,
        'created_at': created_at,
        'read_time': read_time,
        'topic': topic,
        'topic_url': ('/topics?' + urlencode({'name': topic})) if topic else None,
        'version_id': version_id,
        'version_url': f'/sources/{version_id}' if version_id is not None else None,
        'coverage': coverage,
        'coverage_label': coverage_label,
        'is_partial': bool(coverage and coverage != 'full'),
        'coverage_note': _coverage_note(coverage, provenance=provenance, provenance_note=provenance_note),
        'provenance': provenance,
        'explanation_depth': depth_label,
        'brief_summary': brief_summary,
        'detailed_summary': detailed_summary,
        'takeaways': takeaways,
        'claims': claims,
        'passages': passages,
        'pasted_posts': social.pasted_contexts(connection, item_id, linked_origins),
        'discovery_contexts': discovery_contexts,
        'primary_source_suggestion': primary_source_suggestion,
        'undo_intermediary_url': undo_intermediary_url,
        'personal_notes': personal_notes,
        'proposal_url': proposal_url,
        'larger_download': larger_download if status_key == 'blocked' else None,
        'queued_larger_download_bytes': next_max_bytes if job_status in ('waiting', 'retry_at') else None,
        'approvable_host': approval['host'] if status_key == 'blocked' and approval and blocked_host_approvable else None,
        'blocker_summary': redact_text(workspace_queries.plain_blocker(item_summary)) if status_key == 'blocked' else '',
        'working_summary': workspace_queries.working_summary(item_summary) if status_key in ('working', 'analysis', 'discovered') else '',
        'has_recovery_draft': has_recovery_draft,
        'resolved_target': resolved_target,
        'duplicate_candidates': duplicates.pending_for_item(connection, item_id),
        'duplicate_convergence': duplicates.convergence_for_secondary(connection, item_id),
    }

def render_item(
    connection,
    item_id,
    *,
    analysis_id=None,
    smart_error=None,
    smart_form_values=None,
    smart_revision=None,
):
    """Render one source item reader view, optionally preserving smart unblock errors/inputs."""
    return _reader(
        connection,
        item_id,
        analysis_id=analysis_id,
        smart_error=smart_error,
        smart_form_values=smart_form_values,
        smart_revision=smart_revision,
    )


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

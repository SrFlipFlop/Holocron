"""Read-only workspace over retained source items and reviewed knowledge."""
import html
import json
from pathlib import Path
from functools import lru_cache
from urllib.parse import parse_qs, urlencode, urlsplit

from . import social, scheduling
from .redaction import redact_text
from .pagination import PAGE_SIZE, page_number, navigation
from .workspace_queries import (
    shell_summary,
    source_items,
    matching_source_ids,
    matching_page_ids,
    card_status as _card_status,
    plain_blocker as _plain_blocker,
    working_summary as _working_summary,
)


def _esc(value):
    return html.escape(str(value), quote=True)


@lru_cache(maxsize=1)
def _stylesheet():
    return Path(__file__).with_name("workspace.css").read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def shell_script():
    return Path(__file__).with_name("workspace_shell.js").read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def reader_script():
    return Path(__file__).with_name("workspace_reader.js").read_text(encoding="utf-8")


_ICONS = {
    'home': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<path d="M3 10.5L12 3l9 7.5"/><path d="M5 9.5V20h14V9.5"/></svg>'
    ),
    'library': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/>'
        '<path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>'
    ),
    'sources': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<path d="M4 11a9 9 0 0 1 9 9"/><path d="M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1.5"/></svg>'
    ),
    'engine': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 '
        '1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 '
        '0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 '
        '0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 '
        '1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 '
        '1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09c-.66 0-1.25.4-1.51 1z"/></svg>'
    ),
}


def _holocron_mark(spinning=False):
    cls = 'holo-mark spin' if spinning else 'holo-mark'
    return (
        f'<span class="{cls}" aria-hidden="true">'
        '<svg width="24" height="24" viewBox="0 0 24 24" fill="none">'
        '<g class="hm-outer"><polygon points="12,2 21,7 21,17 12,22 3,17 3,7" '
        'stroke="#4cc9f0" stroke-width="1.5" fill="rgba(76,201,240,0.08)"/></g>'
        '<polygon points="12,6.5 17,9.5 17,14.5 12,17.5 7,14.5 7,9.5" '
        'stroke="#e6b84c" stroke-width="1.2" fill="rgba(230,184,76,0.08)"/>'
        '<circle cx="12" cy="12" r="2" fill="#4cc9f0"/></svg></span>'
    )


def _empty_shell():
    return {
        'total_items': 0,
        'blocked_count': 0,
        'ready_count': 0,
        'working_count': 0,
        'waiting_count': 0,
        'running_count': 0,
        'sources_count': 0,
        'topics': [],
        'analysis_enabled': False,
        'workload_cap': None,
        'admitted_24h': 0,
        'has_pause': False,
        'status_filter': '',
        'topic_filter': '',
        'search_query': '',
    }


def shell_context(connection, path=''):
    """Build bounded navigation, filter, and engine context for workspace.page."""
    data = shell_summary(connection)
    location = urlsplit(path) if path else urlsplit('/')
    fields = parse_qs(location.query)
    status_filter = fields.get('status', [''])[0].strip() if location.path == '/' else ''
    if status_filter not in ('blocked', 'ready', 'working'):
        status_filter = ''
    topic_filter = fields.get('topic', [''])[0].strip() if location.path == '/' else ''
    search_query = fields.get('q', [''])[0].strip() if location.path in ('/library', '/search') else ''
    data.update(
        status_filter=status_filter,
        topic_filter=topic_filter,
        search_query=search_query,
    )
    return data


def _current_attr(is_active):
    return ' aria-current="page"' if is_active else ''


def page(title, body, active='', *, shell=None, include_script=True, include_reader=None):
    """Wrap server-rendered content in the responsive dark Holocron workspace shell."""
    active = active or {
        'Home': '/',
        'Knowledge map': '/',
        'Source inbox': '/inbox',
        'Knowledge library': '/library',
        'Sources': '/sources',
        'Work backlog': '/backlog',
        'Processing & usage': '/backlog',
        'Review proposals': '/review',
        'Settings': '/settings',
    }.get(title, '')
    ctx = {**_empty_shell(), **(shell or {})}
    status_filter = ctx['status_filter']
    topic_filter = ctx['topic_filter']
    search_query = ctx['search_query']
    css = _stylesheet()

    # Engine live state
    is_live = bool(ctx['analysis_enabled'] and not ctx['has_pause'])
    dot_cls = 'working' if is_live else 'paused'
    engine_label = 'Engine running' if is_live else ('Engine paused · alert' if ctx['has_pause'] else 'Engine paused')
    if is_live:
        mob_status = f"{ctx['running_count']} working" if ctx['running_count'] else (
            f"{ctx['waiting_count']} queued" if ctx['waiting_count'] else 'Live'
        )
    else:
        mob_status = 'Alert' if ctx['has_pause'] else 'Paused'
    if ctx['workload_cap']:
        usage_line = f"{ctx['admitted_24h']}/{ctx['workload_cap']} today"
    elif ctx['admitted_24h']:
        usage_line = f"{ctx['admitted_24h']} today"
    elif ctx['waiting_count']:
        usage_line = f"{ctx['waiting_count']} queued"
    else:
        usage_line = 'Idle'

    home_active = active == '/' and not status_filter and not topic_filter
    lib_active = active == '/library'
    src_active = active == '/sources'
    eng_active = active == '/backlog'
    blocked_count = ctx['blocked_count']
    blocked_badge = (
        f'<span class="pill blocked side-count">{blocked_count}</span>'
        if blocked_count else '<span class="muted side-count">0</span>'
    )
    topics_html = ''.join(
        f'<a class="side-btn{" active" if topic_filter == tname else ""}" '
        f'href="{_esc("/?" + urlencode({"topic": tname}))}"{_current_attr(topic_filter == tname)} '
        f'title="{_esc(tname)}">'
        f'<span class="side-topic-name">{_esc(tname)}</span>'
        f'<span class="muted">{tcount}</span></a>'
        for tname, tcount in ctx['topics']
    ) or '<p class="muted side-empty">No topics yet</p>'

    sidebar = (
        '<aside class="sidebar desktop-only" aria-label="Workspace">'
        '<div class="brand-row">'
        f'<a class="brand-link" href="/">{_holocron_mark(is_live and bool(ctx["running_count"] or ctx["waiting_count"]))}'
        '<span class="brand-name side-label">Holocron</span></a>'
        '<button class="collapse-btn" id="sidebar-toggle" type="button" '
        'aria-expanded="true" aria-label="Minimize sidebar" title="Minimize sidebar ([)">«</button>'
        '</div>'
        '<nav class="side-nav" aria-label="Primary">'
        f'<a class="side-btn{" active" if home_active else ""}" href="/"{_current_attr(home_active)} title="Home">'
        f'<span class="side-btn-left">{_ICONS["home"]}<span class="side-label">Home</span></span>'
        f'<span class="muted side-count">{ctx["total_items"]}</span></a>'
        f'<a class="side-btn{" active" if lib_active else ""}" href="/library"{_current_attr(lib_active)} title="Library">'
        f'<span class="side-btn-left">{_ICONS["library"]}<span class="side-label">Library</span></span>'
        f'<span class="muted side-count">{ctx["ready_count"]}</span></a>'
        f'<a class="side-btn{" active" if src_active else ""}" href="/sources"{_current_attr(src_active)} title="Sources">'
        f'<span class="side-btn-left">{_ICONS["sources"]}<span class="side-label">Sources</span></span>'
        f'<span class="muted side-count">{ctx["sources_count"]}</span></a>'
        '<div class="side-group">Status</div>'
        f'<a class="side-btn{" active" if status_filter == "blocked" else ""}" '
        f'href="/?status=blocked"{_current_attr(status_filter == "blocked")} title="Needs 5s fix ({blocked_count})">'
        '<span class="side-btn-left"><span class="dot blocked" aria-hidden="true"></span>'
        f'<span class="side-label">Needs 5s fix</span></span>{blocked_badge}</a>'
        f'<a class="side-btn{" active" if status_filter == "ready" else ""}" '
        f'href="/?status=ready"{_current_attr(status_filter == "ready")} title="Ready ({ctx["ready_count"]})">'
        '<span class="side-btn-left"><span class="dot ready" aria-hidden="true"></span>'
        f'<span class="side-label">Ready</span></span><span class="muted side-count">{ctx["ready_count"]}</span></a>'
        f'<a class="side-btn{" active" if status_filter == "working" else ""}" '
        f'href="/?status=working"{_current_attr(status_filter == "working")} title="Working ({ctx["working_count"]})">'
        '<span class="side-btn-left"><span class="dot working" aria-hidden="true"></span>'
        f'<span class="side-label">Working</span></span><span class="muted side-count">{ctx["working_count"]}</span></a>'
        '<div class="side-group">Topics</div>'
        f'<div class="side-topics">{topics_html}</div>'
        '</nav>'
        f'<a class="engine-card{" active" if eng_active else ""}" href="/backlog"{_current_attr(eng_active)} '
        f'title="Engine &amp; Settings ({_esc(usage_line)})">'
        f'<span class="engine-rail-icon">{_ICONS["engine"]}<span class="dot {dot_cls}" aria-hidden="true"></span></span>'
        f'<span class="engine-text"><span class="engine-title"><span class="dot {dot_cls}" aria-hidden="true"></span>'
        f'{_esc(engine_label)}</span>'
        f'<span class="muted engine-sub">{_esc(usage_line)} · Queue &amp; activity →</span></span></a>'
        '</aside>'
    )

    mob_header = (
        '<header class="mob-header mobile-only">'
        f'<div class="mob-header-left">{_holocron_mark(is_live and bool(ctx["running_count"]))}'
        f'<strong class="mob-header-title">{_esc(title)}</strong></div>'
        f'<a class="btn sm mob-status-pill" href="/backlog">'
        f'<span class="dot {dot_cls}" aria-hidden="true"></span><span>{_esc(mob_status)}</span></a>'
        '</header>'
    )

    drop_header = (
        '<header class="drop-header desktop-only">'
        '<div class="drop-bar">'
        '<span class="drop-plus" aria-hidden="true">+</span>'
        '<form method="post" action="/capture">'
        '<label class="visually-hidden" for="drop-url">Drop a URL or multiline batch</label>'
        '<textarea id="drop-url" class="drop-input" name="url" rows="1" required '
        'placeholder="Drop a URL (article, paper, LinkedIn, X) and hit Enter — Holocron handles the rest…"></textarea>'
        '<button class="btn primary sm" type="submit">Send</button>'
        '</form></div>'
        '<div class="search-box">'
        '<form method="get" action="/library" role="search">'
        '<label class="visually-hidden" for="global-search">Search knowledge</label>'
        f'<input id="global-search" type="search" name="q" value="{_esc(search_query)}" placeholder="Filter or search…">'
        '</form></div>'
        '</header>'
    )

    mob_nav = (
        '<a class="mob-fab mobile-only" id="mob-capture-fab" href="/inbox#url" role="button" '
        'aria-label="Capture URL or batch" aria-controls="capture-sheet" aria-expanded="false">+</a>'
        '<nav class="mob-tabbar mobile-only" aria-label="Mobile navigation">'
        f'<a class="{"active" if active == "/" else ""}" href="/"{_current_attr(active == "/")}>'
        f'{_ICONS["home"]}<span>Home</span>'
        f'{("<span class=\"mb-badge\" aria-hidden=\"true\"></span>" if blocked_count else "")}</a>'
        f'<a class="{"active" if lib_active else ""}" href="/library"{_current_attr(lib_active)}>'
        f'{_ICONS["library"]}<span>Library</span></a>'
        f'<a class="{"active" if src_active else ""}" href="/sources"{_current_attr(src_active)}>'
        f'{_ICONS["sources"]}<span>Sources</span></a>'
        f'<a class="{"active" if eng_active else ""}" href="/backlog"{_current_attr(eng_active)}>'
        f'{_ICONS["engine"]}<span>Engine</span></a>'
        '</nav>'
    )

    capture_sheet = (
        '<div class="overlay capture-sheet-overlay" id="capture-sheet" hidden '
        'role="dialog" aria-modal="true" aria-labelledby="capture-sheet-title">'
        '<div class="modal-card">'
        '<div class="modal-head"><div>'
        '<h3 id="capture-sheet-title">Send to Holocron</h3>'
        '<div class="muted">Paste URL(s) or a batch — saved durably in your archive</div></div>'
        '<button type="button" class="btn ghost sm" data-close-capture aria-label="Close capture sheet">✕</button>'
        '</div>'
        '<form method="post" action="/capture">'
        '<label class="visually-hidden" for="mobile-capture-url">Public URL or multiline batch</label>'
        '<textarea class="field-input sheet-textarea" id="mobile-capture-url" name="url" rows="4" required '
        'placeholder="https://arxiv.org/html/…&#10;https://lnkd.in/p/…"></textarea>'
        '<label class="visually-hidden" for="mobile-capture-note">Private note</label>'
        '<input class="field-input" id="mobile-capture-note" name="note" type="text" maxlength="4096" '
        'placeholder="Optional private note (never sent to AI)…">'
        '<div class="modal-actions">'
        '<button type="button" class="btn ghost" data-close-capture>Cancel</button>'
        '<button type="submit" class="btn primary">Send</button>'
        '</div></form></div></div>'
    )

    use_reader = bool(include_script and ((active in ('/', '/library')) if include_reader is None else include_reader))
    reader_overlay = (
        '<div class="overlay right reader-overlay" id="reader-overlay" hidden '
        'role="dialog" aria-modal="true" aria-labelledby="reader-title">'
        '<aside class="sheet-panel reader-sheet" id="reader-sheet">'
        '<div class="sheet-resizer" id="sheet-resizer" role="separator" aria-orientation="vertical" '
        'tabindex="0" aria-label="Resize reader panel" '
        'title="Drag to resize reader (double-click to reset)"></div>'
        '<div class="reader-topbar">'
        '<button type="button" class="btn ghost sm" data-close-reader>← Back</button>'
        '<div class="reader-topbar-right">'
        '<span class="muted reader-resize-hint">Drag left edge to resize</span>'
        '<a class="btn ghost sm" id="reader-full-link" href="/">Full page ↗</a>'
        '<button type="button" class="btn sm" data-close-reader aria-label="Close reader">✕</button>'
        '</div></div>'
        '<div id="reader-body"></div>'
        '</aside></div>'
        if use_reader
        else ''
    )
    script_tag = '<script src="/assets/workspace-shell.js" defer></script>' if include_script else ''
    if use_reader:
        script_tag += '<script src="/assets/workspace-reader.js" defer></script>'
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">'
        f'<title>{_esc(title)} · Holocron</title><style>{css}</style></head><body>'
        '<a class="skip-link" href="#content">Skip to content</a>'
        f'<div class="app-layout" id="app-layout">{sidebar}'
        f'<div class="main-area">{mob_header}{drop_header}'
        f'<main id="content" class="content-pad">{body}</main></div></div>'
        f'{mob_nav}{capture_sheet}{reader_overlay}{script_tag}</body></html>'
    )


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


def _short_date(iso_value):
    if not iso_value or not isinstance(iso_value, str):
        return ''
    return iso_value[:10] if len(iso_value) >= 10 and iso_value[4:5] == '-' and iso_value[7:8] == '-' else iso_value


def _card_meta(item, status_key):
    parts = []
    if status_key == 'ready' and item.get('read_time'):
        parts.append(f"{item['read_time']} read")
    captured = _short_date(item.get('created_at'))
    if captured:
        parts.append(captured)
    return ' · '.join(parts)


def _bento_grid(items, *, show_takeaway_counts=True):
    if not items:
        return (
            '<div class="empty"><h3>No source items yet.</h3>'
            '<p>Drop a public link above or register a source to begin collecting.</p></div>'
        )
    cards = []
    for item in items:
        status_key, status_label = _card_status(item)
        host = item.get('host') or ''
        topic = item.get('topic') or ''
        meta = _card_meta(item, status_key)
        item_id = item['id']
        if status_key == 'blocked':
            body_text = _plain_blocker(item)
            foot_right = 'Open to unblock →'
        elif status_key == 'working':
            body_text = _working_summary(item)
            foot_right = 'Inspect →'
        elif status_key == 'resolved':
            if item.get('resolved_target'):
                _, ttitle = item['resolved_target']
                body_text = f'Linked to direct source: {ttitle}'
            else:
                body_text = 'Linked to a direct source item.'
            foot_right = 'View →'
        else:
            body_text = item.get('brief_summary') or 'Retained source ready to read.'
            tk = item.get('takeaway_count')
            if show_takeaway_counts and tk is not None:
                foot_right = f'{tk} {"takeaway" if tk == 1 else "takeaways"}'
            elif item.get('coverage'):
                foot_right = item['coverage'].replace('-', ' ').capitalize()
            else:
                foot_right = 'Read →'

        topic_html = f'<span class="pill neutral bento-topic">{_esc(topic)}</span>' if topic else ''
        meta_html = f'<span class="muted bento-meta">{_esc(meta)}</span>' if meta else ''
        host_html = f'<span class="bento-host">{_esc(host)}</span>' if host else ''
        card_cls = f'bento-card {status_key}'
        cards.append(
            f'<article class="{card_cls}" data-item-id="{item_id}">'
            '<div class="bento-head">'
            '<div class="bento-badges">'
            f'<span class="pill {status_key}"><span class="dot {status_key}" aria-hidden="true"></span>{_esc(status_label)}</span>'
            f'{topic_html}'
            '</div>'
            f'{meta_html}'
            '</div>'
            f'<h3 class="bento-title"><a class="bento-title-link" href="/items/{item_id}" data-open-reader="{item_id}">{_esc(item["title"])}</a></h3>'
            f'<p class="bento-body">{_esc(body_text)}</p>'
            f'<div class="bento-foot">{host_html}<span class="bento-foot-right">{_esc(foot_right)}</span></div>'
            '</article>'
        )
    return '<div class="bento-grid">' + ''.join(cards) + '</div>'


def _items(connection, **kwargs):
    return source_items(connection, **kwargs)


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
            issue = redact_text(item['error'])
            if issue:
                body += f'<p class="warning">Worker issue: {_esc(issue)}</p>'
        if item.get('resolved_target'):
            tid, ttitle = item['resolved_target']
            body += f'<p class="meta">Resolved to direct source: <a href="/items/{tid}">{_esc(ttitle)}</a></p>'
        else:
            blocked = item['status'] in ('needs_owner_action', 'retry_at') or item['job'] in ('needs_owner_action', 'retry_at')
            unsupported_social = social.is_social_host(item.get('original_url')) and item['status'] != 'proposed'
            has_draft = bool(item.get('has_recovery_draft'))
            guide_link = (
                f'<a href="/items/{item["id"]}/recover">Continue recovery draft</a>'
                if has_draft
                else f'<a href="/items/{item["id"]}/recover">Guided recovery</a>'
            )
            if item.get('needs_selection'):
                body += (f'<p class="meta">Action needed: '
                         f'<a href="/items/{item["id"]}#select-source">Choose underlying source link</a> · '
                         f'{guide_link} · '
                         f'<a href="/items/{item["id"]}#recover-link">Add direct source link</a> · '
                         f'<a href="/items/{item["id"]}#recover-text">Paste source text</a></p>')
            elif has_draft or blocked or unsupported_social:
                body += (f'<p class="meta">Recovery actions: '
                         f'{guide_link} · '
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


def _pages(connection, *, page_ids=None, limit=None, offset=0):
    where, params = "", []
    if page_ids is not None:
        if not page_ids:
            return []
        where = " WHERE p.id IN (" + ",".join("?" for _ in page_ids) + ")"
        params.extend(page_ids)
    tail = " ORDER BY p.topic"
    if limit is not None:
        tail += " LIMIT ? OFFSET ?"
        params.extend((limit, offset))
    return [dict(id=pid, topic=topic, body=body, citations=json.loads(citations), at=at)
            for pid, topic, body, citations, at in connection.execute(
                'SELECT p.id,p.topic,v.body,v.citations,v.created_at FROM knowledge_pages p JOIN page_versions v '
                'ON v.id=(SELECT id FROM page_versions WHERE page_id=p.id ORDER BY id DESC LIMIT 1)' + where + tail, params)]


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
    fields = parse_qs(location.query)
    current_page = page_number(fields)
    query = fields.get('q', [''])[0].strip()
    status_filter = fields.get('status', [''])[0].strip() if location.path == '/' else ''
    if status_filter not in ('blocked', 'ready', 'working'):
        status_filter = ''
    topic_filter = fields.get('topic', [''])[0].strip() if location.path == '/' else ''
    bounded = location.path in ('/', '/inbox', '/library', '/search')
    start = (current_page - 1) * PAGE_SIZE
    matching = matching_source_ids(connection, query, limit=PAGE_SIZE + 1, offset=start) if query and location.path in ('/library', '/search') else None
    library = location.path in ('/library', '/search')
    page_ids = matching_page_ids(connection, query, limit=PAGE_SIZE + 1, offset=start) if library and query else None
    proposals = [] if bounded and location.path != '/' else _proposals(connection)
    pages = _pages(connection, page_ids=page_ids, limit=PAGE_SIZE + 1 if library else None,
                   offset=start if library and page_ids is None else 0) if location.path != '/inbox' else []
    has_more_pages = library and len(pages) > PAGE_SIZE
    if library:
        pages = pages[:PAGE_SIZE]
    is_home = location.path == '/'
    items = _items(
        connection,
        item_ids=matching,
        status_filter=status_filter or None,
        topic_filter=topic_filter or None,
        limit=PAGE_SIZE + 1 if bounded else None,
        offset=start if bounded and matching is None else 0,
        include_card_metadata=(is_home or library),
        include_takeaway_counts=(is_home or (library and bool(query))),
    )
    has_more_sources = len(items) > PAGE_SIZE if bounded else False
    if bounded:
        items = items[:PAGE_SIZE]
    if location.path == '/topics':
        name = fields.get('name', [''])[0].strip()
        if name:
            return _topic(connection, name, proposals, pages, items)
        return 'Topic index', '<p class="eyebrow">CONNECTED BY SUBJECT</p><h1>Topic index</h1>' + _topic_cards(proposals, pages)
    if location.path in ('/library', '/search'):
        query = fields.get('q', [''])[0].strip()
        selected = list(pages)
        source_results = list(items)
        search = ('<form method="get" action="/library" class="library-search">'
                  '<label for="library-query">Topic, source title, retained explanation, claim, or personal note</label>'
                  f'<input id="library-query" type="search" name="q" value="{_esc(query)}">'
                  '<button type="submit">Search library</button></form>')
        has_next = has_more_sources or has_more_pages
        pager = navigation(location.path, fields, current_page, has_next)
        results = (_page_cards(selected) if selected or not query else
                   '<div class="empty"><h3>No matching knowledge pages.</h3>'
                   '<p>No published pages found. Try a topic, source title, or words from a personal note.</p><a href="/library">Show all pages</a></div>')
        results = (
            '<h2>Source library</h2><p>Retained sources and explanations; no page publication required.</p>'
            + _bento_grid(source_results, show_takeaway_counts=bool(query))
            + '<h2>Knowledge pages</h2>' + results
        )
        return 'Knowledge library', ('<p class="eyebrow">SOURCES AND REVIEWED KNOWLEDGE</p><h1>Your library</h1>'
                                     '<p class="lead">Sources, retained explanations and reviewed knowledge, organized by topic.</p>'
                                     + search + results + pager)
    if location.path in ("/", "/inbox"):
        pager = navigation(location.path, fields, current_page, has_more_sources)
    else:
        pager = ""
    snapshot = scheduling.load_snapshot(connection)
    if not is_home:
        for item in items:
            if item['job_id'] is not None:
                item['eligibility'] = scheduling.description(connection, item['job_id'], snapshot=snapshot,
                                                            job_row=item['job_row'], resolved=item['resolved'])
    waiting = connection.execute("SELECT COUNT(*) FROM jobs WHERE status='waiting'").fetchone()[0]
    if is_home:
        counts = shell_summary(connection)
        heading = (
            topic_filter if topic_filter else
            {'blocked': 'Needs 5s fix', 'ready': 'Ready to read', 'working': 'Working in background'}.get(
                status_filter, 'Your archive'
            )
        )
        clear_links = ''
        if topic_filter:
            clear_links = (
                f' <a class="btn ghost sm" href="/">Clear</a>'
                f' <a class="btn ghost sm" href="{_esc(_topic_url(topic_filter))}">Topic index →</a>'
            )
        elif status_filter:
            clear_links = ' <a class="btn ghost sm" href="/">Clear</a>'
        mob_filters = (
            '<div class="mob-filter-bar mobile-only" aria-label="Status filters">'
            f'<a class="btn sm{" primary" if not status_filter and not topic_filter else ""}" href="/">All ({counts["total_items"]})</a>'
            f'<a class="btn sm{" primary" if status_filter == "blocked" else ""}" href="/?status=blocked">5s fix ({counts["blocked_count"]})</a>'
            f'<a class="btn sm{" primary" if status_filter == "ready" else ""}" href="/?status=ready">Ready ({counts["ready_count"]})</a>'
            f'<a class="btn sm{" primary" if status_filter == "working" else ""}" href="/?status=working">Working ({counts["working_count"]})</a>'
            '</div>'
        )
        body = (
            mob_filters
            + '<div class="section-bar">'
            f'<div class="section-bar-left"><h1>{_esc(heading)}</h1>{clear_links}</div>'
            f'<p class="meta">{waiting} waiting {"job" if waiting == 1 else "jobs"} · '
            '<a href="/backlog">View work backlog</a> · <a href="/inbox">Inbox</a> · '
            '<a href="/review">Review</a> · <a href="/settings">Settings</a></p>'
            '</div>'
        )
        if not snapshot.policy['analysis_enabled']:
            body += (
                '<p class="warning"><strong>Background analysis is paused.</strong> '
                'Links and notes are saved. Queued background work will resume when analysis is enabled. '
                'An active analysis may finish. '
                '<a href="/settings">Enable analysis in Settings</a>.</p>'
            )
        body += '<h2>Source items</h2>' + _bento_grid(items, show_takeaway_counts=True) + pager
        if not status_filter and not topic_filter and (proposals or pages):
            body += (
                '<h2>Topics in your archive</h2>'
                '<p class="meta">Membership comes from proposed topics and your corrections.</p>'
                + _topic_cards(proposals, pages, overview=False)
            )
        return 'Home', body

    body = (
        '<p class="eyebrow">COLLECT → UNDERSTAND → CONNECT</p><h1>Your reading queue</h1>'
        '<p class="lead">Capture what matters. Connect it through retained evidence and your review.</p>'
        + _capture(expanded=True) + f'<p class="meta">{waiting} waiting {"job" if waiting == 1 else "jobs"} · '
        '<a href="/backlog">View work backlog</a></p>'
        + _text_capture()
    )
    batch_param = fields.get('batch', [''])[0].strip()
    if batch_param.isdigit():
        body += _batch_report(connection, int(batch_param))
    body += _recent_batches(connection)
    if not snapshot.policy['analysis_enabled']:
        body += ('<p class="warning"><strong>Background analysis is paused.</strong> '
                 'Links and notes are saved. Queued background work will resume when analysis is enabled. '
                 'An active analysis may finish. '
                 '<a href="/settings">Enable analysis in Settings</a>.</p>')
    return 'Source inbox', body + '<h2>Source items</h2>' + _source_list(items) + pager

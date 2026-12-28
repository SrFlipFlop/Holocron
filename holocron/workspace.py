"""Read-only workspace over retained source items and reviewed knowledge."""
import html
import json
from pathlib import Path
from functools import lru_cache
from urllib.parse import parse_qs, urlencode, urlsplit

from . import compilation, draft_review, explanation_depth, learning, reading, recovery_ui, relationships, retrieval, runtime, scheduling, social, topics
from .redaction import redact_text
from .pagination import PAGE_SIZE, page_number, navigation
from .workspace_queries import (
    shell_summary,
    source_items,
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
    'reading': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<path d="M3 5h6a3 3 0 0 1 3 3v12a2 2 0 0 0-2-2H3z"/><path d="M21 5h-6a3 3 0 0 0-3 3v12a2 2 0 0 1 2-2h7z"/></svg>'
    ),
    'priorities': (
        '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.5"/></svg>'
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


def _holocron_mark(spinning=False, *, slot=''):
    cls = 'holo-mark spin' if spinning else 'holo-mark'
    slot_attr = f' data-holo-mark="{_esc(slot)}"' if slot else ''
    return (
        f'<span class="{cls}"{slot_attr} aria-hidden="true">'
        '<svg width="24" height="24" viewBox="0 0 24 24" fill="none">'
        '<g class="hm-outer"><polygon points="12,2 21,7 21,17 12,22 3,17 3,7" '
        'stroke="#4cc9f0" stroke-width="1.5" fill="rgba(76,201,240,0.08)"/></g>'
        '<polygon points="12,6.5 17,9.5 17,14.5 12,17.5 7,14.5 7,9.5" '
        'stroke="#e6b84c" stroke-width="1.2" fill="rgba(230,184,76,0.08)"/>'
        '<circle cx="12" cy="12" r="2" fill="#4cc9f0"/></svg></span>'
    )


def _empty_usage():
    return {
        'total_attempts': 0,
        'measured_attempts': 0,
        'estimated_attempts': 0,
        'unavailable_attempts': 0,
        'no_inference_attempts': 0,
        'partial_measured': 0,
        'in_qty': None,
        'in_known': 0,
        'out_qty': None,
        'out_known': 0,
        'tot_qty': None,
        'tot_known': 0,
        'est_in': None,
        'est_in_known': 0,
        'est_out': None,
        'est_out_known': 0,
        'units': [],
        'est_units': [],
        'billing_modes': [],
    }


def _empty_shell():
    return {
        'total_items': 0,
        'blocked_count': 0,
        'ready_count': 0,
        'working_count': 0,
        'waiting_count': 0,
        'running_count': 0,
        'sources_count': 0,
        'priorities_count': 0,
        'topics': [],
        'analysis_enabled': False,
        'discovery_enabled': False,
        'auto_approve_personal_links': True,
        'respect_personal_robots': False,
        'explanation_depth': explanation_depth.DEFAULT,
        'model': runtime.DEFAULT_MODEL,
        'plan_consented_at': None,
        'personal_approved_hosts': [],
        'credentials_present': False,
        'workload_cap': None,
        'admitted_24h': 0,
        'has_pause': False,
        'auth_pause': None,
        'provider_pause': None,
        'last_analysis_status': None,
        'last_analysis_at': None,
        'last_analysis_error': None,
        'usage': _empty_usage(),
        'current_path': '/',
        'status_filter': '',
        'topic_filter': '',
        'search_query': '',
    }


def shell_context(connection, path='', *, credentials=None):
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
        credentials_present=runtime.credentials_configured(credentials),
        current_path=path or '/',
        status_filter=status_filter,
        topic_filter=topic_filter,
        search_query=search_query,
    )
    return data


def _current_attr(is_active):
    return ' aria-current="page"' if is_active else ''


def _engine_status_info(ctx):
    has_pause = bool(ctx['has_pause'] or ctx.get('auth_pause') or ctx.get('provider_pause'))
    analysis_enabled = bool(ctx['analysis_enabled'])
    running = int(ctx['running_count'] or 0)
    blocked = int(ctx['blocked_count'] or 0)
    working = int(ctx['working_count'] or 0)
    waiting = int(ctx['waiting_count'] or 0)
    if has_pause:
        info = {
            'status_label': 'Paused',
            'sidebar_label': 'Engine paused · alert',
            'mob_label': 'Alert',
            'dot_cls': 'paused',
            'pill_cls': 'blocked',
            'is_live': False,
        }
    elif not analysis_enabled:
        info = {
            'status_label': 'Paused',
            'sidebar_label': 'Engine paused',
            'mob_label': 'Paused',
            'dot_cls': 'paused',
            'pill_cls': 'neutral',
            'is_live': False,
        }
    elif running > 0:
        info = {
            'status_label': 'Working',
            'sidebar_label': 'Engine working',
            'mob_label': f'{running} working',
            'dot_cls': 'working',
            'pill_cls': 'working',
            'is_live': True,
        }
    elif blocked > 0:
        label = f'{blocked} need 5s fix'
        info = {
            'status_label': label,
            'sidebar_label': label,
            'mob_label': label,
            'dot_cls': 'blocked',
            'pill_cls': 'blocked',
            'is_live': True,
        }
    elif working > 0 or waiting > 0:
        info = {
            'status_label': 'Working',
            'sidebar_label': 'Engine working',
            'mob_label': 'Working',
            'dot_cls': 'working',
            'pill_cls': 'working',
            'is_live': True,
        }
    else:
        info = {
            'status_label': 'Running',
            'sidebar_label': 'Engine running',
            'mob_label': 'Running',
            'dot_cls': 'working',
            'pill_cls': 'ready',
            'is_live': True,
        }
    admitted = int(ctx['admitted_24h'] or 0)
    cap = ctx['workload_cap']
    info['admissions_text'] = f'{admitted} / {cap}' if cap else f'{admitted} / uncapped'
    return info


def _engine_return_url(current_path):
    raw = current_path if isinstance(current_path, str) else '/'
    if not raw.startswith('/') or raw.startswith('//') or '\\' in raw or '\r' in raw or '\n' in raw:
        return '/?engine=1'
    parsed = urlsplit(raw)
    if parsed.scheme or parsed.netloc:
        return '/?engine=1'
    pairs = [(k, v) for k, vals in parse_qs(parsed.query, keep_blank_values=True).items() if k != 'engine' for v in vals]
    pairs.append(('engine', '1'))
    return f'{parsed.path or "/"}?{urlencode(pairs)}'


def _engine_inputs(return_to, setting):
    return (
        f'<input type="hidden" name="engine_setting" value="{_esc(setting)}">'
        f'<input type="hidden" name="return_to" value="{_esc(return_to)}">'
    )


def _fmt_usage_qty(value, known, total, label, *, prefix=''):
    if not known or value is None:
        return f'unknown {label}'
    text = f'{prefix}{value:,} {label}'
    if known < total:
        text += f' ({known}/{total} known)'
    return text


def _attempt_word(count):
    return '1 attempt' if count == 1 else f'{count} attempts'


def engine_status(ctx):
    """Expose only display values, never the settings or host records in the shell."""
    info = _engine_status_info(ctx)
    auth = ctx.get("auth_pause")
    pause = ctx.get("provider_pause")
    if pause:
        reason, retry_at = pause
        reset = retry_at or "not supplied; owner retry required"
        pause = f"Provider pause: {reason} · Observed reset (UTC): {reset}."
    error = ctx.get("last_analysis_error")
    # Honest usage & provider summary
    usage = {**_empty_usage(), **(ctx.get('usage') or {})}
    if usage['measured_attempts']:
        m = usage['measured_attempts']
        unit = ', '.join(usage['units']) or 'tokens'
        measured_text = (
            f'{_fmt_usage_qty(usage["in_qty"], usage["in_known"], m, "in")} / '
            f'{_fmt_usage_qty(usage["out_qty"], usage["out_known"], m, "out")} / '
            f'{_fmt_usage_qty(usage["tot_qty"], usage["tot_known"], m, f"total {unit}")} '
            f'({_attempt_word(m)})'
        )
    else:
        measured_text = 'None yet'
    if usage['estimated_attempts']:
        e = usage['estimated_attempts']
        est_unit = ', '.join(usage['est_units']) or 'est. tokens'
        estimated_text = (
            f'{_fmt_usage_qty(usage["est_in"], usage["est_in_known"], e, "in", prefix="~")} / '
            f'{_fmt_usage_qty(usage["est_out"], usage["est_out_known"], e, "out", prefix="~")} '
            f'{est_unit} ({_attempt_word(e)})'
        )
    else:
        estimated_text = 'None'
    if usage['unavailable_attempts']:
        unavailable_text = _attempt_word(usage['unavailable_attempts'])
        if usage['partial_measured']:
            unavailable_text += f' (+{usage["partial_measured"]} partial measured)'
    elif usage['partial_measured']:
        unavailable_text = f'{usage["partial_measured"]} partial measured'
    else:
        unavailable_text = 'None'

    cred_label = 'Connected' if ctx['credentials_present'] else 'Not configured'
    if ctx['workload_cap']:
        usage_line = f"{ctx['admitted_24h']} / {ctx['workload_cap']} today"
    elif ctx['admitted_24h']:
        usage_line = f"{ctx['admitted_24h']} today"
    elif ctx['waiting_count']:
        usage_line = f"{ctx['waiting_count']} queued"
    else:
        usage_line = 'Idle'

    waiting = ctx["waiting_count"]
    running = ctx["running_count"]
    payload = {
        **info,
        "usage_line": usage_line,
        "auth": f"Provider authentication pause: {auth}. Reconnect or resolve eligibility, then retry the job in Queue." if auth else "",
        "provider": pause or "",
        "error": f"Last analysis issue: {error}" if error else "",
        "paused": "" if ctx["analysis_enabled"] else (
            "Background analysis is paused. Links and notes are saved. Queued background work "
            "will resume when analysis is enabled. An active analysis may finish."
        ),
        "total_items": ctx["total_items"],
        "ready": ctx["ready_count"], "blocked": ctx["blocked_count"], "working": ctx["working_count"],
        "waiting": waiting, "running": running,
        "sources": ctx["sources_count"], "priorities": ctx["priorities_count"],
        "waiting_label": f'{waiting} waiting {"job" if waiting == 1 else "jobs"}',
        "spinning": bool(info["is_live"] and (running or waiting)),
        "mob_spinning": bool(info["is_live"] and running),
        "active_work": bool(ctx["working_count"] or running or waiting),
        "jobs": f'{waiting} waiting · {running} running',
        "model": ctx["model"], "credentials": cred_label,
        "measured": measured_text, "estimated": estimated_text, "unavailable": unavailable_text,
        "local": _attempt_word(usage["no_inference_attempts"]),
    }
    return payload


def _render_engine_drawer(ctx, status_info):
    return_to = _engine_return_url(ctx.get('current_path', '/'))

    def alert(key, css):
        value = status_info[key]
        hidden = "" if value else " hidden"
        return f'<div class="{css}" data-engine-alert="{key}" role="alert"{hidden}>{_esc(value)}</div>'

    blocked = status_info["blocked"]
    ready = status_info["ready"]
    working = status_info["working"]

    # Background analysis control
    if ctx['analysis_enabled']:
        analysis_control = (
            '<form class="eng-inline-form" method="post" action="/settings" data-form="analysis">'
            + _engine_inputs(return_to, 'analysis_enabled')
            + '<input type="hidden" name="analysis_enabled" value="no">'
            '<button class="switch ok" type="submit" aria-label="Pause background analysis">Running</button>'
            '</form>'
        )
        analysis_extra = ''
    elif ctx['credentials_present']:
        analysis_control = '<span class="pill neutral">Paused</span>'
        analysis_extra = (
            '<form class="eng-consent-form" method="post" action="/settings" data-form="analysis">'
            + _engine_inputs(return_to, 'analysis_enabled')
            + '<input type="hidden" name="analysis_enabled" value="yes">'
            '<label class="eng-consent">'
            '<input type="checkbox" name="plan_consent" value="yes" required>'
            '<span>I authorize sending retained public source text to the selected ChatGPT model. '
            'Private notes stay local.</span>'
            '</label>'
            '<button class="btn primary sm" type="submit">Resume analysis</button>'
            '</form>'
        )
    else:
        analysis_control = '<span class="pill neutral">Setup needed</span>'
        analysis_extra = (
            '<p class="muted eng-help">Connect ChatGPT first with '
            '<code>python3 -m holocron.chatgpt_auth sign-in</code>, then return here or '
            '<a href="/settings">open Settings</a> to enable analysis.</p>'
        )

    # Personal-capture policy controls (#38)
    auto_on = bool(ctx['auto_approve_personal_links'])
    auto_form = (
        '<form class="eng-inline-form" method="post" action="/settings" data-form="auto-approve">'
        + _engine_inputs(return_to, 'auto_approve_personal_links')
        + f'<input type="hidden" name="auto_approve_personal_links" value="{"no" if auto_on else "yes"}">'
        f'<button class="switch{" on" if auto_on else ""}" type="submit">'
        f'{"On" if auto_on else "Off"}</button></form>'
    )
    robots_on = bool(ctx['respect_personal_robots'])
    robots_form = (
        '<form class="eng-inline-form" method="post" action="/settings" data-form="robots">'
        + _engine_inputs(return_to, 'respect_personal_robots')
        + f'<input type="hidden" name="respect_personal_robots" value="{"no" if robots_on else "yes"}">'
        f'<button class="switch{" on" if robots_on else ""}" type="submit">'
        f'{"Strict" if robots_on else "Off"}</button></form>'
    )

    # Explanation depth selector
    depth_val = explanation_depth.normalize(ctx['explanation_depth'])
    depth_options = ''.join(
        f'<option value="{_esc(opt.key)}"{" selected" if opt.key == depth_val else ""}>{_esc(opt.label)}</option>'
        for opt in explanation_depth.options()
    )
    depth_form = (
        '<form class="eng-depth-form" method="post" action="/settings" data-form="depth">'
        + _engine_inputs(return_to, 'explanation_depth')
        + '<label class="visually-hidden" for="engine-depth">Explanation depth</label>'
        f'<select class="eng-select" id="engine-depth" name="explanation_depth">{depth_options}</select>'
        '<button class="btn sm" type="submit">Save</button></form>'
    )

    # Approved personal hosts list & strict POST /hosts/revoke (host only)
    personal_hosts = ctx.get('personal_approved_hosts') or []
    if personal_hosts:
        host_items = ''.join(
            '<li class="eng-host-item">'
            '<div class="eng-host-meta">'
            f'<strong>{_esc(entry["host"])}</strong>'
            f'<span class="muted">Approved {_esc(entry["approved_at"])}'
            + (f' · {_esc(entry["reason"])}' if entry.get('reason') else '')
            + '</span></div>'
            '<form class="eng-inline-form" method="post" action="/hosts/revoke">'
            f'<input type="hidden" name="host" value="{_esc(entry["host"])}">'
            '<button class="btn ghost sm" type="submit">Revoke</button></form></li>'
            for entry in personal_hosts
        )
        hosts_html = f'<ul class="eng-host-list">{host_items}</ul>'
    else:
        hosts_html = '<p class="muted eng-empty">No individual personal-capture hosts approved yet.</p>'

    return (
        '<div class="overlay right engine-drawer-overlay" id="engine-drawer" hidden '
        'role="dialog" aria-modal="true" aria-labelledby="engine-drawer-title">'
        '<aside class="sheet-panel engine-sheet">'
        '<div class="sheet-head">'
        '<div><div class="sheet-eyebrow">Engine &amp; Settings</div>'
        '<h2 id="engine-drawer-title">Background Engine</h2></div>'
        '<div class="sheet-head-actions">'
        f'<span class="pill {status_info["pill_cls"]}">'
        f'<span class="dot {status_info["dot_cls"]}" aria-hidden="true"></span>'
        f'<span data-engine-value="status_label">{_esc(status_info["status_label"])}</span></span>'
        '<button type="button" class="btn ghost sm" data-close-engine aria-label="Close engine drawer">✕ Close</button>'
        '</div></div>'
        f'<a class="muted" href="{_esc(return_to)}">Refresh</a>'
        '<span class="muted" data-engine-offline hidden>Unable to refresh. Showing last known status.</span>'
        f'{alert("auth", "eng-alert danger")}{alert("provider", "eng-alert")}{alert("paused", "eng-notice")}'
        '<div class="stat-row" aria-label="Queue summary">'
        f'<a class="stat-tile" href="/?status=ready"><small>Ready</small><strong data-engine-value="ready">{ready}</strong></a>'
        f'<a class="stat-tile" href="/?status=working"><small>Working</small>'
        f'<strong class="stat-kyber" data-engine-value="working">{working}</strong></a>'
        f'<a class="stat-tile" href="/?status=blocked"><small>Needs 5s fix</small>'
        f'<strong class="{"stat-gold" if blocked else ""}" data-engine-value="blocked">{blocked}</strong></a>'
        '</div>'
        f'<p class="eng-admissions muted">Daily admissions (24h): '
        f'<strong data-engine-value="admissions_text">{_esc(status_info["admissions_text"])}</strong> · '
        f'<span data-engine-value="jobs">{_esc(status_info["jobs"])}</span></p>'
        '<section class="eng-section" aria-label="Quick controls">'
        '<div class="set-row-wrap">'
        '<div class="set-row">'
        '<div><strong>Background analysis</strong>'
        '<p>Processes queued sources one at a time. Source capture continues even when paused.</p></div>'
        f'{analysis_control}</div>'
        f'{analysis_extra}'
        '</div>'
        '<div class="set-row">'
        '<div><strong>Explanation depth</strong>'
        '<p>Summary &amp; takeaway detail for future analyses.</p></div>'
        f'{depth_form}</div>'
        '<div class="set-row">'
        '<div><strong>Auto-approve personal links</strong>'
        '<p>Ordinary public HTTPS hosts on port 443 fetch per request without allowlisting.</p></div>'
        f'{auto_form}</div>'
        '<div class="set-row">'
        '<div><strong>Respect robots.txt (personal)</strong>'
        '<p>Off skips robots checks for personal captures. Strict enforces checks at every hop.</p></div>'
        f'{robots_form}</div>'
        '<p class="muted eng-policy-note">Changes apply on the next worker claim and never replay blocked jobs. '
        'Scheduled discovery always requires approved hosts and strict robots checks.</p>'
        '</section>'
        '<section class="eng-section" aria-label="Approved personal hosts">'
        '<h3>Approved personal hosts</h3>'
        f'{hosts_html}'
        '</section>'
        '<section class="eng-section eng-usage-card" aria-label="Usage and provider summary">'
        '<h3>Usage &amp; provider summary</h3>'
        f'{alert("error", "eng-alert")}'
        '<dl class="eng-usage-list">'
        f'<div class="eng-usage-row"><dt>Model</dt><dd data-engine-value="model">{_esc(status_info["model"])}</dd></div>'
        f'<div class="eng-usage-row"><dt>ChatGPT credentials</dt><dd data-engine-value="credentials">{_esc(status_info["credentials"])}</dd></div>'
        f'<div class="eng-usage-row"><dt>Daily admissions (24h)</dt>'
        f'<dd><span data-engine-value="admissions_text">{_esc(status_info["admissions_text"])}</span> (workload cap, not provider allowance)</dd></div>'
        f'<div class="eng-usage-row"><dt>Measured (provider-reported)</dt><dd data-engine-value="measured">{_esc(status_info["measured"])}</dd></div>'
        f'<div class="eng-usage-row"><dt>Local estimate (unmeasured)</dt><dd data-engine-value="estimated">{_esc(status_info["estimated"])}</dd></div>'
        f'<div class="eng-usage-row"><dt>Unavailable / unknown</dt><dd data-engine-value="unavailable">{_esc(status_info["unavailable"])}</dd></div>'
        f'<div class="eng-usage-row"><dt>Local steps (no inference)</dt><dd data-engine-value="local">{_esc(status_info["local"])}</dd></div>'
        '</dl>'
        '<p class="muted eng-policy-note">Private notes stay on this device and are never sent to the model.</p>'
        '<div class="eng-links">'
        '<a class="btn sm" href="/processing">Processing &amp; usage →</a>'
        '<a class="btn ghost sm" href="/settings">Full Settings →</a>'
        '</div>'
        '</section>'
        '</aside></div>'
    )


def _render_first_run_setup(credentials_present, model):
    step1_cls = 'setup-step done' if credentials_present else 'setup-step'
    step1_badge = '<span class="pill ready">Connected</span>' if credentials_present else '<span class="pill neutral">Step 1</span>'
    step1_body = (
        '<p class="muted">ChatGPT credential file detected. You are ready to enable background processing.</p>'
        if credentials_present
        else (
            '<p class="muted">Sign in once locally to connect your ChatGPT plan (no API key required):</p>'
            '<code class="setup-code">python3 -m holocron.chatgpt_auth sign-in</code>'
            '<code class="setup-code">python3 -m holocron.chatgpt_auth models</code>'
        )
    )
    return (
        '<section class="setup-card" id="first-run-setup-card" aria-label="First-run setup">'
        '<div class="setup-head">'
        '<div><p class="eyebrow">FIRST-RUN SETUP</p>'
        '<h2>Connect analysis in two calm steps</h2>'
        '<p class="muted">You can drop links and save private notes right now — they stay safely in your archive while setup waits.</p></div>'
        '<button type="button" class="btn ghost sm" data-dismiss-setup>Dismiss</button>'
        '</div>'
        '<div class="setup-steps">'
        f'<article class="{step1_cls}">'
        f'<div class="setup-step-top"><span class="setup-num">1</span><strong>Connect ChatGPT</strong>{step1_badge}</div>'
        f'{step1_body}'
        '</article>'
        '<article class="setup-step">'
        '<div class="setup-step-top"><span class="setup-num">2</span><strong>Enable background processing</strong><span class="pill neutral">Step 2</span></div>'
        f'<p class="muted">Review your consent and turn on background analysis (default model: <code>{_esc(model)}</code>). You can pause anytime.</p>'
        '<div class="setup-actions">'
        '<a class="btn primary sm" href="/settings" data-open-engine aria-controls="engine-drawer" aria-expanded="false">Open Engine drawer</a>'
        '<a class="btn ghost sm" href="/settings">Open Settings</a>'
        '</div>'
        '</article>'
        '</div></section>'
    )


def page(title, body, active='', *, shell=None, include_script=True, include_reader=False, live_route='', live_item_id=None, live_version=''):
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
        'Priorities': '/priorities',
        'Reading selection': '/reading',
    }.get(title, '')
    ctx = {**_empty_shell(), **(shell or {})}
    status_filter = ctx['status_filter']
    topic_filter = ctx['topic_filter']
    search_query = ctx['search_query']
    css = _stylesheet()

    # Engine live state
    status_info = engine_status(ctx)
    is_live = status_info['is_live']
    dot_cls = status_info['dot_cls']
    engine_label = status_info['sidebar_label']
    mob_status = status_info['mob_label']
    home_active = active == '/' and not status_filter and not topic_filter
    lib_active = active == '/library'
    src_active = active == '/sources'
    prio_active = active == '/priorities'
    read_active = active == '/reading'
    eng_active = active == '/backlog'
    blocked_count = ctx['blocked_count']
    blocked_badge = (
        f'<span class="pill blocked side-count" data-live-count="blocked_count">{blocked_count}</span>'
        if blocked_count else '<span class="muted side-count" data-live-count="blocked_count">0</span>'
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
        f'<a class="brand-link" href="/">{_holocron_mark(is_live and bool(ctx["running_count"] or ctx["waiting_count"]), slot="desktop")}'
        '<span class="brand-name side-label">Holocron</span></a>'
        '<button class="collapse-btn" id="sidebar-toggle" type="button" '
        'aria-expanded="true" aria-label="Minimize sidebar" title="Minimize sidebar ([)">«</button>'
        '</div>'
        '<nav class="side-nav" aria-label="Primary">'
        f'<a class="side-btn{" active" if home_active else ""}" href="/"{_current_attr(home_active)} title="Home">'
        f'<span class="side-btn-left">{_ICONS["home"]}<span class="side-label">Home</span></span>'
        f'<span class="muted side-count" data-live-count="total_items">{ctx["total_items"]}</span></a>'
        f'<a class="side-btn{" active" if lib_active else ""}" href="/library"{_current_attr(lib_active)} title="Library">'
        f'<span class="side-btn-left">{_ICONS["library"]}<span class="side-label">Library</span></span>'
        f'<span class="muted side-count" data-live-count="ready_count">{ctx["ready_count"]}</span></a>'
        f'<a class="side-btn{" active" if src_active else ""}" href="/sources"{_current_attr(src_active)} title="Sources">'
        f'<span class="side-btn-left">{_ICONS["sources"]}<span class="side-label">Sources</span></span>'
        f'<span class="muted side-count" data-live-count="sources_count">{ctx["sources_count"]}</span></a>'
        f'<a class="side-btn{" active" if prio_active else ""}" href="/priorities"{_current_attr(prio_active)} title="Priorities">'
        f'<span class="side-btn-left">{_ICONS["priorities"]}<span class="side-label">Priorities</span></span>'
        f'<span class="muted side-count" data-live-count="priorities_count">{ctx["priorities_count"]}</span></a>'
        f'<a class="side-btn{" active" if read_active else ""}" href="/reading"{_current_attr(read_active)} title="Read now">'
        f'<span class="side-btn-left">{_ICONS["reading"]}<span class="side-label">Read now</span></span></a>'
        '<div class="side-group">Status</div>'
        f'<a class="side-btn{" active" if status_filter == "blocked" else ""}" '
        f'href="/?status=blocked"{_current_attr(status_filter == "blocked")} title="Needs 5s fix ({blocked_count})">'
        '<span class="side-btn-left"><span class="dot blocked" aria-hidden="true"></span>'
        f'<span class="side-label">Needs 5s fix</span></span>{blocked_badge}</a>'
        f'<a class="side-btn{" active" if status_filter == "ready" else ""}" '
        f'href="/?status=ready"{_current_attr(status_filter == "ready")} title="Ready ({ctx["ready_count"]})">'
        '<span class="side-btn-left"><span class="dot ready" aria-hidden="true"></span>'
        f'<span class="side-label">Ready</span></span><span class="muted side-count" data-live-count="ready_count">{ctx["ready_count"]}</span></a>'
        f'<a class="side-btn{" active" if status_filter == "working" else ""}" '
        f'href="/?status=working"{_current_attr(status_filter == "working")} title="Working ({ctx["working_count"]})">'
        '<span class="side-btn-left"><span class="dot working" aria-hidden="true"></span>'
        f'<span class="side-label">Working</span></span><span class="muted side-count" data-live-count="working_count">{ctx["working_count"]}</span></a>'
        '<div class="side-group">Topics</div>'
        f'<div class="side-topics">{topics_html}</div>'
        '</nav>'
        f'<a class="engine-card{" active" if eng_active else ""}" id="sidebar-engine-trigger" '
        f'href="/backlog"{_current_attr(eng_active)} data-open-engine aria-controls="engine-drawer" aria-expanded="false" '
        f'title="Engine &amp; Settings ({_esc(status_info["admissions_text"])})">'
        f'<span class="engine-rail-icon">{_ICONS["engine"]}<span class="dot {dot_cls}" aria-hidden="true"></span></span>'
        f'<span class="engine-text"><span class="engine-title"><span class="dot {dot_cls}" aria-hidden="true"></span>'
        f'<span data-engine-value="sidebar_label">{_esc(engine_label)}</span></span>'
        f'<span class="muted engine-sub"><span data-engine-value="usage_line">{_esc(status_info["usage_line"])}</span> · Queue &amp; settings →</span></span></a>'
        '</aside>'
    )

    mob_header = (
        '<header class="mob-header mobile-only">'
        f'<div class="mob-header-left">{_holocron_mark(is_live and bool(ctx["running_count"]), slot="mobile")}'
        f'<strong class="mob-header-title">{_esc(title)}</strong></div>'
        f'<a class="btn sm mob-status-pill" id="mob-engine-pill" href="/backlog" '
        'data-open-engine aria-controls="engine-drawer" aria-expanded="false">'
        f'<span class="dot {dot_cls}" aria-hidden="true"></span><span><span data-engine-value="mob_label">{_esc(mob_status)}</span> · <span data-engine-value="admissions_text">{_esc(status_info["admissions_text"])}</span></span></a>'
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
        f'<span class="mb-badge" data-live-blocked-badge aria-hidden="true"{"" if blocked_count else " hidden"}></span></a>'
        f'<a class="{"active" if lib_active else ""}" href="/library"{_current_attr(lib_active)}>'
        f'{_ICONS["library"]}<span>Library</span></a>'
        f'<a class="{"active" if src_active else ""}" href="/sources"{_current_attr(src_active)}>'
        f'{_ICONS["sources"]}<span>Sources</span></a>'
        f'<a class="{"active" if prio_active else ""}" href="/priorities"{_current_attr(prio_active)}>'
        f'{_ICONS["priorities"]}<span>Priorities</span></a>'
        f'<a class="{"active" if read_active else ""}" href="/reading"{_current_attr(read_active)} '
        'aria-label="Read now">'
        f'{_ICONS["reading"]}<span>Read</span></a>'
        f'<a class="{"active" if eng_active else ""}" id="mob-engine-tab" href="/backlog"{_current_attr(eng_active)} '
        'data-open-engine aria-controls="engine-drawer" aria-expanded="false">'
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

    use_reader = include_script and include_reader and (live_route == 'home' or ' data-open-reader="' in body)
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
    engine_drawer = _render_engine_drawer(ctx, status_info) if include_script and shell else ''
    script_tag = '<script src="/assets/workspace-shell.js" defer></script>' if include_script else ''
    if use_reader:
        script_tag += '<script src="/assets/workspace-reader.js" defer></script>'
    live_attrs = ''
    if live_route:
        live_attrs += f' data-live-route="{_esc(live_route)}"'
        if live_version:
            live_attrs += f' data-live-version="{_esc(live_version)}"'
        if live_item_id is not None:
            live_attrs += f' data-live-item="{int(live_item_id)}"'
    stale_banner = (
        '<div class="live-stale-banner" id="workspace-live-stale" role="status" aria-live="polite" hidden>'
        '<span>Connection lost — showing last known status.</span>'
        '<button type="button" class="btn ghost sm" data-live-retry>Retry now</button>'
        '</div>'
        if live_route
        else ''
    )
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">'
        f'<title>{_esc(title)} · Holocron</title><style>{css}</style></head><body>'
        '<a class="skip-link" href="#content">Skip to content</a>'
        f'<div class="app-layout" id="app-layout"{live_attrs}>{sidebar}'
        f'<div class="main-area">{mob_header}{drop_header}{stale_banner}'
        f'<main id="content" class="content-pad">{body}</main></div></div>'
        f'{mob_nav}{capture_sheet}{engine_drawer}{reader_overlay}{script_tag}</body></html>'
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


def _bento_grid(items, *, learn=False):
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
        elif status_key in ('working', 'analysis', 'discovered'):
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
            if tk is not None:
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
            + (f'<p class="bento-learn">{learning.link(learning.Subject("source", item_id, None), "Track learning")}</p>'
               if learn else '') +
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
        body += (f'<article class="source-row" data-item-id="{item["id"]}"><span class="source-glyph" aria-hidden="true">▤</span><div>'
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
                         f'<a href="/items/{item["id"]}#smart-unblock">5s unblock</a> · '
                         f'{guide_link}</p>')
            elif has_draft or ((blocked or unsupported_social) and not item.get('analysis_failure')):
                body += (f'<p class="meta">Recovery actions: '
                         f'<a href="/items/{item["id"]}#smart-unblock">5s unblock</a> · '
                         f'{guide_link}</p>')
        body += ''.join(f'<p class="personal-note"><span>Your note</span> {_esc(note)}</p>' for (note,) in item['notes'])
        body += '</div></article>'
    return body + '</div>'


def _proposals(connection):
    rows = connection.execute(
        'SELECT id,topic,status,citations,item_id,title FROM grouped_proposals ORDER BY id DESC')
    return [dict(id=pid, topic=topic, status=status, citations=json.loads(citations),
                 item_id=iid, title=title) for pid, topic, status, citations, iid, title in rows]


def _pages(connection, *, page_ids=None, limit=None, offset=0):
    where, params = "", []
    if page_ids is not None:
        if not page_ids:
            return []
        where = " WHERE p.id IN (" + ",".join("?" for _ in page_ids) + ")"
        params.extend(page_ids)
    tail = " ORDER BY p.topic, p.id"
    if limit is not None:
        tail += " LIMIT ? OFFSET ?"
        params.extend((limit, offset))
    return [dict(id=pid, version_id=vid, topic=topic, title=title, body=body, citations=json.loads(citations), at=at)
            for pid, vid, topic, title, body, citations, at in connection.execute(
                'SELECT p.id,v.id,p.topic,p.title,v.body,v.citations,v.created_at FROM grouped_pages p JOIN page_versions v '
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


_SCOPE_LABELS = (
    ('all', 'All'),
    ('sources', 'Sources'),
    ('pages', 'Pages'),
    ('passages', 'Passages'),
)


def _library_scope_nav(path, query, scope):
    links = []
    for value, label in _SCOPE_LABELS:
        params = {'scope': value}
        if query:
            params['q'] = query
        href = path + '?' + urlencode(params)
        active = ' aria-current="true"' if value == scope else ''
        cls = 'btn sm primary' if value == scope else 'btn sm'
        links.append(f'<a class="{cls}" href="{_esc(href)}"{active}>{label}</a>')
    return '<nav class="scope-filters" aria-label="Library search scope">' + ''.join(links) + '</nav>'


def _passage_cards(passages, query=''):
    if not passages:
        if query:
            return ('<div class="empty"><h3>No matching retained passages.</h3>'
                    '<p>No retained passages matched your query. Try another phrase or browse all passages.</p>'
                    '<a href="/library?scope=passages">Browse retained passages</a></div>')
        return ('<div class="empty"><h3>No retained passages yet.</h3>'
                '<p>Acquire a source item to retain passages and search within source text.</p></div>')
    cards = []
    for hit in passages:
        raw = hit['text']
        excerpt = raw[:280]
        prefix = '…' if hit.get('truncated_start') else ''
        if 'truncated_end' in hit:
            suffix = '…' if len(raw) > 280 or hit['truncated_end'] else ''
        else:
            suffix = '…' if hit.get('truncated') or len(raw) > 280 else ''
        coverage = hit.get('coverage') or 'unknown'
        cards.append(
            '<article class="library-card">'
            '<p class="eyebrow">RETAINED PASSAGE</p>'
            f'<h2><a href="{_esc(hit["href"])}">{_esc(hit["title"])}</a></h2>'
            f'<p>{prefix}{_esc(excerpt)}{suffix}</p>'
            f'<p class="meta">Coverage: {_esc(coverage)}</p>'
            '</article>'
        )
    return '<div class="library-grid">' + ''.join(cards) + '</div>'


def _page_cards(pages):
    if not pages:
        return ('<div class="empty"><h3>No published knowledge pages yet.</h3>'
                '<p>Accept or correct a source-backed proposal to create a knowledge page.</p>'
                '<a href="/review">Review proposals →</a></div>')
    body = '<div class="library-grid">'
    for page_record in pages:
        version_link = (
            f' · <a href="/pages/{page_record["id"]}/versions/{page_record["version_id"]}">'
            f'Version #{page_record["version_id"]}</a>'
        )
        body += (f'<article class="library-card"><p class="eyebrow">REVIEWED KNOWLEDGE</p>'
                 f'<h2><a href="/pages/{page_record["id"]}">{_esc(page_record["title"])}</a></h2>'
                 f'<p>{_esc(page_record["body"][:280])}{"…" if len(page_record["body"]) > 280 else ""}</p>'
                 f'<p class="meta">Updated {_esc(page_record["at"])} · {len(page_record["citations"])} citations{version_link}</p>'
                 f'<a href="{_esc(_topic_url(page_record["topic"]))}">Open topic index →</a> '
                 + learning.link(learning.Subject('topic', None, page_record['topic']), 'Track learning')
                 + '</article>')
    return body + '</div>'


def _topic(connection, name, proposals, pages, items):
    related = [p for p in proposals if p['topic'] == name]
    published = [p for p in pages if p['topic'] == name]
    item_ids = {row[0] for row in connection.execute(
        "SELECT item_id FROM topic_memberships WHERE topic=?", (name,))}
    members = [i for i in items if i["id"] in item_ids]
    body = (f'<p class="eyebrow">TOPIC INDEX</p><h1>{_esc(name)}</h1>'
            '<p class="lead">Published knowledge, proposed changes, and their retained source evidence.</p>'
            '<p><a href="/topics">All topics</a> · <a href="/">Knowledge map</a> · '
            + learning.link(learning.Subject('topic', None, name)) + '</p>'
            + relationships.render(connection, topic=name)
            + compilation.panel(connection, name)
            + draft_review.panel(connection, name)
            + (topics.controls(name, members) if item_ids or published else "")
            + '<h2>Knowledge pages</h2>' + _page_cards(published) + '<h2>Proposals and reviews</h2>')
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
    body += '<h2>Source items and personal notes</h2>' + _source_list(members)
    return name, body


def render(connection, path, *, credentials=None, shell=None):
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
    library = location.path in ('/library', '/search')
    scope = fields.get('scope', ['all'])[0].strip().lower() if library else 'all'
    if scope not in retrieval.SCOPES:
        scope = 'all'
    query_too_long = library and len(query) > retrieval.MAX_QUERY
    want_sources = (not library) or scope in ('all', 'sources')
    want_pages = (not library) or scope in ('all', 'pages')
    want_passages = library and scope in ('all', 'passages')
    bounded = location.path in ('/', '/inbox', '/library', '/search')
    start = (current_page - 1) * PAGE_SIZE
    matching = None
    page_ids = None
    passages = []
    has_more_sources = False
    has_more_pages = False
    has_more_passages = False
    if library and not query_too_long:
        if query:
            search_hits = retrieval.search(connection, query, scope=scope, limit=PAGE_SIZE + 1, offset=start)
            if want_sources:
                source_ids = [hit['item_id'] for hit in search_hits['sources']]
                has_more_sources = len(source_ids) > PAGE_SIZE
                matching = source_ids[:PAGE_SIZE]
            if want_pages:
                page_hits = search_hits['pages']
                has_more_pages = len(page_hits) > PAGE_SIZE
                page_ids = [hit['page_id'] for hit in page_hits[:PAGE_SIZE]]
            if want_passages:
                passage_hits = search_hits['passages']
                has_more_passages = len(passage_hits) > PAGE_SIZE
                passages = passage_hits[:PAGE_SIZE]
        elif want_passages:
            passage_hits = retrieval.search(connection, '', scope='passages', limit=PAGE_SIZE + 1, offset=start)['passages']
            has_more_passages = len(passage_hits) > PAGE_SIZE
            passages = passage_hits[:PAGE_SIZE]
    proposals = [] if bounded and location.path != '/' else _proposals(connection)
    if location.path == '/inbox' or not want_pages or query_too_long:
        pages = []
    elif library and query:
        pages = _pages(connection, page_ids=page_ids)
    else:
        pages = _pages(connection, limit=PAGE_SIZE + 1 if library else None, offset=start if library else 0)
        if library:
            has_more_pages = len(pages) > PAGE_SIZE
            pages = pages[:PAGE_SIZE]
    is_home = location.path == '/'
    if not want_sources or query_too_long:
        items = []
    else:
        items = _items(
            connection,
            item_ids=matching,
            status_filter=status_filter or None,
            topic_filter=topic_filter or None,
            limit=PAGE_SIZE + 1 if (bounded and matching is None) else None,
            offset=start if (bounded and matching is None) else 0,
            include_card_metadata=(is_home or library),
            include_takeaway_counts=(is_home or library),
        )
        if bounded and matching is None:
            has_more_sources = len(items) > PAGE_SIZE
            items = items[:PAGE_SIZE]
    reader_items = [item for item in items if _card_status(item)[0] == "blocked"] if (is_home or (library and want_sources)) else []
    if location.path == '/topics':
        name = fields.get('name', [''])[0].strip()
        if name:
            return _topic(connection, name, proposals, pages, items)
        return 'Topic index', '<p class="eyebrow">CONNECTED BY SUBJECT</p><h1>Topic index</h1>' + _topic_cards(proposals, pages)
    if location.path in ('/library', '/search'):
        selected = list(pages)
        source_results = list(items)
        scope_input = f'<input type="hidden" name="scope" value="{_esc(scope)}">' if scope != 'all' else ''
        search = (
            '<form method="get" action="/library" class="library-search">'
            + scope_input +
            '<label for="library-query">Topic, source title, retained explanation, claim, or passage</label>'
            '<div class="library-search-row">'
            f'<input id="library-query" type="search" name="q" value="{_esc(query)}" maxlength="{retrieval.MAX_QUERY}">'
            '<button class="btn primary sm" type="submit">Search library</button>'
            '</div></form>'
            + _library_scope_nav(location.path, '' if query_too_long else query, scope)
        )
        notice = (
            f'<p class="warning">Search queries are limited to {retrieval.MAX_QUERY} characters.</p>'
            if query_too_long else ''
        )
        pager_fields = dict(fields)
        if 'scope' in pager_fields:
            pager_fields['scope'] = [scope]
        if query_too_long:
            pager_fields.pop('q', None)
        has_next = has_more_sources or has_more_pages or has_more_passages
        pager = navigation(location.path, pager_fields, current_page, has_next)
        sections = []
        if want_sources:
            if source_results or not query:
                source_html = _bento_grid(source_results, learn=True)
            else:
                clear_sources = '/library?scope=sources' if scope == 'sources' else '/library'
                source_html = (
                    '<div class="empty"><h3>No matching source items.</h3>'
                    f'<p>No retained source items matched your query.</p><a href="{clear_sources}">Show all sources</a></div>'
                )
            sections.append(
                '<h2>Source library</h2><p>Retained sources and explanations; no page publication required.</p>'
                + source_html
                + recovery_ui.render_home_unblock_strip(connection, limit=0, reader_items=reader_items)
            )
        if want_pages:
            clear_pages = '/library?scope=pages' if scope == 'pages' else '/library'
            pages_html = (_page_cards(selected) if selected or not query else
                          '<div class="empty"><h3>No matching knowledge pages.</h3>'
                          f'<p>No published pages found. Try a topic, or source title.</p><a href="{clear_pages}">Show all pages</a></div>')
            sections.append('<h2>Knowledge pages</h2>' + pages_html)
        if want_passages:
            sections.append(
                '<h2>Retained passages</h2>'
                '<p>Direct excerpts from retained source versions, including historical revisions.</p>'
                + _passage_cards(passages, '' if query_too_long else query)
            )
        return 'Knowledge library', ('<p class="eyebrow">SOURCES AND REVIEWED KNOWLEDGE</p><h1>Your library</h1>'
                                     '<p class="lead">Sources, retained explanations and reviewed knowledge, organized by topic.</p>'
                                     '<p><a class="btn sm" href="/consult">Ask a question</a> '
                                     '<span class="meta">Get a cited answer from matching reviewed knowledge and retained passages (separate from publication).</span></p>'
                                     + search + notice + ''.join(sections) + pager)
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
    waiting = shell["waiting_count"] if shell else connection.execute(
        "SELECT COUNT(*) FROM jobs WHERE status='waiting'"
    ).fetchone()[0]
    if is_home:
        counts = shell or shell_summary(connection)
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
            f'<a class="btn sm{" primary" if not status_filter and not topic_filter else ""}" href="/">All (<span data-live-filter-count="total_items">{counts["total_items"]}</span>)</a>'
            f'<a class="btn sm{" primary" if status_filter == "blocked" else ""}" href="/?status=blocked">5s fix (<span data-live-filter-count="blocked_count">{counts["blocked_count"]}</span>)</a>'
            f'<a class="btn sm{" primary" if status_filter == "ready" else ""}" href="/?status=ready">Ready (<span data-live-filter-count="ready_count">{counts["ready_count"]}</span>)</a>'
            f'<a class="btn sm{" primary" if status_filter == "working" else ""}" href="/?status=working">Working (<span data-live-filter-count="working_count">{counts["working_count"]}</span>)</a>'
            '</div>'
        )
        waiting_label = f'{waiting} waiting {"job" if waiting == 1 else "jobs"}'
        body = (
            mob_filters
            + '<div class="section-bar">'
            f'<div class="section-bar-left"><h1>{_esc(heading)}</h1>{clear_links}</div>'
            f'<p class="meta"><span data-engine-value="waiting_label">{waiting_label}</span> · '
            '<a href="/backlog">View work backlog</a> · <a href="/inbox">Inbox</a> · '
            '<a href="/review">Review</a> · <a href="/settings">Settings</a></p>'
            '</div>'
        )
        credentials_present = runtime.credentials_configured(credentials)
        show_first_run = (
            not status_filter
            and not topic_filter
            and (
                not credentials_present
                or (not snapshot.policy['analysis_enabled'] and not snapshot.policy['plan_consented_at'])
            )
        )
        if show_first_run:
            body += _render_first_run_setup(credentials_present, snapshot.policy['model'])
        reading_html = reading.home_card(connection) if (not status_filter and not topic_filter) else ''
        body += f'<div data-live-region="home-reading">{reading_html}</div>'
        show_strip = not topic_filter and status_filter in ('', 'blocked')
        unblock_html = recovery_ui.render_home_unblock_strip(
            connection,
            limit=(PAGE_SIZE if status_filter == 'blocked' else 5) if show_strip else 0,
            offset=start if status_filter == 'blocked' else 0,
            blocked_count=counts['blocked_count'] if not status_filter else 0,
            reader_items=reader_items,
        )
        body += f'<div data-live-region="home-unblock">{unblock_html}</div>'
        revisits_html = ''
        if not status_filter and not topic_filter and current_page == 1:
            from . import revisits
            revisits_html = revisits.ready_section(connection, back='home')
        body += f'<div data-live-region="home-revisits">{revisits_html}</div>'
        body += f'<div data-live-region="home-items"><h2>Source items</h2>{_bento_grid(items)}{pager}</div>'
        topics_section = ''
        if not status_filter and not topic_filter and (proposals or pages):
            topics_section = (
                '<h2>Topics in your archive</h2>'
                '<p class="meta">Membership comes from proposed topics and your corrections.</p>'
                + _topic_cards(proposals, pages, overview=False)
            )
        body += f'<div data-live-region="home-topics">{topics_section}</div>'
        return 'Home', body

    waiting_label = f'{waiting} waiting {"job" if waiting == 1 else "jobs"}'
    body = (
        '<p class="eyebrow">COLLECT → UNDERSTAND → CONNECT</p><h1>Your reading queue</h1>'
        '<p class="lead">Capture what matters. Connect it through retained evidence and your review.</p>'
        + _capture(expanded=True) + f'<p class="meta"><span data-engine-value="waiting_label">{waiting_label}</span> · '
        '<a href="/backlog">View work backlog</a></p>'
        + _text_capture()
    )
    batch_param = fields.get('batch', [''])[0].strip()
    if batch_param.isdigit():
        body += _batch_report(connection, int(batch_param))
    body += _recent_batches(connection)
    pause_html = ''
    if not snapshot.policy['analysis_enabled']:
        pause_html = ('<p class="warning"><strong>Background analysis is paused.</strong> '
                      'Links and notes are saved. Queued background work will resume when analysis is enabled. '
                      'An active analysis may finish. '
                      '<a href="/settings">Enable analysis in Settings</a>.</p>')
    body += f'<div data-live-region="inbox-pause">{pause_html}</div>'
    return 'Source inbox', body + f'<div data-live-region="inbox-items"><h2>Source items</h2>{_source_list(items)}{pager}</div>'

"""Durable runtime settings, status rendering, and background supervision."""

import html
import ipaddress
import re
from datetime import datetime, timezone
from pathlib import Path

from . import explanation_depth, scheduling
from .settings_store import settings, initialize

DEFAULT_MODEL = "gpt-6.2-sol"
_FORM_FIELDS = frozenset({
    "timezone", "hours_start", "hours_end", "workload_cap",
    "model", "explanation_depth",
    "allowed_hosts",
    "analysis_enabled",
    "discovery_enabled",
    "auto_approve_personal_links",
    "respect_personal_robots",
    "personal_policy_submitted",
    "plan_consent",
    "hosts_consent",
})
_MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,99}")
_DNS_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _credentials_present(credentials):
    if not credentials:
        return False
    try:
        return Path(credentials).is_file()
    except OSError:
        return False


def _checkbox(fields, name):
    value = fields.get(name, "")
    if value not in ("", "yes", "no"):
        raise ValueError(f"Invalid value for {name}.")
    return value == "yes"


def _validate_model(value):
    model = value.strip()
    if not model or len(model) > 100 or not _MODEL_RE.fullmatch(model):
        raise ValueError("Enter a valid model slug (1–100 safe characters).")
    return model


def _normalize_hosts(raw):
    if len(raw) > 2048:
        raise ValueError("Approved publisher hosts list exceeds 2048 characters.")
    unique = []
    seen = set()
    for part in raw.split(","):
        item = part.strip()
        if not item:
            continue
        if any(char.isspace() for char in item) or any(ch in item for ch in ("/", ":", "@", "*", "?", "#")):
            raise ValueError("Enter comma-separated exact public DNS hostnames without URLs, ports, or wildcards.")
        host = item.lower().rstrip(".")
        if not host or len(host) > 253:
            raise ValueError("Each approved publisher host must be a valid public DNS hostname.")
        if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
            raise ValueError("Localhost and .local hostnames are not allowed.")
        try:
            ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            pass
        else:
            raise ValueError("Use exact public DNS hostnames, not IP literals.")
        labels = host.split(".")
        if len(labels) < 2 or labels[-1].isdigit() or any(not _DNS_LABEL_RE.fullmatch(label) for label in labels):
            raise ValueError("Each approved publisher host must be an exact public DNS hostname.")
        if host not in seen:
            seen.add(host)
            unique.append(host)
    if len(unique) > 50:
        raise ValueError("Approve at most 50 publisher hosts.")
    return ",".join(unique)


def save(connection, fields, credentials):
    """Validate and durably persist owner runtime settings in a transaction."""
    if not isinstance(fields, dict):
        raise ValueError("Submit runtime settings as form fields.")
    unknown = set(fields) - _FORM_FIELDS
    if unknown:
        raise ValueError("Unknown runtime settings field.")
    if any(not isinstance(value, str) for value in fields.values()):
        raise ValueError("Submit each runtime settings field as text.")

    initialize(connection)
    manage_tx = not connection.in_transaction
    if manage_tx:
        connection.execute("BEGIN IMMEDIATE")
    try:
        current = settings(connection)
        policy = scheduling.validate(fields, current)
        analysis_enabled = _checkbox(fields, "analysis_enabled")
        discovery_enabled = _checkbox(fields, "discovery_enabled")
        personal_policy_submitted = _checkbox(fields, "personal_policy_submitted")
        if "auto_approve_personal_links" in fields:
            auto_approve_personal_links = _checkbox(fields, "auto_approve_personal_links")
        elif personal_policy_submitted:
            auto_approve_personal_links = False
        else:
            auto_approve_personal_links = bool(current["auto_approve_personal_links"])
        if "respect_personal_robots" in fields:
            respect_personal_robots = _checkbox(fields, "respect_personal_robots")
        elif personal_policy_submitted:
            respect_personal_robots = False
        else:
            respect_personal_robots = bool(current["respect_personal_robots"])
        plan_consent = _checkbox(fields, "plan_consent")
        hosts_consent = _checkbox(fields, "hosts_consent")
        model = _validate_model(fields["model"] if "model" in fields else current["model"])
        depth = fields.get("explanation_depth", current["explanation_depth"])
        if depth not in explanation_depth.PROFILES:
            raise ValueError("Choose a valid explanation depth: Modest, Fuller, or Deep.")
        allowed_hosts = _normalize_hosts(
            fields["allowed_hosts"] if "allowed_hosts" in fields else current["allowed_hosts"]
        )

        if analysis_enabled and not _credentials_present(credentials):
            raise ValueError("ChatGPT credential file is not configured; sign in before enabling analysis.")
        if analysis_enabled and not current["analysis_enabled"] and not plan_consent:
            raise ValueError("Confirm explicit ChatGPT plan usage consent before enabling analysis.")
        if allowed_hosts and allowed_hosts != current["allowed_hosts"] and not hosts_consent:
            raise ValueError("Confirm publisher retention and access approval for the updated approved hosts.")

        now = datetime.now(timezone.utc).isoformat()
        plan_consented_at = now if (analysis_enabled and plan_consent) else current["plan_consented_at"]
        hosts_approved_at = now if (allowed_hosts and hosts_consent) else current["hosts_approved_at"]

        connection.execute(
            "UPDATE runtime_settings SET analysis_enabled = ?, discovery_enabled = ?, "
            "auto_approve_personal_links = ?, respect_personal_robots = ?, "
            "model = ?, explanation_depth = ?, "
            "allowed_hosts = ?, plan_consented_at = ?, hosts_approved_at = ?, updated_at = ? WHERE id = 1",
            (
                int(analysis_enabled),
                int(discovery_enabled),
                int(auto_approve_personal_links),
                int(respect_personal_robots),
                model,
                depth,
                allowed_hosts,
                plan_consented_at,
                hosts_approved_at,
                now,
            ),
        )
        connection.execute("UPDATE runtime_settings SET timezone=?,hours_start=?,hours_end=?,workload_cap=? WHERE id=1", tuple(policy[name] for name in scheduling.COLUMNS))
        if manage_tx:
            connection.commit()
    except Exception:
        if manage_tx and connection.in_transaction:
            connection.rollback()
        raise
    return settings(connection)


def render(connection, credentials, supervisor=None, *, error=None):
    """Render the /settings HTML body fragment for the parent shell."""

    current = settings(connection)
    connected = _credentials_present(credentials)
    pauses = scheduling.active_pauses(connection)
    auth_pause = pauses["auth_pause"]
    pause = pauses["provider_pause"]

    analysis_state = "Enabled" if current["analysis_enabled"] else "Disabled"
    discovery_state = "Enabled" if current["discovery_enabled"] else "Disabled"
    cred_state = "Connected (credential file present)" if connected else "Not configured"
    if supervisor is None:
        runtime_state = "Manual / external"
    elif getattr(supervisor, "running", False):
        runtime_state = "Running"
    else:
        runtime_state = "Stopped"

    analysis_checked = " checked" if current["analysis_enabled"] else ""
    discovery_checked = " checked" if current["discovery_enabled"] else ""
    auto_approve_checked = " checked" if current["auto_approve_personal_links"] else ""
    respect_robots_checked = " checked" if current["respect_personal_robots"] else ""
    personal_hosts = current.get("personal_approved_hosts") or []
    if personal_hosts:
        personal_host_rows = "".join(
            '<li>'
            f'<strong>{html.escape(entry["host"])}</strong> '
            f'<span class="rt-muted">approved {html.escape(entry["approved_at"])}'
            + (f' · {html.escape(entry["reason"])}' if entry.get("reason") else "")
            + '</span> '
            '<form method="post" action="/hosts/revoke" style="display:inline">'
            f'<input type="hidden" name="host" value="{html.escape(entry["host"], quote=True)}">'
            '<button type="submit">Revoke</button>'
            '</form>'
            '</li>'
            for entry in personal_hosts
        )
        personal_hosts_body = f"<ul>{personal_host_rows}</ul>"
    else:
        personal_hosts_body = '<p class="rt-muted">No individual personal-capture hosts approved yet.</p>'

    error_banner = (
        f'<p class="rt-alert" role="alert">{html.escape(str(error))}</p>'
        if error
        else ""
    )
    pause_rows = []
    if auth_pause:
        pause_rows.append(
            f'<p class="rt-alert">Provider authentication pause: {html.escape(auth_pause)} '
            "· Owner action required (reconnect or resolve eligibility, then Retry job).</p>"
        )
    if pause:
        pause_reason = html.escape(pause[0])
        pause_until = html.escape(pause[1] or "not supplied; owner retry required")
        pause_rows.append(
            f'<p class="rt-alert">Provider pause: {pause_reason} · Observed provider reset (UTC): {pause_until}</p>'
        )
    pause_row = "".join(pause_rows)

    last_analysis_at = html.escape(current["last_analysis_at"] or "Never")
    last_analysis_status = html.escape(current["last_analysis_status"] or "Idle")
    last_analysis_error = (
        f'<p class="rt-err">Last analysis error: {html.escape(current["last_analysis_error"])}</p>'
        if current["last_analysis_error"]
        else ""
    )
    last_discovery_at = html.escape(current["last_discovery_at"] or "Never")
    last_discovery_status = html.escape(current["last_discovery_status"] or "Idle")
    last_discovery_error = (
        f'<p class="rt-err">Last discovery error: {html.escape(current["last_discovery_error"])}</p>'
        if current["last_discovery_error"]
        else ""
    )

    depth_options = "".join(
        f'<option value="{key}"{" selected" if key == current["explanation_depth"] else ""}>{label}</option>'
        for key, (label, _) in explanation_depth.PROFILES.items()
    )
    return (
        "<style>"
        ".rt-wrap{display:grid;gap:1.25rem;max-width:48rem}"
        ".rt-card{background:var(--panel,#141922);border:1px solid var(--line,#273142);border-radius:.75rem;padding:1.1rem 1.25rem;color:var(--ink,#e8edf5)}"
        ".rt-card h2,.rt-card h3{margin-top:0;color:var(--ink,#e8edf5)}"
        ".rt-meta{display:grid;grid-template-columns:repeat(auto-fit,minmax(12rem,1fr));gap:.75rem;margin:.75rem 0}"
        ".rt-stat{background:var(--bg,#0d1117);border:1px solid var(--line,#273142);border-radius:.5rem;padding:.65rem .8rem}"
        ".rt-stat small{display:block;color:var(--muted,#9aa7b8);margin-bottom:.2rem}"
        ".rt-stat strong{color:var(--ink,#e8edf5)}"
        ".rt-badge-on{color:var(--accent,#5ea8ff)}.rt-badge-warn{color:var(--gold,#e0b45c)}"
        ".rt-muted{color:var(--muted,#9aa7b8);font-size:.92rem}"
        ".rt-alert{border:1px solid var(--gold,#e0b45c);background:var(--bg,#0d1117);color:var(--gold,#e0b45c);padding:.65rem .8rem;border-radius:.5rem}"
        ".rt-err{color:var(--gold,#e0b45c);margin:.35rem 0 0}"
        ".rt-form{display:grid;gap:.9rem}"
        ".rt-field label{display:block;font-weight:600;margin-bottom:.25rem}"
        ".rt-check{display:flex;align-items:flex-start;gap:.55rem;cursor:pointer}"
        ".rt-check input[type=checkbox]{width:auto;margin:.25rem 0 0;flex:0 0 auto}"
        "</style>"
        '<section class="rt-wrap">'
        '<div class="rt-card">'
        "<h2>Runtime status</h2>"
        f"{error_banner}{pause_row}"
        '<div class="rt-meta">'
        f'<div class="rt-stat"><small>Background runtime</small><strong>{html.escape(runtime_state)}</strong></div>'
        f'<div class="rt-stat"><small>ChatGPT credentials</small><strong class="{"rt-badge-on" if connected else "rt-badge-warn"}">{html.escape(cred_state)}</strong></div>'
        f'<div class="rt-stat"><small>Background analysis</small><strong class="{"rt-badge-on" if current["analysis_enabled"] else "rt-badge-warn"}">{analysis_state}</strong></div>'
        f'<div class="rt-stat"><small>Scheduled discovery</small><strong class="{"rt-badge-on" if current["discovery_enabled"] else "rt-badge-warn"}">{discovery_state}</strong></div>'
        "</div>"
        f'<p class="rt-muted">Analysis tick: {last_analysis_at} ({last_analysis_status}) · '
        f"Discovery tick: {last_discovery_at} ({last_discovery_status})</p>"
        f"{last_analysis_error}{last_discovery_error}"
        "</div>"
        '<div class="rt-card">'
        "<h2>Runtime settings</h2>"
        '<form class="rt-form" method="post" action="/settings">'
        '<div class="rt-field">'
        '<label for="rt-model">ChatGPT model</label>'
        f'<input id="rt-model" name="model" type="text" required maxlength="100" value="{html.escape(current["model"], quote=True)}">'
        "</div>"
        '<div class="rt-field">'
        '<label for="rt-depth">Explanation depth for new analyses</label>'
        f'<select id="rt-depth" name="explanation_depth">{depth_options}</select>'
        '<p class="rt-muted">Modest: 200–300 words and two-sentence takeaways. Fuller (default): 300–500 words and takeaways of 2–4 sentences. Deep: 700–1000 words and expanded takeaways. The source determines how many distinct takeaways are worth keeping. Depth controls how fully each is explained. Brief summaries aim for 60–100 words. Soft targets depend on retained source material; thin sources may be shorter. Changes apply to future analyses; existing explanations stay as generated.</p>'
        '</div><div class="rt-field">'
        '<label for="rt-hosts">Approved publisher hosts (comma-separated public DNS hostnames)</label>'
        f'<input id="rt-hosts" name="allowed_hosts" type="text" maxlength="2048" placeholder="example.com, docs.example.org" value="{html.escape(current["allowed_hosts"], quote=True)}">'
        "</div>"
        '<label class="rt-check">'
        f'<input type="checkbox" name="hosts_consent" value="yes">'
        "<span>I have checked retention and access rules for any new or changed publisher hosts above and accept responsibility for fetching public pages from them.</span>"
        "</label>"
        '<label class="rt-check">'
        f'<input type="checkbox" name="analysis_enabled" value="yes"{analysis_checked}>'
        "<span>Enable background ChatGPT analysis (sequential, one job at a time). Disabling stops new analysis admissions; source acquisition can continue and an active call may finish.</span>"
        "</label>"
        '<label class="rt-check">'
        f'<input type="checkbox" name="plan_consent" value="yes">'
        "<span>I authorize sending retained public source text to the selected ChatGPT model using my configured ChatGPT plan credentials. Private notes are excluded, and plan limits depend on your account.</span>"
        "</label>"
        '<label class="rt-check">'
        f'<input type="checkbox" name="discovery_enabled" value="yes"{discovery_checked}>'
        "<span>Enable independent scheduled discovery for already-approved feed, arXiv, CISA KEV, and Hacker News sources.</span>"
        "</label>"
        '<input type="hidden" name="personal_policy_submitted" value="yes">'
        '<label class="rt-check">'
        f'<input type="checkbox" name="auto_approve_personal_links" value="yes"{auto_approve_checked}>'
        "<span>Auto-approve personal links (default on). Ordinary public HTTPS DNS hostnames on port 443 are acquired for that request only without pre-listing them. Plain HTTP hosts, public IP literals, internationalized names (including punycode), and uncertain hosts still ask for approval. Scheduled discovery and promoted discoveries always require approved hosts above.</span>"
        "</label>"
        '<label class="rt-check">'
        f'<input type="checkbox" name="respect_personal_robots" value="yes"{respect_robots_checked}>'
        "<span>Respect robots.txt for personal captures (default off). When off, personal captures skip robots.txt requests and cached decisions. When on, strict robots checks apply at every hop. Neither mode grants copyright or local retention permission. Scheduled discovery always enforces strict robots checks.</span>"
        "</label>"
        '<p class="rt-muted">Access and local retention: approving a host lets Holocron fetch public pages and retain extracted text locally. A public response or missing robots.txt does not establish retention rights. Changing policy settings applies to the next worker claim and does not replay blocked jobs.</p>'
        '<label>Timezone (IANA name)<input name="timezone" required value="' + html.escape(current['timezone'], quote=True) + '"></label>'
        '<label>Allowed hours start<input type="time" name="hours_start" required value="' + current['hours_start'] + '"></label>'
        '<label>Allowed hours end<input type="time" name="hours_end" required value="' + current['hours_end'] + '"></label>'
        '<p>Start is included; end is excluded. Equal times allow all day. Overnight windows and daylight saving time use the selected timezone.</p>'
        '<label>Optional workload cap<input type="number" name="workload_cap" min="1" max="10000" value="' + str(current['workload_cap'] or '') + '"></label>'
        '<p>Maximum analysis admissions in any rolling 24 hours, including retries. Blank means uncapped. This is your workload setting, not a provider allowance. Process now bypasses hours only, once on the next admission.</p>'
        '<button type="submit">Save runtime settings</button>'
        "</form>"
        "</div>"
        '<div class="rt-card">'
        "<h2>Approved hosts for personal captures</h2>"
        '<p class="rt-muted">Exact-host approvals remembered from one-click unblock actions. They apply only to personal captures (never subdomains, sibling hosts, or discovery jobs) and never override URL, port, DNS, private-network, TLS, downgrade, time, or size safety checks.</p>'
        f"{personal_hosts_body}"
        "</div>"
        "</section>"
    )


from .supervisor import Supervisor, _safe_error

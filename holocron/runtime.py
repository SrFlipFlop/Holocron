"""Durable runtime settings, status rendering, and background supervision."""

import hashlib
import html
import ipaddress
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path

from . import explanation_depth, reading, scheduling
from .settings_store import settings, initialize

DEFAULT_MODEL = "gpt-6.2-sol"
_FORM_FIELDS = frozenset({
    "timezone", "hours_start", "hours_end", "workload_cap",
    "model", "explanation_depth", "engine_setting",
    "allowed_hosts",
    "analysis_enabled",
    "discovery_enabled",
    "auto_approve_personal_links",
    "respect_personal_robots",
    "personal_policy_submitted",
    "mcp_enabled",
    "mcp_policy_submitted",
    "plan_consent",
    "hosts_consent",
    "reading_budget_minutes",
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


def credentials_configured(credentials):
    """Return whether a ChatGPT credentials file exists without reading its contents."""
    return _credentials_present(credentials)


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
        # Drawer forms may be stale. Apply one change against the locked
        # settings row, retaining normal HTML checkbox omission for /settings.
        if "engine_setting" in fields:
            setting = fields["engine_setting"]
            allowed = {"analysis_enabled", "auto_approve_personal_links",
                       "respect_personal_robots", "explanation_depth"}
            permitted = {"engine_setting", setting}
            if setting == "analysis_enabled" and fields.get(setting) == "yes":
                permitted.add("plan_consent")
            if setting not in allowed or setting not in fields or set(fields) - permitted:
                raise ValueError("Submit one Engine setting at a time.")
            fields = {
                "analysis_enabled": "yes" if current["analysis_enabled"] else "no",
                "discovery_enabled": "yes" if current["discovery_enabled"] else "no",
                **fields,
            }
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
        mcp_policy_submitted = _checkbox(fields, "mcp_policy_submitted")
        if "mcp_enabled" in fields:
            mcp_enabled = _checkbox(fields, "mcp_enabled")
        elif mcp_policy_submitted:
            mcp_enabled = False
        else:
            mcp_enabled = bool(current["mcp_enabled"])
        plan_consent = _checkbox(fields, "plan_consent")
        hosts_consent = _checkbox(fields, "hosts_consent")
        model = _validate_model(fields["model"] if "model" in fields else current["model"])
        depth = fields.get("explanation_depth", current["explanation_depth"])
        if not explanation_depth.is_valid(depth):
            depth_labels = [opt.label for opt in explanation_depth.options()]
            raise ValueError(
                f"Choose a valid explanation depth: {', '.join(depth_labels[:-1])}, or {depth_labels[-1]}."
            )
        # Omitted by drawer forms: keep the stored budget. A change rebuilds today's selection on its next view.
        reading_budget = (reading.parse_budget(fields["reading_budget_minutes"])
                          if "reading_budget_minutes" in fields else None)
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
            "mcp_enabled = ?, model = ?, explanation_depth = ?, "
            "allowed_hosts = ?, plan_consented_at = ?, hosts_approved_at = ?, updated_at = ? WHERE id = 1",
            (
                int(analysis_enabled),
                int(discovery_enabled),
                int(auto_approve_personal_links),
                int(respect_personal_robots),
                int(mcp_enabled),
                model,
                depth,
                allowed_hosts,
                plan_consented_at,
                hosts_approved_at,
                now,
            ),
        )
        connection.execute("UPDATE runtime_settings SET timezone=?,hours_start=?,hours_end=?,workload_cap=? WHERE id=1", tuple(policy[name] for name in scheduling.COLUMNS))
        if reading_budget is not None:
            reading.set_budget(connection, reading_budget)
        if manage_tx:
            connection.commit()
    except Exception:
        if manage_tx and connection.in_transaction:
            connection.rollback()
        raise
    return settings(connection)


def manage_mcp_token(connection, action):
    """Generate/rotate or revoke the local read-only MCP bearer token."""
    if action not in ("generate", "revoke"):
        raise ValueError("Choose generate or revoke for the MCP bearer token.")
    initialize(connection)
    now = datetime.now(timezone.utc).isoformat()
    manage_tx = not connection.in_transaction
    if manage_tx:
        connection.execute("BEGIN IMMEDIATE")
    try:
        if action == "generate":
            token = secrets.token_urlsafe(32)
            digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
            connection.execute(
                "UPDATE runtime_settings SET mcp_token_hash = ?, updated_at = ? WHERE id = 1",
                (digest, now),
            )
            result = {
                "token": token,
                "mcp_token_configured": True,
                "mcp_enabled": settings(connection)["mcp_enabled"],
            }
        else:
            connection.execute(
                "UPDATE runtime_settings SET mcp_token_hash = '', mcp_enabled = 0, updated_at = ? WHERE id = 1",
                (now,),
            )
            result = {
                "revoked": True,
                "mcp_token_configured": False,
                "mcp_enabled": False,
            }
        if manage_tx:
            connection.commit()
    except Exception:
        if manage_tx and connection.in_transaction:
            connection.rollback()
        raise
    return result


def render(connection, credentials, supervisor=None, *, error=None, mcp_token=None, mcp_notice=None):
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
    mcp_checked = " checked" if current["mcp_enabled"] else ""
    mcp_state = "Enabled" if current["mcp_enabled"] else "Disabled"
    mcp_token_state = "Configured" if current["mcp_token_configured"] else "Not configured"
    mcp_banner = ""
    if mcp_token:
        mcp_banner = (
            '<div class="rt-alert" role="status">'
            "<p><strong>Copy this local MCP bearer token now.</strong> "
            "Holocron stores only its SHA-256 digest and will not show this token again.</p>"
            f'<p><code data-mcp-token style="word-break:break-all">{html.escape(mcp_token)}</code></p>'
            "</div>"
        )
    elif mcp_notice:
        mcp_banner = f'<p class="rt-alert" role="status">{html.escape(str(mcp_notice))}</p>'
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
        f'<option value="{opt.key}"{" selected" if opt.key == current["explanation_depth"] else ""}>{opt.label}</option>'
        for opt in explanation_depth.options()
    )
    return (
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
        f'<p class="rt-muted">{html.escape(explanation_depth.settings_help())}</p>'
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
        '<input type="hidden" name="mcp_policy_submitted" value="yes">'
        '<label class="rt-check">'
        f'<input type="checkbox" name="mcp_enabled" value="yes"{mcp_checked}>'
        "<span>Enable opt-in local read-only MCP endpoint (<code>POST /mcp</code>). Loopback-only with bearer authentication; exposes bounded search, one-hop relationship lookup, and evidence retrieval without private notes, drafts, or credentials.</span>"
        "</label>"
        '<div class="rt-field">'
        '<label for="rt-reading-budget">Reading time budget (minutes)</label>'
        f'<input id="rt-reading-budget" name="reading_budget_minutes" type="number" inputmode="numeric" '
        f'min="{reading.MIN_BUDGET}" max="{reading.MAX_BUDGET}" step="1" required value="{reading.budget(connection)}">'
        '<p class="rt-muted">How long a <a href="/reading">reading selection</a> may take. Changing it builds a fresh '
        'selection the next time you open it.</p>'
        '</div>'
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
        "<h2>Local read-only MCP</h2>"
        f"{mcp_banner}"
        '<div class="rt-meta">'
        f'<div class="rt-stat"><small>Endpoint</small><strong class="{"rt-badge-on" if current["mcp_enabled"] else "rt-badge-warn"}">{mcp_state}</strong></div>'
        f'<div class="rt-stat"><small>Bearer token</small><strong class="{"rt-badge-on" if current["mcp_token_configured"] else "rt-badge-warn"}">{mcp_token_state}</strong></div>'
        "</div>"
        '<p class="rt-muted">Bound to loopback (<code>127.0.0.1</code>, <code>localhost</code>, or <code>[::1]</code>) on <code>POST /mcp</code>. Toggle enablement in Runtime settings above, then generate a bearer token below. Only a SHA-256 digest is stored.</p>'
        '<div style="display:flex;flex-wrap:wrap;gap:10px;margin-top:10px">'
        '<form method="post" action="/settings/mcp-token">'
        '<input type="hidden" name="action" value="generate">'
        f'<button type="submit">{"Rotate bearer token" if current["mcp_token_configured"] else "Generate bearer token"}</button>'
        "</form>"
        '<form method="post" action="/settings/mcp-token">'
        '<input type="hidden" name="action" value="revoke">'
        '<button type="submit">Revoke token and disable</button>'
        "</form>"
        "</div>"
        "</div>"
        '<div class="rt-card">'
        "<h2>Approved hosts for personal captures</h2>"
        '<p class="rt-muted">Exact-host approvals remembered from one-click unblock actions. They apply only to personal captures (never subdomains, sibling hosts, or discovery jobs) and never override URL, port, DNS, private-network, TLS, downgrade, time, or size safety checks.</p>'
        f"{personal_hosts_body}"
        "</div>"
        "</section>"
    )


from .supervisor import Supervisor, _safe_error

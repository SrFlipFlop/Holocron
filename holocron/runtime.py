"""Durable runtime settings, status rendering, and background supervision."""

import hashlib
import html
import ipaddress
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path

from . import agy_provider, chatgpt_auth, explanation_depth, reading, scheduling
from .agy_provider import AgyConfig
from .redaction import redact_text
from .settings_store import settings, initialize

DEFAULT_MODEL = "gpt-6.2-sol"
VALID_PROVIDERS = ("chatgpt", "agy")
_FORM_FIELDS = frozenset({
    "timezone", "hours_start", "hours_end", "workload_cap",
    "provider", "model", "agy_model", "explanation_depth", "engine_setting",
    "allowed_hosts",
    "analysis_enabled",
    "discovery_enabled",
    "auto_approve_personal_links",
    "respect_personal_robots",
    "personal_policy_submitted",
    "mcp_enabled",
    "mcp_policy_submitted",
    "plan_consent",
    "agy_consent",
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


def save(connection, fields, credentials, *, agy_config=None):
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
        engine_setting = fields.get("engine_setting")
        # Engine forms may be stale. Apply one change against the locked
        # settings row, retaining normal HTML checkbox omission for /settings.
        if engine_setting is not None:
            allowed = {"provider", "analysis_enabled", "auto_approve_personal_links",
                       "respect_personal_robots", "explanation_depth", "model", "agy_model",
                       "reading_budget_minutes", "allowed_hosts", "discovery_enabled",
                       "timezone", "mcp_enabled"}
            permitted = {"engine_setting", engine_setting}
            if engine_setting == "timezone":
                permitted.update(scheduling.COLUMNS)
            if engine_setting == "allowed_hosts":
                permitted.add("hosts_consent")
            if engine_setting == "analysis_enabled" and fields.get(engine_setting) == "yes":
                permitted.update(("plan_consent", "agy_consent"))
            if engine_setting not in allowed or engine_setting not in fields or set(fields) - permitted:
                raise ValueError("Submit one Engine setting at a time.")
            fields = {
                "analysis_enabled": "yes" if current["analysis_enabled"] else "no",
                "discovery_enabled": "yes" if current["discovery_enabled"] else "no",
                **fields,
            }
            if engine_setting == "provider":
                fields["analysis_enabled"] = "no"
        provider = fields.get("provider", current["provider"]).strip()
        if provider not in VALID_PROVIDERS:
            raise ValueError("Choose a valid analysis provider (chatgpt or agy).")
        provider_changed = provider != current["provider"]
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
        agy_consent = _checkbox(fields, "agy_consent")
        hosts_consent = _checkbox(fields, "hosts_consent")
        if engine_setting == "model" and provider == "agy":
            model = current["model"]
            agy_model = _validate_model(fields["model"])
        elif engine_setting == "agy_model":
            model = current["model"]
            agy_model = _validate_model(fields["agy_model"])
        else:
            model = _validate_model(fields["model"] if "model" in fields else current["model"])
            if "agy_model" in fields:
                raw_agy_model = fields["agy_model"].strip()
                agy_model = _validate_model(raw_agy_model) if raw_agy_model else ""
            else:
                agy_model = current["agy_model"]
        depth = fields.get("explanation_depth", current["explanation_depth"])
        if not explanation_depth.is_valid(depth):
            depth_labels = [opt.label for opt in explanation_depth.options()]
            raise ValueError(
                f"Choose a valid explanation depth: {', '.join(depth_labels[:-1])}, or {depth_labels[-1]}."
            )
        # Omitted by partial forms: keep the stored budget. A change rebuilds today's selection on its next view.
        reading_budget = (reading.parse_budget(fields["reading_budget_minutes"])
                          if "reading_budget_minutes" in fields else None)
        allowed_hosts = _normalize_hosts(
            fields["allowed_hosts"] if "allowed_hosts" in fields else current["allowed_hosts"]
        )

        enabling_analysis = analysis_enabled and (not current["analysis_enabled"] or provider_changed)
        if enabling_analysis:
            if provider == "agy":
                if not agy_model:
                    raise ValueError("Choose and save an available Antigravity model before enabling analysis.")
                agy_status = agy_provider.probe_status(agy_config or AgyConfig())
                if not agy_status.cli_installed:
                    raise ValueError("Antigravity CLI (agy) is not installed; install agy before enabling analysis.")
                if not agy_status.isolation_available:
                    raise ValueError(agy_status.isolation_error or "Bubblewrap isolation is unavailable; refusing to enable agy.")
                if not agy_status.signed_in:
                    raise ValueError("Antigravity isolated profile is not signed in; run python3 -m holocron.agy_auth sign-in before enabling analysis.")
                if not agy_consent:
                    raise ValueError("Confirm explicit Google Antigravity usage consent before enabling analysis.")
            else:
                if not _credentials_present(credentials):
                    raise ValueError("ChatGPT credential file is not configured; sign in before enabling analysis.")
                if not plan_consent:
                    raise ValueError("Confirm explicit ChatGPT plan usage consent before enabling analysis.")
        if allowed_hosts and allowed_hosts != current["allowed_hosts"] and not hosts_consent:
            raise ValueError("Confirm publisher retention and access approval for the updated approved hosts.")

        now = datetime.now(timezone.utc).isoformat()
        plan_consented_at = now if (provider == "chatgpt" and analysis_enabled and plan_consent) else current["plan_consented_at"]
        agy_consented_at = now if (provider == "agy" and analysis_enabled and agy_consent) else current["agy_consented_at"]
        hosts_approved_at = now if (allowed_hosts and hosts_consent) else current["hosts_approved_at"]

        if provider_changed:
            # Clear prior provider's pause so switching providers never wedges the new route.
            connection.execute("DELETE FROM provider_auth_pause")
            connection.execute("DELETE FROM provider_pause")

        connection.execute(
            "UPDATE runtime_settings SET analysis_enabled = ?, discovery_enabled = ?, "
            "auto_approve_personal_links = ?, respect_personal_robots = ?, "
            "mcp_enabled = ?, provider = ?, model = ?, agy_model = ?, explanation_depth = ?, "
            "allowed_hosts = ?, plan_consented_at = ?, agy_consented_at = ?, hosts_approved_at = ?, updated_at = ? WHERE id = 1",
            (
                int(analysis_enabled),
                int(discovery_enabled),
                int(auto_approve_personal_links),
                int(respect_personal_robots),
                int(mcp_enabled),
                provider,
                model,
                agy_model,
                depth,
                allowed_hosts,
                plan_consented_at,
                agy_consented_at,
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


def discover_models(credentials, *, provider="chatgpt", agy_config=None):
    if provider == "agy":
        return agy_provider.discover_models(agy_config or AgyConfig())
    return sorted({m["slug"] for m in chatgpt_auth.available_models(credentials)
                   if _MODEL_RE.fullmatch(m["slug"])})


def _setting(name, section="setup"):
    return (
        f'<input type="hidden" name="engine_setting" value="{name}">'
        f'<input type="hidden" name="return_to" value="/engine#{section}">'
    )


def _toggle(current, name, label, help_text, form, section, on="On"):
    enabled = current[name]
    return (
        '<div class="set-row">'
        f'<div><strong>{label}</strong><p>{help_text}</p></div>'
        f'<form class="eng-inline-form" method="post" action="/settings" data-form="{form}">'
        f'{_setting(name, section)}'
        f'<input type="hidden" name="{name}" value="{"no" if enabled else "yes"}">'
        f'<button class="switch{" on" if enabled else ""}" aria-label="{label}" aria-pressed="{str(enabled).lower()}">'
        f'{on if enabled else "Off"}</button></form></div>'
    )


def _analysis_form(current, available, *, provider="chatgpt"):
    if current["analysis_enabled"]:
        button = ('<input type="hidden" name="analysis_enabled" value="no">'
                  '<button type="submit">Pause background analysis</button>')
    else:
        disabled = "" if available else " disabled"
        if provider == "agy":
            action = "Resume analysis" if current["agy_consented_at"] else "Enable analysis"
            consent_name = "agy_consent"
            consent_text = (
                "I authorize sending retained source text, metadata and task prompts to the selected "
                "Google Antigravity (agy) model inside a bwrap-isolated environment. Private notes, "
                "repository files, host hooks and ChatGPT credentials are excluded. Paid AI credit overages "
                "are disabled (useG1Credits: false); account/PAYG billing depends on my plan."
            )
        else:
            action = "Resume analysis" if current["plan_consented_at"] else "Enable analysis"
            consent_name = "plan_consent"
            consent_text = (
                "I authorize sending retained source text to the selected ChatGPT model using my plan allowance. "
                "Private notes are excluded. Limits depend on my account."
            )
        button = (
            '<input type="hidden" name="analysis_enabled" value="yes">'
            '<label class="rt-check">'
            f'<input type="checkbox" name="{consent_name}" value="yes" required{disabled}>'
            f'<span>{consent_text}</span></label>'
            f'<button type="submit"{disabled}>{action}</button>'
        )
    return (
        '<h3>3. Background analysis</h3>'
        '<p>Queued sources run one at a time. Pausing stops new analyses. Capture continues and an active call may finish.</p>'
        '<form class="eng-consent-form" method="post" action="/settings" data-form="analysis">'
        f'{_setting("analysis_enabled")}{button}</form>'
    )


def _model_picker(saved, models, *, provider="chatgpt"):
    options = "".join(
        f'<option value="{html.escape(slug)}"{" selected" if saved == slug else ""}>{html.escape(slug)}</option>'
        for slug in models or []
    )
    disabled = "" if models else " disabled"
    warning = ""
    if models is not None and not models:
        if provider == "agy":
            warning = ('<p class="rt-alert">No models are available. Check Antigravity account eligibility, '
                       'sign in again via agy_auth, then refresh models.</p>')
        else:
            warning = ('<p class="rt-alert">No models are available. Check ChatGPT plan eligibility, '
                       'sign in again, then refresh models.</p>')
    elif models and saved not in models:
        warning = '<p class="rt-alert">Saved model unavailable. Choose and save a listed model.</p>'
    label = "Antigravity model" if provider == "agy" else "ChatGPT model"
    shown = html.escape(saved) if saved else "Not selected"
    return (
        '<h3>2. Choose a model</h3>'
        f'<p>Current model · <strong>{shown}</strong>. Changes apply to the next analysis. Active jobs keep their model.</p>'
        '<form method="post" action="/engine/models"><button>Refresh models</button></form>'
        f'{warning}'
        '<form class="eng-depth-form" method="post" action="/settings">'
        f'{_setting("model")}'
        f'<label for="rt-model">{label}</label>'
        f'<select id="rt-model" name="model" required{disabled}>'
        f'<option value="">Choose a model</option>{options}</select>'
        f'<button{disabled}>Save model</button></form>'
    )


def pause_messages(pauses):
    auth = pauses["auth_pause"]
    limit = pauses["provider_pause"]
    auth_message = (f"Provider authentication pause: {redact_text(auth)}. Reconnect and retry the job in Queue."
                    if auth else "")
    limit_message = ""
    if limit:
        reason, reset = limit
        action = f"Wait until the observed reset (UTC) {reset}." if reset else "Check plan limits before retrying."
        limit_message = f"Provider pause: {redact_text(reason)}. {action}"
    return {"auth": auth_message, "provider": limit_message}


def _pause_alerts(connection):
    messages = pause_messages(scheduling.active_pauses(connection))
    return "".join(
        f'<div class="eng-alert" data-engine-alert="{key}" role="alert"{"" if message else " hidden"}>'
        f'{html.escape(message)}</div>'
        for key, message in messages.items()
    )


def render(connection, credentials, supervisor=None, *, models=None, summary="", error=None, mcp_token=None, mcp_notice=None, agy_config=None):
    """Render the /settings HTML body fragment for the parent shell."""

    current = settings(connection)
    provider = current["provider"]
    connected = _credentials_present(credentials)
    agy_status = agy_provider.probe_status(agy_config or AgyConfig()) if provider == "agy" else None
    analysis_state = "Enabled" if current["analysis_enabled"] else "Disabled"
    discovery_state = "Enabled" if current["discovery_enabled"] else "Disabled"
    cred_state = "Connected (credential file present)" if connected else "Not configured"
    active_auth_label = "Antigravity CLI" if provider == "agy" else "ChatGPT credentials"
    active_auth_state = agy_status.auth_label if agy_status is not None else cred_state
    active_auth_ok = agy_status.ready if agy_status is not None else connected
    if supervisor is None:
        runtime_state = "Manual / external"
    elif getattr(supervisor, "running", False):
        runtime_state = "Running"
    else:
        runtime_state = "Stopped"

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
    last_analysis_at = html.escape(current["last_analysis_at"] or "Never")
    last_analysis_status = html.escape(current["last_analysis_status"] or "Idle")
    last_analysis_error = (
        f'<p class="rt-err">Last analysis error: {html.escape(redact_text(current["last_analysis_error"]))}</p>'
        if current["last_analysis_error"]
        else ""
    )
    last_discovery_at = html.escape(current["last_discovery_at"] or "Never")
    last_discovery_status = html.escape(current["last_discovery_status"] or "Idle")
    last_discovery_error = (
        f'<p class="rt-err">Last discovery error: {html.escape(redact_text(current["last_discovery_error"]))}</p>'
        if current["last_discovery_error"]
        else ""
    )

    depth_options = "".join(
        f'<option value="{opt.key}"{" selected" if opt.key == explanation_depth.normalize(current["explanation_depth"]) else ""}>{opt.label}</option>'
        for opt in explanation_depth.options()
    )
    if provider == "agy":
        active_model = current["agy_model"]
        analysis_available = agy_status.ready and not error and bool(active_model) and (models is None or active_model in models)
        iso_label = "Available (bwrap)" if agy_status.isolation_available else (agy_status.isolation_error or "Unavailable")
        cli_label = (f"Installed ({agy_status.cli_version})" if agy_status.cli_version else "Installed") if agy_status.cli_installed else "Not installed"
        auth_note = (f'<p class="rt-alert">{html.escape(agy_status.auth_error)}</p>' if agy_status.auth_error else "")
        account_section = (
            f'<div class="rt-meta">'
            f'<div class="rt-stat"><small>agy CLI</small><strong class="{"rt-badge-on" if agy_status.cli_installed else "rt-badge-warn"}">{html.escape(cli_label)}</strong></div>'
            f'<div class="rt-stat"><small>Isolation</small><strong class="{"rt-badge-on" if agy_status.isolation_available else "rt-badge-warn"}">{html.escape(iso_label)}</strong></div>'
            f'<div class="rt-stat"><small>Authentication</small><strong class="{"rt-badge-on" if agy_status.signed_in else "rt-badge-warn"}">{html.escape(agy_status.auth_label)}</strong></div>'
            f'</div>'
            f'{auth_note}'
            '<p>Sign in once using an isolated profile on the host (separate from your personal <code>~/.gemini</code> and keyring). Then refresh models below.</p>'
            '<code class="setup-code">python3 -m holocron.agy_auth sign-in</code>'
            '<p class="rt-muted">Data sent: retained source text, metadata, coverage and task prompts over stdin in a bwrap jail with empty read-only config and work mounts. '
            'Excluded: private notes, repository files, host hooks and ChatGPT credentials. Paid overages are disabled (<code>useG1Credits: false</code>).</p>'
        )
    else:
        active_model = current["model"]
        analysis_available = connected and not error and (models is None or active_model in models)
        account_section = (
            f'<strong>{html.escape(cred_state)}</strong>'
            '<p>Sign in or reconnect from the Holocron directory on the host. Complete browser consent, then refresh models here to verify access.</p>'
            '<code class="setup-code">python3 -m holocron.chatgpt_auth sign-in</code>'
            '<p class="rt-muted">For a custom credentials file, append <code>--credentials PATH</code> matching the app.</p>'
        )
    provider_selector = (
        '<form class="eng-depth-form" method="post" action="/settings" data-form="provider">'
        f'{_setting("provider")}'
        '<label for="rt-provider">Provider</label>'
        '<select id="rt-provider" name="provider">'
        f'<option value="chatgpt"{" selected" if provider == "chatgpt" else ""}>ChatGPT plan</option>'
        f'<option value="agy"{" selected" if provider == "agy" else ""}>Google Antigravity (agy CLI)</option>'
        '</select>'
        '<button type="submit">Switch provider</button></form>'
        '<p class="rt-muted">Switching providers pauses background analysis and clears the previous provider pause. '
        'Applies to queued and future attempts for source analyses, topic compilations, consultations and practical exercises. '
        'Active jobs keep their admitted provider and model. No automatic provider fallback.</p>'
    )
    analysis = _analysis_form(current, analysis_available, provider=provider)
    auto = _toggle(current, "auto_approve_personal_links", "Auto-approve personal links",
                   "Fetch ordinary public HTTPS hosts on port 443 per request. Other hosts still require approval.",
                   "auto-approve", "acquisition")
    robots = _toggle(current, "respect_personal_robots", "Respect robots.txt (personal)",
                     "Off skips personal robots checks. Strict checks every hop. Discovery always enforces robots rules.",
                     "robots", "acquisition", "Strict")
    discovery = _toggle(current, "discovery_enabled", "Scheduled discovery",
                        "Poll approved feed, arXiv, CISA KEV and Hacker News sources independently of analysis.",
                        "discovery", "discovery")
    mcp = _toggle(current, "mcp_enabled", "Local read-only MCP",
                  "Allow bounded search, relationship lookup and evidence retrieval without private notes, drafts or credentials.",
                  "mcp", "advanced")
    return (
        '<section class="rt-wrap"><h1>Engine</h1>'
        f'{error_banner}{mcp_banner}{_pause_alerts(connection)}'
        '<nav class="eng-links" aria-label="Engine sections">'
        '<a href="#setup">Setup</a><a href="#engine-summary">Queue &amp; usage</a>'
        '<a href="#acquisition">Acquisition</a><a href="#discovery">Discovery</a>'
        '<a href="#schedule">Schedule</a><a href="#advanced">Advanced</a></nav>'
        '<section id="setup" class="rt-card"><h2>Analysis setup</h2>'
        '<h3>1. Connect your account</h3>'
        f'{provider_selector}'
        f'{account_section}'
        f'{_model_picker(active_model, models, provider=provider)}'
        '<form class="eng-depth-form" method="post" action="/settings" data-form="depth">'
        f'{_setting("explanation_depth")}'
        '<label for="engine-depth">Explanation depth for new analyses</label>'
        f'<select id="engine-depth" name="explanation_depth">{depth_options}</select>'
        '<button>Save depth</button></form>'
        f'<p class="rt-muted">{html.escape(explanation_depth.settings_help())}</p>'
        f'{analysis}</section>'
        f'{summary}'
        '<div class="rt-card">'
        "<h2>Runtime status</h2>"
        '<div class="rt-meta">'
        f'<div class="rt-stat"><small>Background runtime</small><strong>{html.escape(runtime_state)}</strong></div>'
        f'<div class="rt-stat"><small>Active provider</small><strong>{"Google Antigravity (agy)" if provider == "agy" else "ChatGPT plan"}</strong></div>'
        f'<div class="rt-stat"><small>{html.escape(active_auth_label)}</small><strong class="{"rt-badge-on" if active_auth_ok else "rt-badge-warn"}">{html.escape(active_auth_state)}</strong></div>'
        f'<div class="rt-stat"><small>Background analysis</small><strong class="{"rt-badge-on" if current["analysis_enabled"] else "rt-badge-warn"}">{analysis_state}</strong></div>'
        f'<div class="rt-stat"><small>Scheduled discovery</small><strong class="{"rt-badge-on" if current["discovery_enabled"] else "rt-badge-warn"}">{discovery_state}</strong></div>'
        "</div>"
        f'<p class="rt-muted">Analysis tick: {last_analysis_at} ({last_analysis_status}) · '
        f"Discovery tick: {last_discovery_at} ({last_discovery_status})</p>"
        f"{last_analysis_error}{last_discovery_error}"
        "</div>"
        '<div class="rt-card">'
        '<h2 id="acquisition">Acquisition</h2>'
        f'{auto}{robots}'
        '<h3>Approved hosts for personal captures</h3>'
        '<p class="rt-muted">Exact-host approvals apply only to personal captures, never subdomains or discovery jobs. Network safety checks still apply.</p>'
        f'{personal_hosts_body}'
        '</div><div class="rt-card">'
        '<h2 id="discovery">Discovery</h2>'
        f'{discovery}'
        '<form method="post" action="/settings">'
        f'{_setting("allowed_hosts", "discovery")}'
        '<div class="rt-field">'
        '<label for="rt-hosts">Approved publisher hosts (comma-separated public DNS hostnames)</label>'
        f'<input id="rt-hosts" name="allowed_hosts" type="text" maxlength="2048" placeholder="example.com, docs.example.org" value="{html.escape(current["allowed_hosts"], quote=True)}">'
        "</div>"
        '<label class="rt-check">'
        f'<input type="checkbox" name="hosts_consent" value="yes">'
        "<span>I have checked retention and access rules for any new or changed publisher hosts above and accept responsibility for fetching public pages from them.</span>"
        "</label>"
        '<p class="rt-muted">Approval permits fetching public pages and retaining extracted text locally. A public response or missing robots.txt does not establish retention rights. Changes apply on the next worker claim and never replay blocked jobs.</p>'
        '<button>Save approved hosts</button></form></div>'
        '<div class="rt-card"><h2>Reading</h2>'
        '<form class="rt-form" method="post" action="/settings">'
        f'{_setting("reading_budget_minutes", "rt-reading-budget")}'
        '<div class="rt-field">'
        '<label for="rt-reading-budget">Reading time budget (minutes)</label>'
        f'<input id="rt-reading-budget" name="reading_budget_minutes" type="number" inputmode="numeric" '
        f'min="{reading.MIN_BUDGET}" max="{reading.MAX_BUDGET}" step="1" required value="{reading.budget(connection)}">'
        '<p class="rt-muted">How long a <a href="/reading">reading selection</a> may take. Changing it builds a fresh '
        'selection the next time you open it.</p>'
        '</div>'
        '<button>Save reading time</button></form></div>'
        '<div class="rt-card"><h2 id="schedule">Scheduling &amp; workload</h2>'
        '<form class="rt-form" method="post" action="/settings">'
        f'{_setting("timezone", "schedule")}'
        '<label>Timezone (IANA name)<input name="timezone" required value="' + html.escape(current['timezone'], quote=True) + '"></label>'
        '<label>Allowed hours start<input type="time" name="hours_start" required value="' + current['hours_start'] + '"></label>'
        '<label>Allowed hours end<input type="time" name="hours_end" required value="' + current['hours_end'] + '"></label>'
        '<p>Start is included; end is excluded. Equal times allow all day. Overnight windows and daylight saving time use the selected timezone.</p>'
        '<label>Optional workload cap<input type="number" name="workload_cap" min="1" max="10000" value="' + str(current['workload_cap'] or '') + '"></label>'
        '<p>Maximum analysis admissions in any rolling 24 hours, including retries. Blank means uncapped. This is your workload setting, not a provider allowance. Process now bypasses hours only, once on the next admission.</p>'
        '<button type="submit">Save schedule</button>'
        "</form>"
        "</div>"
        '<div class="rt-card">'
        '<h2 id="advanced">Advanced</h2>'
        f'{mcp}'
        '<div class="rt-meta">'
        f'<div class="rt-stat"><small>Endpoint</small><strong class="{"rt-badge-on" if current["mcp_enabled"] else "rt-badge-warn"}">{mcp_state}</strong></div>'
        f'<div class="rt-stat"><small>Bearer token</small><strong class="{"rt-badge-on" if current["mcp_token_configured"] else "rt-badge-warn"}">{mcp_token_state}</strong></div>'
        "</div>"
        '<p class="rt-muted">Bound to loopback (<code>127.0.0.1</code>, <code>localhost</code>, or <code>[::1]</code>) on <code>POST /mcp</code>. Enable the local endpoint above, then generate a bearer token below. Only a SHA-256 digest is stored.</p>'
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
        "</section>"
    )


from .supervisor import Supervisor, _safe_error

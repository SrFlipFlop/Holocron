"""Durable runtime settings, status rendering, and background supervision."""

import hashlib
import html
import ipaddress
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import activity_queries, activity_views, agy_provider, chatgpt_auth, explanation_depth, reading, scheduling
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


def _provider_usage_rollups(connection, now_iso):
    """Return honest per-provider rollups separated into measured, estimated, and unavailable."""
    try:
        by_provider_model = activity_queries.aggregates(connection, None, "", now_iso, "provider")
    except sqlite3.OperationalError:
        return {}
    rollups = {}
    for (prov, _model, _billing), bucket in by_provider_model.items():
        agg = rollups.setdefault(prov, {
            "attempts": 0,
            "measured_attempts": 0,
            "estimated_attempts": 0,
            "unavailable_attempts": 0,
            "no_inference_attempts": 0,
            "partial_measured": 0,
            "in_qty": 0, "in_known": 0,
            "out_qty": 0, "out_known": 0,
            "tot_qty": 0, "tot_known": 0,
            "est_in": 0, "est_in_known": 0,
            "est_out": 0, "est_out_known": 0,
            "units": set(),
            "est_units": set(),
        })
        for key in ("attempts", "measured_attempts", "estimated_attempts", "unavailable_attempts",
                    "no_inference_attempts", "partial_measured", "in_known", "out_known",
                    "tot_known", "est_in_known", "est_out_known"):
            agg[key] += int(bucket.get(key) or 0)
        for key in ("in_qty", "out_qty", "tot_qty", "est_in", "est_out"):
            val = bucket.get(key)
            if val is not None:
                agg[key] += int(val)
        agg["units"].update(bucket.get("units") or set())
        agg["est_units"].update(bucket.get("est_units") or set())
    return rollups


def _fmt_qty_partial(value, known, total, label, *, prefix=""):
    if not known or value is None:
        return f"unknown {label}"
    text = f"{prefix}{value:,} {label}"
    if known < total:
        text += f" ({known}/{total} known)"
    return text


def _fmt_bucket_measured(bucket):
    if not bucket or not bucket["measured_attempts"]:
        return "None reported yet"
    m = bucket["measured_attempts"]
    unit = ", ".join(sorted(bucket["units"])) or "tokens"
    in_s = _fmt_qty_partial(bucket["in_qty"], bucket["in_known"], m, "in")
    out_s = _fmt_qty_partial(bucket["out_qty"], bucket["out_known"], m, "out")
    tot_s = _fmt_qty_partial(bucket["tot_qty"], bucket["tot_known"], m, f"total {unit}")
    suffix = f"; {bucket['partial_measured']} partial" if bucket["partial_measured"] else ""
    return f"{in_s} / {out_s} / {tot_s} ({m} measured{suffix})"


def _fmt_bucket_estimated(bucket):
    if not bucket or not bucket["estimated_attempts"]:
        return "No local estimates"
    e = bucket["estimated_attempts"]
    unit = ", ".join(sorted(bucket["est_units"])) or "est. tokens"
    ein = _fmt_qty_partial(bucket["est_in"], bucket["est_in_known"], e, "in", prefix="~")
    eout = _fmt_qty_partial(bucket["est_out"], bucket["est_out_known"], e, "out", prefix="~")
    return f"{ein} / {eout} {unit} ({e} est.)"


def _fmt_provider_accounting(bucket, *, is_agy=False):
    if not bucket or not bucket["attempts"]:
        return (
            "No attempts recorded yet",
            "Provider token counts are not reported for agy CLI runs; attempts log local estimates or unavailable."
            if is_agy
            else "Plan remaining allowance is not exposed by the Responses API; check ChatGPT Settings → Usage directly.",
        )
    parts = []
    if bucket["measured_attempts"]:
        parts.append(_fmt_bucket_measured(bucket))
    if bucket["estimated_attempts"]:
        parts.append(_fmt_bucket_estimated(bucket))
    if bucket["unavailable_attempts"]:
        parts.append(f"{bucket['unavailable_attempts']} unavailable")
    value = " · ".join(parts) if parts else f"{bucket['no_inference_attempts']} local (no inference)"
    note = (
        "Strictly unmeasured local estimate / unavailable — never merged with ChatGPT measured tokens."
        if is_agy
        else "Measured provider-reported tokens stay strictly separate from estimates and unavailable attempts."
    )
    return value, note


def _fmt_short_ts(value, *, with_seconds=False):
    if not value:
        return "Never"
    text = str(value)
    dt = activity_views._parse_iso(text)
    if not dt:
        return text
    dt_utc = dt.astimezone(timezone.utc)
    return dt_utc.strftime("%Y-%m-%d %H:%M:%S UTC" if with_seconds else "%Y-%m-%d %H:%M UTC")


def _problem_status_counts(connection, now_iso):
    """Aggregate interrupted and failed attempt counts in SQL without hydrating rows."""
    row = connection.execute(
        "SELECT "
        "COALESCE(SUM(CASE "
        "WHEN a.status = 'running' AND a.job_id IS NOT NULL AND ("
        "j.id IS NULL OR j.status <> 'running' "
        "OR (j.lease_until IS NOT NULL AND julianday(j.lease_until) <= julianday(?)) "
        "OR (a.claim_token IS NOT NULL AND a.claim_token <> '' AND j.claim_token IS NOT NULL "
        "AND j.claim_token <> '' AND a.claim_token <> j.claim_token)"
        ") THEN 1 "
        "WHEN a.status = 'interrupted' THEN 1 "
        "ELSE 0 END), 0), "
        "COALESCE(SUM(CASE WHEN a.status = 'failed' THEN 1 ELSE 0 END), 0) "
        "FROM processing_attempts a LEFT JOIN jobs j ON j.id = a.job_id",
        (now_iso,),
    ).fetchone()
    return (int(row[0] or 0), int(row[1] or 0)) if row else (0, 0)


def _render_engine_ledger(connection, now_dt, now_iso, *, by_provider=None):
    """Render compact honest Attempt & Usage Ledger directly on /engine."""
    try:
        recent = activity_views._load_attempts(connection, now_iso, limit=10, offset=0)
        if by_provider is None:
            by_provider = _provider_usage_rollups(connection, now_iso)
        interrupted_n, failed_n = _problem_status_counts(connection, now_iso)
    except sqlite3.OperationalError:
        recent = []
        by_provider = {}
        interrupted_n, failed_n = 0, 0

    measured_n = sum(b["measured_attempts"] for b in by_provider.values())
    estimated_n = sum(b["estimated_attempts"] for b in by_provider.values())
    unavailable_n = sum(b["unavailable_attempts"] for b in by_provider.values())
    partial_n = sum(b["partial_measured"] for b in by_provider.values())
    in_sum = sum(b["in_qty"] for b in by_provider.values() if b["in_known"])
    out_sum = sum(b["out_qty"] for b in by_provider.values() if b["out_known"])
    tot_sum = sum(b["tot_qty"] for b in by_provider.values() if b["tot_known"])
    in_known_n = sum(b["in_known"] for b in by_provider.values())
    out_known_n = sum(b["out_known"] for b in by_provider.values())
    tot_known_n = sum(b["tot_known"] for b in by_provider.values())

    if measured_n:
        measured_headline = (
            f"{_fmt_qty_partial(in_sum, in_known_n, measured_n, 'in')} / "
            f"{_fmt_qty_partial(out_sum, out_known_n, measured_n, 'out')} / "
            f"{_fmt_qty_partial(tot_sum, tot_known_n, measured_n, 'total')}"
        )
        measured_sub = f"{measured_n} provider-reported {'attempt' if measured_n == 1 else 'attempts'}"
        if partial_n:
            measured_sub += f" ({partial_n} partial)"
    else:
        measured_headline = "None yet"
        measured_sub = "No provider-reported token counts recorded"

    unmeasured_headline = f"{estimated_n} estimated · {unavailable_n} unavailable"
    unmeasured_sub = "Never merged with measured totals; unknown is never zero"
    problem_headline = f"{interrupted_n} interrupted · {failed_n} failed"
    problem_sub = "Interrupted and failed attempts stay visible in the ledger"

    if recent:
        rows_html = []
        for attempt in recent:
            eff_status = attempt["effective_status"]
            origin = attempt.get("effective_usage_origin") or attempt["usage_origin"]
            is_problem = eff_status in ("interrupted", "failed")
            row_cls = ' class="is-problem"' if is_problem else ""
            status_cls = eff_status if eff_status in ("succeeded", "running", "interrupted", "failed") else "other"
            usage_cls = {
                "provider_reported": "measured",
                "local_estimate": "estimated",
                "not_applicable": "local",
            }.get(origin, "unavailable")
            usage_tag = {
                "provider_reported": "Measured",
                "local_estimate": "Estimated",
                "not_applicable": "Local",
            }.get(origin, "Unavailable")
            usage_detail = activity_views._usage_summary_text(attempt, eff_status)
            raw_outcome = attempt["outcome"] or (
                activity_views._default_interrupted_outcome(attempt)
                if eff_status == "interrupted"
                else "In progress" if eff_status == "running" else "Completed"
            )
            outcome_text = redact_text(raw_outcome, max_len=240)
            outcome_cls = ' class="we-error-text"' if is_problem else ""
            prov_text = attempt["provider"] or "local"
            model_text = attempt["model"] or "none"
            dur = activity_views._format_duration(attempt["started_at"], attempt["ended_at"], now_dt)
            rows_html.append(
                f"<tr{row_cls}>"
                f'<td><a class="we-mono" href="/processing/attempts/{attempt["id"]}">#{attempt["id"]}</a></td>'
                f'<td class="we-mono we-nowrap" title="{html.escape(str(attempt["started_at"]), quote=True)}">{html.escape(_fmt_short_ts(attempt["started_at"], with_seconds=True))}<br><span class="rt-muted">{html.escape(dur)}</span></td>'
                f'<td><strong>{html.escape(prov_text)}</strong><br><span class="rt-muted we-mono">{html.escape(model_text)}</span></td>'
                f'<td><span class="we-status-pill is-{status_cls}">{html.escape(eff_status)}</span></td>'
                f'<td><span class="we-usage-pill is-{usage_cls}">{usage_tag}</span> {html.escape(usage_detail)}</td>'
                f"<td{outcome_cls}>{html.escape(outcome_text)}</td>"
                "</tr>"
            )
        table_html = (
            '<div class="we-table-wrap"><table class="we-table" aria-label="Recent attempt and usage ledger">'
            "<thead><tr>"
            "<th>Attempt</th><th>Started (UTC)</th><th>Provider / model</th>"
            "<th>Status</th><th>Usage &amp; provenance</th><th>Outcome / redacted error</th>"
            "</tr></thead><tbody>"
            + "".join(rows_html)
            + "</tbody></table></div>"
        )
    else:
        table_html = '<div class="we-empty">No durable attempts recorded yet. Measured, estimated, unavailable, and interrupted runs will appear here honestly once work begins.</div>'

    return (
        '<section class="we-card" id="engine-ledger" aria-label="Attempt and usage ledger">'
        '<div class="we-card-head"><div>'
        '<h2>Attempt &amp; usage ledger</h2>'
        '<p class="we-card-sub">Measured provider-reported tokens, local estimates, unavailable counts, and interrupted or failed runs stay strictly separate.</p>'
        '</div>'
        '<div class="we-hero-links">'
        '<a class="btn sm" href="/processing">Full ledger &amp; filters →</a>'
        '<a class="btn ghost sm" href="/backlog">Queue &amp; retries →</a>'
        '</div></div>'
        '<div class="we-ledger-stats">'
        f'<div class="we-ledger-tile is-measured"><small>Measured (provider-reported)</small><strong>{html.escape(measured_headline)}</strong><span>{html.escape(measured_sub)}</span></div>'
        f'<div class="we-ledger-tile is-unmeasured"><small>Estimated / unavailable</small><strong>{html.escape(unmeasured_headline)}</strong><span>{html.escape(unmeasured_sub)}</span></div>'
        f'<div class="we-ledger-tile is-interrupted"><small>Interrupted / failed</small><strong>{html.escape(problem_headline)}</strong><span>{html.escape(problem_sub)}</span></div>'
        '</div>'
        f'{table_html}'
        '</section>'
    )


def _admitted_24h_count(connection, now_dt):
    cutoff = (now_dt - timedelta(hours=24)).isoformat()
    try:
        row = connection.execute(
            "SELECT COUNT(*) FROM analysis_admissions WHERE admitted_at > ?", (cutoff,)
        ).fetchone()
        return int(row[0] or 0) if row else 0
    except sqlite3.OperationalError:
        return 0


def _render_cap_gauge(admitted_24h, workload_cap):
    if workload_cap:
        pct = max(0, min(100, round((admitted_24h / workload_cap) * 100)))
        fill_cls = "we-cap-fill is-full" if admitted_24h >= workload_cap else "we-cap-fill"
        count_text = f"{admitted_24h:,} / {workload_cap:,} admissions (rolling 24h)"
        bar_html = (
            f'<div class="we-cap-track" role="progressbar" aria-label="Rolling 24h local operational brake" '
            f'aria-valuemin="0" aria-valuemax="{workload_cap}" aria-valuenow="{min(admitted_24h, workload_cap)}">'
            f'<div class="{fill_cls}" style="width:{pct}%"></div></div>'
        )
    else:
        count_text = f"{admitted_24h:,} admissions (rolling 24h · uncapped)"
        bar_html = (
            '<div class="we-cap-track" aria-label="Rolling 24h local operational brake uncapped">'
            '<div class="we-cap-fill" style="width:0%"></div></div>'
        )
    return (
        '<div class="we-cap-panel">'
        '<div class="we-cap-head">'
        f'<strong>{html.escape(count_text)}</strong>'
        '<span class="we-cap-brake-tag">Local operational brake</span>'
        '</div>'
        f'{bar_html}'
        '<p class="we-cap-note"><strong>Local operational brake — not a provider balance or quota.</strong> '
        'Limits Holocron admissions (including retries) in any rolling 24 hours; blank means uncapped.</p>'
        '</div>'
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
    alert_keys = (("auth", "auth"), ("provider_pause", "provider"))
    return "".join(
        f'<div class="eng-alert" data-engine-alert="{dom_key}" role="alert"{"" if messages[msg_key] else " hidden"}>'
        f'{html.escape(messages[msg_key])}</div>'
        for dom_key, msg_key in alert_keys
    )


def render(connection, credentials, supervisor=None, *, models=None, summary="", error=None, mcp_token=None, mcp_notice=None, agy_config=None):
    """Render the /settings and /engine HTML body fragment for the parent shell."""

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    current = settings(connection)
    provider = current["provider"]
    connected = _credentials_present(credentials)
    # Only run the network-enabled `agy login --status` probe when agy is the active provider.
    agy_status = agy_provider.probe_status(agy_config or AgyConfig(), check_auth=(provider == "agy"))
    provider_rollups = _provider_usage_rollups(connection, now_iso)
    admitted_24h = _admitted_24h_count(connection, now_dt)

    analysis_state = "Enabled" if current["analysis_enabled"] else "Disabled"
    discovery_state = "Enabled" if current["discovery_enabled"] else "Disabled"
    cred_state = "Connected (credential file present)" if connected else "Not configured"
    active_auth_label = "Antigravity CLI" if provider == "agy" else "ChatGPT credentials"
    active_auth_state = agy_status.auth_label if provider == "agy" else cred_state
    active_auth_ok = agy_status.ready if provider == "agy" else connected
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
            '<li class="we-host-row">'
            '<div class="we-host-meta">'
            f'<strong>{html.escape(entry["host"])}</strong>'
            f'<span class="rt-muted">approved {html.escape(entry["approved_at"])}'
            + (f' · {html.escape(entry["reason"])}' if entry.get("reason") else "")
            + '</span></div>'
            '<form method="post" action="/hosts/revoke">'
            f'<input type="hidden" name="host" value="{html.escape(entry["host"], quote=True)}">'
            '<button type="submit">Revoke</button>'
            '</form>'
            '</li>'
            for entry in personal_hosts
        )
        personal_hosts_body = f'<ul class="we-host-list">{personal_host_rows}</ul>'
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

    norm_depth = explanation_depth.normalize(current["explanation_depth"])
    depth_options = "".join(
        f'<option value="{opt.key}"{" selected" if opt.key == norm_depth else ""}>{opt.label}</option>'
        for opt in explanation_depth.options()
    )
    depth_legend = "".join(
        f'<div class="we-depth-chip{" is-selected" if opt.key == norm_depth else ""}">'
        f'<strong>{html.escape(opt.label)}</strong>'
        f'<span>{"Default balance" if opt.key == explanation_depth.DEFAULT else ("Compact overview" if opt.key == "modest" else "Expanded detail")}</span>'
        '</div>'
        for opt in explanation_depth.options()
    )

    # ChatGPT card data
    chatgpt_active = provider == "chatgpt"
    chatgpt_model = current["model"]
    chatgpt_available = connected and not error and (models is None or chatgpt_model in models)
    chatgpt_val, chatgpt_note = _fmt_provider_accounting(provider_rollups.get("chatgpt"), is_agy=False)
    chatgpt_consent_label = (
        f"Consented {html.escape(_fmt_short_ts(current['plan_consented_at']))}"
        if current["plan_consented_at"]
        else "Consent required before enabling"
    )
    chatgpt_controls = (
        '<div class="we-provider-controls">'
        f'{_model_picker(chatgpt_model, models, provider="chatgpt")}'
        f'{_analysis_form(current, chatgpt_available, provider="chatgpt")}'
        '</div>'
        if chatgpt_active
        else (
            '<div class="we-provider-footer">'
            f'<span class="rt-muted">Saved model: <strong class="we-mono">{html.escape(chatgpt_model or "Not selected")}</strong></span>'
            '<form method="post" action="/settings" data-form="provider-card-chatgpt">'
            f'{_setting("provider")}'
            '<input type="hidden" name="provider" value="chatgpt">'
            '<button type="submit">Switch to ChatGPT plan</button></form>'
            '</div>'
        )
    )
    chatgpt_card = (
        f'<article class="we-provider-card{" is-active" if chatgpt_active else ""}" data-provider-card="chatgpt">'
        '<div class="we-provider-head">'
        '<div><h3 class="we-provider-title">ChatGPT plan</h3>'
        '<span class="we-provider-slug">chatgpt_auth</span></div>'
        f'<span class="we-badge{" is-active" if chatgpt_active else ""}">{"Active provider" if chatgpt_active else "Standby"}</span>'
        '</div>'
        '<div class="we-provider-stats">'
        f'<div class="we-mini-stat"><small>Credentials</small><strong class="{"is-ok" if connected else "is-warn"}">{html.escape("Connected" if connected else "Not configured")}</strong></div>'
        f'<div class="we-mini-stat"><small>Model</small><strong class="we-mono">{html.escape(chatgpt_model or "Not selected")}</strong></div>'
        f'<div class="we-mini-stat"><small>Consent</small><strong>{html.escape("Recorded" if current["plan_consented_at"] else "Required")}</strong></div>'
        '</div>'
        '<div class="we-accounting-box" data-live-region="engine-chatgpt-accounting">'
        '<span class="we-accounting-label">Measured accounting (provider-reported)</span>'
        f'<span class="we-accounting-value">{html.escape(chatgpt_val)}</span>'
        f'<span class="we-accounting-note">{html.escape(chatgpt_note)}</span>'
        '</div>'
        '<p class="rt-muted">Sign in or reconnect on the host. Complete browser consent, then refresh models to verify access. '
        'For a custom credentials file, append <code>--credentials PATH</code> matching the app.</p>'
        '<code class="setup-code">python3 -m holocron.chatgpt_auth sign-in</code>'
        f'<div class="we-consent-pill-row"><span class="we-badge{" is-ok" if current["plan_consented_at"] else " is-warn"}">{chatgpt_consent_label}</span>'
        f'<span class="rt-muted">{html.escape(cred_state)}</span></div>'
        f'{chatgpt_controls}'
        '</article>'
    )

    # Google Antigravity (agy) card data — preserves #90 opt-in, bwrap isolation, consent & unavailable state
    agy_active = provider == "agy"
    agy_model = current["agy_model"]
    agy_available = agy_status.ready and not error and bool(agy_model) and (models is None or agy_model in models)
    iso_label = "Available (bwrap)" if agy_status.isolation_available else (agy_status.isolation_error or "Unavailable")
    cli_label = (f"Installed ({agy_status.cli_version})" if agy_status.cli_version else "Installed") if agy_status.cli_installed else "Not installed"
    agy_val, agy_note = _fmt_provider_accounting(provider_rollups.get("agy"), is_agy=True)
    agy_consent_label = (
        f"Consented {html.escape(_fmt_short_ts(current['agy_consented_at']))}"
        if current["agy_consented_at"]
        else "Consent required before enabling"
    )
    agy_unverified_standby = (
        not agy_active
        and agy_status.cli_installed
        and agy_status.isolation_available
        and not agy_status.auth_verified
    )
    agy_unavail_html = ""
    if not agy_status.ready and not agy_unverified_standby:
        agy_unavail_html = (
            '<div class="we-unavail-banner" role="status" data-agy-unavailable>'
            '<strong>Unavailable:</strong> Antigravity cannot enable or queue inference until CLI, bwrap isolation, '
            'and isolated profile sign-in are all ready. Holocron never falls back to ChatGPT automatically.'
            '</div>'
        )
    auth_note = (
        '<p class="rt-muted">Local isolated profile token detected. Live <code>agy login --status</code> check runs when you switch to Antigravity.</p>'
        if agy_unverified_standby
        else (f'<p class="rt-alert">{html.escape(agy_status.auth_error)}</p>' if agy_status.auth_error else "")
    )
    agy_controls = (
        '<div class="we-provider-controls">'
        f'{_model_picker(agy_model, models, provider="agy")}'
        f'{_analysis_form(current, agy_available, provider="agy")}'
        '</div>'
        if agy_active
        else (
            '<div class="we-provider-footer">'
            f'<span class="rt-muted">Saved model: <strong class="we-mono">{html.escape(agy_model or "Not selected")}</strong></span>'
            '<form method="post" action="/settings" data-form="provider-card-agy">'
            f'{_setting("provider")}'
            '<input type="hidden" name="provider" value="agy">'
            '<button type="submit">Switch to Antigravity (agy)</button></form>'
            '</div>'
        )
    )
    agy_card_cls = "we-provider-card"
    if agy_active:
        agy_card_cls += " is-active"
    if not agy_status.ready and not agy_unverified_standby:
        agy_card_cls += " is-unavailable"
    agy_badge_cls = " is-active" if agy_active else ("" if agy_unverified_standby else (" is-warn" if not agy_status.ready else ""))
    agy_badge_text = (
        "Active provider"
        if agy_active
        else ("Standby (unverified)" if agy_unverified_standby else ("Unavailable" if not agy_status.ready else "Opt-in standby"))
    )
    agy_card = (
        f'<article class="{agy_card_cls}" data-provider-card="agy">'
        '<div class="we-provider-head">'
        '<div><h3 class="we-provider-title">Google Antigravity</h3>'
        '<span class="we-provider-slug">agy · bwrap-isolated CLI</span></div>'
        f'<span class="we-badge{agy_badge_cls}">{agy_badge_text}</span>'
        '</div>'
        '<div class="we-provider-stats">'
        f'<div class="we-mini-stat"><small>agy CLI</small><strong class="{"is-ok" if agy_status.cli_installed else "is-warn"}">{html.escape(cli_label)}</strong></div>'
        f'<div class="we-mini-stat"><small>Isolation</small><strong class="{"is-ok" if agy_status.isolation_available else "is-warn"}">{html.escape(iso_label)}</strong></div>'
        f'<div class="we-mini-stat"><small>Authentication</small><strong class="{"is-ok" if agy_status.signed_in else ("is-kyber" if agy_unverified_standby else "is-warn")}">{html.escape(agy_status.auth_label)}</strong></div>'
        '</div>'
        f'{agy_unavail_html}{auth_note}'
        '<div class="we-accounting-box" data-live-region="engine-agy-accounting">'
        '<span class="we-accounting-label">Estimated / unavailable accounting</span>'
        f'<span class="we-accounting-value">{html.escape(agy_val)}</span>'
        f'<span class="we-accounting-note">{html.escape(agy_note)}</span>'
        '</div>'
        '<p class="rt-muted" data-agy-disclosure><strong>Data sent &amp; isolation boundary:</strong> retained source text, metadata, coverage and task prompts '
        'are sent over stdin inside a bwrap jail with empty read-only config and work mounts (separate from your personal <code>~/.gemini</code> and keyring). '
        'Excluded: private notes, repository files, host hooks and ChatGPT credentials. Paid AI credit overages are disabled '
        '(<code>useG1Credits: false</code>); account/PAYG billing depends on your plan.</p>'
        '<code class="setup-code">python3 -m holocron.agy_auth sign-in</code>'
        f'<div class="we-consent-pill-row"><span class="we-badge{" is-ok" if current["agy_consented_at"] else " is-warn"}">{agy_consent_label}</span>'
        f'<span class="rt-muted">Opt-in only · no auto-fallback</span></div>'
        f'{agy_controls}'
        '</article>'
    )

    provider_selector = (
        '<div class="we-switch-bar">'
        '<form class="eng-depth-form" method="post" action="/settings" data-form="provider">'
        f'{_setting("provider")}'
        '<label for="rt-provider">Active provider</label>'
        '<select id="rt-provider" name="provider">'
        f'<option value="chatgpt"{" selected" if provider == "chatgpt" else ""}>ChatGPT plan</option>'
        f'<option value="agy"{" selected" if provider == "agy" else ""}>Google Antigravity (agy CLI)</option>'
        '</select>'
        '<button type="submit">Switch provider</button></form>'
        '<p class="rt-muted">Switching providers pauses background analysis and clears the previous provider pause. '
        'Applies to queued and future attempts for source analyses, topic compilations, consultations and practical exercises. '
        'Active jobs keep their admitted provider and model. No automatic provider fallback.</p>'
        '</div>'
    )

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

    ledger_html = _render_engine_ledger(connection, now_dt, now_iso, by_provider=provider_rollups)
    cap_gauge_html = _render_cap_gauge(admitted_24h, current["workload_cap"])

    return (
        '<section class="rt-wrap we-wrap">'
        '<header class="we-hero">'
        '<div class="we-hero-copy">'
        '<p class="we-eyebrow">Engine &amp; Runtime</p>'
        '<h1>Engine</h1>'
        '<p class="we-lead">Side-by-side provider isolation, honest usage accounting, acquisition safety, and local scheduling.</p>'
        '</div>'
        '<div class="we-hero-links">'
        '<a class="btn sm" href="/processing">Processing &amp; usage</a>'
        '<a class="btn ghost sm" href="/backlog">Queue &amp; retries</a>'
        '</div>'
        '</header>'
        f'{error_banner}{mcp_banner}{_pause_alerts(connection)}'
        '<nav class="eng-links we-jump-nav" aria-label="Engine sections">'
        '<a href="#setup">Providers</a>'
        '<a href="#engine-summary">Queue &amp; usage</a>'
        '<a href="#engine-ledger">Ledger</a>'
        '<a href="#controls">Depth &amp; budget</a>'
        '<a href="#schedule">Schedule &amp; cap</a>'
        '<a href="#acquisition">Acquisition</a>'
        '<a href="#discovery">Discovery</a>'
        '<a href="#advanced">Advanced</a>'
        '</nav>'
        '<section id="setup" class="rt-card we-card">'
        '<div class="we-card-head"><div>'
        '<h2>1. Providers &amp; consent</h2>'
        '<p class="we-card-sub">Connect your account, choose a model, and grant explicit consent for the active provider. No automatic fallback.</p>'
        '</div></div>'
        f'<div class="we-provider-grid">{chatgpt_card}{agy_card}</div>'
        f'{provider_selector}'
        '</section>'
        f'{summary}'
        f'<div data-live-region="engine-ledger">{ledger_html}</div>'
        '<div class="we-controls-grid" id="controls">'
        '<div class="rt-card we-card">'
        '<h2>Explanation depth</h2>'
        '<form class="eng-depth-form" method="post" action="/settings" data-form="depth">'
        f'{_setting("explanation_depth")}'
        '<label for="engine-depth">Explanation depth for new analyses</label>'
        f'<select id="engine-depth" name="explanation_depth">{depth_options}</select>'
        '<button>Save depth</button></form>'
        f'<div class="we-depth-legend">{depth_legend}</div>'
        f'<p class="rt-muted" style="margin-top:10px">{html.escape(explanation_depth.settings_help())}</p>'
        '</div>'
        '<div class="rt-card we-card">'
        '<h2>Daily reading budget</h2>'
        '<form class="rt-form" method="post" action="/settings">'
        f'{_setting("reading_budget_minutes", "rt-reading-budget")}'
        '<div class="rt-field">'
        '<label for="rt-reading-budget">Reading time budget (minutes)</label>'
        f'<input id="rt-reading-budget" name="reading_budget_minutes" type="number" inputmode="numeric" '
        f'min="{reading.MIN_BUDGET}" max="{reading.MAX_BUDGET}" step="1" required value="{reading.budget(connection)}">'
        '<p class="rt-muted">How long a <a href="/reading">reading selection</a> may take. Changing it builds a fresh '
        'selection the next time you open it.</p>'
        '</div>'
        '<button>Save reading time</button></form>'
        '</div>'
        '<div class="rt-card we-card we-span-2">'
        '<h2 id="schedule">Allowed hours, timezone &amp; rolling 24h workload cap</h2>'
        f'<div data-live-region="engine-cap">{cap_gauge_html}</div>'
        '<form class="rt-form" method="post" action="/settings">'
        f'{_setting("timezone", "schedule")}'
        '<div class="we-schedule-grid">'
        '<label class="we-full">Timezone (IANA name)<input name="timezone" required value="' + html.escape(current['timezone'], quote=True) + '"></label>'
        '<label>Allowed hours start<input type="time" name="hours_start" required value="' + current['hours_start'] + '"></label>'
        '<label>Allowed hours end<input type="time" name="hours_end" required value="' + current['hours_end'] + '"></label>'
        '</div>'
        '<p class="rt-muted">Start is included; end is excluded. Equal times allow all day. Overnight windows and daylight saving time use the selected timezone.</p>'
        '<div class="we-brake-box">'
        '<label>Optional workload cap (local operational brake)<input type="number" name="workload_cap" min="1" max="10000" value="' + str(current['workload_cap'] or '') + '"></label>'
        '<p><strong>Local operational brake — not a provider balance or quota.</strong> '
        'Maximum analysis admissions in any rolling 24 hours, including retries. Blank means uncapped. '
        'Process now bypasses hours only, once on the next admission.</p>'
        '</div>'
        '<button type="submit">Save schedule</button>'
        '</form>'
        '</div>'
        '<div class="rt-card we-card">'
        '<h2 id="acquisition">Personal capture &amp; safety policy</h2>'
        f'{auto}{robots}'
        '<h3>Saved host approvals</h3>'
        '<p class="rt-muted">Exact-host approvals apply only to personal captures, never subdomains or discovery jobs. Network safety checks still apply.</p>'
        f'{personal_hosts_body}'
        '</div>'
        '<div class="rt-card we-card">'
        '<h2 id="discovery">Discovery &amp; approved publisher hosts</h2>'
        f'{discovery}'
        '<form method="post" action="/settings">'
        f'{_setting("allowed_hosts", "discovery")}'
        '<div class="rt-field">'
        '<label for="rt-hosts">Approved publisher hosts (comma-separated public DNS hostnames)</label>'
        f'<input id="rt-hosts" name="allowed_hosts" type="text" maxlength="2048" placeholder="example.com, docs.example.org" value="{html.escape(current["allowed_hosts"], quote=True)}">'
        '</div>'
        '<label class="rt-check">'
        '<input type="checkbox" name="hosts_consent" value="yes">'
        '<span>I have checked retention and access rules for any new or changed publisher hosts above and accept responsibility for fetching public pages from them.</span>'
        '</label>'
        '<p class="rt-muted">Approval permits fetching public pages and retaining extracted text locally. A public response or missing robots.txt does not establish retention rights. Changes apply on the next worker claim and never replay blocked jobs.</p>'
        '<button>Save approved hosts</button></form>'
        '</div>'
        '<div class="rt-card we-card">'
        '<h2>Runtime status</h2>'
        '<div class="rt-meta">'
        f'<div class="rt-stat"><small>Background runtime</small><strong>{html.escape(runtime_state)}</strong></div>'
        f'<div class="rt-stat"><small>Active provider</small><strong>{"Google Antigravity (agy)" if provider == "agy" else "ChatGPT plan"}</strong></div>'
        f'<div class="rt-stat"><small>{html.escape(active_auth_label)}</small><strong class="{"rt-badge-on" if active_auth_ok else "rt-badge-warn"}">{html.escape(active_auth_state)}</strong></div>'
        f'<div class="rt-stat"><small>Background analysis</small><strong class="{"rt-badge-on" if current["analysis_enabled"] else "rt-badge-warn"}">{analysis_state}</strong></div>'
        f'<div class="rt-stat"><small>Scheduled discovery</small><strong class="{"rt-badge-on" if current["discovery_enabled"] else "rt-badge-warn"}">{discovery_state}</strong></div>'
        '</div>'
        f'<p class="rt-muted">Analysis tick: {last_analysis_at} ({last_analysis_status}) · '
        f'Discovery tick: {last_discovery_at} ({last_discovery_status})</p>'
        f'{last_analysis_error}{last_discovery_error}'
        '</div>'
        '<div class="rt-card we-card">'
        '<h2 id="advanced">Advanced · Local read-only MCP</h2>'
        f'{mcp}'
        '<div class="rt-meta">'
        f'<div class="rt-stat"><small>Endpoint</small><strong class="{"rt-badge-on" if current["mcp_enabled"] else "rt-badge-warn"}">{mcp_state}</strong></div>'
        f'<div class="rt-stat"><small>Bearer token</small><strong class="{"rt-badge-on" if current["mcp_token_configured"] else "rt-badge-warn"}">{mcp_token_state}</strong></div>'
        '</div>'
        '<p class="rt-muted">Bound to loopback (<code>127.0.0.1</code>, <code>localhost</code>, or <code>[::1]</code>) on <code>POST /mcp</code>. Enable the local endpoint above, then generate a bearer token below. Only a SHA-256 digest is stored.</p>'
        '<div class="we-action-row">'
        '<form method="post" action="/settings/mcp-token">'
        '<input type="hidden" name="action" value="generate">'
        f'<button type="submit">{"Rotate bearer token" if current["mcp_token_configured"] else "Generate bearer token"}</button>'
        '</form>'
        '<form method="post" action="/settings/mcp-token">'
        '<input type="hidden" name="action" value="revoke">'
        '<button type="submit">Revoke token and disable</button>'
        '</form>'
        '</div>'
        '</div>'
        '</div>'
        '</section>'
    )


from .supervisor import Supervisor, _safe_error

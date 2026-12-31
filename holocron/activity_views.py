"""Private Processing & usage views over durable accounting records."""
import html
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlencode, urlsplit
from . import scheduling, source_links
from .activity_usage import _parse_iso, redact_text, BILLING_LABELS, USAGE_ORIGIN_LABELS
from .activity_queries import aggregates, filters
from .pagination import PAGE_SIZE, page_number, navigation

def _esc(value):
    return html.escape(str(value), quote=True)


def _fmt_int(value):
    return f"{value:,}"


def _format_duration(started_iso, ended_iso, now_dt):
    start_dt = _parse_iso(started_iso)
    end_dt = _parse_iso(ended_iso) if ended_iso else now_dt
    if not start_dt or not end_dt:
        return "Unknown"
    seconds = max(0, int((end_dt - start_dt).total_seconds()))
    if seconds < 60:
        return f"{seconds}s"
    minutes, rem = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {rem}s"
    hours, rem_m = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {rem_m}m"
    days, rem_h = divmod(hours, 24)
    return f"{days}d {rem_h}h"


def _effective_status(attempt, job_map, now_iso):
    status = attempt["status"]
    if status == "running" and attempt["job_id"] is not None:
        job = job_map.get(attempt["job_id"])
        if not job or job["status"] != "running":
            return "interrupted"
        if job["lease_until"]:
            lease_dt = _parse_iso(job["lease_until"])
            now_dt = _parse_iso(now_iso)
            lease_active = (lease_dt > now_dt) if (lease_dt and now_dt) else (job["lease_until"] > now_iso)
            if not lease_active:
                return "interrupted"
        if attempt["claim_token"] and job["claim_token"] and attempt["claim_token"] != job["claim_token"]:
            return "interrupted"
    return status


def _is_local_no_inference(attempt):
    return attempt["usage_origin"] == "not_applicable" or attempt["stage"] == "prepare"


def _default_interrupted_outcome(attempt):
    if attempt["effective_usage_origin"] == "not_applicable":
        return "Interrupted during local preparation before inference; no inference call made."
    return "Interrupted before completion; consumption unknown."


def _usage_summary_text(attempt, effective_status):
    origin = attempt.get("effective_usage_origin") or attempt["usage_origin"]
    if origin == "not_applicable":
        if effective_status == "interrupted":
            return "No inference (interrupted during local preparation)"
        return "No inference (local step)"
    if effective_status == "interrupted" and origin != "provider_reported":
        return "Unavailable (unknown — interrupted before completion)"
    if origin == "provider_reported":
        unit = attempt["usage_unit"] or "tokens"
        parts = []
        if attempt["input_quantity"] is not None:
            parts.append(f"{_fmt_int(attempt['input_quantity'])} in")
        if attempt["output_quantity"] is not None:
            parts.append(f"{_fmt_int(attempt['output_quantity'])} out")
        if attempt["total_quantity"] is not None:
            parts.append(f"{_fmt_int(attempt['total_quantity'])} total")
        return f"Provider-reported: {' / '.join(parts)} {unit}"
    if origin == "local_estimate":
        unit = attempt["estimate_unit"] or "est. tokens"
        parts = []
        if attempt["estimate_input_quantity"] is not None:
            parts.append(f"~{_fmt_int(attempt['estimate_input_quantity'])} in")
        if attempt["estimate_output_quantity"] is not None:
            parts.append(f"~{_fmt_int(attempt['estimate_output_quantity'])} out")
        return f"Local estimate (unmeasured): {' / '.join(parts)} {unit}"
    return "Unavailable (unknown)"


def _cost_text(attempt):
    if attempt["cost_origin"] in ("provider_reported", "verified_pricing") and attempt["cost_usd"] is not None:
        return f"${attempt['cost_usd']:.4f} ({attempt['cost_origin'].replace('_', ' ')})"
    if attempt["billing_mode"] == "chatgpt_plan" or attempt["cost_origin"] == "not_applicable_plan":
        return "Included in plan (not separately billed)"
    if attempt["billing_mode"] in ("local_no_inference", "fixture"):
        return "Not billed"
    return "Unavailable"


def _fmt_qty(value, known, total, label, *, prefix=""):
    if known == 0 or value is None:
        return f"unknown {label}"
    text = f"{prefix}{_fmt_int(value)} {label}"
    if known < total:
        text += f" ({known}/{total} known)"
    return text


def _render_agg_cells(bucket):
    if bucket["measured_attempts"]:
        m = bucket["measured_attempts"]
        unit = ", ".join(sorted(bucket["units"])) or "tokens"
        in_str = _fmt_qty(bucket["in_qty"], bucket["in_known"], m, "in")
        out_str = _fmt_qty(bucket["out_qty"], bucket["out_known"], m, "out")
        tot_str = _fmt_qty(bucket["tot_qty"], bucket["tot_known"], m, f"total {_esc(unit)}")
        measured_cell = f"{in_str} / {out_str} ({tot_str}; {m} measured)"
    elif bucket["no_inference_attempts"] == bucket["attempts"]:
        measured_cell = "No inference"
    else:
        measured_cell = "Unavailable"

    if bucket["estimated_attempts"]:
        e = bucket["estimated_attempts"]
        est_unit = ", ".join(sorted(bucket["est_units"])) or "est. tokens"
        ein = _fmt_qty(bucket["est_in"], bucket["est_in_known"], e, "in", prefix="~")
        eout = _fmt_qty(bucket["est_out"], bucket["est_out_known"], e, "out", prefix="~")
        est_cell = f"{ein} / {eout} ({_esc(est_unit)}; {e} estimated)"
    else:
        est_cell = "None"

    unknown_cell = str(bucket["unavailable_attempts"])
    if bucket["partial_measured"]:
        unknown_cell += f" (+{bucket['partial_measured']} partial)"
    if bucket["known_cost_attempts"]:
        if bucket["known_cost_attempts"] == bucket["attempts"]:
            suffix = ""
        elif "chatgpt_plan" in bucket["billing_modes"]:
            suffix = f" ({bucket['known_cost_attempts']} billed; +plan usage)"
        else:
            suffix = f" ({bucket['known_cost_attempts']}/{bucket['attempts']} known)"
        cost_cell = f"${bucket['cost_usd']:.4f}{suffix}"
    elif bucket["billing_modes"] == {"chatgpt_plan"}:
        cost_cell = "Included in plan"
    elif bucket["billing_modes"].issubset({"local_no_inference", "fixture"}):
        cost_cell = "Not billed"
    else:
        cost_cell = "Unavailable"
    return (
        f"<td>{bucket['attempts']}</td>"
        f"<td>{measured_cell}</td>"
        f"<td>{est_cell}</td>"
        f"<td>{unknown_cell}</td>"
        f"<td>{cost_cell}</td>"
    )


_CSS = ""


_ATTEMPT_SELECT_COLS = (
    "a.id, a.job_id, a.item_id, a.source_version_id, a.task_type, a.stage, a.status, "
    "a.outcome, a.provider, a.model, a.billing_mode, a.started_at, a.ended_at, a.claim_token, "
    "a.provider_event_id, a.usage_origin, a.usage_unit, a.input_quantity, a.output_quantity, "
    "a.total_quantity, a.cached_input_quantity, a.reasoning_output_quantity, "
    "a.estimate_input_quantity, a.estimate_output_quantity, a.estimate_unit, "
    "a.cost_usd, a.cost_origin, a.usage_note, a.rate_limit_note, a.retry_at, a.observed_retry_at, "
    "COALESCE((SELECT title FROM source_versions WHERE id = a.source_version_id), "
    "(SELECT title FROM source_versions WHERE item_id = a.item_id ORDER BY id DESC LIMIT 1), "
    "(SELECT original_url FROM source_items WHERE id = a.item_id))"
)


def _attempt_from_row(row, job_map, now_iso):
    item = {
        "id": row[0],
        "job_id": row[1],
        "item_id": row[2],
        "source_version_id": row[3],
        "task_type": row[4],
        "stage": row[5],
        "status": row[6],
        "outcome": row[7],
        "provider": row[8],
        "model": row[9],
        "billing_mode": row[10],
        "started_at": row[11],
        "ended_at": row[12],
        "claim_token": row[13],
        "provider_event_id": row[14],
        "usage_origin": row[15],
        "usage_unit": row[16],
        "input_quantity": row[17],
        "output_quantity": row[18],
        "total_quantity": row[19],
        "cached_input_quantity": row[20],
        "reasoning_output_quantity": row[21],
        "estimate_input_quantity": row[22],
        "estimate_output_quantity": row[23],
        "estimate_unit": row[24],
        "cost_usd": row[25],
        "cost_origin": row[26],
        "usage_note": row[27],
        "rate_limit_note": row[28],
        "retry_at": row[29],
        "observed_retry_at": row[30],
        "source_label": row[31],
    }
    item["effective_status"] = _effective_status(item, job_map, now_iso)
    if item["usage_origin"] == "provider_reported":
        item["effective_usage_origin"] = "provider_reported"
    elif _is_local_no_inference(item):
        item["effective_usage_origin"] = "not_applicable"
    elif item["effective_status"] == "interrupted":
        item["effective_usage_origin"] = "unavailable"
    else:
        item["effective_usage_origin"] = item["usage_origin"]
    return item


def _load_attempts(connection, now_iso, *, where="1", values=(), limit=None, offset=0):
    sql = (f"SELECT {_ATTEMPT_SELECT_COLS},j.status,j.lease_until,j.claim_token "
           "FROM processing_attempts a LEFT JOIN jobs j ON j.id=a.job_id WHERE " + where +
           " ORDER BY a.started_at DESC,a.id DESC")
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        values = [*values, limit, offset]
    rows = connection.execute(sql, values).fetchall()
    return [_attempt_from_row(row, {row[1]: {"status":row[32], "lease_until":row[33], "claim_token":row[34]}}, now_iso)
            for row in rows]


def _render_attempt_detail(connection, attempt_id, *, now=None):
    now_dt = now or datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    row = connection.execute(
        f"SELECT {_ATTEMPT_SELECT_COLS}, j.status, j.lease_until, j.claim_token "
        "FROM processing_attempts a LEFT JOIN jobs j ON j.id = a.job_id "
        "WHERE a.id = ?",
        (attempt_id,),
    ).fetchone()
    if not row:
        return None
    job_map = (
        {row[1]: {"status": row[32], "lease_until": row[33], "claim_token": row[34]}}
        if row[1] is not None and row[32] is not None
        else {}
    )
    attempt = _attempt_from_row(row, job_map, now_iso)
    eff_status = attempt["effective_status"]
    source_html = (
        f'<a href="/items/{attempt["item_id"]}">{_esc(attempt["source_label"] or f"Source item #{attempt["item_id"]}")}</a>'
        if attempt["item_id"] is not None
        else "Not source-specific"
    )
    if attempt["source_version_id"] is not None:
        source_html += f' · <a href="/sources/{attempt["source_version_id"]}">Source version #{attempt["source_version_id"]}</a>'

    usage_rows = ""
    if attempt["effective_usage_origin"] == "provider_reported":
        unit = attempt["usage_unit"] or "tokens"
        usage_rows += (
            f"<dt>Measured input ({_esc(unit)})</dt><dd>{_fmt_int(attempt['input_quantity']) if attempt['input_quantity'] is not None else 'Unavailable'}</dd>"
            f"<dt>Measured output ({_esc(unit)})</dt><dd>{_fmt_int(attempt['output_quantity']) if attempt['output_quantity'] is not None else 'Unavailable'}</dd>"
            f"<dt>Measured total ({_esc(unit)})</dt><dd>{_fmt_int(attempt['total_quantity']) if attempt['total_quantity'] is not None else 'Unavailable'}</dd>"
        )
        if attempt["cached_input_quantity"] is not None:
            usage_rows += f"<dt>Cached input ({_esc(unit)})</dt><dd>{_fmt_int(attempt['cached_input_quantity'])}</dd>"
        if attempt["reasoning_output_quantity"] is not None:
            usage_rows += f"<dt>Reasoning output ({_esc(unit)})</dt><dd>{_fmt_int(attempt['reasoning_output_quantity'])}</dd>"
    elif attempt["effective_usage_origin"] == "local_estimate":
        est_unit = attempt["estimate_unit"] or "est. tokens"
        usage_rows += (
            "<dt>Measured provider usage</dt><dd>Unavailable (provider did not report usage)</dd>"
            f"<dt>Local estimate ({_esc(est_unit)})</dt><dd>"
            f"~{_fmt_int(attempt['estimate_input_quantity']) if attempt['estimate_input_quantity'] is not None else 'unknown'} in / "
            f"~{_fmt_int(attempt['estimate_output_quantity']) if attempt['estimate_output_quantity'] is not None else 'unknown'} out</dd>"
        )
    elif attempt["effective_usage_origin"] == "not_applicable":
        usage_rows += "<dt>Inference usage</dt><dd>No model inference performed</dd>"
    else:
        usage_rows += "<dt>Measured provider usage</dt><dd>Unavailable (unknown; never treated as zero)</dd>"

    body = (
        _CSS
        + '<section class="pu-wrap we-wrap"><p><a href="/processing">← Processing &amp; usage</a> · '
        '<a href="/backlog">Work backlog</a> · <a href="/engine">Engine</a></p>'
        + f'<div class="pu-card"><p class="eyebrow">TASK ATTEMPT #{attempt["id"]}</p>'
        + f'<h1>{_esc(attempt["task_type"])} · {_esc(eff_status)}</h1>'
        + '<dl class="pu-kv">'
        + f'<dt>Task type</dt><dd>{_esc(attempt["task_type"])}</dd>'
        + f'<dt>Stage</dt><dd>{_esc(attempt["stage"])}</dd>'
        + f'<dt>Status</dt><dd>{_esc(eff_status)}</dd>'
        + f'<dt>Associated source</dt><dd>{source_html}</dd>'
        + f'<dt>Provider</dt><dd>{_esc(attempt["provider"] or "None (local)")}</dd>'
        + f'<dt>Model</dt><dd>{_esc(attempt["model"] or "None")}</dd>'
        + f'<dt>Billing classification</dt><dd>{_esc(BILLING_LABELS.get(attempt["billing_mode"], attempt["billing_mode"]))}</dd>'
        + f'<dt>Started at (UTC)</dt><dd>{_esc(attempt["started_at"])}</dd>'
        + f'<dt>Ended at (UTC)</dt><dd>{_esc(attempt["ended_at"] or ("Interrupted (no end recorded)" if eff_status == "interrupted" else "In progress"))}</dd>'
        + f'<dt>Duration</dt><dd>{_esc(_format_duration(attempt["started_at"], attempt["ended_at"], now_dt))}</dd>'
        + f'<dt>Usage provenance</dt><dd>{_esc(USAGE_ORIGIN_LABELS.get(attempt["effective_usage_origin"], attempt["effective_usage_origin"]))}</dd>'
        + usage_rows
        + f'<dt>Cost</dt><dd>{_esc(_cost_text(attempt))}</dd>'
        + f'<dt>Provider event ID</dt><dd>{_esc(attempt["provider_event_id"] or "Not reported")}</dd>'
        + f'<dt>Next eligible / reset</dt><dd>{_esc(attempt["retry_at"] or "None recorded")}</dd>'
        + (
            f'<dt>Observed publisher wait</dt><dd>{_esc(attempt["observed_retry_at"])}</dd>'
            if attempt["observed_retry_at"]
            else ""
        )
        + f'<dt>Rate-limit signal</dt><dd>{_esc(attempt["rate_limit_note"] or "Not reported")}</dd>'
        + f'<dt>Usage provenance note</dt><dd>{_esc(attempt["usage_note"] or "None")}</dd>'
        + f'<dt>Attempt outcome</dt><dd>{_esc(attempt["outcome"] or (_default_interrupted_outcome(attempt) if eff_status == "interrupted" else "No outcome recorded"))}</dd>'
        + "</dl></div></section>"
    )
    return f"Attempt #{attempt['id']}", body


def render(connection, path, *, now=None):
    """Render Processing & usage (/processing, /backlog) or attempt drill-down."""
    location = urlsplit(path)
    detail_match = re.fullmatch(r"/(?:processing|backlog)/attempts/(\d+)", location.path)
    if detail_match:
        return _render_attempt_detail(connection, int(detail_match[1]), now=now)
    if location.path not in ("/backlog", "/processing"):
        return None

    now_dt = now or datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    params = parse_qs(location.query)
    period = params.get("period", ["all"])[0]
    if period not in ("all", "24h", "7d", "30d"):
        period = "all"
    task_filter = params.get("task_type", [""])[0].strip()

    snapshot = scheduling.load_snapshot(connection, now_dt)
    rt = snapshot.policy
    auth_pause = snapshot.auth_pause
    pause = snapshot.provider_pause
    current_page = page_number(params)
    history_page = page_number(params, "history_page")
    jobs_rows = connection.execute(
        "SELECT j.id, j.item_id, COALESCE(i.original_url,j.topic), j.status, j.created_at, j.attempts, "
        "j.retry_at, j.last_error, j.priority, j.lease_until, j.claim_token, i.status, "
        "COALESCE((SELECT title FROM source_versions WHERE item_id = j.item_id ORDER BY id DESC LIMIT 1), "
        "(SELECT title FROM discoveries WHERE item_id = j.item_id ORDER BY id LIMIT 1), i.original_url), "
        f"EXISTS(SELECT 1 FROM source_associations WHERE origin_item_id=i.id AND relation IN {source_links.RELATIONS_SQL}), "
        "j.consultation_id, j.exercise_id "
        "FROM jobs j LEFT JOIN source_items i ON i.id = j.item_id ORDER BY j.priority DESC, "
        f"EXISTS(SELECT 1 FROM captures c WHERE c.item_id = j.item_id AND c.provenance IN {scheduling.MANUAL_PROVENANCES_SQL}) DESC, j.id LIMIT ? OFFSET ?",
        (PAGE_SIZE + 1, (current_page - 1) * PAGE_SIZE),
    ).fetchall()
    has_more_jobs = len(jobs_rows) > PAGE_SIZE
    jobs_rows = jobs_rows[:PAGE_SIZE]

    cutoff = None
    if period == "24h":
        cutoff = (now_dt - timedelta(hours=24)).isoformat()
    elif period == "7d":
        cutoff = (now_dt - timedelta(days=7)).isoformat()
    elif period == "30d":
        cutoff = (now_dt - timedelta(days=30)).isoformat()

    where, filter_values = filters(cutoff, task_filter)
    filtered = _load_attempts(connection, now_iso, where=where, values=filter_values,
                              limit=PAGE_SIZE + 1, offset=(history_page - 1) * PAGE_SIZE)
    has_more_attempts = len(filtered) > PAGE_SIZE
    filtered = filtered[:PAGE_SIZE]
    active_attempts = [a for a in _load_attempts(connection, now_iso, where="a.status='running'")
                       if a['effective_status'] == 'running']
    queued_count, oldest_queued = connection.execute(
        "SELECT COUNT(*),MIN(created_at) FROM jobs WHERE status IN ('waiting','retry_at','needs_owner_action')"
    ).fetchone()
    attempt_count = connection.execute('SELECT COUNT(*) FROM processing_attempts').fetchone()[0]
    attempted_count, completed_count = connection.execute(
        "SELECT COALESCE(SUM(attempts),0),COALESCE(SUM(status='proposed'),0) FROM jobs"
    ).fetchone()
    oldest_age = _format_duration(oldest_queued, now_iso, now_dt) if oldest_queued else "None queued"

    body = _CSS + '<section class="pu-wrap we-wrap">'
    body += (
        '<header class="we-hero"><div class="we-hero-copy">'
        '<p class="we-eyebrow">Shared Processing &amp; Usage Monitor</p>'
        "<h1>Processing &amp; usage</h1>"
        '<p class="we-lead">Durable activity, work backlog controls, and honest observed consumption across task types, providers, models, and periods.</p>'
        '</div><div class="we-hero-links">'
        '<a class="btn sm" href="/engine">Engine settings</a>'
        '<a class="btn ghost sm" href="/inbox">Inbox</a>'
        '</div></header>'
    )

    admitted = connection.execute("SELECT COUNT(*) FROM analysis_admissions WHERE admitted_at > ?", ((now_dt - timedelta(hours=24)).isoformat(),)).fetchone()[0]
    body += '<div data-live-region="backlog-activity">'
    body += ('<div class="pu-banner">Allowed analysis hours: ' + _esc(rt['hours_start']) + '–' + _esc(rt['hours_end']) + ' ' + _esc(rt['timezone']) +
             ' (equal times: all day). Rolling 24h workload cap (local operational brake, not a provider balance or quota): ' + _esc(str(rt['workload_cap']) if rt['workload_cap'] else 'uncapped') +
             ' · ' + str(admitted) + ' analysis admissions in the last rolling 24 hours, including retries. Acquisition and eligibility waits are not inference attempts. '
             'Process now bypasses hours once; other waits still apply.</div>')
    if auth_pause:
        body += (
            f'<div class="pu-banner"><strong>Provider authentication pause:</strong> {_esc(auth_pause)} · '
            "Owner action required (reconnect or resolve eligibility, then Retry job).</div>"
        )
    if pause:
        body += (
            f'<div class="pu-banner"><strong>Provider pause:</strong> {_esc(pause[0])} · '
            f'Observed provider reset: {_esc(pause[1] or "not supplied; owner retry required")}</div>'
        )
    if not rt["analysis_enabled"]:
        body += (
            '<div class="pu-banner">Background analysis is paused in <a href="/settings">Settings</a>. '
            "Queued items remain durable; an active call may finish.</div>"
        )

    # Current activity card
    body += '<div class="pu-card"><h2>Current activity</h2><div class="pu-stats">'
    body += f'<div class="pu-stat"><small>Active work</small><strong>{len(active_attempts)} running</strong></div>'
    body += f'<div class="pu-stat"><small>Queued / waiting</small><strong>{queued_count} items</strong></div>'
    body += f'<div class="pu-stat"><small>Oldest queued age</small><strong>{_esc(oldest_age)}</strong></div>'
    body += f'<div class="pu-stat"><small>Background analysis</small><strong>{"Enabled" if rt["analysis_enabled"] else "Paused"}</strong></div>'
    body += f'<div class="pu-stat"><small>Recorded attempts</small><strong>{attempt_count} total</strong></div>'
    body += "</div>"
    if active_attempts:
        for active in active_attempts:
            src = (
                f'<a href="/items/{active["item_id"]}">{_esc(active["source_label"] or f"Source item #{active["item_id"]}")}</a>'
                if active["item_id"] is not None
                else "Not source-specific"
            )
            body += (
                f'<p>Running: <strong>{_esc(active["task_type"])}</strong> ({_esc(active["stage"])}) · '
                f'{src} · {_esc(active["provider"] or "local")}/{_esc(active["model"] or "none")} · '
                f'Elapsed {_esc(_format_duration(active["started_at"], None, now_dt))} · '
                f'<a href="/processing/attempts/{active["id"]}">Inspect attempt #{active["id"]}</a></p>'
            )
    else:
        body += '<p class="meta">No attempt is currently running.</p>'
    body += "</div></div>"

    # Observed consumption card (keep filter <form> outside live-region updates)
    task_types = [row[0] for row in connection.execute("SELECT DISTINCT task_type FROM processing_attempts ORDER BY task_type")]
    period_options = "".join(
        f'<option value="{val}"{" selected" if period == val else ""}>{label}</option>'
        for val, label in (
            ("all", "All time"),
            ("24h", "Last 24 hours"),
            ("7d", "Last 7 days"),
            ("30d", "Last 30 days"),
        )
    )
    task_options = '<option value="">All task types</option>' + "".join(
        f'<option value="{_esc(tt)}"{" selected" if task_filter == tt else ""}>{_esc(tt)}</option>'
        for tt in task_types
    )
    body += (
        '<div class="pu-card"><h2>Observed consumption</h2>'
        '<p class="pu-note">Provider-reported usage, local character-based estimates, and unavailable/unknown attempts '
        "are kept strictly separate. Unknown consumption is never zero, and attempt counts are not remaining token balances. "
        "ChatGPT plan remaining allowance is not exposed by the Responses API; check ChatGPT Settings → Usage directly.</p>"
        f'<form method="get" action="{_esc(location.path)}" class="pu-filters">'
        f'<label>Time period<select name="period">{period_options}</select></label>'
        f'<label>Task type<select name="task_type">{task_options}</select></label>'
        '<button type="submit">Apply filter</button></form>'
        '<div data-live-region="backlog-consumption">'
    )

    by_task = aggregates(connection, cutoff, task_filter, now_iso, 'task')
    by_source = aggregates(connection, cutoff, task_filter, now_iso, 'source')
    source_labels = {}
    if by_source:
        ids = [item_id for item_id in by_source if item_id is not None]
        if ids:
            placeholders = ','.join('?' for _ in ids)
            source_labels = dict(connection.execute(
                "SELECT i.id,COALESCE((SELECT title FROM source_versions WHERE item_id=i.id ORDER BY id DESC LIMIT 1),"
                "(SELECT title FROM discoveries WHERE item_id=i.id ORDER BY id LIMIT 1),i.original_url) "
                f"FROM source_items i WHERE i.id IN ({placeholders})", ids,
            ))
    by_provider_model = aggregates(connection, cutoff, task_filter, now_iso, 'provider')
    by_day = aggregates(connection, cutoff, task_filter, now_iso, 'day')

    body += "<h3>By task type</h3>"
    if by_task:
        body += (
            '<div class="pu-table-wrap"><table class="pu-table"><thead><tr>'
            "<th>Task type</th><th>Attempts</th><th>Measured provider usage</th>"
            "<th>Local estimate (unmeasured)</th><th>Unknown attempts</th><th>Cost</th>"
            "</tr></thead><tbody>"
        )
        for tt, bucket in sorted(by_task.items()):
            body += f"<tr><td><strong>{_esc(tt)}</strong></td>{_render_agg_cells(bucket)}</tr>"
        body += "</tbody></table></div>"
    else:
        body += '<p class="meta">No recorded attempts match this filter.</p>'

    body += "<h3>By source</h3>"
    if by_source:
        body += (
            '<div class="pu-table-wrap"><table class="pu-table"><thead><tr>'
            "<th>Source</th><th>Attempts</th><th>Measured provider usage</th>"
            "<th>Local estimate (unmeasured)</th><th>Unknown attempts</th><th>Cost</th>"
            "</tr></thead><tbody>"
        )
        def _source_label(src_id):
            if src_id is None:
                return "Not source-specific"
            return source_labels.get(src_id) or f"Source item #{src_id}"

        for src_id, bucket in sorted(
            by_source.items(),
            key=lambda pair: (pair[0] is None, _source_label(pair[0]).casefold(), pair[0] or 0),
        ):
            src_label = _source_label(src_id)
            src_cell = (
                f'<a href="/items/{src_id}">{_esc(src_label)}</a>'
                if src_id is not None
                else f"<strong>{_esc(src_label)}</strong>"
            )
            body += f"<tr><td>{src_cell}</td>{_render_agg_cells(bucket)}</tr>"
        body += "</tbody></table></div>"
    else:
        body += '<p class="meta">No source activity recorded for this filter.</p>'

    body += "<h3>By provider, model &amp; billing</h3>"
    if by_provider_model:
        body += (
            '<div class="pu-table-wrap"><table class="pu-table"><thead><tr>'
            "<th>Provider / model</th><th>Billing mode</th><th>Attempts</th>"
            "<th>Measured provider usage</th><th>Local estimate (unmeasured)</th>"
            "<th>Unknown attempts</th><th>Cost</th>"
            "</tr></thead><tbody>"
        )
        for (prov, mod, bill), bucket in sorted(by_provider_model.items()):
            bill_label = BILLING_LABELS.get(bill, bill)
            body += (
                f"<tr><td><strong>{_esc(prov)}</strong> / {_esc(mod)}</td>"
                f"<td>{_esc(bill_label)}</td>{_render_agg_cells(bucket)}</tr>"
            )
        body += "</tbody></table></div>"
    else:
        body += '<p class="meta">No provider or model usage recorded for this filter.</p>'

    body += "<h3>By time period (UTC day)</h3>"
    if by_day:
        body += (
            '<div class="pu-table-wrap"><table class="pu-table"><thead><tr>'
            "<th>UTC date</th><th>Attempts</th><th>Measured provider usage</th>"
            "<th>Local estimate (unmeasured)</th><th>Unknown attempts</th><th>Cost</th>"
            "</tr></thead><tbody>"
        )
        for day, bucket in sorted(by_day.items(), reverse=True):
            body += f"<tr><td><strong>{_esc(day)}</strong></td>{_render_agg_cells(bucket)}</tr>"
        body += "</tbody></table></div>"
    else:
        body += '<p class="meta">No time-period activity recorded for this filter.</p>'
    body += "</div></div>"

    # Durable attempt history card
    body += '<div data-live-region="backlog-summary"><div class="pu-card"><h2>Attempt history</h2>'
    if filtered:
        body += (
            '<div class="pu-table-wrap"><table class="pu-table"><thead><tr>'
            "<th>Attempt</th><th>Started (UTC)</th><th>Task type</th><th>Source</th>"
            "<th>Provider / model</th><th>Billing</th><th>Status</th>"
            "<th>Usage &amp; provenance</th><th>Outcome</th>"
            "</tr></thead><tbody>"
        )
        for attempt in filtered:
            eff_status = attempt["effective_status"]
            src_cell = (
                f'<a href="/items/{attempt["item_id"]}">{_esc(attempt["source_label"] or f"Item #{attempt["item_id"]}")}</a>'
                if attempt["item_id"] is not None
                else "Not source-specific"
            )
            bill_short = {
                "chatgpt_plan": "ChatGPT plan",
                "antigravity_cli": "Antigravity CLI",
                "separately_billed_api": "Separately billed API",
                "local_no_inference": "Local",
                "fixture": "Fixture",
            }.get(attempt["billing_mode"], attempt["billing_mode"])
            outcome_text = redact_text(
                attempt["outcome"] or (
                    _default_interrupted_outcome(attempt)
                    if eff_status == "interrupted"
                    else "In progress" if eff_status == "running" else "Completed"
                ),
                max_len=240,
            )
            is_problem = eff_status in ("interrupted", "failed")
            status_cls = eff_status if eff_status in ("succeeded", "running", "interrupted", "failed") else "other"
            origin = attempt.get("effective_usage_origin") or attempt["usage_origin"]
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
            body += (
                f'<tr{" class=\"is-problem\"" if is_problem else ""}><td><a href="/processing/attempts/{attempt["id"]}">#{attempt["id"]}</a></td>'
                f'<td>{_esc(attempt["started_at"])}<br><small>{_esc(_format_duration(attempt["started_at"], attempt["ended_at"], now_dt))}</small></td>'
                f'<td>{_esc(attempt["task_type"])}</td>'
                f"<td>{src_cell}</td>"
                f'<td>{_esc(attempt["provider"] or "local")} / {_esc(attempt["model"] or "none")}</td>'
                f"<td>{_esc(bill_short)}</td>"
                f'<td><span class="we-status-pill is-{status_cls}">{_esc(eff_status)}</span></td>'
                f'<td><span class="we-usage-pill is-{usage_cls}">{usage_tag}</span> {_esc(_usage_summary_text(attempt, eff_status))}</td>'
                f'<td{" class=\"we-error-text\"" if is_problem else ""}>{_esc(outcome_text)}</td></tr>'
            )
        body += "</tbody></table></div>"
    else:
        body += '<p class="meta">No durable attempts have been recorded yet.</p>'
    body += "</div>"

    body += navigation(location.path, params, history_page, has_more_attempts, key="history_page")
    body += "</div>"

    # Work backlog & existing queue controls card (preserves all /backlog controls & semantics)
    body += (
        '<div class="pu-card" data-live-region="backlog-jobs"><h2>Work backlog</h2>'
        "<p>Higher priority first, then manual captures, then oldest jobs.</p>"
        f'<p data-backlog-counts>{attempted_count} attempted · {completed_count} completed</p>'
    )
    if not jobs_rows:
        body += '<p class="meta">No queued or historical ingestion jobs yet.</p>'
    attempts_by_job = {}
    if jobs_rows:
        ids = [row[0] for row in jobs_rows]
        placeholders = ','.join('?' for _ in ids)
        for attempt in _load_attempts(connection, now_iso,
                where=f"a.id IN (SELECT MAX(id) FROM processing_attempts WHERE job_id IN ({placeholders}) GROUP BY job_id)", values=ids):
            attempts_by_job[attempt['job_id']] = [attempt]

    for jid, iid, url, status, created, attempts_count, retry, error, priority, lease, _, item_status, title, linked, cid, eid in jobs_rows:
        resolved = status == "resolved" or linked
        decision = scheduling.eligibility(
            connection,
            jid,
            now_dt,
            snapshot=snapshot,
            job_row=scheduling.JobState(item_id=iid, status=status, retry_at=retry, lease_until=lease, attempts=attempts_count, last_error=error),
            resolved=resolved,
        )
        reason = decision.reason
        eligible = (
            "completed" if status == "proposed"
            else "resolved" if resolved
            else "running; lease until " + scheduling.format_time(decision.next_at, rt, tz=snapshot.tz)
            if decision.code == "running" else scheduling.format_time(decision.next_at, rt, tz=snapshot.tz)
        )
        age = _format_duration(created, now_iso, now_dt)
        latest_link = ""
        job_attempts = attempts_by_job.get(jid) or []
        if job_attempts:
            latest = job_attempts[0]
            latest_link = f' · <a href="/processing/attempts/{latest["id"]}">Latest attempt #{latest["id"]}</a>'
        if iid is not None:
            href = f"/items/{iid}"
            label = url or title
        elif cid is not None:
            href = f"/consult/{cid}"
            label = f"Consultation · #{cid}"
        elif eid is not None:
            href = f"/learn/exercises/{eid}"
            label = f"Practical exercise · #{eid}"
        else:
            href = "/topics?" + urlencode(dict(name=url))
            label = f"Topic compilation · {url}"
        stage_suffix = ""
        if status == "running" and item_status in ("preparing", "analyzing"):
            stage_label = "Acquiring" if item_status == "preparing" else "Analyzing"
            stage_suffix = f" · Stage: {stage_label}"
        body += (
            f'<article class="pu-job" data-job-id="{jid}"><div class="pu-job-meta"><h3><a href="{_esc(href)}">{_esc(label)}</a></h3>'
            f'<p>State: {_esc(status)}{stage_suffix} · Queued since: {_esc(created)} (age {_esc(age)}){latest_link}</p>'
            f'<p>Attempts: {attempts_count} · Next eligible: {_esc(eligible)}</p>'
            f'<p>Pause reason: {_esc(reason)} · Lease: {_esc(lease or "none")}</p>'
            + (f'<p>Last observed issue: {_esc(redact_text(error))}</p>' if error else '')
            + f'<p>Priority: {priority}</p></div>'
            '<div class="pu-controls">'
            f'<form method="post" action="/jobs/{jid}/priority">'
            '<label>Priority (higher first)<input type="number" name="priority" min="-100" max="100" required></label>'
            "<button>Set priority</button></form>"
            + (f'<form method="post" action="/jobs/{jid}/retry"><button>Retry job</button></form>' if not resolved and status not in ('running', 'proposed', 'superseded') else '')
            + (f'<form method="post" action="/jobs/{jid}/process-now"><button>Process now</button></form>' if not resolved and status not in ('running', 'proposed', 'superseded') else '')
            + "</div></article>"
        )
    body += navigation(location.path, params, current_page, has_more_jobs)
    body += "</div></section>"
    return "Processing & usage", body

"""Server-rendered guided manual recovery workspace and final review views."""

from functools import lru_cache
import html
from pathlib import Path
import sqlite3

from . import acquisition_policy, recovery, social, source_links, workspace_queries

CSS = ''
_UNSET = object()


def _esc(value):
    return html.escape(str(value), quote=True)


@lru_cache(maxsize=1)
def draft_script():
    return Path(__file__).with_name("recovery_draft.js").read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def smart_unblock_script():
    return Path(__file__).with_name("smart_unblock.js").read_text(encoding="utf-8")


def _smart_detect_label(kind, text_len=0):
    if kind == "url":
        return "Detected: Direct article URL · links and queues acquisition"
    if kind == "url_and_text":
        return f"Detected: Article URL + pasted text ({text_len} chars)"
    if kind == "text":
        return f"Detected: Pasted text ({text_len} chars) · kept on this source"
    return "Paste a direct URL, URL + text, or copied post text — auto-detected & autosaved"


def _host_approval_html(item_id, host_approval):
    if not host_approval:
        return ""
    if host_approval.get("approvable") is True:
        host = host_approval["host"]
        reason_code = host_approval.get("reason_code", "")
        reason = host_approval.get("reason", "")
        notice = host_approval.get("retention_notice", "")
        return (
            '<div class="su-approve-banner">'
            '<div class="su-approve-copy">'
            f'<strong>Approve {_esc(host)} for personal captures</strong>'
            f'<span class="su-approve-reason">{_esc(reason)} {_esc(notice)}</span>'
            '</div>'
            '<form class="su-approve-form" method="post" action="/hosts/approve">'
            f'<input type="hidden" name="host" value="{_esc(host)}">'
            f'<input type="hidden" name="item_id" value="{item_id}">'
            f'<input type="hidden" name="reason" value="{_esc(reason_code)}">'
            f'<button type="submit" class="btn primary sm">Approve {_esc(host)}</button>'
            '</form>'
            '</div>'
        )
    return (
        f'<p class="su-policy-hint">{_esc(host_approval.get("reason", ""))} '
        '<a href="/settings">Manage approved hosts in Settings →</a></p>'
    )


def _format_bytes_human(num_bytes):
    if num_bytes is None:
        return "Unknown size"
    value = int(num_bytes)
    if value >= 1_000_000:
        return f"{value / 1_048_576:.2f} MiB"
    if value >= 1_000:
        return f"{round(value / 1_000)} KB"
    return f"{value} B"


def _gauge_width_class(declared_bytes, hard_max_bytes):
    """Map observed byte size onto a discrete CSS width class (zero inline styles)."""
    hard = max(1, int(hard_max_bytes))
    if declared_bytes is None:
        return "wr-w-50 is-unknown"
    val = int(declared_bytes)
    if val > hard:
        return "wr-w-100 is-over-hard"
    if val <= acquisition_policy.GENERIC_MAX_BYTES:
        return "wr-w-12"
    pct = int(round((val / hard) * 20.0)) * 5
    pct = max(15, min(100, pct))
    return f"wr-w-{pct}"


def _social_open_label(original_url, *, card=True):
    if card:
        return "1. Open ↗"
    if social.is_social_host(original_url):
        platform = social.platform_name(original_url)
        if platform and platform not in ("Social", "social"):
            return f"Open {platform} post ↗"
        return "Open post in browser ↗"
    return "Open original page ↗"


def _is_social_recovery(original_url, failure):
    if social.is_social_host(original_url):
        return True
    return bool(failure and failure.get("category") == "Social post discovery")


def _plain_url_row_html(original_url, *, open_label, has_external_link):
    """Render plain-text copy-friendly URL alongside at most one external link button."""
    if not original_url:
        return ""
    open_btn = ""
    if has_external_link and acquisition_policy.is_download_url(original_url):
        open_btn = (
            f'<a class="btn sm su-open-btn wr-open-btn" href="{_esc(original_url)}" '
            f'target="_blank" rel="noopener noreferrer">{_esc(open_label)}</a>'
        )
    return (
        '<div class="wr-url-row" data-wr-url-row>'
        f'<code class="wr-url-text" data-wr-url>{_esc(original_url)}</code>'
        f'{open_btn}'
        '</div>'
    )


def _social_scope_picker_html(item_id, selected_scope="", *, required=False):
    """Render the inline 3-way scope picker for social post recovery (#89)."""
    choices = (
        ("article", "Article only", "Analyze only the linked article; keep commentary as context."),
        ("post", "Post only", "Analyze pasted post text; don't fetch links."),
        ("both", "Both items", "Keep two linked items with separate evidence."),
    )
    req_attr = " required" if required else ""
    pills = "".join(
        f'<label class="wr-scope-pill" for="wr-scope-{item_id}-{value}">'
        f'<input id="wr-scope-{item_id}-{value}" type="radio" name="recovery_scope" '
        f'value="{value}"{" checked" if selected_scope == value else ""}{req_attr}>'
        f'<span class="wr-scope-label"><strong>{_esc(title)}</strong>'
        f'<small>{_esc(desc)}</small></span>'
        '</label>'
        for value, title, desc in choices
    )
    return (
        f'<fieldset class="wr-scope-fieldset" data-su-scope-picker data-item-id="{item_id}">'
        '<legend>What should Holocron save? (Required when post includes links)</legend>'
        f'<div class="wr-scope-options">{pills}</div>'
        '</fieldset>'
    )


def _social_steps_html(*, card=True):
    """Render the 2-step guided social recovery flow without scraping or cookie import."""
    step1_action = "Use the Open button above to view the post in your browser" if card else "Open the post in your browser"
    step2_action = (
        "Paste the link and/or post text below, then pick Article only, Post only, or Both items."
    )
    return (
        '<div class="wr-social-flow" data-wr-social-steps aria-label="2-step social post recovery">'
        '<div class="wr-step-grid">'
        '<div class="wr-step">'
        '<span class="wr-step-num" aria-hidden="true">1</span>'
        '<div class="wr-step-copy">'
        '<strong>Open &amp; copy</strong>'
        f'{_esc(step1_action)} and copy the link or post text you want to keep.'
        '</div>'
        '</div>'
        '<div class="wr-step">'
        '<span class="wr-step-num" aria-hidden="true">2</span>'
        '<div class="wr-step-copy">'
        '<strong>Paste &amp; pick scope</strong>'
        f'{_esc(step2_action)}'
        '</div>'
        '</div>'
        '</div>'
        '<p class="wr-no-scrape-note">Manual browser copy only &mdash; no scraping, no cookie import, no automated sign-in.</p>'
        '</div>'
    )


def _larger_download_html(item_id, larger_download):
    if not larger_download:
        return ""
    limit_bytes = int(larger_download["limit_bytes"])
    hard_max = int(larger_download.get("hard_max_bytes") or acquisition_policy.HARD_MAX_DOWNLOAD_BYTES)
    declared_bytes = larger_download.get("declared_bytes")
    default_limit = int(acquisition_policy.GENERIC_MAX_BYTES)
    at_hard_bound = bool(larger_download.get("already_at_hard_bound"))
    is_eligible = bool(larger_download.get("eligible"))
    proposed = int(larger_download.get("proposed_max_bytes") or hard_max)
    width_cls = _gauge_width_class(declared_bytes, hard_max)
    is_over_hard = declared_bytes is not None and declared_bytes > hard_max

    if declared_bytes is not None:
        size_badge = f"{declared_bytes:,} B ({_format_bytes_human(declared_bytes)})"
        length_note = f"Server declared {declared_bytes:,} bytes."
        if at_hard_bound:
            gauge_label = (
                f"HTML download size gauge: {declared_bytes:,} bytes observed; "
                f"exceeded 4 MB hard download limit ({hard_max:,} bytes). No larger automatic override is available."
            )
        else:
            gauge_label = (
                f"HTML download size gauge: {declared_bytes:,} bytes observed against "
                f"512 KB default ({default_limit:,} bytes) and 4 MB override ({hard_max:,} bytes)."
            )
    else:
        size_badge = "Size unknown (> 4 MB)" if at_hard_bound else "Size unknown (> 512 KB)"
        length_note = "Response length was unknown or exceeded the limit while streaming."
        if at_hard_bound:
            gauge_label = (
                f"HTML download size gauge: response size unknown, exceeded 4 MB hard download limit "
                f"({hard_max:,} bytes); no larger automatic override is available."
            )
        else:
            gauge_label = (
                f"HTML download size gauge: response size unknown, exceeded 512 KB default "
                f"({default_limit:,} bytes); 4 MB override ({hard_max:,} bytes) available."
            )

    ceiling_note = (
        '<div class="wr-ceiling-note" data-wr-extraction-ceiling>'
        '<span class="wr-ceiling-tag">Separate limit</span>'
        '<span>Extracted text is capped separately at the <strong>40,000-character</strong> extraction '
        'limit (distinct from the HTML download byte limit). Longer pages are saved with truncated coverage.</span>'
        '</div>'
    )

    end_tick_label = (
        f"4 MB hard limit ({hard_max:,} B)"
        if at_hard_bound
        else f"4 MB override ({hard_max:,} B)"
    )
    gauge_html = (
        f'<div class="wr-gauge-wrap" role="img" aria-label="{_esc(gauge_label)}" data-wr-size-gauge>'
        '<div class="wr-gauge-track">'
        f'<div class="wr-gauge-fill {width_cls}"></div>'
        '<span class="wr-gauge-marker" aria-hidden="true"></span>'
        '</div>'
        '<div class="wr-gauge-ticks">'
        '<span>0</span>'
        f'<span class="wr-gauge-tick-default">512 KB default ({default_limit:,} B)</span>'
        f'<span>{_esc(end_tick_label)}</span>'
        '</div>'
        '</div>'
    )

    if is_eligible:
        warn_too_big = (
            f" Note: {declared_bytes:,} bytes also exceeds the {proposed:,}-byte (4 MiB) hard limit."
            if is_over_hard
            else ""
        )
        expected_attempts = int(larger_download.get("expected_attempts") or 0)
        return (
            '<div class="su-approve-banner su-larger-download-banner">'
            '<div class="wr-gauge-head">'
            f'<strong class="wr-gauge-title">HTML download limit reached ({limit_bytes:,} bytes)</strong>'
            f'<span class="wr-gauge-size{" is-over" if is_over_hard else ""}">{_esc(size_badge)}</span>'
            '</div>'
            f'{gauge_html}'
            '<div class="wr-gauge-actions">'
            '<div class="su-approve-copy">'
            f'<span class="su-approve-reason">{_esc(length_note)}{_esc(warn_too_big)} '
            f'Retry once with a larger limit up to {proposed:,} bytes (4 MiB) for this item only. '
            'Ordinary limits still apply to future attempts and other items; or paste the text below.</span>'
            '</div>'
            f'<form class="su-approve-form su-larger-download-form" method="post" '
            f'action="/items/{item_id}/recover/larger-download" data-larger-download-form>'
            f'<input type="hidden" name="expected_attempts" value="{expected_attempts}">'
            '<button type="submit" class="btn primary sm">Retry with larger limit</button>'
            '</form>'
            '</div>'
            f'{ceiling_note}'
            '</div>'
        )
    if larger_download.get("already_at_hard_bound"):
        return (
            '<div class="su-approve-banner su-larger-download-banner su-hard-limit-banner">'
            '<div class="wr-gauge-head">'
            f'<strong class="wr-gauge-title">Hard download limit reached ({limit_bytes:,} bytes / 4 MiB)</strong>'
            f'<span class="wr-gauge-size is-over">{_esc(size_badge)}</span>'
            '</div>'
            f'{gauge_html}'
            '<div class="su-approve-copy">'
            f'<span class="su-approve-reason">{_esc(length_note)} '
            'Holocron will not automatically download more than 4,194,304 bytes. '
            'Open the original page in your browser and paste the text or link a lighter HTML page below.</span>'
            '</div>'
            f'{ceiling_note}'
            '</div>'
        )
    return ""


def render_smart_unblock_card(
    connection,
    item_id,
    *,
    item_row=None,
    display_title=None,
    failure=None,
    host_approval=_UNSET,
    larger_download=_UNSET,
    draft=_UNSET,
    draft_state=_UNSET,
    context="item",
    form_values=None,
    error=None,
    stale_conflict=False,
    revision_override=None,
    include_script=False,
    expand_details=False,
):
    """Render the reusable inline 5-second smart unblock card."""
    if item_row is None:
        item_row = connection.execute(
            "SELECT original_url, status FROM source_items WHERE id = ?",
            (item_id,),
        ).fetchone()
    if item_row is None:
        return ""
    original_url, _item_status = item_row[0], item_row[1]
    if display_title is None:
        title_row = connection.execute(
            "SELECT COALESCE((SELECT title FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1), "
            "(SELECT title FROM discoveries WHERE item_id = ? ORDER BY id LIMIT 1), ?)",
            (item_id, item_id, original_url or f"Source item #{item_id}"),
        ).fetchone()
        display_title = title_row[0] if title_row else (original_url or f"Source item #{item_id}")

    if host_approval is _UNSET:
        host_approval = acquisition_policy.blocked_host_summary(connection, item_id)
    if larger_download is _UNSET:
        if failure is not None and "larger_download" in failure:
            larger_download = failure["larger_download"]
        else:
            larger_download = acquisition_policy.larger_download_summary(connection, item_id)
    if failure is None:
        failure = recovery.explain_acquisition_failure(
            connection,
            item_id,
            item_row=item_row,
            host_approval_override=host_approval,
            larger_download_override=larger_download,
        )
    if draft is _UNSET:
        draft = recovery.get_draft(connection, item_id)
    if draft_state is _UNSET:
        draft_state = recovery.get_draft_state(connection, item_id)

    draft_revision = (
        int(revision_override)
        if revision_override is not None
        else (draft["revision"] if draft else draft_state["revision"])
    )
    draft_client_token = draft_state["client_token"] if draft_state["active"] else ""
    draft_client_seq = draft_state["client_seq"] if draft_state["active"] else 0
    confirm_token = (
        (form_values.get("confirm_token") if form_values else None)
        or (draft["confirm_token"] if draft else "")
        or ""
    )

    if form_values is not None:
        smart_value = form_values.get("smart_input", "")
        title_val = form_values.get("title", "")
        attr_val = form_values.get("attribution", "")
        cov_val = form_values.get("coverage", "excerpt")
        note_val = form_values.get("note", "")
        scope_val = form_values.get("recovery_scope", "")
    elif draft:
        smart_value = recovery.compose_smart_input(draft["target_url"], draft["source_text"])
        title_val = draft["title"]
        attr_val = draft["attribution"]
        cov_val = draft["coverage"]
        note_val = draft["note"]
        scope_val = ""
    else:
        smart_value = ""
        title_val = ""
        attr_val = ""
        cov_val = "excerpt"
        note_val = ""
        scope_val = ""

    cov_val = cov_val if cov_val in recovery.VALID_COVERAGES else "excerpt"
    scope_val = scope_val if scope_val in ("", "article", "post", "both") else ""
    parsed = recovery.parse_smart_input(smart_value)
    detect_label = _smart_detect_label(parsed["kind"], len(parsed["source_text"]))
    is_unsaved = bool(not stale_conflict and error and form_values is not None)
    is_social = _is_social_recovery(original_url, failure)
    is_oversized = bool(larger_download and (larger_download.get("eligible") or larger_download.get("already_at_hard_bound")))

    if stale_conflict:
        status_text = "Draft out of date — reload before editing."
        status_state = "error"
        status_cls = "su-draft-status su-draft-error"
        status_role = 'role="alert" aria-live="assertive"'
    elif is_unsaved:
        status_text = "Edits not saved yet"
        status_state = "error"
        status_cls = "su-draft-status su-draft-error"
        status_role = 'role="alert" aria-live="assertive"'
    elif draft:
        status_text = "Draft saved"
        status_state = "saved"
        status_cls = "su-draft-status su-draft-ok"
        status_role = 'role="status" aria-live="polite"'
    else:
        status_text = "Autosaves locally"
        status_state = "idle"
        status_cls = "su-draft-status"
        status_role = 'role="status" aria-live="polite"'

    url_row_html = _plain_url_row_html(
        original_url,
        open_label=_social_open_label(original_url, card=True),
        has_external_link=True,
    )

    cov_options = "".join(
        f'<option value="{opt}"{" selected" if cov_val == opt else ""}>{label}</option>'
        for opt, label in (
            ("excerpt", "Excerpt"),
            ("full", "Full post / article"),
            ("abstract-only", "Abstract only"),
        )
    )

    section_id = "smart-unblock" if context == "item" else f"smart-unblock-{item_id}"
    item_link_html = (
        f'<a class="su-item-link" href="/items/{item_id}">{_esc(display_title)}</a>'
        if context == "home"
        else ""
    )
    error_html = f'<div class="hr-recover-error su-error" role="alert">{_esc(error)}</div>' if error else ""
    details_open = " open" if (expand_details or (error and form_values is not None and any((title_val, attr_val, note_val)))) else ""
    stage_note = ""
    if failure and failure.get("is_acquisition_failure"):
        stage_note = (
            f'<span class="muted">Failed stage: {_esc(failure["stage"])} · '
            f'{_esc(failure["category"])}</span>'
        )
    guide_label = "Continue guided recovery draft →" if draft else "Full review &amp; recovery guide →"
    dirty_attr = ' data-draft-dirty="1"' if is_unsaved else ""
    expanded_cls = " expanded" if parsed["kind"] != "empty" else ""
    summary_text = (failure or {}).get("plain_summary") or "Holocron couldn't read this page automatically."
    script_tag = '<script src="/assets/smart-unblock.js" defer></script>' if include_script else ""
    if is_oversized:
        badge_html = '<span class="wr-badge is-oversized">Size limit</span>'
    elif is_social:
        badge_html = '<span class="wr-badge is-social">Sign-in blocked</span>'
    else:
        badge_html = '<span class="pill blocked wr-badge is-blocked"><span class="dot blocked" aria-hidden="true"></span>5s unblock</span>'

    social_steps_html = _social_steps_html(card=True) if is_social else ""
    dest_val = (form_values or {}).get("destination", "") if is_social else ""
    scope_picker_html = _social_scope_picker_html(item_id, scope_val) if is_social else ""
    dest_picker_html = ""
    if is_social:
        from . import capture as _capture
        found_links = _capture.detected_links(smart_value)
        if len(found_links) > 1:
            opts = "".join(
                f'<option value="{_esc(u)}"{" selected" if dest_val == u else ""}>{_esc(u)}</option>'
                for u in found_links
            )
            dest_picker_html = (
                f'<div class="wr-dest-picker" data-wr-dest-picker>'
                f'<label for="su-dest-{item_id}">Choose linked article URL</label>'
                f'<select id="su-dest-{item_id}" name="destination" class="field-input">'
                f'<option value="">Select one link…</option>{opts}</select></div>'
            )

    header = (
        f'<section class="inline-unblock" id="{section_id}" data-su-card="{item_id}" aria-label="5-second smart unblock">'
        '<div class="inline-unblock-top">'
        '<div class="su-headline">'
        f'{badge_html}'
        f'<strong class="su-summary">{_esc(summary_text)}</strong>'
        '</div>'
        '<div class="su-top-meta">'
        f'{item_link_html}'
        f'<span class="{status_cls}" data-su-status {status_role} data-draft-state="{status_state}">{_esc(status_text)}</span>'
        '</div>'
        '</div>'
        f'{url_row_html}'
        f'{error_html}'
        f'{_host_approval_html(item_id, host_approval)}'
        f'{_larger_download_html(item_id, larger_download)}'
        f'{social_steps_html}'
    )
    # A guided draft may quote a URL on its first line without linking a new source.
    if draft and form_values is None and parsed["target_url"] != draft["target_url"].strip():
        return (
            header
            + '<p>Keep the source URL and pasted text separate in guided recovery.</p>'
            f'<a class="su-guide-link" href="/items/{item_id}/recover">{guide_label}</a></section>'
        )
    return (
        header
        + f'<form id="su-form-{item_id}" class="su-form" method="post" action="/items/{item_id}/recover/smart" '
        f'data-su-form data-detected-mode="{parsed["kind"]}" '
        f'data-draft-url="/items/{item_id}/recover/draft" data-item-id="{item_id}" '
        f'data-draft-revision="{draft_revision}" data-draft-client-token="{_esc(draft_client_token)}" '
        f'data-draft-client-seq="{draft_client_seq}"{dirty_attr}>'
        f'<input type="hidden" name="draft_revision" value="{draft_revision}">'
        f'<input type="hidden" name="confirm_token" value="{_esc(confirm_token)}">'
        f'{scope_picker_html}'
        f'{dest_picker_html}'
        '<div class="inline-unblock-row">'
        f'<textarea id="su-input-{item_id}" class="inline-unblock-input{expanded_cls}" '
        'name="smart_input" data-su-input rows="2" maxlength="42050" '
        'aria-label="Direct article URL or pasted source text" '
        'placeholder="2. Paste the real article URL, URL + copied text, or post text here…">'
        f'{_esc(smart_value)}</textarea>'
        '<button type="submit" class="btn gold su-submit-btn">Unblock &amp; analyze</button>'
        '</div>'
        '<div class="su-meta-row">'
        f'<span class="su-detect-label" data-su-detect>{_esc(detect_label)}</span>'
        '<span class="su-boundary-note">Pasted source text is sent for analysis only when you click '
        'Unblock &amp; analyze. Private notes stay local and are never sent.</span>'
        '</div>'
        f'<details class="su-more-details"{details_open}>'
        '<summary>More details</summary>'
        '<div class="su-more-grid">'
        f'<div><label for="su-title-{item_id}">Title (optional)</label>'
        f'<input id="su-title-{item_id}" class="field-input" name="title" type="text" maxlength="300" '
        f'value="{_esc(title_val)}" placeholder="Leave blank to keep existing title"></div>'
        f'<div><label for="su-attr-{item_id}">Author / attribution (optional)</label>'
        f'<input id="su-attr-{item_id}" class="field-input" name="attribution" type="text" maxlength="200" '
        f'value="{_esc(attr_val)}" placeholder="Author or publisher"></div>'
        f'<div><label for="su-cov-{item_id}">Coverage</label>'
        f'<select id="su-cov-{item_id}" class="field-input" name="coverage">{cov_options}</select></div>'
        f'<div><label for="su-note-{item_id}">Private note (never sent)</label>'
        f'<input id="su-note-{item_id}" class="field-input" name="note" type="text" maxlength="4096" '
        f'value="{_esc(note_val)}" placeholder="Optional private note"></div>'
        '</div>'
        '<div class="su-more-footer">'
        f'{stage_note}'
        f'<a class="su-guide-link" href="/items/{item_id}/recover">{guide_label}</a>'
        f'<button type="submit" form="su-discard-form-{item_id}" class="btn danger sm">Discard draft</button>'
        '</div>'
        '</details>'
        '</form>'
        f'<form id="su-discard-form-{item_id}" class="su-discard-form" method="post" '
        f'action="/items/{item_id}/recover/discard" data-su-discard="{item_id}"></form>'
        '</section>'
        f'{script_tag}'
    )


def render_home_unblock_strip(connection, *, limit=5, offset=0, blocked_count=0, reader_items=()):
    """Render the inline 5-second smart unblock strip at the top of Home using batched queries."""
    rows = connection.execute(
        "SELECT i.id, i.original_url, i.status, "
        "COALESCE((SELECT title FROM source_versions WHERE item_id = i.id ORDER BY id DESC LIMIT 1), "
        "(SELECT title FROM discoveries WHERE item_id = i.id ORDER BY id LIMIT 1), i.original_url), "
        "j.status, j.last_error, j.retry_at "
        "FROM source_items i LEFT JOIN jobs j ON j.item_id = i.id "
        f"WHERE {workspace_queries.BLOCKED_SQL} ORDER BY i.id DESC LIMIT ? OFFSET ?", (max(50, limit), offset),
    ).fetchall() if limit else []
    # Combine the Home strip and this page's blocked cards before batching.
    # Reader-only forms stay hidden until the sheet borrows their DOM nodes.
    strip_ids = {row[0] for row in rows}
    reader_ids = {item["id"] for item in reader_items}
    rows.extend(
        (item["id"], item["original_url"], item["status"], item["title"],
         item["job"], item["error"], item["job_row"].retry_at)
        for item in reader_items if item["id"] not in strip_ids
    )
    if not rows:
        return ""

    ids = [r[0] for r in rows]
    placeholders = ",".join("?" for _ in ids)
    host_summaries = acquisition_policy.blocked_host_summaries(connection, ids)
    larger_summaries = acquisition_policy.larger_download_summaries(connection, ids)
    drafts = recovery.drafts_for_items(connection, ids)
    draft_states = recovery.draft_states_for_items(connection, ids)
    social_ctxs = social.linked_contexts(connection, ids)
    has_version_ids = {
        r[0]
        for r in connection.execute(
            f"SELECT DISTINCT item_id FROM source_versions WHERE item_id IN ({placeholders})",
            tuple(ids),
        )
    }
    latest_attempts = {}
    try:
        for att_row in connection.execute(
            "SELECT item_id, task_type, stage, status, outcome FROM processing_attempts "
            f"WHERE id IN (SELECT MAX(id) FROM processing_attempts WHERE item_id IN ({placeholders}) GROUP BY item_id)",
            tuple(ids),
        ):
            latest_attempts[att_row[0]] = att_row[1:]
    except sqlite3.OperationalError:
        pass

    eligible = []
    for item_id, orig_url, item_status, title, job_status, last_error, retry_at in rows:
        needs_selection = bool(
            social_ctxs.get(item_id, {}).get("resolution_state") == "needs_selection"
            and social_ctxs[item_id].get("candidates")
        )
        host_approval = host_summaries.get(item_id)
        larger_download = larger_summaries.get(item_id)
        failure = recovery.explain_acquisition_failure(
            connection,
            item_id,
            item_row=(orig_url, item_status),
            job_row=(job_status, last_error, retry_at),
            resolved_override=False,
            host_approval_override=host_approval,
            larger_download_override=larger_download,
            attempt_override=latest_attempts.get(item_id),
            has_version_override=(item_id in has_version_ids),
            needs_selection=needs_selection,
        )
        has_draft = item_id in drafts
        if failure and (failure["is_acquisition_failure"] or has_draft or needs_selection):
            eligible.append((item_id, orig_url, item_status, title, failure, host_approval, larger_download))

    if not eligible:
        return ""

    shown = [row for row in eligible if row[0] in strip_ids][:limit]
    shown_ids = {row[0] for row in shown}
    hidden = [row for row in eligible if row[0] in reader_ids and row[0] not in shown_ids]

    def card(item_id, orig_url, item_status, title, failure, host_approval, larger_download):
        return render_smart_unblock_card(
            connection,
            item_id,
            item_row=(orig_url, item_status),
            display_title=title,
            failure=failure,
            host_approval=host_approval,
            larger_download=larger_download,
            draft=drafts.get(item_id),
            draft_state=draft_states.get(
                item_id,
                {"revision": 0, "active": False, "client_token": "", "client_seq": 0},
            ),
            context="home",
            include_script=False,
        )

    more_link = ""
    if blocked_count > len(shown):
        more_link = (
            f'<p class="su-more-count"><a href="/?status=blocked">'
            f'View all {blocked_count} blocked items →</a></p>'
        )
    markup = ""
    if shown:
        markup = (
            '<section class="inline-unblock-strip" aria-label="Needs 5-second unblock">'
            + "".join(card(*row) for row in shown) + more_link + '</section>'
        )
    if hidden:
        markup += '<div hidden>' + "".join(card(*row) for row in hidden) + '</div>'
    return markup + '<script src="/assets/smart-unblock.js" defer></script>' if markup else ""


def _origin_context_html(connection, item_id, original_url):
    parts = []
    social_ctx = social.get_context(connection, item_id)
    if social_ctx and social_ctx.get("commentary"):
        if social_ctx.get("context_kind") == "intermediary":
            who = social_ctx.get("platform") or "intermediary page"
            heading = f"Retained intermediary excerpt · attributed to {_esc(who)}"
            help_text = "Attributed to the intermediary page; preserved separately from underlying source claims."
        else:
            who = (
                f"{social_ctx['author']} on {social_ctx['platform']}"
                if social_ctx.get("author")
                else f"{social_ctx['platform']} post"
            )
            heading = f"Retained discovery post commentary · attributed to {_esc(who)}"
            help_text = "Attributed to the social post; preserved separately from underlying source claims."
        cov_note = (
            " Retained text is truncated at 40,000 characters."
            if social_ctx.get("commentary_coverage") == "truncated"
            else ""
        )
        parts.append(
            f'<div class="hr-recover-box"><h3>{heading}</h3>'
            f'<p class="hr-recover-help">{help_text}{cov_note}</p>'
            f'<blockquote>{_esc(social_ctx["commentary"])}</blockquote></div>'
        )
    if social_ctx and social_ctx.get("resolution_state") == "needs_selection" and social_ctx.get("candidates"):
        cand_items = "".join(
            f'<li><strong>{_esc(c.get("label") or c["url"])}</strong><br><small>{_esc(c["url"])}</small></li>'
            for c in social_ctx["candidates"]
        )
        parts.append(
            '<div class="hr-recover-box"><h3>Detected candidate links in post (for reference)</h3>'
            '<p class="hr-recover-help">Copy any link you choose below, or find a link in the comments on the original page. '
            'Holocron will not guess or crawl comments automatically.</p>'
            f'<ul>{cand_items}</ul></div>'
        )
    notes = [
        row[0]
        for row in connection.execute(
            "SELECT note FROM captures WHERE item_id = ? AND note <> '' ORDER BY id",
            (item_id,),
        )
    ]
    if notes:
        rendered_notes = "".join(f"<p>{_esc(note)}</p>" for note in notes)
        parts.append(
            '<div class="hr-recover-note"><h3>Existing private notes · yours (never sent for analysis)</h3>'
            f'{rendered_notes}</div>'
        )
    return "".join(parts)


def render_guide(
    connection,
    item_id,
    *,
    form_values=None,
    error=None,
    saved_notice=False,
    unsaved_edits=False,
    stale_conflict=False,
    revision_override=None,
):
    """Render the guided manual recovery workspace for one source item."""
    item = connection.execute(
        "SELECT id, canonical_url, original_url, status, created_at FROM source_items WHERE id = ?",
        (item_id,),
    ).fetchone()
    if not item:
        return None
    _, _canonical, original_url, _item_status, captured_at = item
    title_row = connection.execute(
        "SELECT COALESCE((SELECT title FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1), "
        "(SELECT title FROM discoveries WHERE item_id = ? ORDER BY id LIMIT 1), ?)",
        (item_id, item_id, original_url or f"Source item #{item_id}"),
    ).fetchone()
    display_title = title_row[0] if title_row else (original_url or f"Source item #{item_id}")

    resolved_target = source_links.resolved_target(connection, item_id)
    if resolved_target:
        tid, ttitle, _tstatus = resolved_target
        body = (
            CSS
            + '<div class="hr-recover"><article class="hr-recover-card">'
            f'<div class="hr-recover-kicker">Guided manual recovery · Source item #{item_id}</div>'
            f'<h1>{_esc(display_title)}</h1>'
            '<div class="hr-recover-box"><h2>Already resolved</h2>'
            f'<p>This capture is already linked to <a href="/items/{tid}">{_esc(ttitle)}</a>. '
            'Your original encounter and notes remain preserved on both items.</p></div>'
            f'<p><a href="/items/{item_id}">← Back to source item #{item_id}</a> · '
            f'<a href="/items/{tid}">Open linked source item #{tid} →</a></p>'
            '</article></div>'
        )
        return f"Recovery guide: {display_title}", body

    failure = recovery.explain_acquisition_failure(connection, item_id)
    draft = recovery.get_draft(connection, item_id)
    draft_state_meta = recovery.get_draft_state(connection, item_id)
    draft_revision = (
        int(revision_override)
        if revision_override is not None
        else (draft["revision"] if draft else draft_state_meta["revision"])
    )
    draft_client_token = draft_state_meta["client_token"] if draft_state_meta["active"] else ""
    draft_client_seq = draft_state_meta["client_seq"] if draft_state_meta["active"] else 0
    values = {
        "target_url": draft["target_url"] if draft else "",
        "title": draft["title"] if draft else "",
        "attribution": draft["attribution"] if draft else "",
        "coverage": draft["coverage"] if draft else "excerpt",
        "source_text": draft["source_text"] if draft else "",
        "note": draft["note"] if draft else "",
        "recovery_scope": "",
    }
    if form_values is not None:
        for key in values:
            if key in form_values:
                values[key] = form_values[key]
    values["recovery_scope"] = values["recovery_scope"] if values["recovery_scope"] in ("", "article", "post", "both") else ""

    error_html = f'<div class="hr-recover-error" role="alert">{_esc(error)}</div>' if error else ""
    is_unsaved = bool(not stale_conflict and (unsaved_edits or (error and form_values is not None)))

    if stale_conflict:
        draft_status_text = (
            "This form is out of date with a newer save, discard, or recovery. "
            "Reload this page to load the latest saved state before editing."
        )
        draft_state = "error"
        draft_status_class = "hr-draft-status hr-draft-error"
        draft_status_role = 'role="alert" aria-live="assertive"'
    elif is_unsaved:
        draft_status_text = (
            "Your edits below are not saved on the server yet. "
            "Adjust your inputs or click Save draft now to retry."
        )
        draft_state = "error"
        draft_status_class = "hr-draft-status hr-draft-error"
        draft_status_role = 'role="alert" aria-live="assertive"'
    elif saved_notice and draft:
        draft_status_text = (
            f'Draft saved locally at {draft["updated_at"]}. No analysis runs until you confirm.'
        )
        draft_state = "saved"
        draft_status_class = "hr-draft-status hr-draft-ok"
        draft_status_role = 'role="status" aria-live="polite"'
    elif draft:
        draft_status_text = (
            f'Draft restored from local storage (saved at {draft["updated_at"]}). '
            'No analysis runs until you confirm.'
        )
        draft_state = "saved"
        draft_status_class = "hr-draft-status hr-draft-ok"
        draft_status_role = 'role="status" aria-live="polite"'
    else:
        draft_status_text = (
            "Changes save automatically as a local draft on this installation. "
            "No analysis runs until you review and confirm."
        )
        draft_state = "idle"
        draft_status_class = "hr-draft-status hr-draft-ok"
        draft_status_role = 'role="status" aria-live="polite"'

    is_social = _is_social_recovery(original_url, failure)
    host_approval = failure.get("host_approval") if failure else None
    larger_download = failure.get("larger_download") if failure else None
    is_oversized = bool(larger_download and (larger_download.get("eligible") or larger_download.get("already_at_hard_bound")))

    wb_url_row = _plain_url_row_html(
        original_url,
        open_label=_social_open_label(original_url, card=False),
        has_external_link=True,
    )
    if not acquisition_policy.is_download_url(original_url):
        open_help_html = (
            '<p class="hr-recover-help">This capture has no external URL. Supply updated source text or '
            'link a direct public source URL below.</p>'
        )
    else:
        open_help_html = (
            '<p class="hr-recover-help">Open the original page in a new browser tab, locate the article or paper '
            'you want (including a link in comments if needed), copy its URL and/or source text, and return to '
            f'this tab (<code>/items/{item_id}/recover</code>). Holocron does not crawl comments or guess destinations.</p>'
        )

    retry_html = (
        f'<dt>Next scheduled retry</dt><dd>{_esc(failure["retry_at"])}</dd>'
        if failure and failure.get("retry_at")
        else ""
    )
    detail_html = (
        f'<dt>Reported reason</dt><dd>{_esc(failure["detail"])}</dd>'
        if failure and failure.get("detail")
        else ""
    )

    cov = values["coverage"] if values["coverage"] in recovery.VALID_COVERAGES else "excerpt"
    cov_options = "".join(
        f'<option value="{opt}"{" selected" if cov == opt else ""}>{label}</option>'
        for opt, label in (
            ("full", "full — complete article, paper, or standalone post"),
            ("excerpt", "excerpt — partial text or selected passages"),
            ("abstract-only", "abstract-only — abstract only"),
        )
    )

    plain_summary = (failure or {}).get("plain_summary") or "Holocron couldn't read this page automatically."
    if is_oversized:
        wb_badge = '<span class="wr-badge is-oversized">Size limit</span>'
    elif is_social:
        wb_badge = '<span class="wr-badge is-social">Sign-in blocked</span>'
    else:
        wb_badge = '<span class="wr-badge is-blocked">Needs fix</span>'

    social_steps_html = _social_steps_html(card=False) if is_social else ""
    scope_picker_html = _social_scope_picker_html(item_id, values["recovery_scope"]) if is_social else ""
    smart_script_tag = '<script src="/assets/smart-unblock.js" defer></script>' if is_social else ""

    body = (
        CSS
        + f'<div class="hr-recover" data-recovery-workbench="{item_id}"><article class="hr-recover-card">'
        '<header class="wr-wb-header">'
        '<div class="wr-wb-meta">'
        f'<div class="hr-recover-kicker">Recovery workbench · Source item #{item_id}</div>'
        f'{wb_badge}'
        '</div>'
        f'<h1>{_esc(display_title)}</h1>'
        f'<p class="wr-wb-summary">{_esc(plain_summary)}</p>'
        f'{wb_url_row}'
        f'<p class="hr-recover-help"><a href="/items/{item_id}">← Back to source item #{item_id}</a> · Captured {_esc(captured_at)}</p>'
        '</header>'
        + error_html
        + _host_approval_html(item_id, host_approval)
        + _larger_download_html(item_id, larger_download)
        + social_steps_html
        + '<section class="hr-recover-box" aria-label="Acquisition failure details">'
        '<p class="wr-wb-step-head">Why acquisition stopped</p>'
        f'<p>{_esc(failure["action_summary"])}</p>'
        '<details class="wr-tech-details">'
        '<summary>Technical details</summary>'
        '<dl class="hr-recover-dl">'
        f'<dt>Failed stage</dt><dd>{_esc(failure["stage"])}</dd>'
        f'<dt>Failure type</dt><dd>{_esc(failure["category"])}</dd>'
        + detail_html
        + retry_html
        + '</dl>'
        '</details>'
        + open_help_html
        + _origin_context_html(connection, item_id, original_url)
        + '</section>'
        '<section aria-label="Guided recovery draft form">'
        '<h2>Choose source destination and optional pasted text</h2>'
        '<p class="hr-recover-help">Supply a direct source URL alone, a chosen source URL plus pasted source text, '
        'or pasted source text for this captured source itself. Supplied text does not require another fetch to fail first.</p>'
        f'<p id="draft-status" class="{draft_status_class}" {draft_status_role} '
        f'data-draft-state="{draft_state}">{_esc(draft_status_text)}</p>'
        f'<form id="guided-recovery-form" method="post" action="/items/{item_id}/recover/review" '
        f'data-draft-url="/items/{item_id}/recover/draft" '
        f'data-draft-revision="{draft_revision}" data-item-id="{item_id}" '
        f'data-draft-client-token="{_esc(draft_client_token)}" data-draft-client-seq="{draft_client_seq}"'
        f'{" data-draft-dirty=\"1\"" if is_unsaved else ""}>'
        f'<input type="hidden" name="draft_revision" value="{draft_revision}">'
        + scope_picker_html
        + '<label for="draft-target-url">Chosen source URL (optional when pasting text for this capture itself)</label>'
        '<p class="hr-recover-help">Paste the direct public article or paper URL (for example, a link found in comments). '
        'Leave blank — or keep this capture\'s URL — to keep the original source identity.</p>'
        f'<input id="draft-target-url" name="target_url" type="text" inputmode="url" maxlength="2048" '
        f'value="{_esc(values["target_url"])}" placeholder="https://publisher.example/article">'
        '<label for="draft-source-text">Pasted source text (optional when linking a direct URL)</label>'
        '<p class="hr-recover-help">20 to 40,000 characters. Treated as untrusted source content and sent to the '
        'configured analysis model only after you confirm final review. Leave blank for URL-only recovery.</p>'
        f'<textarea id="draft-source-text" name="source_text" rows="8" maxlength="40000" '
        f'placeholder="Paste article, excerpt, abstract, or standalone post text here…">{_esc(values["source_text"])}</textarea>'
        '<label for="draft-title">Title or heading (optional — applies when pasting source text)</label>'
        f'<input id="draft-title" name="title" type="text" maxlength="300" '
        f'value="{_esc(values["title"])}" placeholder="Leave blank to keep existing title or first line">'
        '<label for="draft-attribution">Author or source attribution (optional — leave blank rather than guessing)</label>'
        f'<input id="draft-attribution" name="attribution" type="text" maxlength="200" '
        f'value="{_esc(values["attribution"])}" placeholder="Author name, publisher, or platform">'
        '<label for="draft-coverage">Coverage of pasted text (applies when pasting source text)</label>'
        f'<select id="draft-coverage" name="coverage">{cov_options}</select>'
        '<label for="draft-note">Private note (optional — stored separately and never sent for analysis)</label>'
        '<p class="hr-recover-help">Your own reminder, question, or context. Excluded from model payloads.</p>'
        f'<textarea id="draft-note" name="note" rows="3" maxlength="4096" '
        f'placeholder="Optional private note…">{_esc(values["note"])}</textarea>'
        '<div class="hr-recover-actions">'
        '<button type="submit" class="hr-recover-primary">Review recovery →</button>'
        f'<button type="submit" formaction="/items/{item_id}/recover/draft" class="hr-recover-secondary">Save draft now</button>'
        '</div>'
        '</form>'
        '<div class="hr-recover-boundary">'
        '<p><strong>Local draft boundary:</strong> Drafts persist locally with no automatic expiry until you '
        'confirm recovery or discard them. Opening this guide, autosaving, and viewing the review do not run '
        'acquisition or call any model provider.</p>'
        f'<form id="guided-recovery-discard-form" method="post" action="/items/{item_id}/recover/discard">'
        '<button type="submit" class="hr-recover-danger">Discard draft</button>'
        '</form>'
        '<p class="hr-recover-help">Discarding removes only the unfinished draft; your original capture and notes stay intact.</p>'
        '</div>'
        '</section>'
        '</article></div>'
        '<script src="/assets/recovery-draft.js" defer></script>'
        + smart_script_tag
    )
    return f"Guided recovery: {display_title}", body


def render_storage_fallback(item_id, message, *, form_values=None, draft_revision=None):
    """Render an actionable retry page without reading SQLite, preserving any submitted inputs."""
    title = f"Recovery storage error: Source item #{item_id}"
    error_html = f'<div class="hr-recover-error" role="alert"><p>{_esc(message)}</p></div>'
    if form_values is None:
        body = (
            CSS
            + '<div class="hr-recover"><article class="hr-recover-card">'
            f'<div class="hr-recover-kicker">Guided manual recovery · Source item #{item_id}</div>'
            '<h1>Temporary local storage error</h1>'
            + error_html
            + f'<p><a href="/items/{item_id}/recover/review">Retry final review</a> · '
            f'<a href="/items/{item_id}/recover">Back to guided recovery</a> · '
            f'<a href="/items/{item_id}">Back to source item</a></p>'
            '</article></div>'
        )
        return title, body

    rev_value = int(draft_revision) if draft_revision is not None else 0
    values = {
        "target_url": form_values.get("target_url", ""),
        "title": form_values.get("title", ""),
        "attribution": form_values.get("attribution", ""),
        "coverage": form_values.get("coverage", "excerpt"),
        "source_text": form_values.get("source_text", ""),
        "note": form_values.get("note", ""),
    }
    cov = values["coverage"] if values["coverage"] in recovery.VALID_COVERAGES else "excerpt"
    cov_options = "".join(
        f'<option value="{opt}"{" selected" if cov == opt else ""}>{label}</option>'
        for opt, label in (
            ("full", "full — complete article, paper, or standalone post"),
            ("excerpt", "excerpt — partial text or selected passages"),
            ("abstract-only", "abstract-only — abstract only"),
        )
    )
    body = (
        CSS
        + '<div class="hr-recover"><article class="hr-recover-card">'
        f'<div class="hr-recover-kicker">Guided manual recovery · Source item #{item_id}</div>'
        '<h1>Temporary local storage error</h1>'
        + error_html
        + '<p id="draft-status" class="hr-draft-status hr-draft-error" role="alert" aria-live="assertive" '
        'data-draft-state="error">Your edits below are not saved on the server yet. Retry when local storage is available.</p>'
        f'<form id="guided-recovery-form" method="post" action="/items/{item_id}/recover/review" '
        f'data-draft-url="/items/{item_id}/recover/draft" data-draft-revision="{rev_value}" '
        f'data-item-id="{item_id}" data-draft-dirty="1">'
        f'<input type="hidden" name="draft_revision" value="{rev_value}">'
        '<label for="draft-target-url">Chosen source URL</label>'
        f'<input id="draft-target-url" name="target_url" type="text" inputmode="url" maxlength="2048" value="{_esc(values["target_url"])}">'
        '<label for="draft-source-text">Pasted source text</label>'
        f'<textarea id="draft-source-text" name="source_text" rows="8" maxlength="40000">{_esc(values["source_text"])}</textarea>'
        '<label for="draft-title">Title or heading</label>'
        f'<input id="draft-title" name="title" type="text" maxlength="300" value="{_esc(values["title"])}">'
        '<label for="draft-attribution">Author or source attribution</label>'
        f'<input id="draft-attribution" name="attribution" type="text" maxlength="200" value="{_esc(values["attribution"])}">'
        '<label for="draft-coverage">Coverage of pasted text</label>'
        f'<select id="draft-coverage" name="coverage">{cov_options}</select>'
        '<label for="draft-note">Private note (optional — stored separately and never sent for analysis)</label>'
        f'<textarea id="draft-note" name="note" rows="3" maxlength="4096">{_esc(values["note"])}</textarea>'
        '<div class="hr-recover-actions">'
        '<button type="submit" class="hr-recover-primary">Retry review →</button>'
        f'<button type="submit" formaction="/items/{item_id}/recover/draft" class="hr-recover-secondary">Retry saving draft</button>'
        '</div>'
        '</form>'
        f'<p><a href="/items/{item_id}/recover">Reload guided recovery</a> · <a href="/items/{item_id}">Back to source item</a></p>'
        '</article></div>'
        '<script src="/assets/recovery-draft.js" defer></script>'
    )
    return title, body


def render_review(connection, item_id, *, error=None, recovery_scope=""):
    """Render the explicit final review before retaining material or queuing analysis."""
    item = connection.execute(
        "SELECT id, original_url, status FROM source_items WHERE id = ?",
        (item_id,),
    ).fetchone()
    if not item:
        return None
    resolved_target = source_links.resolved_target(connection, item_id)
    if resolved_target:
        tid, ttitle, _ = resolved_target
        body = (
            CSS
            + '<div class="hr-recover"><article class="hr-recover-card">'
            f'<div class="hr-recover-kicker">Final recovery review · Source item #{item_id}</div>'
            '<h1>Already resolved</h1>'
            f'<div class="hr-recover-box"><p>This capture is already linked to <a href="/items/{tid}">{_esc(ttitle)}</a>.</p></div>'
            f'<p><a href="/items/{tid}">Open linked source item #{tid} →</a></p>'
            '</article></div>'
        )
        return f"Review recovery: Source item #{item_id}", body

    draft = recovery.get_draft(connection, item_id)
    if not draft:
        body = (
            CSS
            + '<div class="hr-recover"><article class="hr-recover-card">'
            f'<div class="hr-recover-kicker">Final recovery review · Source item #{item_id}</div>'
            '<h1>No recovery draft ready for review</h1>'
            '<div class="hr-recover-box"><p>Start or edit your recovery draft first, then review it before confirming.</p></div>'
            f'<p><a class="hr-recover-link-btn hr-recover-primary" href="/items/{item_id}/recover">Open guided recovery →</a></p>'
            '</article></div>'
        )
        return f"Review recovery: Source item #{item_id}", body

    try:
        plan = recovery.plan_recovery(
            connection,
            item_id,
            target_url=draft["target_url"],
            title=draft["title"],
            attribution=draft["attribution"],
            coverage=draft["coverage"],
            source_text=draft["source_text"],
            note=draft["note"],
        )
    except ValueError as err:
        return render_guide(connection, item_id, form_values=draft, error=str(err))

    error_html = f'<div class="hr-recover-error" role="alert">{_esc(error)}</div>' if error else ""

    if plan["mode"] == "same_source_text":
        identity_html = (
            '<dl class="hr-recover-dl">'
            f'<dt>Target source identity</dt><dd>Same source item (#{item_id}) — original identity preserved; no separate linked article invented</dd>'
            f'<dt>Source URL</dt><dd>{_esc(plan["origin_url"] or "(no external URL)")}</dd>'
            '</dl>'
        )
    elif plan["target_exists"]:
        identity_html = (
            '<dl class="hr-recover-dl">'
            f'<dt>Target source identity</dt><dd>Converges with existing <a href="/items/{plan["target_item_id"]}">'
            f'Source item #{plan["target_item_id"]}: {_esc(plan["target_existing_title"])}</a></dd>'
            f'<dt>Target URL</dt><dd>{_esc(plan["target_canonical"])}</dd>'
            f'<dt>Original discovery</dt><dd>Attached from <a href="/items/{item_id}">Source item #{item_id}</a> ({_esc(plan["origin_url"])})</dd>'
            '</dl>'
        )
    else:
        identity_html = (
            '<dl class="hr-recover-dl">'
            f'<dt>Target source identity</dt><dd>New linked source item for {_esc(plan["target_canonical"])}</dd>'
            f'<dt>Target URL</dt><dd>{_esc(plan["target_canonical"])}</dd>'
            f'<dt>Original discovery</dt><dd>Attached from <a href="/items/{item_id}">Source item #{item_id}</a> ({_esc(plan["origin_url"])})</dd>'
            '</dl>'
        )

    social_ctx = social.get_context(connection, item_id)
    commentary_html = ""
    if social_ctx and social_ctx.get("commentary"):
        who = (
            f"{social_ctx['author']} on {social_ctx['platform']}"
            if social_ctx.get("author")
            else f"{social_ctx['platform']} post"
        )
        commentary_html = (
            f'<div class="hr-recover-box"><h3>Original discovery commentary · attributed to {_esc(who)}</h3>'
            '<p class="hr-recover-help">Preserved separately from underlying source claims.</p>'
            f'<blockquote>{_esc(social_ctx["commentary"])}</blockquote></div>'
        )

    scope_value = recovery_scope if recovery_scope in ("", "article", "post", "both") else ""
    if plan["has_text"] and scope_value == "article":
        material_html = (
            '<section class="hr-recover-box" aria-label="Discovery context review" data-wr-article-context-review>'
            '<h2>Article only · Discovery context preserved separately</h2>'
            '<p>No pasted post commentary will be attributed as article evidence. '
            'The linked article URL will be fetched and analyzed on its own, while the pasted commentary below '
            'is preserved separately as discovery context.</p>'
            f'<blockquote>{_esc(plan["normalized_text"])}</blockquote>'
            '</section>'
        )
    elif plan["has_text"]:
        if scope_value == "both":
            from . import source_versions as _source_versions
            prepared_post = _source_versions.prepare_supplied_text(
                draft["source_text"],
                coverage=draft["coverage"],
                title=draft["title"],
                attribution=draft["attribution"],
            )
            post_plan = _source_versions.plan_supplied_text_retention(
                connection,
                item_id,
                prepared_post,
                reuse_policy="compatible_fetched",
            )
            vplan = {
                "reused_version_id": post_plan.reused_version_id,
                "reused_analysis": post_plan.reused_analysis,
                "resolved_title": post_plan.resolved_title,
                "resolved_publisher": post_plan.resolved_publisher,
            }
            section_heading = f"Standalone post text to retain on Source item #{item_id}"
        else:
            vplan = plan["version_plan"]
            section_heading = "Supplied source text to retain"
        if vplan["reused_version_id"] is not None and vplan["reused_analysis"]:
            version_outcome = (
                f'Matches existing retained Source version #{vplan["reused_version_id"]} with identical text and '
                'coverage; existing completed analysis will be reused with no duplicate inference.'
            )
        elif vplan["reused_version_id"] is not None:
            version_outcome = (
                f'Matches existing retained Source version #{vplan["reused_version_id"]}; no duplicate version '
                'will be created, and analysis will queue under normal controls.'
            )
        else:
            version_outcome = (
                'Retains a new owner-supplied source version with the attribution and coverage below '
                '(preserving any prior source versions and analyses) and queues eligible analysis without '
                'requiring another fetch to fail first.'
            )
        material_html = (
            '<section class="hr-recover-box" aria-label="Supplied source material review">'
            f'<h2>{_esc(section_heading)}</h2>'
            '<dl class="hr-recover-dl">'
            f'<dt>Title</dt><dd>{_esc(vplan["resolved_title"])}</dd>'
            f'<dt>Attribution / publisher</dt><dd>{_esc(vplan["resolved_publisher"])}</dd>'
            f'<dt>Coverage</dt><dd>{_esc(plan["coverage"])}</dd>'
            f'<dt>Scope</dt><dd>{len(plan["normalized_text"])} characters across {len(plan["passages"])} '
            f'{"passage" if len(plan["passages"]) == 1 else "passages"}</dd>'
            f'<dt>Version &amp; analysis effect</dt><dd>{_esc(version_outcome)}</dd>'
            '</dl>'
            '<h3>Exact supplied text (treated as untrusted source content)</h3>'
            f'<blockquote>{_esc(plan["normalized_text"])}</blockquote>'
            '</section>'
        )
    else:
        if plan["target_exists"] and plan["target_has_completed_analysis"]:
            pending_detail = (
                "No pasted text was supplied. Because this URL converges with an existing analyzed source item, "
                "your discovery context will attach to it while preserving its existing retained content and analysis."
            )
        else:
            pending_detail = (
                "Content acquisition is still pending. Holocron has NOT fetched this URL yet, and no unseen "
                "fetched page content is presented as reviewed here. Confirming will link this encounter and "
                "queue automated acquisition under your existing host approvals, robots rules, scheduling, "
                "pause/backoff, and workload-cap controls."
            )
        material_html = (
            '<section class="hr-recover-box" aria-label="Pending acquisition review">'
            '<h2>URL-only recovery · Content acquisition pending</h2>'
            f'<p>{_esc(pending_detail)}</p>'
            '</section>'
        )

    note_body = (
        f'<p>{_esc(plan["note"])}</p>'
        if plan["note"].strip()
        else '<p class="hr-recover-help">No new private note entered for this recovery.</p>'
    )
    note_html = (
        '<section class="hr-recover-note" aria-label="Separate private note">'
        '<h2>Private note · yours (separate from source text)</h2>'
        '<p class="hr-recover-help">Stored separately on the source item and NEVER sent to any analysis provider.</p>'
        + note_body
        + '</section>'
    )

    scope_value = recovery_scope if recovery_scope in ("", "article", "post", "both") else ""
    if scope_value == "both":
        mode_banner = (
            '<div class="hr-recover-box" data-wr-both-review>'
            '<h2>Both items · Two separate evidence records</h2>'
            '<p>Confirming keeps the linked article and the standalone pasted post as <strong>two separate items</strong> '
            'with distinct evidence and citations.</p>'
            '</div>'
        )
    else:
        mode_banner = ""

    hidden_fields = "".join(
        f'<input type="hidden" name="{name}" value="{_esc(val)}">'
        for name, val in (
            ("confirm_token", draft["confirm_token"]),
            ("draft_revision", str(draft["revision"])),
            ("target_url", draft["target_url"]),
            ("title", draft["title"]),
            ("attribution", draft["attribution"]),
            ("coverage", draft["coverage"]),
            ("source_text", draft["source_text"]),
            ("note", draft["note"]),
            ("recovery_scope", scope_value),
        )
        if name != "recovery_scope" or val
    )

    body = (
        CSS
        + '<div class="hr-recover"><article class="hr-recover-card">'
        f'<div class="hr-recover-kicker">Final recovery review · Source item #{item_id}</div>'
        '<h1>Review before retaining and queuing</h1>'
        f'<p><a href="/items/{item_id}/recover">← Back to edit draft</a> · '
        f'<a href="/items/{item_id}">Source item #{item_id}</a></p>'
        + error_html
        + mode_banner
        + '<section class="hr-recover-box" aria-label="Target identity and discovery">'
        '<h2>Target source identity &amp; discovery</h2>'
        + identity_html
        + '</section>'
        + commentary_html
        + material_html
        + note_html
        + '<section class="hr-recover-boundary" aria-label="Retention and analysis boundary">'
        '<h2>Retention and analysis boundary</h2>'
        '<p><strong>Nothing has been retained or queued yet.</strong> Viewing this review triggers no external fetch '
        'or model call. Only confirming below retains supplied text as a source version and queues eligible work '
        'under your normal Settings, allowed hours, pause/backoff, and rolling cap controls. '
        '<strong>Process now</strong> remains a separate action with its existing restrictions, and no knowledge '
        'page is published automatically.</p>'
        f'<form method="post" action="/items/{item_id}/recover/confirm">'
        + hidden_fields
        + '<div class="hr-recover-actions">'
        '<button type="submit" class="hr-recover-primary">Confirm and queue recovery</button>'
        f'<a class="hr-recover-link-btn hr-recover-secondary" href="/items/{item_id}/recover">Back to edit draft</a>'
        '</div>'
        '</form>'
        f'<form method="post" action="/items/{item_id}/recover/discard" style="margin-top:14px">'
        '<button type="submit" class="hr-recover-danger">Discard draft</button>'
        '</form>'
        '</section>'
        '</article></div>'
    )
    return f"Review recovery: Source item #{item_id}", body

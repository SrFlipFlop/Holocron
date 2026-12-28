"""Server-side HTML rendering for immediate capture outcomes, batch retry, and unified forms."""

from __future__ import annotations

import html

from . import capture_triage, source_versions


def _esc(value) -> str:
    return html.escape(str(value), quote=True)


def render_capture_form(
    *,
    expanded: bool = True,
    url_value: str = "",
    note_value: str = "",
) -> str:
    """Render the link/batch capture form keeping the exact opening <form> tag for CSRF tests."""
    return (
        f'<details class="capture-panel"{" open" if expanded else ""}>'
        '<summary>Capture a link or batch</summary>'
        '<form method="post" action="/capture">'
        '<label for="url">Public URL or multiline batch '
        '(one URL per line; all valid entries are saved without interest filtering)</label>'
        f'<textarea id="url" name="url" required rows="3" '
        f'placeholder="https://publisher.example/article&#10;https://arxiv.org/abs/2612.02443v1">{_esc(url_value)}</textarea>'
        '<label for="note">Private note (optional — stored separately and never sent for analysis)</label>'
        f'<textarea id="note" name="note" maxlength="4096" rows="2">{_esc(note_value)}</textarea>'
        '<button type="submit">Capture link(s)</button>'
        '</form></details>'
    )


def render_text_capture_form(
    *,
    expanded: bool = False,
    title: str = "",
    url: str = "",
    attribution: str = "",
    coverage: str = "excerpt",
    source_text: str = "",
    note: str = "",
) -> str:
    """Render the pasted source-text form keeping the exact opening <form> tag for CSRF tests."""
    selected_cov = coverage if coverage in source_versions.VALID_COVERAGES else "excerpt"
    options = [
        ("full", "full — complete standalone post or source"),
        ("excerpt", "excerpt — partial text or selected passages"),
        ("abstract-only", "abstract-only — abstract only"),
    ]
    options_html = "".join(
        f'<option value="{val}"{" selected" if val == selected_cov else ""}>{_esc(label)}</option>'
        for val, label in options
    )
    return (
        f'<details id="paste-source-text" class="capture-panel text-capture-panel"{" open" if expanded else ""}>'
        '<summary>Paste source text (standalone post or excerpt)</summary>'
        '<p class="meta">Pasted source text is retained with owner-supplied provenance and sent to the '
        'configured analysis model when analysis runs. Private notes stay separate and are never sent for analysis.</p>'
        '<form method="post" action="/capture/text">'
        '<label for="text-title">Title or post heading (optional)</label>'
        f'<input id="text-title" name="title" type="text" maxlength="300" value="{_esc(title)}" '
        'placeholder="Standalone post or note title">'
        '<label for="text-url">Reference URL (optional — leave blank for a standalone post without a link)</label>'
        f'<input id="text-url" name="url" type="url" maxlength="2048" value="{_esc(url)}" '
        'placeholder="https://social.example/post">'
        '<label for="text-attribution">Author or source attribution (optional — leave blank rather than guessing)</label>'
        f'<input id="text-attribution" name="attribution" type="text" maxlength="200" value="{_esc(attribution)}" '
        'placeholder="Author name or platform">'
        '<label for="text-coverage">Coverage of pasted text</label>'
        f'<select id="text-coverage" name="coverage" required>{options_html}</select>'
        '<label for="text-source">Source text to retain and analyze (sent to model; separate from private notes)</label>'
        f'<textarea id="text-source" name="source_text" required rows="6" '
        f'placeholder="Paste the source text or standalone post here…">{_esc(source_text)}</textarea>'
        '<label for="text-note">Private note (optional — stored separately and never sent for analysis)</label>'
        f'<textarea id="text-note" name="note" rows="2">{_esc(note)}</textarea>'
        '<button type="submit">Retain pasted source text for analysis</button>'
        '</form></details>'
    )


def render_batch_outcome(connection, batch_id: int) -> str:
    """Render an immediately visible batch outcome summary with a retry form for rejected lines only."""
    row = connection.execute(
        "SELECT id, note, created_at FROM capture_batches WHERE id=?",
        (batch_id,),
    ).fetchone()
    if not row:
        return ""
    bid, note, created_at = row
    entries = connection.execute(
        "SELECT ordinal, submitted_url, outcome, item_id, error "
        "FROM capture_batch_entries WHERE batch_id=? ORDER BY ordinal",
        (bid,),
    ).fetchall()
    saved = sum(1 for _, _, o, _, _ in entries if o == "saved")
    duplicates = sum(1 for _, _, o, _, _ in entries if o == "duplicate")
    invalid_entries = [(raw, err) for _, raw, o, _, err in entries if o == "invalid"]
    invalid = len(invalid_entries)
    role = "alert" if invalid else "status"
    tone = "capture-outcome-warn" if invalid else "capture-outcome-ok"

    body = (
        f'<section id="capture-outcome" class="capture-panel capture-outcome {tone}" '
        f'role="{role}" tabindex="-1" aria-label="Batch capture summary">'
        f'<h2>Batch capture summary · Batch #{bid}</h2>'
        f'<p class="capture-outcome-counts">'
        f'<strong>{saved} saved · {duplicates} duplicate · {invalid} invalid</strong>'
        f' <span class="muted">· Submitted {_esc(created_at)}</span></p>'
    )
    if note:
        body += f'<p class="personal-note"><span>Batch note</span> {_esc(note)}</p>'
    body += '<ol class="capture-outcome-list">'
    for _ordinal, submitted_url, outcome, item_id, error in entries:
        label = {
            "saved": "Saved",
            "duplicate": "Duplicate · capture context added",
            "invalid": "Invalid · not saved",
        }.get(outcome, outcome)
        if item_id is not None:
            body += (
                f'<li><strong>{_esc(label)}</strong> · '
                f'<a href="/items/{item_id}">{_esc(submitted_url)}</a></li>'
            )
        else:
            body += (
                f'<li><strong class="warning">{_esc(label)}</strong> · '
                f'<span class="capture-outcome-url">{_esc(submitted_url)}</span>'
                f'<br><span class="warning">{_esc(error)}</span></li>'
            )
    body += "</ol>"

    if invalid_entries:
        rejected_text = "\n".join(raw for raw, _ in invalid_entries)
        body += (
            '<div class="capture-retry-box">'
            '<h3>Fix rejected lines</h3>'
            '<p class="meta">Only the rejected lines are listed below. Saved and duplicate items '
            'are already retained and will not be resubmitted. Your private note stays separate.</p>'
            '<form method="post" action="/capture">'
            '<label for="retry-rejected-urls">Rejected line(s) to correct (one public HTTP or HTTPS URL per line)</label>'
            f'<textarea id="retry-rejected-urls" name="url" rows="{min(6, max(2, invalid))}" required>{_esc(rejected_text)}</textarea>'
            '<label for="retry-rejected-note">Private note (optional — stored separately and never sent for analysis)</label>'
            f'<textarea id="retry-rejected-note" name="note" rows="2">{_esc(note)}</textarea>'
            '<button type="submit" class="btn primary sm">Resubmit corrected lines</button>'
            '</form></div>'
        )
    return body + "</section>"


def render_capture_error_outcome(
    *,
    message: str,
    classification: capture_triage.CaptureClassification | None = None,
    note: str = "",
    offer_text_paste: bool = False,
) -> str:
    """Render an immediately visible error banner when capture validation rejects input."""
    heading = "No source items were saved."
    detail_html = f'<p class="capture-outcome-lead">{_esc(message)}</p>'
    if classification is not None:
        if classification.kind == "too_long":
            detail_html += (
                f'<p class="meta">Input length: {classification.char_count:,} / '
                f'{capture_triage.MAX_CAPTURE_TEXT_LENGTH:,} characters. '
                'Shorten the text or split URLs into batches of up to 100 per submission. '
                'Your original input is preserved below without silent clipping.</p>'
            )
        elif classification.kind == "too_many_lines":
            detail_html += (
                f'<p class="meta">Submitted {len(classification.lines)} lines; the batch limit is '
                f'{capture_triage.MAX_BATCH_URLS} URLs per submission. '
                'Your original input is preserved below without silent clipping.</p>'
            )
        elif classification.kind in ("prose_with_urls", "prose_plain", "all_invalid", "invalid_single"):
            detail_html += (
                '<p class="meta">For link or batch capture, enter <strong>one public HTTP or HTTPS URL per line</strong>. '
                'Nothing was queued or sent for analysis.</p>'
            )
        if classification.embedded_urls:
            items = "".join(
                f'<li><code>{_esc(u.canonical)}</code>'
                + (' <span class="pill neutral">Social post permalink</span>' if u.is_social_permalink else '')
                + (' <span class="pill neutral">Shortened link</span>' if u.is_shortener else '')
                + "</li>"
                for u in classification.embedded_urls
            )
            detail_html += (
                '<div class="capture-detected-links">'
                '<p class="meta"><strong>Detected links inside your text (not saved):</strong></p>'
                f'<ul>{items}</ul></div>'
            )
        if classification.kind == "all_invalid" and classification.lines:
            rows = "".join(
                f'<li><span class="capture-outcome-url">{_esc(entry.raw)}</span> — '
                f'<span class="warning">{_esc(entry.error)}</span></li>'
                for entry in classification.lines[:20]
            )
            more = len(classification.lines) - 20
            extra = f'<p class="meta">And {more} more invalid line(s) preserved in the editor below.</p>' if more > 0 else ""
            detail_html += f'<ol class="capture-outcome-list">{rows}</ol>{extra}'

    if note and len(note) > capture_triage.MAX_NOTE_LENGTH:
        detail_html += (
            f'<p class="warning">Private note length is {len(note):,} / '
            f'{capture_triage.MAX_NOTE_LENGTH:,} characters. '
            'Shorten the private note; it was not clipped.</p>'
        )

    cta = ""
    if offer_text_paste:
        cta = (
            '<p class="capture-outcome-actions">'
            '<a class="btn sm primary" href="#paste-source-text">Paste source text with original input intact ↓</a>'
            '</p>'
        )

    return (
        '<section id="capture-outcome" class="capture-panel capture-outcome capture-outcome-error" '
        'role="alert" tabindex="-1" aria-label="Capture validation error">'
        f'<h2>{_esc(heading)}</h2>'
        f'{detail_html}{cta}'
        '</section>'
    )

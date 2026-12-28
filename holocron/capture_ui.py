"""Server-side HTML rendering for immediate capture outcomes, batch retry, and unified forms."""

from __future__ import annotations

import html
from functools import lru_cache
from pathlib import Path

from . import capture_triage, source_links, source_versions


@lru_cache(maxsize=1)
def capture_script() -> str:
    return Path(__file__).with_name("capture_ui.js").read_text(encoding="utf-8")


def _lookup_existing_items(connection, urls: list[str]) -> dict[str, tuple[int, str]]:
    """Read-only lookup mapping canonical URL -> (terminal_item_id, display_title)."""
    unique = [u for u in dict.fromkeys(urls) if u]
    if not unique:
        return {}
    placeholders = ",".join("?" for _ in unique)
    rows = connection.execute(
        f"SELECT canonical_url, id, original_url FROM source_items WHERE canonical_url IN ({placeholders})",
        tuple(unique),
    ).fetchall()
    result: dict[str, tuple[int, str]] = {}
    for canon, item_id, original_url in rows:
        try:
            terminal_id = source_links.terminal_item(connection, item_id)
        except ValueError:
            terminal_id = item_id
        title_row = connection.execute(
            "SELECT COALESCE("
            "(SELECT title FROM source_versions WHERE item_id=? ORDER BY id DESC LIMIT 1),"
            "(SELECT title FROM discoveries WHERE item_id=? ORDER BY id LIMIT 1),"
            "original_url) FROM source_items WHERE id=?",
            (terminal_id, terminal_id, terminal_id),
        ).fetchone()
        display_title = (title_row[0] if title_row and title_row[0] else original_url or canon)
        result[canon] = (terminal_id, str(display_title))
    return result


def build_preview_payload(connection, raw_text: str, note: str = "") -> dict:
    """Strictly read-only preview of links, duplicates, invalids, prose, and length limits."""
    classification = capture_triage.classify_capture_input(raw_text)
    meta = capture_triage.suggested_metadata(classification)
    note_text = note if isinstance(note, str) else ""
    note_too_long = len(note_text) > capture_triage.MAX_NOTE_LENGTH

    canon_candidates = [entry.canonical for entry in classification.lines if entry.canonical]
    canon_candidates.extend(u.canonical for u in classification.embedded_urls)
    existing = _lookup_existing_items(connection, canon_candidates)

    seen_in_batch: set[str] = set()
    lines_payload = []
    counts = {"new": 0, "duplicate": 0, "invalid": 0, "total": len(classification.lines)}
    for entry in classification.lines:
        if not entry.valid or not entry.canonical:
            counts["invalid"] += 1
            lines_payload.append({
                "ordinal": entry.ordinal,
                "raw": entry.raw,
                "canonical": None,
                "status": "invalid",
                "existing_item_id": None,
                "existing_title": "",
                "error": entry.error,
            })
            continue
        match = existing.get(entry.canonical)
        if match is not None:
            counts["duplicate"] += 1
            lines_payload.append({
                "ordinal": entry.ordinal,
                "raw": entry.raw,
                "canonical": entry.canonical,
                "status": "duplicate",
                "existing_item_id": match[0],
                "existing_title": match[1],
                "error": "",
            })
        elif entry.canonical in seen_in_batch:
            counts["duplicate"] += 1
            lines_payload.append({
                "ordinal": entry.ordinal,
                "raw": entry.raw,
                "canonical": entry.canonical,
                "status": "duplicate_in_batch",
                "existing_item_id": None,
                "existing_title": "",
                "error": "Duplicate of an earlier line in this batch.",
            })
        else:
            counts["new"] += 1
            lines_payload.append({
                "ordinal": entry.ordinal,
                "raw": entry.raw,
                "canonical": entry.canonical,
                "status": "new",
                "existing_item_id": None,
                "existing_title": "",
                "error": "",
            })
        seen_in_batch.add(entry.canonical)

    embedded_payload = []
    for item in classification.embedded_urls:
        match = existing.get(item.canonical)
        embedded_payload.append({
            "raw": item.raw,
            "canonical": item.canonical,
            "host": item.host,
            "is_social_permalink": item.is_social_permalink,
            "is_shortener": item.is_shortener,
            "existing_item_id": match[0] if match else None,
            "existing_title": match[1] if match else "",
        })

    error = classification.error
    if note_too_long:
        note_err = (
            f"Private note is {len(note_text):,} characters, which exceeds the "
            f"{capture_triage.MAX_NOTE_LENGTH:,}-character limit. Nothing was clipped or saved."
        )
        error = f"{error} {note_err}".strip() if error else note_err

    return {
        "kind": classification.kind,
        "char_count": classification.char_count,
        "max_chars": capture_triage.MAX_CAPTURE_TEXT_LENGTH,
        "note_char_count": len(note_text),
        "max_note_chars": capture_triage.MAX_NOTE_LENGTH,
        "note_too_long": note_too_long,
        "error": error,
        "lines": lines_payload,
        "counts": counts,
        "embedded_urls": embedded_payload,
        "suggested_title": meta["suggested_title"],
        "suggested_reference_url": meta["suggested_reference_url"],
        "suggested_platform": meta["suggested_platform"],
    }


def render_preview_panel(payload: dict, *, raw_text: str, note: str = "") -> str:
    """Render a read-only server-side preview panel for non-connect-src pages (zero DB writes)."""
    kind = payload["kind"]
    counts = payload["counts"]
    error = payload.get("error") or ""

    if kind in ("too_long", "too_many_lines", "empty") or payload.get("note_too_long"):
        return (
            '<section id="capture-preview" class="capture-panel capture-outcome capture-outcome-error" '
            'role="alert" tabindex="-1" aria-label="Capture preview">'
            '<h2>Cannot save yet — nothing was queued.</h2>'
            f'<p class="capture-outcome-lead">{_esc(error)}</p>'
            f'<p class="meta">Text: {payload["char_count"]:,} / {payload["max_chars"]:,} chars · '
            f'Private note: {payload["note_char_count"]:,} / {payload["max_note_chars"]:,} chars. '
            'Nothing was clipped or saved.</p>'
            '<p class="capture-outcome-actions"><a class="btn ghost sm" href="/inbox">Cancel</a></p>'
            '</section>'
        )

    if kind in ("url_batch", "mixed_batch"):
        rows_html = []
        for entry in payload["lines"]:
            st = entry["status"]
            if st == "new":
                badge = '<span class="pill ready">New</span>'
                detail = f'<span class="capture-outcome-url">{_esc(entry["raw"])}</span>'
            elif st == "duplicate":
                badge = '<span class="pill neutral">Already saved</span>'
                detail = (
                    f'<span class="capture-outcome-url">{_esc(entry["raw"])}</span> · '
                    f'<a href="/items/{entry["existing_item_id"]}">{_esc(entry["existing_title"] or f"Item #{entry["existing_item_id"]}")}</a>'
                )
            elif st == "duplicate_in_batch":
                badge = '<span class="pill neutral">Duplicate in batch</span>'
                detail = f'<span class="capture-outcome-url">{_esc(entry["raw"])}</span>'
            else:
                badge = '<span class="pill blocked">Invalid</span>'
                detail = (
                    f'<span class="capture-outcome-url">{_esc(entry["raw"])}</span>'
                    f'<br><span class="warning">{_esc(entry["error"])}</span>'
                )
            rows_html.append(f"<li>{badge} {detail}</li>")

        valid_only_lines = "\n".join(e["raw"] for e in payload["lines"] if e["status"] != "invalid")
        submit_value = valid_only_lines if counts["invalid"] > 0 and valid_only_lines else raw_text
        submit_label = (
            f'Save {counts["new"] + counts["duplicate"]} valid line(s)'
            if counts["invalid"] > 0 and counts["new"] + counts["duplicate"] > 0
            else "Save batch"
        )
        note_html = f'<p class="personal-note"><span>Private note (separate)</span> {_esc(note)}</p>' if note else ""
        return (
            '<section id="capture-preview" class="capture-panel capture-outcome capture-outcome-warn" '
            'role="status" tabindex="-1" aria-label="Batch capture preview">'
            '<h2>Batch preview — nothing saved yet</h2>'
            f'<p class="capture-outcome-counts"><strong>{counts["new"]} new · '
            f'{counts["duplicate"]} duplicate · {counts["invalid"]} invalid</strong></p>'
            f'{note_html}'
            f'<ol class="capture-outcome-list">{"".join(rows_html)}</ol>'
            '<div class="capture-retry-box">'
            '<form method="post" action="/capture">'
            '<label for="preview-batch-urls">Edit lines before saving (one public HTTP or HTTPS URL per line)</label>'
            f'<textarea id="preview-batch-urls" name="url" rows="{min(8, max(2, len(payload["lines"])))}" required>{_esc(raw_text)}</textarea>'
            '<label for="preview-batch-note">Private note (optional — stored separately and never sent for analysis)</label>'
            f'<textarea id="preview-batch-note" name="note" rows="2">{_esc(note)}</textarea>'
            '<div class="capture-preview-actions">'
            f'<button type="submit" class="btn primary sm">{_esc(submit_label)}</button>'
            '<a class="btn ghost sm" href="/inbox">Cancel</a>'
            '</div></form>'
            + (
                '<form method="post" action="/capture">'
                f'<input type="hidden" name="url" value="{_esc(submit_value)}">'
                f'<input type="hidden" name="note" value="{_esc(note)}">'
                f'<button type="submit" class="btn sm">Skip invalid lines &amp; save {counts["new"] + counts["duplicate"]} valid</button>'
                '</form>'
                if counts["invalid"] > 0 and counts["new"] + counts["duplicate"] > 0
                else ""
            )
            + '</div></section>'
        )

    if kind in ("prose_plain", "prose_with_urls"):
        embedded_html = ""
        if payload["embedded_urls"]:
            outbound = [u for u in payload["embedded_urls"] if not u["is_social_permalink"]]
            choices = outbound
            items = []
            for idx, u in enumerate(choices, 1):
                tags = []
                if u["is_shortener"]:
                    tags.append('<span class="pill neutral">Shortened link</span>')
                if u["existing_item_id"] is not None:
                    tags.append(
                        f'<a class="pill ready" href="/items/{u["existing_item_id"]}">Already saved #{u["existing_item_id"]}</a>'
                    )
                tag_str = " " + " ".join(tags) if tags else ""
                items.append(
                    f'<li><label class="capture-link-choice">'
                    f'<input type="radio" name="selected_url" value="{_esc(u["canonical"])}"{" checked" if idx == 1 else ""}> '
                    f'<code>{_esc(u["canonical"])}</code>{tag_str}</label></li>'
                )
            default_mode_article = " checked" if choices else ""
            default_mode_post = "" if choices else " checked"
            dest_body = (
                f'<ul class="capture-link-list">{"".join(items)}</ul>'
                if choices
                else '<p class="meta">No outbound article link was detected separate from the post permalink. Choose Post itself only to analyze this post.</p>'
            )
            embedded_html = (
                '<form method="post" action="/capture/social" class="capture-social-fallback">'
                '<fieldset><legend>Choose what to analyze</legend>'
                f'<label class="capture-link-choice"><input type="radio" name="mode" value="article_only"{default_mode_article}> '
                '<strong>Linked article only</strong> — retains post as discovery context only</label>'
                f'<label class="capture-link-choice"><input type="radio" name="mode" value="post_only"{default_mode_post}> '
                '<strong>Post itself only</strong> — analyzes pasted post with confirmed coverage; does not read the linked article</label>'
                '<label class="capture-link-choice"><input type="radio" name="mode" value="both"> '
                '<strong>Both (separate items)</strong> — creates or reuses distinct post and article items with separate evidence and citations</label>'
                '</fieldset>'
                '<fieldset><legend>Outbound destination link</legend>'
                f'{dest_body}</fieldset>'
                '<label for="preview-post-permalink">Post permalink (optional — kept separate from outbound links)</label>'
                f'<input id="preview-post-permalink" name="post_permalink" type="url" maxlength="2048" value="{_esc(payload["suggested_reference_url"])}">'
                '<label for="preview-social-title">Title or heading (optional)</label>'
                f'<input id="preview-social-title" name="title" type="text" maxlength="300" value="{_esc(payload["suggested_title"])}">'
                '<label for="preview-social-attribution">Author or attribution (optional)</label>'
                '<input id="preview-social-attribution" name="attribution" type="text" maxlength="200" placeholder="Author name or platform">'
                '<label for="preview-social-coverage">Coverage of pasted post</label>'
                '<select id="preview-social-coverage" name="coverage">'
                '<option value="full">full — complete standalone post</option>'
                '<option value="excerpt" selected>excerpt — partial text or selected passages</option>'
                '<option value="abstract-only">abstract-only — abstract only</option></select>'
                '<label for="preview-social-text">Pasted post text (preserved without clipping)</label>'
                f'<textarea id="preview-social-text" name="source_text" rows="5" required>{_esc(raw_text)}</textarea>'
                '<label for="preview-social-note">Private note (optional — separate and never sent for analysis)</label>'
                f'<textarea id="preview-social-note" name="note" rows="2">{_esc(note)}</textarea>'
                f'<input type="hidden" name="platform" value="{_esc(payload["suggested_platform"])}">'
                '<div class="capture-preview-actions">'
                '<button type="submit" class="btn primary sm">Confirm capture scope</button>'
                '<a class="btn ghost sm" href="/inbox">Cancel</a>'
                '</div></form>'
            )
        return (
            '<section id="capture-preview" class="capture-panel capture-outcome capture-outcome-warn" '
            'role="status" tabindex="-1" aria-label="Source text preview">'
            '<h2>Preview — nothing saved yet</h2>'
            '<p class="meta">Review the detected links or confirm pasted source text below. '
            'Private notes stay separate and are never sent for analysis.</p>'
            f'{embedded_html}'
            '<p class="capture-outcome-actions">'
            '<a class="btn ghost sm" href="#paste-source-text">Or paste plain source text below ↓</a> '
            '<a class="btn ghost sm" href="/inbox">Cancel</a>'
            '</p></section>'
        )

    return render_capture_error_outcome(
        message=error or "No source items were saved.",
        classification=capture_triage.classify_capture_input(raw_text),
        note=note,
        offer_text_paste=len(raw_text.strip()) >= 20,
    )


def _esc(value) -> str:
    return html.escape(str(value), quote=True)


def render_capture_form(
    *,
    expanded: bool = True,
    url_value: str = "",
    note_value: str = "",
) -> str:
    """Render the unified capture composer keeping exact <form> opening tag for CSRF tests."""
    return (
        f'<details class="capture-panel unified-capture-panel"{" open" if expanded else ""}>'
        '<summary>Capture links, batch, or pasted source text</summary>'
        '<p class="meta">Drop one public URL for quick capture, one URL per line for a batch preview, '
        'or paste prose / a social post to review before saving. Private notes stay separate and are never sent for analysis.</p>'
        '<form method="post" action="/capture">'
        '<label for="url">Public URL, batch (one URL per line), or pasted text</label>'
        f'<textarea id="url" name="url" required rows="3" '
        f'placeholder="https://publisher.example/article&#10;Or one URL per line, or paste a post/excerpt…">{_esc(url_value)}</textarea>'
        '<div class="capture-char-meter" id="inbox-char-meter" aria-live="polite"></div>'
        '<label for="note">Private note (optional — stored separately and never sent for analysis)</label>'
        f'<textarea id="note" name="note" rows="2">{_esc(note_value)}</textarea>'
        '<div class="capture-preview-actions">'
        '<button type="submit" class="btn primary sm">Capture link(s)</button>'
        '<button type="submit" class="btn ghost sm" formaction="/capture/preview">Preview before saving</button>'
        '</div>'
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


def render_pair_outcome(connection, post_item_id: int, article_item_id: int) -> str:
    """Render an immediately visible outcome banner after saving both post and linked article."""
    post_row = connection.execute(
        "SELECT i.id, i.status, "
        "COALESCE((SELECT title FROM source_versions WHERE item_id=i.id ORDER BY id DESC LIMIT 1), "
        "NULLIF(i.original_url, ''), 'Pasted social post'), "
        "(SELECT coverage FROM source_versions WHERE item_id=i.id ORDER BY id DESC LIMIT 1) "
        "FROM source_items i WHERE i.id = ?",
        (post_item_id,),
    ).fetchone()
    article_row = connection.execute(
        "SELECT i.id, i.status, "
        "COALESCE((SELECT title FROM source_versions WHERE item_id=i.id ORDER BY id DESC LIMIT 1), "
        "(SELECT title FROM discoveries WHERE item_id=i.id ORDER BY id LIMIT 1), "
        "NULLIF(i.original_url, ''), 'Linked article'), "
        "i.original_url "
        "FROM source_items i WHERE i.id = ?",
        (article_item_id,),
    ).fetchone()
    if not post_row or not article_row:
        return ""
    post_cov = post_row[3] or "excerpt"
    return (
        '<section id="capture-outcome" class="capture-panel capture-outcome capture-outcome-ok" '
        'role="status" tabindex="-1" aria-label="Paired social capture saved">'
        '<h2>Saved both items separately</h2>'
        '<p class="meta">The pasted social post and the linked article are tracked as distinct source items '
        'with separate evidence, analyses, and citations. Private notes stay separate and are never sent for analysis.</p>'
        '<ol class="capture-outcome-list">'
        f'<li><span class="pill neutral">Supplied post · {_esc(post_cov)}</span> '
        f'<a href="/items/{post_row[0]}">{_esc(post_row[2])}</a> '
        f'<span class="muted">({ _esc(post_row[1].replace("_", " ")) })</span></li>'
        f'<li><span class="pill neutral">Linked article</span> '
        f'<a href="/items/{article_row[0]}">{_esc(article_row[2])}</a> '
        f'<span class="muted">({ _esc(article_row[1].replace("_", " ")) })</span></li>'
        '</ol></section>'
    )

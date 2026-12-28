"""Private capture forms. Editing a rejected submission does not enqueue it."""
import re
from html import escape

from .urls import canonical_url
from .capture import detected_links


def link_form(text="", note="", *, retry=False):
    key = "retry-" if retry else ""
    label = "Correct rejected lines" if retry else "Public URL, batch or source text"
    return (
        '<form method="post" action="/capture">'
        '<input type="hidden" name="intent" value="review">'
        f'<label for="{key}url">{label} (one URL per line)</label>'
        f'<textarea id="{key}url" name="url" required rows="3" placeholder="https://publisher.example/article">{escape(text)}</textarea>'
        f'<label for="{key}note">Private note (optional — never sent for analysis)</label>'
        f'<textarea id="{key}note" name="note" rows="2">{escape(note)}</textarea>'
        '<button type="submit">Send</button></form>'
    )


def text_form(text="", note="", *, expanded=False, title="", attribution="", coverage="", url=""):
    options = [
        ("", "Choose coverage"),
        ("full", "full — complete standalone post or source"),
        ("excerpt", "excerpt — partial text or selected passages"),
        ("abstract-only", "abstract-only — abstract only"),
    ]
    choices = "".join(
        f'<option value="{value}"{" selected" if value == coverage else ""}>{label}</option>'
        for value, label in options
    )
    return (
        f'<details class="capture-panel text-capture-panel"{" open" if expanded else ""}>'
        '<summary>Paste source text (standalone post or excerpt)</summary>'
        '<p class="meta">Pasted source text is retained with owner-supplied provenance and sent to the configured analysis model when analysis runs. '
        'Private notes stay separate and are never sent for analysis.</p>'
        '<form method="post" action="/capture/text">'
        '<label for="text-title">Title or post heading (optional)</label>'
        f'<input id="text-title" name="title" type="text" value="{escape(title)}">'
        '<label for="text-url">Reference URL (optional)</label>'
        f'<input id="text-url" name="url" type="url" value="{escape(url)}">'
        '<label for="text-attribution">Author or source attribution (optional)</label>'
        f'<input id="text-attribution" name="attribution" type="text" value="{escape(attribution)}">'
        '<label for="text-coverage">Coverage of pasted text</label>'
        f'<select id="text-coverage" name="coverage" required>{choices}</select>'
        '<label for="text-source">Source text to retain and analyze (20–40,000 characters)</label>'
        f'<textarea id="text-source" name="source_text" required rows="6">{escape(text)}</textarea>'
        '<label for="text-note">Private note (optional — stored separately and never sent for analysis)</label>'
        f'<textarea id="text-note" name="note" rows="2">{escape(note)}</textarea>'
        '<button type="submit">Retain pasted source text for analysis</button></form></details>'
    )


def rejected(fields, error, *, supplied=False):
    values = {name: entries[0] for name, entries in fields.items()}
    alert = f'<h1 role="alert">No source items were saved</h1><p class="warning">{escape(str(error))}</p>'
    if supplied:
        return alert + text_form(
            values.get("source_text", ""), values.get("note", ""), expanded=True,
            title=values.get("title", ""), url=values.get("url", ""),
            attribution=values.get("attribution", ""), coverage=values.get("coverage", ""),
        )
    text, note = values.get("url", ""), values.get("note", "")
    return (alert + '<p>Enter one URL per line or choose Paste source text.</p>'
            + text_form(text, note) + link_form(text, note, retry=True))


def selected_links_form(links, note):
    choices = "".join(
        f'<label><input type="checkbox" name="link" value="{escape(url)}"> {escape(url)}</label>'
        for url in links
    )
    return (
        '<section class="capture-panel"><h2>Detected links</h2>'
        '<p>Save only selected links. The pasted text will be discarded.</p>'
        '<form method="post" action="/capture"><input type="hidden" name="intent" value="links">'
        f'<fieldset><legend>Select one or more links</legend>{choices}</fieldset>'
        '<label for="links-note">Private note (optional — never sent for analysis)</label>'
        f'<textarea id="links-note" name="note" rows="2">{escape(note)}</textarea>'
        '<button type="submit">Save selected links</button></form></section>'
    )


def render_review(connection, text, note):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    # A single public link is the only input that skips confirmation.
    if len(lines) == 1:
        try:
            canonical_url(lines[0])
        except ValueError:
            pass
        else:
            return None
    # Some scripts do not separate words with spaces.
    if any(re.search(r"\s", line) or (len(line) >= 20 and "://" not in line) for line in lines):
        if len(text.replace("\r\n", "\n")) > 40_000:
            raise ValueError("Source text must be 40,000 characters or fewer.")
        links = detected_links(text)
        return (
            '<h1>Review source text</h1>'
            '<p role="status">No source items were saved. For a batch, enter one URL per line.</p>'
            '<a href="/inbox">Cancel</a>'
            + (selected_links_form(links, note) if links else "")
            + text_form(text, note, expanded=True)
            + (_batch_preview(connection, text, note, lines, optional=True) if links else "")
        )
    return _batch_preview(connection, text, note, lines)


def _batch_preview(connection, text, note, lines, *, optional=False):
    if len(lines) > 100:
        if optional:
            return ""
        raise ValueError("Submit between 1 and 100 URLs in a batch.")
    seen = set()
    rows = []
    new = duplicate = invalid = 0
    for url in lines:
        try:
            identity = canonical_url(url)
        except ValueError as error:
            label = f"Invalid · {error}"
            invalid += 1
        else:
            if identity in seen or connection.execute(
                "SELECT 1 FROM source_items WHERE canonical_url = ?", (identity,)
            ).fetchone():
                duplicate += 1
                label = "Duplicate · adds capture context"
            else:
                new += 1
                label = "New"
            seen.add(identity)
        rows.append(f'<li><strong>{escape(label)}</strong> · {escape(url)}</li>')
    if not seen:
        if optional:
            return ""
        raise ValueError("No valid public HTTP or HTTPS links found.")
    heading = '<h2>Batch preview</h2>' if optional else '<h1>Batch preview</h1>'
    cancel = '' if optional else ' <a href="/inbox">Cancel</a>'
    return (
        f'{heading}<section class="capture-panel">'
        f'<p role="status">{new} new · {duplicate} duplicate · {invalid} invalid</p>'
        '<p>Nothing saved yet. Invalid lines stay in the report for correction.</p>'
        f'<ol>{"".join(rows)}</ol><form method="post" action="/capture">'
        f'<textarea hidden name="url">{escape(text)}</textarea>'
        '<label for="batch-note">Private note (optional — never sent for analysis)</label>'
        f'<textarea id="batch-note" name="note" rows="2">{escape(note)}</textarea>'
        f'<button type="submit">Save batch</button>{cancel}</form></section>'
    )

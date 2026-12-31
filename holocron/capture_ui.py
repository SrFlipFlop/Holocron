"""Private capture forms. Editing a rejected submission does not enqueue it."""
import re
from html import escape

from . import source_links
from .urls import canonical_url, work_dedup_key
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


def coverage_options(coverage):
    options = [
        ("", "Choose coverage"),
        ("full", "full — complete standalone post or source"),
        ("excerpt", "excerpt — partial text or selected passages"),
        ("abstract-only", "abstract-only — abstract only"),
    ]
    return "".join(
        f'<option value="{value}"{" selected" if value == coverage else ""}>{label}</option>'
        for value, label in options
    )


def text_form(text="", note="", *, expanded=False, title="", attribution="", coverage="", url=""):
    choices = coverage_options(coverage)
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


def rejected(fields, error, *, supplied=False, post=False):
    values = {name: entries[0] for name, entries in fields.items()}
    alert = f'<h1 role="alert">No source items were saved</h1><p class="warning">{escape(str(error))}</p>'
    if values.get("intent") == "links" and values.get("original"):
        text, note = values["original"], values.get("note", "")
        return (alert + selected_links_form(detected_links(text), note, text)
                + text_form(text, note, expanded=True))
    if post:
        text = values.get("source_text", "")
        return alert + post_form(text, values.get("note", ""), detected_links(text), values=values)
    if supplied:
        return alert + text_form(
            values.get("source_text", ""), values.get("note", ""), expanded=True,
            title=values.get("title", ""), url=values.get("url", ""),
            attribution=values.get("attribution", ""), coverage=values.get("coverage", ""),
        )
    text, note = values.get("url", ""), values.get("note", "")
    return (alert + '<p>Enter one URL per line or choose Paste source text.</p>'
            + text_form(text, note) + link_form(text, note, retry=True))


def post_form(text, note, links, *, values=None):
    """Offer explicit post scopes without changing the general link and prose forms."""
    values = values or {}
    options = "".join(
        f'<option value="{escape(url)}"{" selected" if url == values.get("destination") else ""}>'
        f'{escape(url)}</option>' for url in links
    )
    choices = (
        ("article", "Article only — retain the post as discovery context. Analyze only the linked source."),
        ("post", "Post only — analyze the supplied words. Do not fetch the links."),
        ("both", "Both — keep two linked items with separate evidence and citations."),
    )
    scopes = "".join(
        f'<label><input type="radio" name="scope" value="{scope}" required'
        f'{" checked" if values.get("scope") == scope else ""}> {label}</label>'
        for scope, label in choices
    )
    coverage = coverage_options(values.get("coverage", ""))
    return (
        f'<details class="capture-panel"{" open" if values else ""}>'
        '<summary>Social post · Choose article, post or both</summary>'
        '<form method="post" action="/capture/post">'
        f'<fieldset><legend>What should Holocron analyze?</legend>{scopes}</fieldset>'
        '<label for="destination">Linked article (required for article or both)</label>'
        f'<select id="destination" name="destination"><option value="">Choose a link</option>{options}</select>'
        '<label for="permalink">Post permalink (optional, separate from the article)</label>'
        f'<input id="permalink" name="permalink" type="url" value="{escape(values.get("permalink", ""))}">'
        '<label for="post-title">Post title (optional)</label>'
        f'<input id="post-title" name="title" value="{escape(values.get("title", ""))}">'
        '<label for="post-author">Post author (optional)</label>'
        f'<input id="post-author" name="attribution" value="{escape(values.get("attribution", ""))}">'
        '<label for="post-text">Supplied post (20–40,000 characters)</label>'
        f'<textarea id="post-text" name="source_text" rows="5" required>{escape(text)}</textarea>'
        '<label for="post-coverage">Coverage of the post only</label>'
        '<select id="post-coverage" name="coverage" required>'
        f'{coverage}</select>'
        '<p>The post does not establish article coverage. Only selected evidence goes to the analysis model.</p>'
        '<label for="post-note">Private note (never sent for analysis)</label>'
        f'<textarea id="post-note" name="note">{escape(note)}</textarea>'
        '<button type="submit">Confirm evidence and save</button> <a href="/inbox">Cancel</a>'
        '</form></details>'
    )


def selected_links_form(links, note, text):
    choices = "".join(
        f'<label><input type="checkbox" name="link" value="{escape(url)}"> {escape(url)}</label>'
        for url in links
    )
    return (
        '<section class="capture-panel"><h2>Detected links</h2>'
        '<p>Save only selected links. The pasted text will be discarded.</p>'
        '<form method="post" action="/capture"><input type="hidden" name="intent" value="links">'
        f'<textarea hidden name="original">{escape(text)}</textarea>'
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
    # Short lines can be prose too. Offer both interpretations for ambiguous batches.
    non_links = [line for line in lines if not re.fullmatch(r"https?://\S+", line, re.I)]
    if non_links and (len(text.strip()) >= 20 or any(re.search(r"\s", line) for line in non_links)):
        if len(text.replace("\r\n", "\n")) > 40_000:
            raise ValueError("Source text must be 40,000 characters or fewer.")
        links = detected_links(text)
        batch = _batch_preview(connection, text, note, lines, optional=True) if links else ""
        return (
            '<h1>Review source text</h1>'
            '<p role="status">No source items were saved. For a batch, enter one URL per line.</p>'
            '<a href="/inbox">Cancel</a>'
            + batch
            + (post_form(text, note, links) if links else "")
            + (selected_links_form(links, note, text) if links else "")
            + text_form(text, note, expanded=True)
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
            identity = work_dedup_key(url)
        except ValueError as error:
            label = f"Invalid · {error}"
            invalid += 1
        else:
            if identity in seen or source_links.find_source_item(
                connection, url, match_work_identity=True
            ) is not None:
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

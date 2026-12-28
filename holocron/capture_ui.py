"""Private capture forms. Editing a rejected submission does not enqueue it."""
from html import escape


def link_form(text="", note="", *, retry=False):
    key = "retry-" if retry else ""
    label = "Correct rejected lines" if retry else "Public URL or multiline batch"
    return (
        '<form method="post" action="/capture">'
        f'<label for="{key}url">{label} (one URL per line)</label>'
        f'<textarea id="{key}url" name="url" required rows="3" placeholder="https://publisher.example/article">{escape(text)}</textarea>'
        f'<label for="{key}note">Private note (optional — never sent for analysis)</label>'
        f'<textarea id="{key}note" name="note" rows="2">{escape(note)}</textarea>'
        '<button type="submit">Capture link(s)</button></form>'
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

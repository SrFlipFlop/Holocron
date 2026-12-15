"""Server-rendered guided manual recovery workspace and final review views."""

from functools import lru_cache
import html
from pathlib import Path

from . import recovery, social, source_links

CSS = '''<style>
.hr-recover{max-width:960px;margin:auto;min-width:0}
.hr-recover *{box-sizing:border-box}
.hr-recover-card{background:#f0eee6;color:#263733;padding:clamp(20px,3.5vw,40px);border-radius:6px;min-width:0}
.hr-recover-card a{color:#29523d;overflow-wrap:anywhere}
.hr-recover-card h1{font:400 clamp(26px,3vw,38px)/1.2 Georgia,serif;letter-spacing:-.6px;margin:14px 0}
.hr-recover-card h2{margin-top:26px;font:400 22px/1.3 Georgia,serif;color:#1e2f2b}
.hr-recover-card h3{font-size:16px;margin-top:18px;color:#1e2f2b}
.hr-recover-card p,.hr-recover-card li{line-height:1.7}
.hr-recover-kicker{font-size:11px;letter-spacing:1.6px;text-transform:uppercase;color:#55685d}
.hr-recover-box{border:1px solid #b5beae;background:#e7e9df;padding:16px 18px;border-radius:4px;margin:16px 0}
.hr-recover-boundary{border:1px solid #a89968;background:#efe9d5;padding:16px 18px;border-radius:4px;margin:18px 0}
.hr-recover-error{border:2px solid #9d302b;background:#f8e2e0;color:#5a1614;padding:14px 16px;border-radius:4px;margin:16px 0;font-weight:500}
.hr-recover-note{border-left:3px solid #9b8858;background:#ece8da;padding:14px 18px;margin:16px 0}
.hr-recover-card blockquote{margin:12px 0;padding:14px 18px;border-left:3px solid #7d9276;background:#e3e7dc;white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.7;color:#1f302c}
.hr-recover-card label{display:block;color:#23342f;font-size:14px;font-weight:600;margin:16px 0 4px}
.hr-recover-help{color:#4d5f56;font-size:13px;margin:0 0 8px}
.hr-recover-card input[type=text],.hr-recover-card input[type=url],.hr-recover-card textarea,.hr-recover-card select{display:block;width:100%;max-width:100%;padding:10px 12px;border:1px solid #6b7f74;border-radius:4px;background:#faf9f5;color:#1a2925;margin:4px 0 10px;font:inherit}
.hr-recover-card textarea{min-height:110px}
.hr-recover-actions{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin-top:20px}
.hr-recover-actions button,.hr-recover-link-btn{display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding:10px 18px;border-radius:4px;font-weight:600;text-decoration:none;cursor:pointer;max-width:100%}
.hr-recover-primary{background:#214b37;color:#f4f7f2;border:1px solid #1b3f2e}
.hr-recover-secondary{background:#e2e6dc;color:#1f332d;border:1px solid #6f8278}
.hr-recover-danger{background:#f3e3e1;color:#6b1f1c;border:1px solid #a95450}
.hr-draft-status{padding:10px 14px;border-radius:4px;font-size:13px;margin:12px 0;line-height:1.5}
.hr-draft-ok{background:#e1ece4;border:1px solid #799e84;color:#1d3b2b}
.hr-draft-error{background:#f8e2e0;border:2px solid #9d302b;color:#5a1614;font-weight:600}
.hr-recover-dl{display:grid;grid-template-columns:minmax(130px,200px) minmax(0,1fr);gap:8px 16px;margin:12px 0}
.hr-recover-dl dt{font-weight:600;color:#3d5047}
.hr-recover-dl dd{margin:0;overflow-wrap:anywhere}
@media(max-width:700px){.hr-recover-card{padding:18px 16px}.hr-recover-dl{grid-template-columns:minmax(0,1fr)}.hr-recover-actions{flex-direction:column;align-items:stretch}.hr-recover-actions button,.hr-recover-link-btn{width:100%}}
</style>'''


def _esc(value):
    return html.escape(str(value), quote=True)


@lru_cache(maxsize=1)
def draft_script():
    return Path(__file__).with_name("recovery_draft.js").read_text(encoding="utf-8")


def _origin_context_html(connection, item_id, original_url):
    parts = []
    social_ctx = social.get_context(connection, item_id)
    if social_ctx and social_ctx.get("commentary"):
        who = (
            f"{social_ctx['author']} on {social_ctx['platform']}"
            if social_ctx.get("author")
            else f"{social_ctx['platform']} post"
        )
        cov_note = (
            " Retained post text is truncated at 40,000 characters."
            if social_ctx.get("commentary_coverage") == "truncated"
            else ""
        )
        parts.append(
            f'<div class="hr-recover-box"><h3>Retained discovery post commentary · attributed to {_esc(who)}</h3>'
            f'<p class="hr-recover-help">Attributed to the social post; preserved separately from underlying source claims.{cov_note}</p>'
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
    }
    if form_values is not None:
        for key in values:
            if key in form_values:
                values[key] = form_values[key]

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

    open_link_html = ""
    if original_url.startswith(("http://", "https://")):
        open_link_html = (
            f'<p><a class="hr-recover-link-btn hr-recover-secondary" href="{_esc(original_url)}" '
            'target="_blank" rel="noopener noreferrer">Open original page in browser ↗</a></p>'
            '<p class="hr-recover-help">Open the original page in a new browser tab, locate the article or paper '
            'you want (including a link in comments if needed), copy its URL and/or source text, and return to '
            f'this tab (<code>/items/{item_id}/recover</code>). Holocron does not crawl comments or guess destinations.</p>'
        )
    else:
        open_link_html = (
            '<p class="hr-recover-help">This capture has no external URL. Supply updated source text or '
            'link a direct public source URL below.</p>'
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

    body = (
        CSS
        + '<div class="hr-recover"><article class="hr-recover-card">'
        f'<div class="hr-recover-kicker">Guided manual recovery · Source item #{item_id}</div>'
        f'<h1>Recover: {_esc(display_title)}</h1>'
        f'<p><a href="/items/{item_id}">← Back to source item #{item_id}</a> · Captured {_esc(captured_at)}</p>'
        + error_html
        + '<section class="hr-recover-box" aria-label="Acquisition failure details">'
        '<h2>1. Why acquisition stopped</h2>'
        '<dl class="hr-recover-dl">'
        f'<dt>Failed stage</dt><dd>{_esc(failure["stage"])}</dd>'
        f'<dt>Failure type</dt><dd>{_esc(failure["category"])}</dd>'
        + detail_html
        + retry_html
        + '</dl>'
        f'<p>{_esc(failure["action_summary"])}</p>'
        '</section>'
        '<section class="hr-recover-box" aria-label="Open original page">'
        '<h2>2. Open the original page and return here</h2>'
        + open_link_html
        + _origin_context_html(connection, item_id, original_url)
        + '</section>'
        '<section aria-label="Guided recovery draft form">'
        '<h2>3. Choose source destination and optional pasted text</h2>'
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
        '<label for="draft-target-url">Chosen source URL (optional when pasting text for this capture itself)</label>'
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


def render_review(connection, item_id, *, error=None):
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

    if plan["has_text"]:
        vplan = plan["version_plan"]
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
            '<h2>Supplied source text to retain</h2>'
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

    hidden_fields = "".join(
        f'<input type="hidden" name="{name}" value="{_esc(val)}">'
        for name, val in (
            ("confirm_token", draft["confirm_token"]),
            ("target_url", draft["target_url"]),
            ("title", draft["title"]),
            ("attribution", draft["attribution"]),
            ("coverage", draft["coverage"]),
            ("source_text", draft["source_text"]),
            ("note", draft["note"]),
        )
    )

    body = (
        CSS
        + '<div class="hr-recover"><article class="hr-recover-card">'
        f'<div class="hr-recover-kicker">Final recovery review · Source item #{item_id}</div>'
        '<h1>Review before retaining and queuing</h1>'
        f'<p><a href="/items/{item_id}/recover">← Back to edit draft</a> · '
        f'<a href="/items/{item_id}">Source item #{item_id}</a></p>'
        + error_html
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

"""HTTP route matching, form parsing, and response mapping for guided recovery."""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import html
import json
import re
import sqlite3
from urllib.parse import parse_qs

from . import capture, processing_actions, reader_ui, recovery, recovery_ui, social, source_links, source_versions, workspace
from .db import connect
from .workspace import page

_MAX_ITEM_ID = 2**63 - 1
_JSON_CONTENT_TYPE = "application/json; charset=utf-8"
_JSON_CSP = "default-src 'none'"

_GET_GUIDE_RE = re.compile(r"/items/(\d+)/recover")
_GET_REVIEW_RE = re.compile(r"/items/(\d+)/recover/review")
_POST_ROUTES = (
    ("draft", re.compile(r"/items/(\d+)/recover/draft")),
    ("review", re.compile(r"/items/(\d+)/recover/review")),
    ("confirm", re.compile(r"/items/(\d+)/recover/confirm")),
    ("discard", re.compile(r"/items/(\d+)/recover/discard")),
    ("smart", re.compile(r"/items/([1-9][0-9]{0,18})/recover/smart")),
    ("larger_download", re.compile(r"/items/([1-9][0-9]{0,18})/recover/larger-download")),
)

_CONTENT_FIELDS = frozenset({"target_url", "title", "attribution", "coverage", "source_text", "note"})
_VALID_RECOVERY_SCOPES = frozenset({"", "article", "post", "both"})
_SMART_FIELDS = frozenset({
    "smart_input",
    "title",
    "attribution",
    "coverage",
    "note",
    "draft_revision",
    "confirm_token",
    "recovery_scope",
    "destination",
})
_POST_ALLOWLISTS = {
    "draft": _CONTENT_FIELDS | {"draft_revision", "client_token", "client_seq", "recovery_scope"},
    "review": _CONTENT_FIELDS | {"draft_revision", "recovery_scope", "destination"},
    "confirm": _CONTENT_FIELDS | {"confirm_token", "draft_revision", "recovery_scope"},
    "discard": frozenset(),
    "smart": _SMART_FIELDS,
    "larger_download": frozenset({"expected_attempts"}),
}
_FIELD_VALIDATION_MESSAGES = {
    "draft": "Submit each recovery draft field once.",
    "review": "Submit each recovery field once.",
    "confirm": "Submit each recovery confirmation field once.",
    "discard": "Discard accepts no fields.",
    "smart": "Submit each smart unblock field once.",
    "larger_download": "Submit only the optional attempt check for a larger download retry.",
}
_STORAGE_ERROR_MESSAGES = {
    "draft": "Unable to save recovery draft to local storage. Try again.",
    "review": (
        "Unable to save recovery draft for review due to a local storage error. "
        "Your inputs remain available; retry when storage is ready."
    ),
    "confirm": (
        "Unable to commit recovery due to a local storage error. "
        "Any previously saved draft remains intact; retry or return to edit."
    ),
    "discard": (
        "Unable to discard the recovery draft due to a local storage error. "
        "Your original capture is untouched; try again."
    ),
    "smart": (
        "Unable to commit recovery due to a local storage error. "
        "Any previously saved draft remains intact; retry or return to edit."
    ),
    "larger_download": (
        "Unable to queue a larger download retry due to a local storage error. "
        "Your original capture is untouched; try again."
    ),
}
_LARGE_TEXT_ACTIONS = frozenset({"draft", "review", "confirm", "smart"})


@dataclass(frozen=True)
class RecoveryRoute:
    action: str
    item_id: int


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: str
    headers: dict[str, str] | None = None
    content_type: str = "text/html; charset=utf-8"
    csp: str | None = None


def match_get_route(route):
    """Match guided recovery GET routes."""
    match = _GET_GUIDE_RE.fullmatch(route)
    if match:
        return RecoveryRoute(action="guide", item_id=int(match[1]))
    match = _GET_REVIEW_RE.fullmatch(route)
    if match:
        return RecoveryRoute(action="review", item_id=int(match[1]))
    return None


def match_post_route(path):
    """Match guided recovery and smart unblock POST routes."""
    for action, pattern in _POST_ROUTES:
        match = pattern.fullmatch(path)
        if not match:
            continue
        item_id = int(match[1])
        if action in ("smart", "larger_download") and item_id > _MAX_ITEM_ID:
            return None
        return RecoveryRoute(action=action, item_id=item_id)
    return None


def uses_large_text_limit(route):
    """Return True when the matched POST route accepts bounded source text bodies."""
    return route.action in _LARGE_TEXT_ACTIONS


def _validate_fields(action, fields):
    if action == "discard":
        if fields:
            raise ValueError(_FIELD_VALIDATION_MESSAGES[action])
        return
    if set(fields) - _POST_ALLOWLISTS[action] or any(len(values) != 1 for values in fields.values()):
        raise ValueError(_FIELD_VALIDATION_MESSAGES[action])


def _parse_content_fields(fields):
    return {
        "target_url": fields.get("target_url", [""])[0],
        "title": fields.get("title", [""])[0],
        "attribution": fields.get("attribution", [""])[0],
        "coverage": (fields.get("coverage", ["excerpt"])[0] or "excerpt").strip(),
        "source_text": fields.get("source_text", [""])[0],
        "note": fields.get("note", [""])[0],
    }


def _parse_recovery_scope(fields):
    raw = fields.get("recovery_scope", [""])[0].strip()
    if raw not in _VALID_RECOVERY_SCOPES:
        raise ValueError("Choose a valid scope: Article only, Post only, or Both items.")
    return raw


def _deterministic_confirm_token(action, origin_item_id, *parts):
    """Derive a stable idempotency token when a caller omits confirm_token."""
    digest = hashlib.sha256(
        json.dumps([action, int(origin_item_id), *parts], ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:40]
    return f"auto-{action}-{digest}"


def _is_social_origin(database, item_id):
    with connect(database) as connection:
        row = connection.execute(
            "SELECT original_url FROM source_items WHERE id = ?",
            (item_id,),
        ).fetchone()
    return bool(row and social.is_social_host(row[0] or ""))


def _has_url_and_non_url_text(*, raw_text="", target_url="", source_text=""):
    """Return True when the submission mixes at least one HTTP(S) URL with non-URL prose."""
    if raw_text:
        links = capture.detected_links(raw_text)
        if not links:
            return False
        stripped = raw_text
        for link in links:
            stripped = stripped.replace(link, " ")
        return bool(stripped.strip())
    t_url = (target_url or "").strip()
    s_text = (source_text or "").strip()
    if t_url and s_text:
        return True
    links = capture.detected_links(s_text)
    if links:
        stripped = s_text
        for link in links:
            stripped = stripped.replace(link, " ")
        return bool(stripped.strip())
    return False


def _strip_single_url_from_commentary(raw_text, url):
    stripped = (raw_text or "").strip()
    if not stripped:
        return ""
    if stripped == (url or "").strip():
        return ""
    return stripped


def _commit_article_only(
    database,
    origin_item_id,
    *,
    destination,
    commentary="",
    title="",
    attribution="",
    coverage="excerpt",
    note="",
    confirm_token=None,
    client_revision=None,
):
    """Link origin capture to article only, preserving commentary separately in pasted_posts."""
    now = datetime.now(timezone.utc).isoformat()
    clean_confirm_token = (confirm_token or "").strip()
    if len(clean_confirm_token) > recovery.MAX_TOKEN_LENGTH:
        raise ValueError("Invalid recovery confirmation token.")
    if not destination:
        raise ValueError("Include a direct article URL to save Article only.")
    if not isinstance(note, str) or len(note) > recovery.MAX_NOTE_LENGTH:
        raise ValueError("Note must be 4096 characters or fewer.")
    clean_commentary = _strip_single_url_from_commentary(commentary, destination)
    if len(clean_commentary) > 40_000:
        raise ValueError("Pasted source text must be 40,000 characters or fewer.")
    effective_token = clean_confirm_token or _deterministic_confirm_token(
        "article", origin_item_id, destination, clean_commentary, title, attribution, coverage, note
    )
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        origin = connection.execute(
            "SELECT id, canonical_url, original_url, status FROM source_items WHERE id = ?",
            (origin_item_id,),
        ).fetchone()
        if not origin:
            raise ValueError("Source item not found.")
        prior = connection.execute(
            "SELECT origin_item_id, target_item_id FROM recovery_confirmations WHERE confirm_token = ?",
            (effective_token,),
        ).fetchone()
        if prior is not None:
            if prior[0] != origin_item_id:
                raise ValueError("Invalid recovery confirmation token for this capture.")
            return prior[1]
        if client_revision is not None:
            current = recovery.get_draft_state(connection, origin_item_id)["revision"]
            if current != client_revision:
                raise recovery.StaleDraftError(
                    "Draft changed in another view. Reload to see the latest state.",
                    current_revision=current,
                )
        if origin[3] == "resolved" or source_links.is_resolved(connection, origin_item_id):
            raise ValueError("This capture is already linked to a direct source item.")
        job = connection.execute(
            "SELECT status, lease_until FROM jobs WHERE item_id = ?",
            (origin_item_id,),
        ).fetchone()
        if job and job[0] == "running" and job[1] and job[1] > now:
            raise ValueError("Source is currently processing; wait for the active worker attempt to finish.")

        origin_url = origin[2] or ""
        article_id, _ = capture._capture_one(connection, destination, note, now)
        target_id = source_links.terminal_item(connection, article_id, forbidden=(origin_item_id,))
        source_links.check_article_target(connection, article_id, target_id, origin_url)
        target_id = source_links.record_resolution_link(
            connection,
            origin_item_id,
            target_id,
            relation="direct_source_recovery",
            note=note,
            now=now,
        )
        source_links.finalize_resolved_origin(connection, origin_item_id, now=now)
        connection.execute(
            "UPDATE social_post_contexts SET resolution_state = 'resolved_link', candidates_json = '[]' "
            "WHERE item_id = ?",
            (origin_item_id,),
        )
        if clean_commentary:
            cov = coverage if coverage in source_versions.VALID_COVERAGES else "excerpt"
            connection.execute(
                "INSERT INTO pasted_posts(post_id, article_id, permalink, title, attribution, "
                "commentary, coverage, captured_at) VALUES (NULL, ?, ?, ?, ?, ?, ?, ?)",
                (target_id, origin_url, title, attribution, clean_commentary, cov, now),
            )
        connection.execute(
            "INSERT OR IGNORE INTO recovery_confirmations "
            "(confirm_token, origin_item_id, target_item_id, created_at) VALUES (?, ?, ?, ?)",
            (effective_token, origin_item_id, target_id, now),
        )
        recovery._deactivate_draft_in_tx(connection, origin_item_id, now=now)
        return target_id


def _commit_both_items(
    database,
    origin_item_id,
    *,
    destination,
    source_text,
    title="",
    attribution="",
    coverage="excerpt",
    note="",
    confirm_token=None,
    client_revision=None,
):
    """Atomically keep both a linked article and the standalone post item with separate evidence."""
    now = datetime.now(timezone.utc).isoformat()
    clean_confirm_token = (confirm_token or "").strip()
    if len(clean_confirm_token) > recovery.MAX_TOKEN_LENGTH:
        raise ValueError("Invalid recovery confirmation token.")
    if not destination:
        raise ValueError("For Both items, include an article URL alongside the post text.")
    if not isinstance(note, str) or len(note) > recovery.MAX_NOTE_LENGTH:
        raise ValueError("Note must be 4096 characters or fewer.")
    prepared = source_versions.prepare_supplied_text(
        source_text,
        coverage=coverage,
        title=title,
        attribution=attribution,
    )
    effective_token = clean_confirm_token or _deterministic_confirm_token(
        "both",
        origin_item_id,
        destination,
        prepared.normalized_text,
        title,
        attribution,
        prepared.coverage,
        note,
    )
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        origin = connection.execute(
            "SELECT id, canonical_url, original_url, status FROM source_items WHERE id = ?",
            (origin_item_id,),
        ).fetchone()
        if not origin:
            raise ValueError("Source item not found.")
        prior = connection.execute(
            "SELECT origin_item_id, target_item_id FROM recovery_confirmations WHERE confirm_token = ?",
            (effective_token,),
        ).fetchone()
        if prior is not None:
            if prior[0] != origin_item_id:
                raise ValueError("Invalid recovery confirmation token for this capture.")
            return prior[1]
        if client_revision is not None:
            current = recovery.get_draft_state(connection, origin_item_id)["revision"]
            if current != client_revision:
                raise recovery.StaleDraftError(
                    "Draft changed in another view. Reload to see the latest state.",
                    current_revision=current,
                )
        if origin[3] == "resolved" or source_links.is_resolved(connection, origin_item_id):
            raise ValueError("This capture is already linked to a direct source item.")
        job = connection.execute(
            "SELECT status, lease_until FROM jobs WHERE item_id = ?",
            (origin_item_id,),
        ).fetchone()
        if job and job[0] == "running" and job[1] and job[1] > now:
            raise ValueError("Source is currently processing; wait for the active worker attempt to finish.")

        origin_url = origin[2] or ""
        article_id, _ = capture._capture_one(connection, destination, note, now)
        target_id = source_links.terminal_item(connection, article_id, forbidden=(origin_item_id,))
        source_links.check_article_target(connection, article_id, target_id, origin_url)
        post_id = capture._retain_text(
            connection, prepared, note, now, item_id=origin_item_id, standalone_post=True
        )
        connection.execute(
            "INSERT INTO pasted_posts(post_id, article_id, permalink, title, attribution, "
            "commentary, coverage, captured_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (post_id, target_id, origin_url, title, attribution, prepared.normalized_text, prepared.coverage, now),
        )
        connection.execute(
            "UPDATE social_post_contexts SET resolution_state = 'standalone_post', candidates_json = '[]' "
            "WHERE item_id = ? AND resolution_state = 'needs_selection'",
            (origin_item_id,),
        )
        connection.execute(
            "INSERT OR IGNORE INTO recovery_confirmations "
            "(confirm_token, origin_item_id, target_item_id, created_at) VALUES (?, ?, ?, ?)",
            (effective_token, origin_item_id, target_id, now),
        )
        recovery._deactivate_draft_in_tx(connection, origin_item_id, now=now)
        return target_id


def _apply_scope_to_fields(scope, content_fields, *, raw_text="", destination=""):
    """Normalize URL/text fields according to the explicit 3-way social scope picker."""
    if not scope:
        return content_fields
    if scope == "post":
        pasted = (raw_text if raw_text else content_fields.get("source_text", "")).strip()
        if not pasted:
            raise ValueError("Paste the post text you want Holocron to save.")
        return {**content_fields, "target_url": "", "source_text": pasted}
    combined = raw_text if raw_text else "\n".join(
        part for part in (content_fields.get("target_url", ""), content_fields.get("source_text", "")) if part
    )
    links = capture.detected_links(combined)
    explicit_dest = (destination or "").strip() or content_fields.get("target_url", "").strip()
    if explicit_dest:
        if links and explicit_dest not in links and raw_text:
            raise ValueError("Choose one of the detected links from the pasted post.")
        chosen_url = explicit_dest
    elif len(links) == 1:
        chosen_url = links[0]
    elif len(links) > 1:
        raise ValueError("Multiple links were found. Choose which single article URL to use.")
    else:
        chosen_url = ""
    if scope == "article":
        if not chosen_url:
            raise ValueError("Include a direct article URL to save Article only.")
        commentary = _strip_single_url_from_commentary(
            raw_text if raw_text else content_fields.get("source_text", ""),
            chosen_url,
        )
        return {**content_fields, "target_url": chosen_url, "source_text": commentary}
    # scope == "both"
    if not chosen_url:
        raise ValueError("For Both items, include an article URL alongside the post text.")
    post_text = (raw_text if raw_text else content_fields.get("source_text", "")).strip()
    if len(post_text) < 20:
        raise ValueError("For Both items, paste both the article link and at least 20 characters of post text.")
    return {**content_fields, "target_url": chosen_url, "source_text": post_text}


def _parse_nonneg_int(fields, name, error_message, *, default=None, max_value=_MAX_ITEM_ID):
    raw = fields.get(name, [""])[0].strip()
    if not raw:
        return default
    if not raw.isascii() or not raw.isdigit():
        raise ValueError(error_message)
    value = int(raw)
    if max_value is not None and value > max_value:
        raise ValueError(error_message)
    return value


def _json_response(status, payload):
    return HttpResponse(
        status,
        json.dumps(payload),
        content_type=_JSON_CONTENT_TYPE,
        csp=_JSON_CSP,
    )


def _redirect(location):
    return HttpResponse(303, "", headers={"Location": location})


def _recovery_error_shell(connection, request_path, credentials):
    # Engine settings should return to a readable page after a failed POST.
    item_path = request_path.partition("/recover")[0]
    return workspace.shell_context(connection, item_path, credentials=credentials)


def _render_stale_error(
    route,
    error,
    *,
    database,
    credentials,
    request_path,
    wants_json,
    submitted_draft_fields,
    submitted_client_revision,
    recovery_scope="",
):
    if route.action in ("draft", "smart") and wants_json:
        return _json_response(
            409,
            {
                "saved": False,
                "stale": True,
                "revision": error.current_revision,
                "error": str(error),
            },
        )
    if route.action == "confirm":
        with connect(database) as connection:
            rendered = recovery_ui.render_review(
                connection,
                route.item_id,
                error=str(error),
                recovery_scope=recovery_scope,
            )
            shell = _recovery_error_shell(connection, request_path, credentials)
        if rendered is not None:
            return HttpResponse(409, page(*rendered, active="/inbox", shell=shell))
    if route.action in ("draft", "review", "smart"):
        with connect(database) as connection:
            rendered = recovery_ui.render_guide(
                connection,
                route.item_id,
                form_values=submitted_draft_fields,
                error=str(error),
                stale_conflict=True,
                revision_override=submitted_client_revision,
            )
            shell = _recovery_error_shell(connection, request_path, credentials)
        if rendered is not None:
            return HttpResponse(409, page(*rendered, active="/inbox", shell=shell))
    return HttpResponse(
        409,
        page(
            "Draft out of date",
            f'<p role="alert">{html.escape(str(error))}</p><p><a href="/">Back to inbox</a></p>',
        ),
    )


def _render_validation_error(
    route,
    error,
    *,
    database,
    credentials,
    request_path,
    wants_json,
    submitted_draft_fields=None,
    submitted_client_revision=None,
    submitted_smart_values=None,
    recovery_scope="",
):
    if route.action == "draft" and wants_json:
        return _json_response(400, {"saved": False, "error": str(error)})
    if route.action in ("draft", "review"):
        with connect(database) as connection:
            rendered = recovery_ui.render_guide(
                connection,
                route.item_id,
                form_values=submitted_draft_fields,
                error=str(error),
                revision_override=submitted_client_revision,
            )
            shell = _recovery_error_shell(connection, request_path, credentials)
        if rendered is not None:
            return HttpResponse(400, page(*rendered, active="/inbox", shell=shell))
    elif route.action == "confirm":
        with connect(database) as connection:
            rendered = recovery_ui.render_review(
                connection,
                route.item_id,
                error=str(error),
                recovery_scope=recovery_scope,
            )
            shell = _recovery_error_shell(connection, request_path, credentials)
        if rendered is not None:
            return HttpResponse(400, page(*rendered, active="/inbox", shell=shell))
    elif route.action in ("smart", "larger_download"):
        if wants_json:
            return _json_response(400, {"ok": False, "error": str(error)})
        with connect(database) as connection:
            rendered = reader_ui.render_item(
                connection,
                route.item_id,
                smart_error=str(error),
                smart_form_values=submitted_smart_values,
                smart_revision=submitted_client_revision,
            )
            shell = _recovery_error_shell(connection, request_path, credentials)
        if rendered is not None:
            return HttpResponse(400, page(*rendered, active="/inbox", shell=shell))
    return HttpResponse(
        400,
        page(
            "Invalid capture",
            f'<p>{html.escape(str(error))}</p><p><a href="/">Back to inbox</a></p>',
        ),
    )


def _render_storage_error(
    item_id,
    message,
    *,
    database,
    credentials,
    request_path,
    view="guide",
    form_values=None,
    draft_revision=None,
    recovery_scope="",
):
    rendered = None
    shell = None
    try:
        with connect(database) as connection:
            shell = _recovery_error_shell(connection, request_path, credentials)
            if view == "review":
                rendered = recovery_ui.render_review(
                    connection, item_id, error=message, recovery_scope=recovery_scope
                )
            else:
                rendered = recovery_ui.render_guide(
                    connection,
                    item_id,
                    form_values=form_values,
                    error=message,
                    unsaved_edits=form_values is not None,
                    revision_override=draft_revision,
                )
    except (sqlite3.Error, OSError):
        rendered = None
        shell = None
    if rendered is None:
        rendered = recovery_ui.render_storage_fallback(
            item_id,
            message,
            form_values=form_values,
            draft_revision=draft_revision,
        )
    return HttpResponse(500, page(*rendered, active="/inbox", shell=shell))


def handle_get(route, query, *, database, credentials, request_path):
    """Render guided recovery guide or final review page."""
    qs = parse_qs(query)
    with connect(database) as connection:
        if route.action == "guide":
            rendered = recovery_ui.render_guide(
                connection,
                route.item_id,
                saved_notice=bool(qs.get("saved")),
            )
        else:
            raw_scope = qs.get("scope", [""])[0].strip()
            scope = raw_scope if raw_scope in ("article", "post", "both") else ""
            rendered = recovery_ui.render_review(
                connection,
                route.item_id,
                recovery_scope=scope,
            )
        shell = workspace.shell_context(connection, request_path, credentials=credentials)
    if rendered is None:
        return HttpResponse(404, page("Not found", "<p>Page not found.</p>", shell=shell))
    return HttpResponse(200, page(*rendered, active="/inbox", shell=shell))


def handle_body_error(route, error, *, database, credentials, request_path, wants_json):
    """Format pre-dispatch body parsing errors (size, UTF-8, query syntax) for recovery POST routes."""
    return _render_validation_error(
        route,
        error,
        database=database,
        credentials=credentials,
        request_path=request_path,
        wants_json=wants_json,
    )


def handle_post(route, fields, *, database, credentials, request_path, wants_json):
    """Validate and execute one guided recovery or smart unblock POST action."""
    submitted_draft_fields = None
    submitted_client_revision = None
    submitted_smart_values = None
    recovery_scope = ""
    try:
        _validate_fields(route.action, fields)
        if route.action == "draft":
            recovery_scope = _parse_recovery_scope(fields)
            content_fields = _parse_content_fields(fields)
            submitted_draft_fields = {**content_fields, "recovery_scope": recovery_scope}
            submitted_client_revision = _parse_nonneg_int(
                fields, "draft_revision", "Invalid draft revision."
            )
            client_seq = _parse_nonneg_int(
                fields, "client_seq", "Invalid draft sequence.", default=0
            )
            client_token = fields.get("client_token", [""])[0].strip()
            result = recovery.save_draft(
                database,
                route.item_id,
                client_revision=submitted_client_revision,
                client_token=client_token,
                client_seq=client_seq,
                **content_fields,
            )
            if wants_json:
                return _json_response(200, result)
            return _redirect(f"/items/{route.item_id}/recover?saved=1")

        if route.action == "review":
            recovery_scope = _parse_recovery_scope(fields)
            raw_fields = _parse_content_fields(fields)
            destination = fields.get("destination", [""])[0].strip()
            submitted_draft_fields = {**raw_fields, "recovery_scope": recovery_scope, "destination": destination}
            submitted_client_revision = _parse_nonneg_int(
                fields, "draft_revision", "Invalid draft revision."
            )
            if not recovery_scope and _is_social_origin(database, route.item_id) and _has_url_and_non_url_text(
                raw_text=raw_fields["source_text"],
            ):
                if submitted_client_revision is not None:
                    with connect(database) as connection:
                        current_rev = recovery.get_draft_state(connection, route.item_id)["revision"]
                    if submitted_client_revision < current_rev:
                        raise recovery.StaleDraftError(
                            "A newer draft save, discard, or recovery already completed; reload to see the latest state.",
                            current_revision=current_rev,
                        )
                raise ValueError("Choose what Holocron should save: Article only, Post only, or Both items.")
            scoped_fields = _apply_scope_to_fields(recovery_scope, raw_fields, destination=destination)
            recovery.save_validated_review_draft(
                database,
                route.item_id,
                client_revision=submitted_client_revision,
                **scoped_fields,
            )
            location = f"/items/{route.item_id}/recover/review"
            if recovery_scope in ("article", "post", "both"):
                location += f"?scope={recovery_scope}"
            return _redirect(location)

        if route.action == "confirm":
            confirm_token = fields.get("confirm_token", [None])[0]
            recovery_scope = _parse_recovery_scope(fields)
            submitted_client_revision = _parse_nonneg_int(
                fields, "draft_revision", "Invalid draft revision."
            )
            if recovery_scope == "both":
                parsed_fields = _parse_content_fields(fields)
                target_id = _commit_both_items(
                    database,
                    route.item_id,
                    destination=parsed_fields["target_url"].strip(),
                    source_text=parsed_fields["source_text"],
                    title=parsed_fields["title"],
                    attribution=parsed_fields["attribution"],
                    coverage=parsed_fields["coverage"],
                    note=parsed_fields["note"],
                    confirm_token=confirm_token,
                    client_revision=submitted_client_revision,
                )
            elif recovery_scope == "article":
                parsed_fields = _parse_content_fields(fields)
                target_id = _commit_article_only(
                    database,
                    route.item_id,
                    destination=parsed_fields["target_url"].strip(),
                    commentary=parsed_fields["source_text"],
                    title=parsed_fields["title"],
                    attribution=parsed_fields["attribution"],
                    coverage=parsed_fields["coverage"],
                    note=parsed_fields["note"],
                    confirm_token=confirm_token,
                    client_revision=submitted_client_revision,
                )
            elif set(fields) & _CONTENT_FIELDS:
                target_id = recovery.commit_recovery(
                    database,
                    route.item_id,
                    confirm_token=confirm_token,
                    client_revision=submitted_client_revision,
                    **_parse_content_fields(fields),
                )
            else:
                target_id = recovery.commit_recovery(
                    database,
                    route.item_id,
                    confirm_token=confirm_token,
                    client_revision=submitted_client_revision,
                )
            return _redirect(f"/items/{target_id}")

        if route.action == "discard":
            recovery.discard_draft(database, route.item_id)
            return _redirect(f"/items/{route.item_id}")

        if route.action == "larger_download":
            expected_attempts = _parse_nonneg_int(
                fields, "expected_attempts", "Invalid attempt count."
            )
            if expected_attempts is None:
                raise ValueError("Reload the page and retry with the current attempt check.")
            with connect(database) as connection:
                connection.execute("BEGIN IMMEDIATE")
                result = processing_actions.retry_with_larger_limit(
                    connection,
                    route.item_id,
                    expected_attempts=expected_attempts,
                )
            location = f"/items/{result.item_id}"
            if wants_json:
                return _json_response(
                    200,
                    {
                        "ok": True,
                        "item_id": result.item_id,
                        "job_id": result.job_id,
                        "status": result.status,
                        "retry_at": result.retry_at,
                        "max_bytes": result.max_bytes,
                        "applied": result.applied,
                        "already_queued": result.already_queued,
                        "location": location,
                    },
                )
            return _redirect(location)

        smart_input = fields.get("smart_input", [""])[0]
        recovery_scope = _parse_recovery_scope(fields)
        destination = fields.get("destination", [""])[0].strip()
        submitted_client_revision = _parse_nonneg_int(
            fields, "draft_revision", "Invalid draft revision."
        )
        content_fields = _parse_content_fields(fields)
        confirm_token = fields.get("confirm_token", [None])[0]
        submitted_smart_values = {
            "smart_input": smart_input,
            "title": content_fields["title"],
            "attribution": content_fields["attribution"],
            "coverage": content_fields["coverage"],
            "note": content_fields["note"],
            "confirm_token": confirm_token or "",
            "recovery_scope": recovery_scope,
            "destination": destination,
        }
        parsed = recovery.parse_smart_input(smart_input)
        submitted_draft_fields = {
            **content_fields,
            "target_url": parsed["target_url"],
            "source_text": parsed["source_text"],
            "recovery_scope": recovery_scope,
            "destination": destination,
        }
        if not recovery_scope and _is_social_origin(database, route.item_id) and _has_url_and_non_url_text(
            raw_text=smart_input,
        ):
            raise ValueError("Choose what Holocron should save: Article only, Post only, or Both items.")
        if recovery_scope == "both":
            scoped = _apply_scope_to_fields(
                "both",
                {**content_fields, "target_url": parsed["target_url"], "source_text": parsed["source_text"]},
                raw_text=smart_input,
                destination=destination,
            )
            target_id = _commit_both_items(
                database,
                route.item_id,
                destination=scoped["target_url"],
                source_text=scoped["source_text"],
                title=content_fields["title"],
                attribution=content_fields["attribution"],
                coverage=content_fields["coverage"],
                note=content_fields["note"],
                confirm_token=confirm_token,
                client_revision=submitted_client_revision,
            )
        elif recovery_scope == "article":
            scoped = _apply_scope_to_fields(
                "article",
                {**content_fields, "target_url": parsed["target_url"], "source_text": parsed["source_text"]},
                raw_text=smart_input,
                destination=destination,
            )
            target_id = _commit_article_only(
                database,
                route.item_id,
                destination=scoped["target_url"],
                commentary=scoped["source_text"],
                title=content_fields["title"],
                attribution=content_fields["attribution"],
                coverage=content_fields["coverage"],
                note=content_fields["note"],
                confirm_token=confirm_token,
                client_revision=submitted_client_revision,
            )
        else:
            commit_fields = {
                **content_fields,
                "target_url": parsed["target_url"],
                "source_text": parsed["source_text"],
            }
            if recovery_scope == "post":
                commit_fields = _apply_scope_to_fields(
                    "post",
                    commit_fields,
                    raw_text=smart_input,
                )
            target_id = recovery.commit_recovery(
                database,
                route.item_id,
                client_revision=submitted_client_revision,
                confirm_token=confirm_token,
                **commit_fields,
            )
        location = f"/items/{target_id}"
        if wants_json:
            return _json_response(
                200,
                {"ok": True, "target_item_id": target_id, "location": location},
            )
        return _redirect(location)

    except processing_actions.LargerDownloadConflictError as error:
        if wants_json:
            return _json_response(409, {"ok": False, "conflict": True, "error": str(error)})
        with connect(database) as connection:
            rendered = reader_ui.render_item(
                connection,
                route.item_id,
                smart_error=str(error),
            )
            shell = _recovery_error_shell(connection, request_path, credentials)
        if rendered is not None:
            return HttpResponse(409, page(*rendered, active="/inbox", shell=shell))
        return HttpResponse(
            409,
            page(
                "Source status changed",
                f'<p role="alert">{html.escape(str(error))}</p><p><a href="/">Back to inbox</a></p>',
            ),
        )
    except recovery.StaleDraftError as error:
        return _render_stale_error(
            route,
            error,
            database=database,
            credentials=credentials,
            request_path=request_path,
            wants_json=wants_json,
            submitted_draft_fields=submitted_draft_fields,
            submitted_client_revision=submitted_client_revision,
            recovery_scope=recovery_scope,
        )
    except (ValueError, UnicodeError) as error:
        return _render_validation_error(
            route,
            error,
            database=database,
            credentials=credentials,
            request_path=request_path,
            wants_json=wants_json,
            submitted_draft_fields=submitted_draft_fields,
            submitted_client_revision=submitted_client_revision,
            submitted_smart_values=submitted_smart_values,
            recovery_scope=recovery_scope,
        )
    except (sqlite3.Error, OSError):
        message = _STORAGE_ERROR_MESSAGES[route.action]
        if route.action == "draft" and wants_json:
            return _json_response(500, {"saved": False, "error": message})
        if route.action in ("smart", "larger_download") and wants_json:
            return _json_response(500, {"ok": False, "error": message})
        if route.action == "confirm":
            return _render_storage_error(
                route.item_id,
                message,
                database=database,
                credentials=credentials,
                request_path=request_path,
                view="review",
                recovery_scope=recovery_scope,
            )
        if route.action == "discard":
            return _render_storage_error(
                route.item_id,
                message,
                database=database,
                credentials=credentials,
                request_path=request_path,
                view="guide",
            )
        return _render_storage_error(
            route.item_id,
            message,
            database=database,
            credentials=credentials,
            request_path=request_path,
            view="guide",
            form_values=submitted_draft_fields,
            draft_revision=submitted_client_revision,
        )

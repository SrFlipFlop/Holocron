"""Durable owner capture and recovery operations, independent of HTTP rendering."""
import hashlib
import re
import uuid
from datetime import datetime, timezone
from .db import connect
from .urls import canonical_url
from . import social, source_links, source_versions


def detected_links(text):
    """Distinct public links in reading order, retaining the first spelling."""
    links = {}
    for match in re.finditer(r"""\bhttps?://[^\s<>"'“”‘’]+""", text, re.IGNORECASE):
        url = match.group().rstrip(".,;:!?…")
        for opening, closing in (("(", ")"), ("[", "]"), ("{", "}")):
            extra = url.count(closing) - url.count(opening)
            if extra > 0:
                url = url[:max(len(url.rstrip(closing)), len(url) - extra)]
        try:
            identity = canonical_url(url)
        except ValueError:
            continue
        links.setdefault(identity, url)
    return list(links.values())


def _capture_one(connection, url, note, now):
    identity = canonical_url(url)
    created = connection.execute(
        "INSERT OR IGNORE INTO source_items (canonical_url, original_url, created_at) VALUES (?, ?, ?)",
        (identity, url, now),
    ).rowcount
    item_id = connection.execute(
        "SELECT id FROM source_items WHERE canonical_url = ?", (identity,)
    ).fetchone()[0]
    connection.execute(
        "UPDATE source_items SET status = 'captured' WHERE id = ? AND status = 'discovered'",
        (item_id,),
    )
    connection.execute(
        "INSERT INTO captures (item_id, original_url, note, captured_at) VALUES (?, ?, ?, ?)",
        (item_id, url, note, now),
    )
    if not source_links.is_resolved(connection, item_id):
        connection.execute(
            "INSERT OR IGNORE INTO jobs (item_id, created_at, acquisition_scope) VALUES (?, ?, 'personal')",
            (item_id, now),
        )
    return item_id, bool(created)


def capture(database, url, note):
    if len(note) > 4096:
        raise ValueError("Note must be 4096 characters or fewer.")
    canonical_url(url)
    now = datetime.now(timezone.utc).isoformat()
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        item_id, _ = _capture_one(connection, url, note, now)
    return item_id


def capture_batch(database, urls, note):
    if len(note) > 4096:
        raise ValueError("Note must be 4096 characters or fewer.")
    if not urls or len(urls) > 100:
        raise ValueError("Submit between 1 and 100 URLs in a batch.")
    now = datetime.now(timezone.utc).isoformat()
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        batch_id = connection.execute(
            "INSERT INTO capture_batches (note, created_at) VALUES (?, ?)", (note, now)
        ).lastrowid
        for ordinal, raw_url in enumerate(urls, 1):
            try:
                item_id, created = _capture_one(connection, raw_url, note, now)
                outcome = "saved" if created else "duplicate"
                error = ""
            except ValueError as err:
                item_id = None
                outcome = "invalid"
                error = str(err)[:500]
            connection.execute(
                "INSERT INTO capture_batch_entries (batch_id, ordinal, submitted_url, outcome, item_id, error) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (batch_id, ordinal, raw_url, outcome, item_id, error),
            )
        if not connection.execute(
            "SELECT 1 FROM capture_batch_entries WHERE batch_id = ? AND item_id IS NOT NULL", (batch_id,)
        ).fetchone():
            raise ValueError("No valid public HTTP or HTTPS links found.")
    return batch_id


def recover_direct_link(database, origin_item_id, target_url, note=""):
    if len(note) > 4096:
        raise ValueError("Note must be 4096 characters or fewer.")
    target_identity = canonical_url(target_url)
    now = datetime.now(timezone.utc).isoformat()
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        origin = connection.execute(
            "SELECT id, canonical_url, original_url, status FROM source_items WHERE id = ?",
            (origin_item_id,),
        ).fetchone()
        if not origin:
            raise ValueError("Source item not found.")
        origin_job = connection.execute(
            "SELECT status, lease_until FROM jobs WHERE item_id = ?", (origin_item_id,)
        ).fetchone()
        if origin_job and origin_job[0] == "running" and origin_job[1] and origin_job[1] > now:
            raise ValueError("Source is currently processing; wait for the active worker attempt to finish.")
        if target_identity == origin[1]:
            raise ValueError("Direct source URL matches this capture's URL. Retry the job or supply source text instead.")
        connection.execute(
            "INSERT OR IGNORE INTO source_items (canonical_url, original_url, created_at) VALUES (?, ?, ?)",
            (target_identity, target_url, now),
        )
        target_item_id = connection.execute(
            "SELECT id FROM source_items WHERE canonical_url = ?", (target_identity,)
        ).fetchone()[0]
        # Resolve both sides consistently while retaining the original association history.
        target_item_id = source_links.record_resolution_link(
            connection,
            origin_item_id,
            target_item_id,
            relation="direct_source_recovery",
            note=note,
            now=now,
        )
        connection.execute(
            "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) VALUES (?, ?, ?, 'direct-source recovery', ?)",
            (target_item_id, target_url, note, now),
        )
        connection.execute(
            "INSERT OR IGNORE INTO jobs (item_id, created_at, acquisition_scope) VALUES (?, ?, 'personal')",
            (target_item_id, now),
        )
        connection.execute(
            "UPDATE source_items SET status = 'captured' WHERE id = ? AND status = 'discovered'",
            (target_item_id,),
        )
        # Manual recovery consumes the origin override without transferring it.
        source_links.finalize_resolved_origin(connection, origin_item_id, now=now)
        connection.execute(
            "UPDATE social_post_contexts SET resolution_state = 'resolved_link', candidates_json = '[]' WHERE item_id = ?",
            (origin_item_id,),
        )
        connection.execute(
            "INSERT INTO recovery_drafts "
            "(item_id, target_url, title, attribution, coverage, source_text, note, "
            "updated_at, revision, active, client_token, client_seq, confirm_token) "
            "VALUES (?, '', '', '', 'excerpt', '', '', ?, 1, 0, '', 0, '') "
            "ON CONFLICT(item_id) DO UPDATE SET target_url = '', title = '', attribution = '', "
            "coverage = 'excerpt', source_text = '', note = '', updated_at = excluded.updated_at, "
            "revision = recovery_drafts.revision + 1, active = 0, client_token = '', client_seq = 0, confirm_token = ''",
            (origin_item_id, now),
        )
    return target_item_id


def select_social_source(database, item_id, *, selected_url="", mode="link", note=""):

    if mode not in ("link", "standalone"):
        raise ValueError("Choose either a candidate link or standalone post analysis.")
    if len(note) > 4096:
        raise ValueError("Note must be 4096 characters or fewer.")
    now = datetime.now(timezone.utc).isoformat()
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        item = connection.execute(
            "SELECT id, original_url, status FROM source_items WHERE id = ?",
            (item_id,),
        ).fetchone()
        if not item:
            raise ValueError("Source item not found.")
        if source_links.is_resolved(connection, item_id):
            raise ValueError("This social capture is already resolved to an underlying source.")
        job = connection.execute(
            "SELECT status, lease_until FROM jobs WHERE item_id = ?", (item_id,)
        ).fetchone()
        if job and job[0] == "running" and job[1] and job[1] > now:
            raise ValueError("Source is currently processing; wait for the active worker attempt to finish.")
        ctx = social.get_context(connection, item_id)
        if not ctx or ctx["resolution_state"] != "needs_selection":
            raise ValueError("This capture does not have pending candidate links awaiting selection.")

        if mode == "standalone":
            commentary = ctx["commentary"].strip()
            if len(commentary) < 80:
                raise ValueError(
                    "Retained post text is too short to analyze as a standalone source; "
                    "select a candidate link or paste source text instead."
                )
            passages = [part.strip() for part in commentary.split("\n") if part.strip()]
            if len(passages) > 80:
                passages = passages[:79] + ["\n".join(passages[79:])]
            normalized = "\n".join(passages)
            fingerprint = hashlib.sha256(normalized.encode()).hexdigest()
            platform = ctx["platform"] or social.platform_name(item[1])
            author = ctx["author"].strip()
            publisher = f"{author} on {platform}" if author else f"{platform} post"
            title = ctx["title"].strip() or (f"Post by {author} on {platform}" if author else f"{platform} post")
            stored_coverage = ctx.get("commentary_coverage")
            if stored_coverage == "truncated" or len(normalized) > 40_000:
                coverage = "truncated"
            elif stored_coverage in ("full", "excerpt", "abstract-only"):
                coverage = stored_coverage
            else:
                coverage = "excerpt"
            if note:
                connection.execute(
                    "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) "
                    "VALUES (?, ?, ?, 'owner-selected standalone post', ?)",
                    (item_id, item[1], note, now),
                )
            version_id = source_versions.retain_or_reuse_version(
                connection, item_id, content_fingerprint=fingerprint,
                title=title, publisher=publisher, published_at=None,
                observed_at=now, extraction_version="social-post-v1", coverage=coverage,
                provenance="fetched-social-post", passages=passages,
            )
            connection.execute(
                "UPDATE social_post_contexts SET resolution_state = 'standalone_post', candidates_json = '[]' "
                "WHERE item_id = ?",
                (item_id,),
            )
            completed = connection.execute(
                "SELECT 1 FROM analyses a JOIN proposals p ON p.analysis_id = a.id WHERE a.version_id = ?",
                (version_id,),
            ).fetchone()
            new_job_status = "proposed" if completed else "waiting"
            new_item_status = "proposed" if completed else "waiting_for_inference"
            connection.execute(
                "DELETE FROM automatic_failures WHERE job_id IN (SELECT id FROM jobs WHERE item_id = ?)",
                (item_id,),
            )
            connection.execute(
                "INSERT INTO jobs (item_id, status, created_at, acquisition_scope) VALUES (?, ?, ?, 'personal') "
                "ON CONFLICT(item_id) DO UPDATE SET status = ?, lease_until = NULL, claim_token = NULL, "
                "retry_at = NULL, last_error = NULL, refresh_requested = 0, "
                "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0",
                (item_id, new_job_status, now, new_job_status),
            )
            connection.execute("UPDATE source_items SET status = ? WHERE id = ?", (new_item_status, item_id))
            connection.execute(
                "INSERT INTO recovery_drafts "
                "(item_id, target_url, title, attribution, coverage, source_text, note, "
                "updated_at, revision, active, client_token, client_seq, confirm_token) "
                "VALUES (?, '', '', '', 'excerpt', '', '', ?, 1, 0, '', 0, '') "
                "ON CONFLICT(item_id) DO UPDATE SET target_url = '', title = '', attribution = '', "
                "coverage = 'excerpt', source_text = '', note = '', updated_at = excluded.updated_at, "
                "revision = recovery_drafts.revision + 1, active = 0, client_token = '', client_seq = 0, confirm_token = ''",
                (item_id, now),
            )
            return item_id

        chosen = canonical_url(selected_url)
        allowed_candidates = set()
        for candidate in ctx["candidates"]:
            try:
                allowed_candidates.add(canonical_url(candidate.get("url", "")))
            except ValueError:
                continue
        if chosen not in allowed_candidates:
            raise ValueError("Select one of the retained candidate links for this post, or use Link a direct source URL.")
        target_id = social.link_social_resolution(
            connection,
            item_id,
            chosen,
            now=now,
            provenance="owner-selected social link",
            note=note,
        )
        connection.execute(
            "UPDATE social_post_contexts SET resolution_state = 'resolved_link', candidates_json = '[]' "
            "WHERE item_id = ?",
            (item_id,),
        )
        connection.execute(
            "INSERT INTO recovery_drafts "
            "(item_id, target_url, title, attribution, coverage, source_text, note, "
            "updated_at, revision, active, client_token, client_seq, confirm_token) "
            "VALUES (?, '', '', '', 'excerpt', '', '', ?, 1, 0, '', 0, '') "
            "ON CONFLICT(item_id) DO UPDATE SET target_url = '', title = '', attribution = '', "
            "coverage = 'excerpt', source_text = '', note = '', updated_at = excluded.updated_at, "
            "revision = recovery_drafts.revision + 1, active = 0, client_token = '', client_seq = 0, confirm_token = ''",
            (item_id, now),
        )
        return target_id


def supply_source_text(
    database,
    *,
    source_text,
    coverage,
    item_id=None,
    title="",
    attribution="",
    url="",
    note="",
):
    prepared = source_versions.prepare_supplied_text(
        source_text,
        coverage=coverage,
        title=title,
        attribution=attribution,
    )
    if not isinstance(note, str) or len(note) > 4096:
        raise ValueError("Note must be 4096 characters or fewer.")
    now = datetime.now(timezone.utc).isoformat()
    url_clean = url.strip()
    if url_clean:
        url_identity = canonical_url(url_clean)
    else:
        url_identity = None

    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        item_id = _retain_text(connection, prepared, item_id, url_identity, url_clean, note, now)
        connection.execute(
            "INSERT INTO recovery_drafts "
            "(item_id, target_url, title, attribution, coverage, source_text, note, "
            "updated_at, revision, active, client_token, client_seq, confirm_token) "
            "VALUES (?, '', '', '', 'excerpt', '', '', ?, 1, 0, '', 0, '') "
            "ON CONFLICT(item_id) DO UPDATE SET target_url = '', title = '', attribution = '', "
            "coverage = 'excerpt', source_text = '', note = '', updated_at = excluded.updated_at, "
            "revision = recovery_drafts.revision + 1, active = 0, client_token = '', client_seq = 0, confirm_token = ''",
            (item_id, now),
        )
    return item_id




def _retain_text(connection, prepared, item_id, url_identity, url_clean, note, now):
    if item_id is not None:
        existing = connection.execute(
            "SELECT id, original_url, status FROM source_items WHERE id = ?", (item_id,)
        ).fetchone()
        if not existing:
            raise ValueError("Source item not found.")
        if existing[2] == "resolved" or source_links.is_resolved(connection, item_id):
            raise ValueError("This capture is already linked to a direct source item; supply text there instead.")
        job = connection.execute(
            "SELECT status, lease_until FROM jobs WHERE item_id = ?", (item_id,)
        ).fetchone()
        if job and job[0] == "running" and job[1] and job[1] > now:
            raise ValueError("Source is currently processing; wait for the active worker attempt to finish.")
        capture_url = existing[1]
    elif url_identity is not None:
        connection.execute(
            "INSERT OR IGNORE INTO source_items (canonical_url, original_url, created_at) VALUES (?, ?, ?)",
            (url_identity, url_clean, now),
        )
        existing = connection.execute(
            "SELECT id, original_url, status FROM source_items WHERE canonical_url = ?", (url_identity,)
        ).fetchone()
        item_id = existing[0]
        if existing[2] == "resolved" or source_links.is_resolved(connection, item_id):
            raise ValueError("This URL is already linked to a direct source item; supply text there instead.")
        job = connection.execute(
            "SELECT status, lease_until FROM jobs WHERE item_id = ?", (item_id,)
        ).fetchone()
        if job and job[0] == "running" and job[1] and job[1] > now:
            raise ValueError("Source is currently processing; wait for the active worker attempt to finish.")
        capture_url = url_clean
    else:
        canonical = f"urn:holocron:supplied:{uuid.uuid4().hex}"
        item_id = connection.execute(
            "INSERT INTO source_items (canonical_url, original_url, status, created_at) VALUES (?, '', 'waiting_for_inference', ?)",
            (canonical, now),
        ).lastrowid
        capture_url = ""

    connection.execute(
        "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) "
        "VALUES (?, ?, ?, 'owner-supplied source text', ?)",
        (item_id, capture_url, note, now),
    )
    source_versions.retain_supplied_text(
        connection,
        item_id,
        prepared,
        observed_at=now,
        reuse_policy="strict",
    )
    connection.execute(
        "UPDATE social_post_contexts SET resolution_state = 'standalone_post', candidates_json = '[]' "
        "WHERE item_id = ? AND resolution_state = 'needs_selection'",
        (item_id,),
    )
    return item_id


def capture_post(database, *, source_text="", scope="", destination="", permalink="",
                 title="", attribution="", coverage="", note=""):
    """Keep the supplied discovery context out of the article's source versions."""
    if scope not in {"post", "article", "both"}:
        raise ValueError("Choose the evidence to analyze.")
    if len(note) > 4096 or len(source_text) > 40_000:
        raise ValueError("Use up to 40,000 post characters and 4,096 private note characters.")
    prepared = source_versions.prepare_supplied_text(
        source_text, coverage=coverage, title=title, attribution=attribution,
    )
    permalink = permalink.strip()
    identity = canonical_url(permalink) if permalink else None
    if scope != "post" and destination not in detected_links(source_text):
        raise ValueError("Choose one article link from the supplied post.")
    if scope != "post" and canonical_url(destination) == identity:
        raise ValueError("Choose an article distinct from the post permalink.")
    now = datetime.now(timezone.utc).isoformat()
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        article_id = post_id = None
        if scope != "post":
            article_id, _ = _capture_one(connection, destination, note, now)
        if scope != "article":
            post_identity = identity or f"urn:holocron:post:{prepared.fingerprint}"
            post_id = _retain_text(connection, prepared, None, post_identity, permalink, note, now)
            if article_id and source_links.terminal_item(connection, article_id) == post_id:
                raise ValueError("This destination already resolves to the post.")
        connection.execute(
            "INSERT INTO pasted_posts(post_id, article_id, permalink, title, attribution, "
            "commentary, coverage, captured_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (post_id, article_id, permalink, title, attribution, source_text, prepared.coverage, now),
        )
        return article_id or post_id

"""Durable owner capture and recovery operations, independent of HTTP rendering."""
import hashlib
import uuid
from datetime import datetime, timezone
from .db import connect
from .urls import canonical_url
from . import social, source_links, source_versions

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
                (batch_id, ordinal, raw_url[:2048], outcome, item_id, error),
            )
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
    if coverage not in ("full", "excerpt", "abstract-only"):
        raise ValueError("Choose coverage: full, excerpt, or abstract-only.")
    if len(note) > 4096:
        raise ValueError("Note must be 4096 characters or fewer.")
    if len(title) > 300:
        raise ValueError("Title must be 300 characters or fewer.")
    if len(attribution) > 200:
        raise ValueError("Attribution must be 200 characters or fewer.")
    if not isinstance(source_text, str):
        raise ValueError("Enter source text to retain and analyze.")
    passages = [part.strip() for part in source_text.replace("\r\n", "\n").replace("\r", "\n").split("\n") if part.strip()]
    normalized = "\n".join(passages)
    if len(normalized) < 20:
        raise ValueError("Pasted source text must contain at least 20 non-whitespace characters.")
    if len(normalized) > 40_000:
        raise ValueError("Pasted source text must be 40,000 characters or fewer.")
    if len(passages) > 80:
        passages = passages[:79] + ["\n".join(passages[79:])]
    fingerprint = hashlib.sha256(normalized.encode()).hexdigest()
    attribution_clean = attribution.strip()
    publisher = (
        f"Owner-supplied ({attribution_clean})"
        if attribution_clean
        else "Owner-supplied text (publisher not verified)"
    )
    now = datetime.now(timezone.utc).isoformat()
    url_clean = url.strip()
    if url_clean:
        url_identity = canonical_url(url_clean)
    else:
        url_identity = None

    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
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

        resolved_title = title.strip()
        if not resolved_title:
            prior_title = connection.execute(
                "SELECT COALESCE((SELECT title FROM source_versions WHERE item_id=? ORDER BY id DESC LIMIT 1), "
                "(SELECT title FROM discoveries WHERE item_id=? ORDER BY id LIMIT 1), '')",
                (item_id, item_id),
            ).fetchone()[0]
            resolved_title = prior_title or passages[0][:120]

        connection.execute(
            "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) "
            "VALUES (?, ?, ?, 'owner-supplied source text', ?)",
            (item_id, capture_url, note, now),
        )
        version_id = source_versions.retain_or_reuse_version(
            connection, item_id, content_fingerprint=fingerprint,
            title=resolved_title, publisher=publisher, published_at=None,
            observed_at=now, extraction_version="owner-supplied-v1", coverage=coverage,
            provenance="owner-supplied", passages=passages, match_metadata=True,
        )

        completed = connection.execute(
            "SELECT 1 FROM analyses a JOIN proposals p ON p.analysis_id = a.id WHERE a.version_id = ?",
            (version_id,),
        ).fetchone()
        existing_job = connection.execute("SELECT id FROM jobs WHERE item_id = ?", (item_id,)).fetchone()
        if existing_job:
            connection.execute("DELETE FROM automatic_failures WHERE job_id = ?", (existing_job[0],))
        if completed:
            if existing_job:
                connection.execute(
                    "UPDATE jobs SET status = 'proposed', last_error = NULL, retry_at = NULL, "
                    "refresh_requested = 0, lease_until = NULL, claim_token = NULL, "
                    "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0 WHERE item_id = ?",
                    (item_id,),
                )
            else:
                connection.execute(
                    "INSERT INTO jobs (item_id, status, created_at, acquisition_scope) VALUES (?, 'proposed', ?, 'personal')",
                    (item_id, now),
                )
            connection.execute("UPDATE source_items SET status = 'proposed' WHERE id = ?", (item_id,))
        else:
            if existing_job:
                connection.execute(
                    "UPDATE jobs SET status = 'waiting', last_error = NULL, retry_at = NULL, "
                    "refresh_requested = 0, lease_until = NULL, claim_token = NULL, "
                    "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0 WHERE item_id = ?",
                    (item_id,),
                )
            else:
                connection.execute(
                    "INSERT INTO jobs (item_id, status, created_at, acquisition_scope) VALUES (?, 'waiting', ?, 'personal')",
                    (item_id, now),
                )
            connection.execute("UPDATE source_items SET status = 'waiting_for_inference' WHERE id = ?", (item_id,))
        connection.execute(
            "UPDATE social_post_contexts SET resolution_state = 'standalone_post', candidates_json = '[]' "
            "WHERE item_id = ? AND resolution_state = 'needs_selection'",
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
    return item_id



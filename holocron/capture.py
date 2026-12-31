"""Durable owner capture and recovery operations, independent of HTTP rendering."""
import hashlib
import re
import uuid
from datetime import datetime, timezone
from .db import connect
from .urls import canonical_url, work_dedup_key
from . import social, source_links, source_versions


def detected_links(text):
    """Distinct public links in reading order, retaining the first spelling."""
    links: dict[str, str] = {}
    for match in re.finditer(r"""\bhttps?://[^\s<>"'“”‘’]+""", text, re.IGNORECASE):
        url = match.group().rstrip(".,;:!?…")
        for opening, closing in (("(", ")"), ("[", "]"), ("{", "}")):
            extra = url.count(closing) - url.count(opening)
            if extra > 0:
                url = url[:max(len(url.rstrip(closing)), len(url) - extra)]
        try:
            identity = work_dedup_key(url)
        except ValueError:
            continue
        links.setdefault(identity, url)
    return list(links.values())


def _capture_one(connection, url, note, now):
    item_id, created = source_links.ensure_source_item(
        connection, url, now=now, status="captured", match_work_identity=True
    )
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
    return item_id, created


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
    canonical_url(target_url)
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
        target_item_id, _ = source_links.ensure_source_item(
            connection, target_url, now=now, status="captured", match_work_identity=True
        )
        if target_item_id == origin_item_id:
            raise ValueError("Direct source URL matches this capture's URL. Retry the job or supply source text instead.")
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
            is_intermediary = ctx.get("context_kind") == "intermediary"
            commentary = ctx["commentary"].strip()
            if len(commentary) < 80:
                raise ValueError(
                    "Retained page text is too short to analyze as a standalone source; "
                    "select a candidate link or paste source text instead."
                    if is_intermediary
                    else "Retained post text is too short to analyze as a standalone source; "
                         "select a candidate link or paste source text instead."
                )
            passages = [part.strip() for part in commentary.split("\n") if part.strip()]
            if len(passages) > 80:
                passages = passages[:79] + ["\n".join(passages[79:])]
            normalized = "\n".join(passages)
            fingerprint = hashlib.sha256(normalized.encode()).hexdigest()
            stored_coverage = ctx.get("commentary_coverage")
            if stored_coverage == "truncated" or len(normalized) > 40_000:
                coverage = "truncated"
            elif stored_coverage in ("full", "excerpt", "abstract-only"):
                coverage = stored_coverage
            else:
                coverage = "excerpt"
            if is_intermediary:
                from urllib.parse import urlsplit
                host = (urlsplit(item[1]).hostname or "").lower().rstrip(".")
                publisher = ctx["platform"].strip() or host
                title = ctx["title"].strip() or host
                extraction_ver = "html-v1"
                prov = "fetched"
                cap_prov = "owner-selected standalone page"
                new_res_state = "standalone_page"
            else:
                platform = ctx["platform"] or social.platform_name(item[1])
                author = ctx["author"].strip()
                publisher = f"{author} on {platform}" if author else f"{platform} post"
                title = ctx["title"].strip() or (f"Post by {author} on {platform}" if author else f"{platform} post")
                extraction_ver = "social-post-v1"
                prov = "fetched-social-post"
                cap_prov = "owner-selected standalone post"
                new_res_state = "standalone_post"
            if note:
                connection.execute(
                    "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (item_id, item[1], note, cap_prov, now),
                )
            version_id = source_versions.retain_or_reuse_version(
                connection, item_id, content_fingerprint=fingerprint,
                title=title, publisher=publisher, published_at=None,
                observed_at=now, extraction_version=extraction_ver, coverage=coverage,
                provenance=prov, passages=passages,
            )
            connection.execute(
                "UPDATE social_post_contexts SET resolution_state = ?, candidates_json = '[]' "
                "WHERE item_id = ?",
                (new_res_state, item_id),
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
        is_intermediary = ctx.get("context_kind") == "intermediary"
        target_id = social.link_social_resolution(
            connection,
            item_id,
            chosen,
            now=now,
            relation="intermediary_source_resolution" if is_intermediary else "social_post_resolution",
            provenance="owner-selected intermediary source" if is_intermediary else "owner-selected social link",
            note=note,
            max_hops=source_links.MAX_RESOLUTION_HOPS,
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


def follow_primary_source(database, item_id, *, note=""):
    """Follow a validated analysis-detected primary_source link and retain this page as Discovery context."""
    import json
    from urllib.parse import urlsplit
    from .urls import same_work_url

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
            raise ValueError("This capture is already resolved to an underlying source.")
        job = connection.execute(
            "SELECT status, lease_until FROM jobs WHERE item_id = ?", (item_id,)
        ).fetchone()
        if job and job[0] == "running" and job[1] and job[1] > now:
            raise ValueError("Source is currently processing; wait for the active worker attempt to finish.")
        row = connection.execute(
            "SELECT a.primary_source_json, v.id, v.title, v.publisher, v.coverage "
            "FROM analyses a JOIN source_versions v ON v.id = a.version_id "
            "WHERE v.item_id = ? ORDER BY v.id DESC LIMIT 1",
            (item_id,),
        ).fetchone()
        if not row or not row[0]:
            raise ValueError("No validated original source suggestion is available for this item.")
        try:
            suggestion = json.loads(row[0])
        except ValueError as err:
            raise ValueError("Original source suggestion could not be read.") from err
        target_url = canonical_url(suggestion.get("url", ""))
        if same_work_url(target_url, item[1]):
            raise ValueError("Suggested original source matches this item's own URL.")
        version_id, title, publisher, coverage = row[1], row[2], row[3], row[4]
        passages = [
            p[0] for p in connection.execute(
                "SELECT text FROM passages WHERE version_id = ? ORDER BY ordinal", (version_id,)
            )
        ]
        excerpt = "\n".join(passages)
        host = (urlsplit(item[1]).hostname or "").lower().rstrip(".")
        social.save_context(
            connection,
            item_id,
            platform=publisher or host,
            author="",
            title=title or host,
            commentary=excerpt,
            commentary_coverage=coverage,
            observed_at=now,
            resolution_state="resolved_link",
            context_kind="intermediary",
            discovery_method="analysis_fallback",
        )
        return social.link_social_resolution(
            connection,
            item_id,
            target_url,
            now=now,
            relation="intermediary_source_resolution",
            provenance="intermediary source resolution",
            note=note,
            max_hops=source_links.MAX_RESOLUTION_HOPS,
        )


def undo_intermediary_resolution(database, item_id):
    """Undo an intermediary convergence without deleting captures, provenance, or the target item."""
    from urllib.parse import urlsplit

    now = datetime.now(timezone.utc).isoformat()
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        item = connection.execute(
            "SELECT id, original_url FROM source_items WHERE id = ?",
            (item_id,),
        ).fetchone()
        if not item:
            raise ValueError("Source item not found.")
        job = connection.execute(
            "SELECT status, lease_until FROM jobs WHERE item_id = ?", (item_id,)
        ).fetchone()
        if job and job[0] == "running" and job[1] and job[1] > now:
            raise ValueError("Source is currently processing; wait for the active worker attempt to finish.")
        active = source_links.active_origin_relation(connection, item_id)
        if not active or active[1] != "intermediary_source_resolution":
            raise ValueError("This item is not currently resolved as an intermediary summary page.")
        target_id, _ = active
        connection.execute(
            "UPDATE source_associations SET relation = ? "
            "WHERE origin_item_id = ? AND target_item_id = ? AND relation = 'intermediary_source_resolution'",
            (source_links.UNDONE_INTERMEDIARY_RELATION, item_id, target_id),
        )
        ctx = social.get_context(connection, item_id)
        if ctx:
            connection.execute(
                "UPDATE social_post_contexts SET resolution_state = 'standalone_page', candidates_json = '[]' "
                "WHERE item_id = ?",
                (item_id,),
            )
        else:
            host = (urlsplit(item[1]).hostname or "").lower().rstrip(".")
            social.save_context(
                connection,
                item_id,
                platform=host,
                title=host,
                commentary="",
                observed_at=now,
                resolution_state="standalone_page",
                context_kind="intermediary",
            )
        existing_version = connection.execute(
            "SELECT id FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
            (item_id,),
        ).fetchone()
        if existing_version:
            source_versions.sync_post_retention_job(connection, item_id, existing_version[0], now=now)
        elif ctx and len((ctx.get("commentary") or "").strip()) >= 80:
            passages = [part.strip() for part in ctx["commentary"].split("\n") if part.strip()]
            if len(passages) > 80:
                passages = passages[:79] + ["\n".join(passages[79:])]
            normalized = "\n".join(passages)
            fp = hashlib.sha256(normalized.encode()).hexdigest()
            host = (urlsplit(item[1]).hostname or "").lower().rstrip(".")
            stored_cov = ctx.get("commentary_coverage")
            cov = (
                "truncated" if (stored_cov == "truncated" or len(normalized) > 40_000)
                else stored_cov if stored_cov in ("full", "excerpt", "abstract-only")
                else "excerpt"
            )
            vid = source_versions.retain_or_reuse_version(
                connection,
                item_id,
                content_fingerprint=fp,
                title=ctx.get("title") or host,
                publisher=ctx.get("platform") or host,
                published_at=None,
                observed_at=now,
                extraction_version="html-v1",
                coverage=cov,
                provenance="fetched",
                passages=passages,
            )
            source_versions.sync_post_retention_job(connection, item_id, vid, now=now)
        else:
            connection.execute("UPDATE source_items SET status = 'captured' WHERE id = ?", (item_id,))
            connection.execute(
                "INSERT INTO jobs (item_id, status, created_at, acquisition_scope) VALUES (?, 'waiting', ?, 'personal') "
                "ON CONFLICT(item_id) DO UPDATE SET status = 'waiting', lease_until = NULL, claim_token = NULL, "
                "retry_at = NULL, last_error = NULL, refresh_requested = 0, "
                "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0",
                (item_id, now),
            )
    return item_id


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
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        item_id = _retain_text(connection, prepared, note, now, item_id=item_id, url=url.strip())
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


def _retain_text(connection, prepared, note, now, *, item_id=None, url="", standalone_post=False):
    identity = canonical_url(url) if url else None
    if item_id is None:
        if url:
            item_id, _ = source_links.ensure_source_item(
                connection, url, now=now, status="captured", match_work_identity=True
            )
        else:
            identity = (f"urn:holocron:post:{prepared.fingerprint}" if standalone_post
                        else f"urn:holocron:supplied:{uuid.uuid4().hex}")
            connection.execute(
                "INSERT OR IGNORE INTO source_items (canonical_url, original_url, created_at) VALUES (?, ?, ?)",
                (identity, url, now),
            )
            item_id = connection.execute(
                "SELECT id FROM source_items WHERE canonical_url = ?", (identity,)
            ).fetchone()[0]
        capture_url = url
    else:
        existing = connection.execute(
            "SELECT original_url FROM source_items WHERE id = ?", (item_id,)
        ).fetchone()
        if not existing:
            raise ValueError("Source item not found.")
        capture_url = existing[0]

    if source_links.is_resolved(connection, item_id):
        raise ValueError("This capture is already linked to a direct source item; supply text there instead.")
    job = connection.execute(
        "SELECT status, lease_until FROM jobs WHERE item_id = ?", (item_id,)
    ).fetchone()
    if job and job[0] == "running" and job[1] and job[1] > now:
        raise ValueError("Source is currently processing; wait for the active worker attempt to finish.")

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
    include_article = scope in {"article", "both"}
    include_post = scope in {"post", "both"}
    if not (include_article or include_post):
        raise ValueError("Choose the evidence to analyze.")
    source_text = source_text.replace("\r\n", "\n")
    if len(note) > 4096 or len(source_text) > 40_000:
        raise ValueError("Use up to 40,000 post characters and 4,096 private note characters.")
    prepared = source_versions.prepare_supplied_text(
        source_text, coverage=coverage, title=title, attribution=attribution,
    )
    permalink = permalink.strip()
    identity = canonical_url(permalink) if permalink else None
    if include_article and destination not in detected_links(source_text):
        raise ValueError("Choose one article link from the supplied post.")
    if include_article and canonical_url(destination) == identity:
        raise ValueError("Choose an article distinct from the post permalink.")
    now = datetime.now(timezone.utc).isoformat()
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        article_id = post_id = None
        if include_article:
            article_id, _ = _capture_one(connection, destination, note, now)
        if include_post:
            post_id = _retain_text(connection, prepared, note, now, url=permalink, standalone_post=True)
        if article_id:
            target = source_links.terminal_item(connection, article_id)
            source_links.check_article_target(connection, article_id, target, permalink)
        connection.execute(
            "INSERT INTO pasted_posts(post_id, article_id, permalink, title, attribution, "
            "commentary, coverage, captured_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (post_id, article_id, permalink, title, attribution, source_text, prepared.coverage, now),
        )
        return article_id or post_id

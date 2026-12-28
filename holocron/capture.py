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


VALID_SOCIAL_CAPTURE_MODES = ("article_only", "post_only", "both")
MAX_PLATFORM_LENGTH = 40
MAX_CANDIDATE_LABEL_LENGTH = 200


def _ensure_article_item(connection, url_canon, url_raw, *, capture_provenance, note, now):
    """Create or reuse a canonical article item and ensure one personal acquisition job."""
    connection.execute(
        "INSERT OR IGNORE INTO source_items (canonical_url, original_url, created_at) VALUES (?, ?, ?)",
        (url_canon, url_raw, now),
    )
    raw_article_id = connection.execute(
        "SELECT id FROM source_items WHERE canonical_url = ?",
        (url_canon,),
    ).fetchone()[0]
    article_id = source_links.terminal_item(connection, raw_article_id)
    connection.execute(
        "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (article_id, url_raw, note, capture_provenance, now),
    )
    source_links.ensure_acquisition_job(connection, article_id, "personal", now=now)
    connection.execute(
        "UPDATE source_items SET status = 'captured' WHERE id = ? AND status = 'discovered'",
        (article_id,),
    )
    return article_id


def _clean_outbound_candidates(outbound_links, *, exclude_canonical=None):
    cleaned = []
    seen = set()
    for raw in outbound_links or ():
        url_val = raw["canonical"] if isinstance(raw, dict) else getattr(raw, "canonical", str(raw))
        try:
            canon = canonical_url(str(url_val).strip())
        except ValueError:
            continue
        if exclude_canonical and canon == exclude_canonical:
            continue
        if canon in seen:
            continue
        seen.add(canon)
        label = str(raw.get("label", canon) if isinstance(raw, dict) else canon)
        if len(label) > MAX_CANDIDATE_LABEL_LENGTH:
            raise ValueError(f"Link label must be {MAX_CANDIDATE_LABEL_LENGTH} characters or fewer.")
        cleaned.append({"url": canon, "label": label})
    return cleaned


def capture_pasted_social_post(
    database,
    *,
    mode,
    post_text,
    coverage,
    selected_url="",
    post_permalink="",
    title="",
    attribution="",
    platform="",
    note="",
    outbound_links=(),
):
    """Persist a pasted social post using one of three explicit scopes: article_only, post_only, both."""
    if mode not in VALID_SOCIAL_CAPTURE_MODES:
        raise ValueError("Choose a capture scope: linked article only, post itself only, or both.")
    if coverage not in source_versions.VALID_COVERAGES:
        raise ValueError("Choose coverage: full, excerpt, or abstract-only.")
    if not isinstance(note, str) or len(note) > 4096:
        raise ValueError("Note must be 4096 characters or fewer.")
    if not isinstance(title, str) or len(title) > source_versions.MAX_TITLE_LENGTH:
        raise ValueError("Title must be 300 characters or fewer.")
    if not isinstance(attribution, str) or len(attribution) > source_versions.MAX_ATTRIBUTION_LENGTH:
        raise ValueError("Attribution must be 200 characters or fewer.")

    permalink_clean = (post_permalink or "").strip()
    permalink_canon = canonical_url(permalink_clean) if permalink_clean else None
    selected_clean = (selected_url or "").strip()
    selected_canon = None
    if mode in ("article_only", "both"):
        if not selected_clean:
            raise ValueError("Select the linked article URL to capture.")
        selected_canon = canonical_url(selected_clean)
        if permalink_canon and selected_canon == permalink_canon:
            raise ValueError("Post permalink and linked article URL must be distinct.")
    elif selected_clean:
        selected_canon = canonical_url(selected_clean)

    if mode in ("post_only", "both"):
        prepared = source_versions.prepare_supplied_text(
            post_text,
            coverage=coverage,
            title=title,
            attribution=attribution,
        )
        normalized_post_text = prepared.normalized_text
    else:
        prepared = None
        if not isinstance(post_text, str):
            raise ValueError("Enter pasted post text.")
        normalized_post_text, _ = source_versions.normalize_source_text(post_text)
        if not normalized_post_text:
            raise ValueError("Enter pasted post text to retain as discovery context.")
        if len(normalized_post_text) > source_versions.MAX_SOURCE_TEXT_LENGTH:
            raise ValueError(
                f"Pasted post text is {len(normalized_post_text):,} characters, which exceeds the "
                f"{source_versions.MAX_SOURCE_TEXT_LENGTH:,}-character limit. Nothing was clipped or saved."
            )

    if not isinstance(platform, str) or len(platform.strip()) > MAX_PLATFORM_LENGTH:
        raise ValueError(f"Platform name must be {MAX_PLATFORM_LENGTH} characters or fewer.")
    resolved_platform = (
        social.platform_name(permalink_canon)
        if permalink_canon and social.is_social_host(permalink_canon)
        else (platform.strip() or "Social")
    )
    cleaned_candidates = _clean_outbound_candidates(outbound_links, exclude_canonical=permalink_canon)
    if selected_canon and not any(c["url"] == selected_canon for c in cleaned_candidates):
        cleaned_candidates.insert(0, {"url": selected_canon, "label": selected_canon})

    now = datetime.now(timezone.utc).isoformat()
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")

        if mode == "article_only":
            article_id = _ensure_article_item(
                connection,
                selected_canon,
                selected_clean,
                capture_provenance="pasted social post (article only)",
                note=note,
                now=now,
            )

            origin_id = None
            if permalink_canon:
                existing_origin = connection.execute(
                    "SELECT id, status FROM source_items WHERE canonical_url = ?",
                    (permalink_canon,),
                ).fetchone()
                if existing_origin is None:
                    origin_id = connection.execute(
                        "INSERT INTO source_items (canonical_url, original_url, status, created_at) "
                        "VALUES (?, ?, 'resolved', ?)",
                        (permalink_canon, permalink_clean, now),
                    ).lastrowid
                elif existing_origin[1] == "resolved" or source_links.is_resolved(connection, existing_origin[0]):
                    try:
                        if source_links.terminal_item(connection, existing_origin[0]) == article_id:
                            origin_id = existing_origin[0]
                    except ValueError:
                        origin_id = None
                else:
                    # Do not clobber an existing active standalone post into resolved.
                    origin_id = None
            if origin_id is None:
                origin_id = connection.execute(
                    "INSERT INTO source_items (canonical_url, original_url, status, created_at) "
                    "VALUES (?, ?, 'resolved', ?)",
                    (f"urn:holocron:discovery-post:{uuid.uuid4().hex}", permalink_clean, now),
                ).lastrowid

            social.save_context(
                connection,
                origin_id,
                platform=resolved_platform,
                author=attribution.strip(),
                title=title.strip(),
                commentary=normalized_post_text,
                commentary_coverage=coverage,
                observed_at=now,
                resolution_state="resolved",
                candidates=cleaned_candidates,
            )
            source_links.record_resolution_link(
                connection,
                origin_id,
                article_id,
                relation="social_post_resolution",
                note=note,
                now=now,
            )
            source_links.finalize_resolved_origin(connection, origin_id, now=now)
            return {
                "mode": "article_only",
                "article_item_id": article_id,
                "origin_item_id": origin_id,
            }

        # Shared post item creation/reuse for post_only and both.
        post_item_id = None
        post_capture_url = permalink_clean
        if permalink_canon:
            existing_post = connection.execute(
                "SELECT id, status FROM source_items WHERE canonical_url = ?",
                (permalink_canon,),
            ).fetchone()
            if existing_post is None:
                post_item_id = connection.execute(
                    "INSERT INTO source_items (canonical_url, original_url, status, created_at) "
                    "VALUES (?, ?, 'waiting_for_inference', ?)",
                    (permalink_canon, permalink_clean, now),
                ).lastrowid
            elif existing_post[1] == "resolved" or source_links.is_resolved(connection, existing_post[0]):
                if mode == "post_only":
                    raise ValueError(
                        "This post permalink is already linked as discovery context for a direct source; "
                        "omit the permalink to analyze the pasted post separately."
                    )
                # In 'both' mode, keep the previously resolved discovery origin intact and create a distinct supplied item.
                post_item_id = connection.execute(
                    "INSERT INTO source_items (canonical_url, original_url, status, created_at) "
                    "VALUES (?, ?, 'waiting_for_inference', ?)",
                    (f"urn:holocron:supplied:{uuid.uuid4().hex}", permalink_clean, now),
                ).lastrowid
            else:
                post_item_id = existing_post[0]
                job = connection.execute(
                    "SELECT status, lease_until FROM jobs WHERE item_id = ?",
                    (post_item_id,),
                ).fetchone()
                if job and job[0] == "running" and job[1] and job[1] > now:
                    raise ValueError("This post is currently processing; wait for the active worker attempt to finish.")
        else:
            post_item_id = connection.execute(
                "INSERT INTO source_items (canonical_url, original_url, status, created_at) "
                "VALUES (?, '', 'waiting_for_inference', ?)",
                (f"urn:holocron:supplied:{uuid.uuid4().hex}", now),
            ).lastrowid
            post_capture_url = ""

        capture_prov = (
            "pasted social post (post only)"
            if mode == "post_only"
            else "pasted social post (post + article)"
        )
        connection.execute(
            "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (post_item_id, post_capture_url, note, capture_prov, now),
        )
        source_versions.retain_supplied_text(
            connection,
            post_item_id,
            prepared,
            observed_at=now,
            reuse_policy="strict",
        )
        resolution_state = "pasted_post_only" if mode == "post_only" else "pasted_post_both"
        existing_ctx = social.get_context(connection, post_item_id)
        if existing_ctx is None or existing_ctx["resolution_state"] in ("pasted_post_only", "pasted_post_both", "needs_selection"):
            social.save_context(
                connection,
                post_item_id,
                platform=resolved_platform,
                author=attribution.strip(),
                title=title.strip(),
                commentary=prepared.normalized_text,
                commentary_coverage=coverage,
                observed_at=now,
                resolution_state=resolution_state,
                candidates=cleaned_candidates,
            )

        if mode == "post_only":
            return {"mode": "post_only", "post_item_id": post_item_id}

        # mode == 'both': create/reuse separate article item and link with non-resolving pair relation.
        article_id = _ensure_article_item(
            connection,
            selected_canon,
            selected_clean,
            capture_provenance="pasted social post (linked article)",
            note=note,
            now=now,
        )
        source_links.record_reference_link(connection, post_item_id, article_id, note=note, now=now)
        return {
            "mode": "both",
            "post_item_id": post_item_id,
            "article_item_id": article_id,
        }



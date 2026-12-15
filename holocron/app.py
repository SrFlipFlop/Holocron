"""Private browser capture backed by a durable SQLite inbox."""

import argparse
import base64
import hashlib
import hmac
import html
import ipaddress
import os
import re
import sqlite3
import ssl
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, urlunsplit

from . import review, discovery, kev, source_links, source_versions


SCHEMA = """
CREATE TABLE IF NOT EXISTS provider_pause (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    reason TEXT NOT NULL,
    retry_at TEXT
);
CREATE TABLE IF NOT EXISTS source_items (
    id INTEGER PRIMARY KEY,
    canonical_url TEXT NOT NULL UNIQUE,
    original_url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'captured',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS captures (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES source_items(id),
    original_url TEXT NOT NULL,
    note TEXT NOT NULL,
    provenance TEXT NOT NULL DEFAULT 'manual capture',
    captured_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL UNIQUE REFERENCES source_items(id),
    status TEXT NOT NULL DEFAULT 'waiting',
    created_at TEXT NOT NULL,
    lease_until TEXT,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS source_versions (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES source_items(id),
    title TEXT NOT NULL,
    publisher TEXT NOT NULL,
    published_at TEXT,
    observed_at TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    extraction_version TEXT NOT NULL,
    UNIQUE(item_id, fingerprint)
);
CREATE TABLE IF NOT EXISTS passages (
    id INTEGER PRIMARY KEY,
    version_id INTEGER NOT NULL REFERENCES source_versions(id),
    ordinal INTEGER NOT NULL,
    text TEXT NOT NULL,
    UNIQUE(version_id, ordinal)
);
CREATE TABLE IF NOT EXISTS analyses (
    id INTEGER PRIMARY KEY,
    version_id INTEGER NOT NULL UNIQUE REFERENCES source_versions(id),
    brief_summary TEXT NOT NULL,
    detailed_summary TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS takeaways (
    id INTEGER PRIMARY KEY,
    analysis_id INTEGER NOT NULL REFERENCES analyses(id),
    ordinal INTEGER NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS claims (
    id INTEGER PRIMARY KEY,
    analysis_id INTEGER NOT NULL REFERENCES analyses(id),
    text TEXT NOT NULL,
    passage_ordinal INTEGER NOT NULL,
    supported INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS capture_batches (
    id INTEGER PRIMARY KEY,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS capture_batch_entries (
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES capture_batches(id),
    ordinal INTEGER NOT NULL,
    submitted_url TEXT NOT NULL,
    outcome TEXT NOT NULL,
    item_id INTEGER REFERENCES source_items(id),
    error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS source_associations (
    id INTEGER PRIMARY KEY,
    origin_item_id INTEGER NOT NULL REFERENCES source_items(id),
    target_item_id INTEGER NOT NULL REFERENCES source_items(id),
    relation TEXT NOT NULL DEFAULT 'direct_source_recovery',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(origin_item_id, target_item_id)
);
CREATE INDEX IF NOT EXISTS idx_captures_item_provenance ON captures(item_id, provenance);
CREATE INDEX IF NOT EXISTS idx_source_associations_target_relation ON source_associations(target_item_id, relation);
CREATE INDEX IF NOT EXISTS idx_capture_batch_entries_batch_ordinal ON capture_batch_entries(batch_id, ordinal);
CREATE INDEX IF NOT EXISTS idx_takeaways_analysis_ordinal ON takeaways(analysis_id, ordinal);
CREATE INDEX IF NOT EXISTS idx_claims_analysis_id ON claims(analysis_id);
"""


_POST_FORM_RE = re.compile(
    r'(<form\b[^>]*\bmethod=["\']?post["\']?[^>]*>)(.*?)(</form>)',
    re.IGNORECASE | re.DOTALL,
)
_CSRF_INPUT_RE = re.compile(r'\bname=["\']?csrf_token["\']?', re.IGNORECASE)


def _inject_csrf_tokens(body, token):
    hidden = f'<input type="hidden" name="csrf_token" value="{html.escape(token, quote=True)}">'

    def _replace(match):
        opening, inner, closing = match.groups()
        if _CSRF_INPUT_RE.search(inner):
            return match.group(0)
        return opening + hidden + inner + closing

    return _POST_FORM_RE.sub(_replace, body)


def _waiting_item_status(connection, item_id):
    has_unanalyzed_version = connection.execute(
        "SELECT 1 FROM source_versions v "
        "WHERE v.item_id = ? "
        "AND v.id = (SELECT MAX(id) FROM source_versions WHERE item_id = v.item_id) "
        "AND NOT EXISTS (SELECT 1 FROM analyses a WHERE a.version_id = v.id)",
        (item_id,),
    ).fetchone() is not None
    return "waiting_for_inference" if has_unanalyzed_version else "captured"


def _apply_owner_retry_or_refresh(
    connection,
    job_id,
    item_id,
    *,
    refresh_requested=False,
    existing_refresh_requested=None,
    now=None,
):
    from . import activity

    job_id = int(job_id)
    item_id = int(item_id)
    latest_version = connection.execute(
        "SELECT provenance FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
        (item_id,),
    ).fetchone()
    if refresh_requested:
        effective_refresh_requested = True
    elif existing_refresh_requested is not None:
        effective_refresh_requested = bool(existing_refresh_requested)
    else:
        job_refresh = connection.execute(
            "SELECT refresh_requested FROM jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        effective_refresh_requested = bool(job_refresh and job_refresh[0])

    external_fetch_pending = (
        (effective_refresh_requested or latest_version is None)
        and (latest_version is None or latest_version[0] != "owner-supplied")
    )
    if external_fetch_pending:
        now_val = datetime.now(timezone.utc) if now is None else now
        retry_at = activity.observed_source_retry_at(connection, job_id, now_val)
    else:
        retry_at = None

    if retry_at is not None:
        if refresh_requested:
            connection.execute(
                "UPDATE jobs SET status = 'retry_at', retry_at = ?, refresh_requested = 1 WHERE id = ?",
                (retry_at, job_id),
            )
        else:
            connection.execute(
                "UPDATE jobs SET status = 'retry_at', retry_at = ? WHERE id = ?",
                (retry_at, job_id),
            )
        connection.execute(
            "UPDATE source_items SET status = 'retry_at' WHERE id = ?",
            (item_id,),
        )
    else:
        if refresh_requested:
            connection.execute(
                "UPDATE jobs SET status = 'waiting', retry_at = NULL, last_error = NULL, refresh_requested = 1 WHERE id = ?",
                (job_id,),
            )
            item_status = "captured"
        else:
            connection.execute(
                "UPDATE jobs SET status = 'waiting', retry_at = NULL, last_error = NULL WHERE id = ?",
                (job_id,),
            )
            item_status = _waiting_item_status(connection, item_id)
        connection.execute(
            "UPDATE source_items SET status = ? WHERE id = ?",
            (item_status, item_id),
        )
    return retry_at


def canonical_url(value):
    if (
        not value
        or len(value) > 2048
        or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ValueError("Enter a public HTTP or HTTPS URL (up to 2048 characters).")
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except ValueError as error:
        raise ValueError("Enter a valid public URL.") from error
    if port == 0:
        raise ValueError("Enter a valid public URL.")
    if parts.scheme.lower() not in ("http", "https") or not host or parts.username or parts.password:
        raise ValueError("Enter a public HTTP or HTTPS URL without credentials.")
    host = host.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise ValueError("Enter a public URL.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or any(not part for part in host.split(".")):
            raise ValueError("Enter a public URL.") from None
    else:
        from .public_fetch import is_public_ip

        if not is_public_ip(host):
            raise ValueError("Enter a public URL.")
    default_port = 80 if parts.scheme.lower() == "http" else 443
    authority = host if port in (None, default_port) else f"{host}:{port}"
    if ":" in host:
        authority = f"[{host}]" if port in (None, default_port) else f"[{host}]:{port}"
    return urlunsplit((parts.scheme.lower(), authority, parts.path or "/", parts.query, ""))


def connect(database):
    connection = sqlite3.connect(database, timeout=10)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize(database):
    database.parent.mkdir(parents=True, exist_ok=True)
    with connect(database) as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(SCHEMA + review.SCHEMA + discovery.SCHEMA + kev.SCHEMA)
        from . import runtime, activity, social
        runtime.initialize(connection)
        activity.initialize(connection)
        social.initialize(connection)
        if connection.in_transaction:
            connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        try:
            version_columns = {row[1] for row in connection.execute("PRAGMA table_info(source_versions)")}
            if "coverage" not in version_columns:
                connection.execute("ALTER TABLE source_versions ADD COLUMN coverage TEXT NOT NULL DEFAULT 'excerpt'")
                connection.execute("UPDATE source_versions SET coverage='abstract-only' WHERE extraction_version='arxiv-abstract-v1'")
            if "content_fingerprint" not in version_columns:
                connection.execute("ALTER TABLE source_versions ADD COLUMN content_fingerprint TEXT")
                connection.execute("UPDATE source_versions SET content_fingerprint=fingerprint")
            if "provenance" not in version_columns:
                connection.execute("ALTER TABLE source_versions ADD COLUMN provenance TEXT NOT NULL DEFAULT 'fetched'")
            analysis_columns = {row[1] for row in connection.execute("PRAGMA table_info(analyses)")}
            if "explanation_depth" not in analysis_columns:
                connection.execute("ALTER TABLE analyses ADD COLUMN explanation_depth TEXT")
            review_columns = {row[1] for row in connection.execute("PRAGMA table_info(review_decisions)")}
            if "citations" not in review_columns:
                connection.execute("ALTER TABLE review_decisions ADD COLUMN citations TEXT NOT NULL DEFAULT '[]'")
            columns = {row[1] for row in connection.execute("PRAGMA table_info(jobs)")}
            for name, declaration in {"priority": "INTEGER NOT NULL DEFAULT 0", "attempts": "INTEGER NOT NULL DEFAULT 0",
                                      "retry_at": "TEXT", "claim_token": "TEXT", "refresh_requested": "INTEGER NOT NULL DEFAULT 0"}.items():
                if name not in columns:
                    connection.execute(f"ALTER TABLE jobs ADD COLUMN {name} {declaration}")
            if "lease_until" not in columns:
                connection.execute("ALTER TABLE jobs ADD COLUMN lease_until TEXT")
            if "last_error" not in columns:
                connection.execute("ALTER TABLE jobs ADD COLUMN last_error TEXT")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status_lease ON jobs(status, lease_until)")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_claim_token ON jobs(claim_token) WHERE claim_token IS NOT NULL"
            )
            connection.commit()
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise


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
            "INSERT OR IGNORE INTO jobs (item_id, created_at) VALUES (?, ?)", (item_id, now)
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
            "INSERT OR IGNORE INTO jobs (item_id, created_at) VALUES (?, ?)",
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
    return target_item_id


def select_social_source(database, item_id, *, selected_url="", mode="link", note=""):
    from . import social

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
            latest = connection.execute(
                "SELECT id, content_fingerprint, coverage FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
                (item_id,),
            ).fetchone()
            if latest and (latest[1], latest[2]) == (fingerprint, coverage):
                version_id = latest[0]
            else:
                version_id = source_versions.append_version(
                    connection, item_id, previous_version_id=latest[0] if latest else None,
                    content_fingerprint=fingerprint, title=title, publisher=publisher, published_at=None,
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
                "INSERT INTO jobs (item_id, status, created_at) VALUES (?, ?, ?) "
                "ON CONFLICT(item_id) DO UPDATE SET status = ?, lease_until = NULL, claim_token = NULL, "
                "retry_at = NULL, last_error = NULL, refresh_requested = 0",
                (item_id, new_job_status, now, new_job_status),
            )
            connection.execute("UPDATE source_items SET status = ? WHERE id = ?", (new_item_status, item_id))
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
        latest = connection.execute(
            "SELECT id, content_fingerprint, coverage, provenance, title, publisher "
            "FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
            (item_id,),
        ).fetchone()
        if latest and (latest[1], latest[2], latest[3], latest[4], latest[5]) == (
            fingerprint,
            coverage,
            "owner-supplied",
            resolved_title,
            publisher,
        ):
            version_id = latest[0]
        else:
            version_id = source_versions.append_version(
                connection, item_id, previous_version_id=latest[0] if latest else None,
                content_fingerprint=fingerprint, title=resolved_title, publisher=publisher, published_at=None,
                observed_at=now, extraction_version="owner-supplied-v1", coverage=coverage,
                provenance="owner-supplied", passages=passages,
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
                    "refresh_requested = 0, lease_until = NULL, claim_token = NULL WHERE item_id = ?",
                    (item_id,),
                )
            else:
                connection.execute(
                    "INSERT INTO jobs (item_id, status, created_at) VALUES (?, 'proposed', ?)",
                    (item_id, now),
                )
            connection.execute("UPDATE source_items SET status = 'proposed' WHERE id = ?", (item_id,))
        else:
            if existing_job:
                connection.execute(
                    "UPDATE jobs SET status = 'waiting', last_error = NULL, retry_at = NULL, "
                    "refresh_requested = 0, lease_until = NULL, claim_token = NULL WHERE item_id = ?",
                    (item_id,),
                )
            else:
                connection.execute(
                    "INSERT INTO jobs (item_id, status, created_at) VALUES (?, 'waiting', ?)",
                    (item_id, now),
                )
            connection.execute("UPDATE source_items SET status = 'waiting_for_inference' WHERE id = ?", (item_id,))
        connection.execute(
            "UPDATE social_post_contexts SET resolution_state = 'standalone_post', candidates_json = '[]' "
            "WHERE item_id = ? AND resolution_state = 'needs_selection'",
            (item_id,),
        )
    return item_id


def page(title, body, active=''):
    from .workspace import page as workspace_page
    return workspace_page(title, body, active)


class CaptureHandler(BaseHTTPRequestHandler):
    def authenticated(self):
        header = self.headers.get("Authorization", "")
        try:
            scheme, encoded = header.split(" ", 1)
            decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
            username, password = decoded.split(":", 1)
        except (ValueError, UnicodeError):
            password = ""
            scheme = ""
            username = ""
        if (
            scheme.lower() == "basic"
            and username == "owner"
            and hmac.compare_digest(password.encode("utf-8"), self.server.password.encode("utf-8"))
        ):
            return True
        self.respond(401, page("Sign in", "<p>Sign in as owner to view your private inbox.</p>"), {"WWW-Authenticate": 'Basic realm="Holocron"'})
        return False

    def respond(self, status, body, extra=None):
        csrf_token = getattr(self.server, "csrf_token", None)
        if body and csrf_token:
            body = _inject_csrf_tokens(body, csrf_token)
        content = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if not self.authenticated():
            return
        from . import workspace, reader_ui, runtime
        if urlsplit(self.path).path == "/settings":
            with connect(self.server.database) as connection:
                body = runtime.render(connection, self.server.credentials, getattr(self.server, "supervisor", None))
            self.respond(200, page("Settings", body))
            return
        with connect(self.server.database) as connection:
            rendered = workspace.render(connection, self.path) or reader_ui.render(connection, self.path)
        if rendered is not None:
            headers = None
            item_route = re.fullmatch(r"/items/(\d+)", urlsplit(self.path).path)
            if item_route:
                with connect(self.server.database) as connection:
                    job = connection.execute("SELECT status FROM jobs WHERE item_id=?", (item_route[1],)).fetchone()
                    enabled = runtime.settings(connection)["analysis_enabled"]
                if enabled and job and job[0] in ("waiting", "running"):
                    headers = {"Refresh": "5"}
            route = urlsplit(self.path).path
            active = ('/review' if route.startswith(('/proposals/', '/review')) else
                      '/library' if route.startswith(('/pages/', '/library', '/search')) else
                      '/inbox' if route.startswith(('/items/', '/analyses/')) else
                      '/sources' if route.startswith('/sources/') else
                      '/' if route.startswith('/topics') else '')
            self.respond(200, page(*rendered, active=active), headers)
            return
        from . import activity
        with connect(self.server.database) as connection:
            activity_page = activity.render(connection, self.path)
        if activity_page is not None:
            self.respond(200, page(*activity_page, active="/backlog"))

            return
        with connect(self.server.database) as connection:
            review_body = discovery.render(connection, self.path)
            kev_body = kev.render(connection, self.path)
            if kev_body is not None:
                review_body = (review_body or "") + kev_body
            if review_body is None:
                review_body = review.render(connection, self.path)
        if review_body is not None:
            self.respond(200, page("Sources", review_body, active="/sources"))
            return
        self.respond(404, page("Not found", "<p>Page not found.</p>"))

    def do_POST(self):
        if not self.authenticated():
            return
        control = re.fullmatch(r"/jobs/(\d+)/(priority|retry|process-now)", self.path)
        review_post = self.path.startswith("/proposals/") and self.path.endswith("/review") and self.path.split("/")[2].isdigit()
        refresh_post = self.path.startswith("/items/") and self.path.endswith("/refresh") and self.path.split("/")[2].isdigit()
        promote_post = re.fullmatch(r"/items/(\d+)/promote", self.path)
        recover_link_post = re.fullmatch(r"/items/(\d+)/recover/link", self.path)
        recover_text_post = re.fullmatch(r"/items/(\d+)/recover/text", self.path)
        select_source_post = re.fullmatch(r"/items/(\d+)/select-source", self.path)
        capture_text_post = self.path == "/capture/text"
        if self.path != "/capture" and not review_post and not refresh_post and not control and self.path not in ("/sources/register", "/sources/arxiv", "/sources/kev/register", "/settings") and not promote_post and not recover_link_post and not recover_text_post and not select_source_post and not capture_text_post:
            self.respond(404, page("Not found", "<p>Page not found.</p>"))
            return
        forwarded_proto = self.headers.get("X-Forwarded-Proto", "").split(",", 1)[0].strip().lower()
        expected_scheme = "https" if isinstance(self.connection, ssl.SSLSocket) or forwarded_proto == "https" else "http"
        host = (self.headers.get("Host") or "").strip()
        if not host or any(char in host for char in " \t\r\n/@"):
            self.respond(403, page("Forbidden", "<p>Cross-site capture rejected.</p>"))
            return
        expected_origin = f"{expected_scheme}://{host.lower()}"
        sec_fetch_site = self.headers.get("Sec-Fetch-Site")
        if sec_fetch_site is not None and sec_fetch_site.strip().lower() != "same-origin":
            self.respond(403, page("Forbidden", "<p>Cross-site capture rejected.</p>"))
            return
        origin = self.headers.get("Origin")
        if origin is not None:
            if origin.strip().lower() != expected_origin:
                self.respond(403, page("Forbidden", "<p>Cross-site capture rejected.</p>"))
                return
        else:
            referer = self.headers.get("Referer")
            if not referer:
                self.respond(403, page("Forbidden", "<p>Cross-site capture rejected.</p>"))
                return
            try:
                ref_parts = urlsplit(referer.strip())
            except ValueError:
                self.respond(403, page("Forbidden", "<p>Cross-site capture rejected.</p>"))
                return
            if (
                ref_parts.scheme.lower() != expected_scheme
                or ref_parts.netloc.lower() != host.lower()
                or ref_parts.username is not None
                or ref_parts.password is not None
            ):
                self.respond(403, page("Forbidden", "<p>Cross-site capture rejected.</p>"))
                return
        if self.headers.get("Content-Type", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
            self.respond(415, page("Unsupported form", "<p>Submit the capture form.</p>"))
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            # Each Unicode character can require four UTF-8 bytes, each escaped
            # as %XX. Include every bounded text-form field plus keys/separators.
            text_form_max = 12 * (40_000 + 4096 + 300 + 200 + 2048) + 1024
            max_size = text_form_max if (capture_text_post or recover_text_post) else 65536
            if size < 0 or size > max_size:
                raise ValueError("Form is too large.")
            raw_body = self.rfile.read(size).decode("utf-8")
            fields = parse_qs(raw_body, keep_blank_values=True, strict_parsing=True) if raw_body else {}
            expected_csrf = getattr(self.server, "csrf_token", None)
            csrf_values = fields.pop("csrf_token", None)
            if (
                not expected_csrf
                or not csrf_values
                or len(csrf_values) != 1
                or not hmac.compare_digest(csrf_values[0].encode("utf-8"), expected_csrf.encode("utf-8"))
            ):
                self.respond(403, page("Forbidden", "<p>Cross-site or missing CSRF token rejected.</p>"))
                return
            if self.path == "/settings":
                from . import runtime
                if any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit each setting once.")
                with connect(self.server.database) as connection:
                    runtime.save(connection, {key: values[0] for key, values in fields.items()}, self.server.credentials)
                self.respond(303, "", {"Location": "/settings"})
                return
            with connect(self.server.database) as connection:
                location = discovery.post(connection, self.path, fields) or kev.post(connection, self.path, fields)
            if location:
                self.respond(303, "", {"Location": location})
                return
            if capture_text_post or recover_text_post:
                allowed_fields = {"title", "attribution", "coverage", "source_text", "note"} | ({"url"} if capture_text_post else set())
                if set(fields) - allowed_fields or any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit each pasted source text field once.")
                if "source_text" not in fields or "coverage" not in fields:
                    raise ValueError("Provide both pasted source text and an explicit coverage label.")
                target_id = supply_source_text(
                    self.server.database,
                    item_id=int(recover_text_post[1]) if recover_text_post else None,
                    title=fields.get("title", [""])[0],
                    attribution=fields.get("attribution", [""])[0],
                    url=fields.get("url", [""])[0] if capture_text_post else "",
                    coverage=fields["coverage"][0].strip(),
                    source_text=fields["source_text"][0],
                    note=fields.get("note", [""])[0],
                )
                self.respond(303, "", {"Location": f"/items/{target_id}"})
                return
            if select_source_post:
                if set(fields) - {"url", "mode", "note"} or any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Choose one candidate source link or standalone mode and one optional note.")
                mode = fields.get("mode", ["link"])[0].strip() or "link"
                selected_url = fields.get("url", [""])[0].strip()
                if mode == "link" and not selected_url:
                    raise ValueError("Select one of the candidate source links.")
                target_id = select_social_source(
                    self.server.database,
                    int(select_source_post[1]),
                    selected_url=selected_url,
                    mode=mode,
                    note=fields.get("note", [""])[0],
                )
                self.respond(303, "", {"Location": f"/items/{target_id}"})
                return
            if recover_link_post:
                if set(fields) - {"url", "note"} or len(fields.get("url", [])) != 1 or len(fields.get("note", [""])) != 1:
                    raise ValueError("Enter one direct source URL and one optional note.")
                target_id = recover_direct_link(
                    self.server.database,
                    int(recover_link_post[1]),
                    fields["url"][0].strip(),
                    fields.get("note", [""])[0],
                )
                self.respond(303, "", {"Location": f"/items/{target_id}"})
                return
            if promote_post:
                if fields:
                    raise ValueError("Promotion accepts no fields.")
                item_id = int(promote_post[1])
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if not connection.execute("SELECT 1 FROM discoveries WHERE item_id=?", (item_id,)).fetchone():
                        raise ValueError("Discovered source item not found.")
                    if source_links.is_resolved(connection, item_id):
                        raise ValueError("This capture is already linked to a direct source item; analyze the linked source instead.")
                    now = datetime.now(timezone.utc).isoformat()
                    connection.execute("INSERT OR IGNORE INTO jobs (item_id,created_at) VALUES (?,?)", (item_id,now))
                    connection.execute("UPDATE jobs SET status='waiting' WHERE item_id=? AND status='proposed' AND EXISTS (SELECT 1 FROM source_versions v WHERE v.item_id=? AND v.id=(SELECT MAX(id) FROM source_versions WHERE item_id=v.item_id) AND NOT EXISTS (SELECT 1 FROM analyses a WHERE a.version_id=v.id))", (item_id,item_id))
                    connection.execute(
                        "UPDATE source_items SET status=? WHERE id=? AND EXISTS (SELECT 1 FROM jobs WHERE item_id=? AND status='waiting')",
                        (_waiting_item_status(connection, item_id), item_id, item_id),
                    )
                self.respond(303, "", {"Location": f"/items/{item_id}"})
                return
            if control:
                raw_job_id, action = control.groups()
                job_id = int(raw_job_id)
                if action == "process-now":
                    if fields:
                        raise ValueError("Process now accepts no fields.")
                    with connect(self.server.database) as connection:
                        connection.execute("BEGIN IMMEDIATE")
                        job = connection.execute("SELECT item_id, status FROM jobs WHERE id=?", (job_id,)).fetchone()
                        if not job or job[1] in ('running', 'proposed', 'resolved') or source_links.is_resolved(connection, job[0]):
                            raise ValueError("Select queued work; running, completed, or resolved work cannot be requested now.")
                        connection.execute("INSERT OR IGNORE INTO process_now(job_id) VALUES (?)", (job_id,))
                    self.respond(303, "", {"Location": "/processing"})
                    return
                if action == "priority":
                    if set(fields) != {"priority"} or len(fields["priority"]) != 1:
                        raise ValueError("Enter one priority.")
                    priority = int(fields["priority"][0])
                    if not -100 <= priority <= 100:
                        raise ValueError("Priority must be between -100 and 100.")
                elif fields:
                    raise ValueError("Retry accepts no fields.")
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    job = connection.execute(
                        "SELECT item_id, status, refresh_requested FROM jobs WHERE id = ?",
                        (job_id,),
                    ).fetchone()
                    if not job:
                        raise ValueError("Job not found.")
                    if action == "priority":
                        connection.execute("UPDATE jobs SET priority = ? WHERE id = ?", (priority, job_id))
                    elif job[1] not in ("running", "proposed", "resolved") and not source_links.is_resolved(connection, job[0]):
                        # Unknown reset/auth pauses require an explicit owner retry; a known reset cannot be bypassed.
                        connection.execute("DELETE FROM provider_auth_pause")
                        connection.execute("DELETE FROM provider_pause WHERE retry_at IS NULL")
                        connection.execute("DELETE FROM automatic_failures WHERE job_id=?", (job_id,))
                        # Only the latest valid attempt may impose a publisher wait;
                        # owner retry can clear our default transient-failure delay.
                        _apply_owner_retry_or_refresh(
                            connection,
                            job_id,
                            job[0],
                            refresh_requested=False,
                            existing_refresh_requested=bool(job[2]),
                        )
                self.respond(303, "", {"Location": "/backlog"})
                return
            if review_post or refresh_post:
                if any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit each field once.")
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if review_post:
                        if any(k not in {"decision", "topic", "body", "acknowledge"} and not (k.startswith("claim_") and k[6:].isdigit()) for k in fields):
                            raise ValueError("Unknown review field.")
                        location = review.decide(connection, int(self.path.split("/")[2]), {k: v[0] for k,v in fields.items()})
                    else:
                        item_id = int(self.path.split("/")[2])
                        job = connection.execute("SELECT status, id FROM jobs WHERE item_id=?", (item_id,)).fetchone()
                        if not job or job[0] in ("running", "resolved") or source_links.is_resolved(connection, item_id):
                            raise ValueError("Source does not exist, is currently processing, or is already resolved to another source.")
                        latest_prov = connection.execute(
                            "SELECT provenance FROM source_versions WHERE item_id=? ORDER BY id DESC LIMIT 1",
                            (item_id,),
                        ).fetchone()
                        orig = connection.execute("SELECT original_url FROM source_items WHERE id=?", (item_id,)).fetchone()
                        if (latest_prov and latest_prov[0] == "owner-supplied") or not (orig and orig[0].startswith(("http://", "https://"))):
                            raise ValueError("Owner-supplied source text cannot be refreshed from an external URL; submit updated pasted text or link a direct source URL instead.")
                        _apply_owner_retry_or_refresh(connection, job[1], item_id, refresh_requested=True)
                        location = f"/items/{item_id}"
                self.respond(303, "", {"Location": location})
                return
            if set(fields) - {"url", "note"} or len(fields.get("url", [])) != 1 or len(fields.get("note", [""])) != 1:
                raise ValueError("Enter one URL or batch of URLs and one optional note.")
            note = fields.get("note", [""])[0]
            lines = [line.strip() for line in fields["url"][0].splitlines() if line.strip()]
            if not lines:
                raise ValueError("Enter a public HTTP or HTTPS URL (up to 2048 characters).")
            if len(lines) == 1:
                item_id = capture(self.server.database, lines[0], note)
                location = f"/items/{item_id}"
            else:
                batch_id = capture_batch(self.server.database, lines, note)
                location = f"/inbox?batch={batch_id}"
        except (ValueError, UnicodeError) as error:
            if self.path == "/settings":
                from . import runtime
                with connect(self.server.database) as connection:
                    body = runtime.render(connection, self.server.credentials, getattr(self.server, "supervisor", None))
                self.respond(400, page("Settings", f'<p class="error" role="alert">{html.escape(str(error))}</p>' + body))
                return
            self.respond(400, page("Invalid capture", f'<p>{html.escape(str(error))}</p><p><a href="/">Back to inbox</a></p>'))
            return
        self.respond(303, "", {"Location": location})


def create_server(host, port, database, password, *, credentials=Path("data/chatgpt-auth.json")):
    if not password:
        raise ValueError("Set a nonempty owner password.")
    database = Path(database)
    initialize(database)
    server = ThreadingHTTPServer((host, port), CaptureHandler)
    server.database = database
    server.password = password
    server.credentials = Path(credentials)
    server.csrf_secret = os.urandom(32)
    server.csrf_token = hmac.new(server.csrf_secret, b"holocron-csrf-v1", hashlib.sha256).hexdigest()
    return server


def main():
    parser = argparse.ArgumentParser(description="Run the private Holocron capture inbox")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--database", type=Path, default=Path("data/holocron.sqlite3"))
    parser.add_argument("--credentials", type=Path, default=Path("data/chatgpt-auth.json"))
    args = parser.parse_args()
    password = os.environ.get("HOLOCRON_PASSWORD")
    if not password:
        parser.error("set HOLOCRON_PASSWORD before starting")
    from .runtime import Supervisor
    with create_server(args.host, args.port, args.database, password, credentials=args.credentials) as server:
        server.supervisor = Supervisor(args.database, args.credentials)
        server.supervisor.start()
        print(f"Holocron listening on http://{args.host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.supervisor.stop()


if __name__ == "__main__":
    main()

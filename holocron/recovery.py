"""Durable guided manual recovery drafts, failure explanations, review plans, and commit."""

from datetime import datetime, timezone
import hashlib
import re
import sqlite3
import uuid

from urllib.parse import urlsplit

from . import acquisition_policy, social, source_links, source_versions
from .db import connect
from .redaction import redact_text
from .urls import canonical_url

VALID_COVERAGES = ("full", "excerpt", "abstract-only")
MAX_URL_LENGTH = 2048
MAX_TITLE_LENGTH = 300
MAX_ATTRIBUTION_LENGTH = 200
MAX_SOURCE_TEXT_LENGTH = 40_000
MIN_SOURCE_TEXT_LENGTH = 20
MAX_NOTE_LENGTH = 4096
MAX_TOKEN_LENGTH = 128


class StaleDraftError(ValueError):
    """Raised when a delayed draft write is older than the server's current draft revision."""

    def __init__(self, message, *, current_revision):
        super().__init__(message)
        self.current_revision = current_revision

_STAGE_PREFIXES = (
    ("Publisher robots.txt:", "Publisher robots.txt"),
    ("Article fetch:", "Article fetch"),
)
_HTTP_CODE_RE = re.compile(r"\bHTTP(?:\s+Error)?\s+(\d{3})\b", re.IGNORECASE)
_SINGLE_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)
_UNSET = object()


def parse_smart_input(raw_text):
    """Auto-detect single URL, URL + pasted text, or text-only from one smart input."""
    if not isinstance(raw_text, str):
        return {"kind": "empty", "target_url": "", "source_text": ""}
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    first_idx = None
    for idx, line in enumerate(lines):
        if line.strip():
            first_idx = idx
            break
    if first_idx is None:
        return {"kind": "empty", "target_url": "", "source_text": ""}
    first = lines[first_idx].strip()
    rest = "\n".join(lines[first_idx + 1:]).strip()
    if _SINGLE_URL_RE.match(first):
        if not rest:
            return {"kind": "url", "target_url": first, "source_text": ""}
        return {"kind": "url_and_text", "target_url": first, "source_text": rest}
    return {"kind": "text", "target_url": "", "source_text": normalized.strip()}


def compose_smart_input(target_url, source_text):
    """Compose target URL and pasted source text back into one smart input string."""
    url = (target_url or "").strip()
    text = (source_text or "").strip()
    if url and text:
        return f"{url}\n{text}"
    return url or text


def _plain_host_label(url):
    if not url or not isinstance(url, str):
        return "This site"
    try:
        host = (urlsplit(url).hostname or "").strip().lower().rstrip(".")
    except ValueError:
        return "This site"
    if not host:
        return "This site"
    if host == "lnkd.in" or host == "linkedin.com" or host.endswith(".linkedin.com"):
        return "LinkedIn"
    if host == "x.com" or host.endswith(".x.com") or host == "twitter.com" or host.endswith(".twitter.com"):
        return "X"
    if host.startswith("www."):
        host = host[4:]
    return host or "This site"


def _plain_failure_summary(
    *,
    original_url,
    stage,
    category,
    detail,
    host_approval,
    is_acquisition_failure,
    needs_selection=False,
):
    """Return one crisp plain-English sentence explaining why acquisition stopped."""
    host_label = _plain_host_label(original_url)
    if category == "Already resolved":
        return "This capture is already linked to its direct source."
    if needs_selection and not is_acquisition_failure:
        return f"This {host_label} post mentions several links, so pick the one you want to read."
    if not is_acquisition_failure:
        if category == "Social post discovery":
            return f"Open this {host_label} post to grab the direct article link or copy the post text."
        return "Paste a direct article URL or the source text below whenever you want to replace or supply it manually."

    lowered = (detail or "").lower()
    if host_approval is not None:
        host = host_approval["host"]
        code = host_approval.get("reason_code", "")
        if code == "plain_http":
            return f"{host} uses plain HTTP, so approve this exact host before Holocron fetches it."
        if code == "public_ip_literal":
            return f"{host} is a direct public IP address, so approve this exact host before Holocron fetches it."
        if code == "internationalized_host":
            return f"{host} is an internationalized hostname, so approve this exact host before Holocron fetches it."
        if code == "non_standard_port":
            return f"{host} uses a non-standard port, so approve this exact host before Holocron fetches it."
        if code == "auto_approve_disabled":
            return f"Auto-approval for personal links is off, so approve {host} before Holocron fetches it."
        if code == "discovery_host_not_approved":
            return f"{host} comes from scheduled discovery, so add it to approved publisher hosts in Settings first."
        if code == "restricted_host_not_approved":
            return f"{host} is still under previous host restrictions, so approve it in Settings or retry this item first."
        return f"{host} needs explicit approval before Holocron can fetch it."

    if category == "Robots disallow":
        return f"{host_label}'s robots.txt blocks automated fetching, so open it in your browser and paste the link or text."

    if category == "Authentication or access denied":
        return f"{host_label} requires sign-in or blocks automated access, so Holocron couldn't read this page automatically."

    if category == "Host approval or access policy":
        if "private address" in lowered:
            return "Holocron stopped this fetch for safety because it pointed to a private or local address."
        if "port is not allowed" in lowered:
            return "Holocron stopped this fetch because that network port is not allowed."
        if "downgrade from https to http" in lowered:
            return "Holocron stopped this fetch because a redirect tried to downgrade HTTPS to plain HTTP."
        return f"Holocron's host safety policy stopped fetching from {host_label}."

    if category == "Oversized or unsupported content":
        if "exceeds the configured size limit" in lowered:
            return f"This page from {host_label} is too large to fetch automatically."
        if "must be an html page" in lowered or ".pdf" in lowered:
            return f"This link on {host_label} isn't a supported HTML page, so paste the text or a direct HTML link instead."
        if "too little extractable text" in lowered or "no source text was extracted" in lowered:
            return f"Holocron couldn't extract enough readable text from {host_label}, so paste the text you want kept."
        return f"Holocron couldn't read this unsupported content from {host_label}."

    if category == "Source unavailable or transport failure":
        http_match = _HTTP_CODE_RE.search(detail or "")
        http_code = int(http_match.group(1)) if http_match else None
        if http_code == 429 or "rate limit" in lowered:
            return f"{host_label} is rate-limiting automated requests right now, so wait for a retry or paste the text."
        if http_code in (404, 410):
            return f"{host_label} returned HTTP {http_code} and couldn't find this page."
        if http_code is not None and http_code >= 500:
            return f"{host_label} returned a temporary server error (HTTP {http_code}), so retry later or paste the text."
        if "time budget" in lowered or "timeout" in lowered or http_code == 408:
            return f"Fetching from {host_label} timed out before finishing, so retry later or paste the text."
        if "hostname could not be resolved" in lowered:
            return f"Holocron couldn't find the address for {host_label}, so check the link or paste the text."
        if "ssl" in lowered or "tls" in lowered or "certificate" in lowered:
            return f"Holocron couldn't verify a secure connection to {host_label}."
        return f"{host_label} couldn't be reached right now, so retry later or paste the link or text."

    return f"Holocron couldn't automatically read this page from {host_label}, so paste the direct link or text below."


def _normalize_text(source_text):
    if not isinstance(source_text, str):
        raise ValueError("Enter source text to retain and analyze.")
    passages = [
        part.strip()
        for part in source_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if part.strip()
    ]
    normalized = "\n".join(passages)
    if len(passages) > 80:
        passages = passages[:79] + ["\n".join(passages[79:])]
    return normalized, passages


def _latest_attempt(connection, item_id):
    try:
        return connection.execute(
            "SELECT task_type, stage, status, outcome FROM processing_attempts "
            "WHERE item_id = ? ORDER BY id DESC LIMIT 1",
            (item_id,),
        ).fetchone()
    except sqlite3.OperationalError:
        return None


def explain_acquisition_failure(
    connection,
    item_id,
    *,
    item_row=None,
    job_row=None,
    resolved_override=_UNSET,
    host_approval_override=_UNSET,
    attempt_override=_UNSET,
    has_version_override=_UNSET,
    needs_selection=False,
):
    """Classify the actual failed acquisition stage and actionable recovery guidance."""
    if item_row is None:
        item_row = connection.execute(
            "SELECT original_url, status FROM source_items WHERE id = ?",
            (item_id,),
        ).fetchone()
    if item_row is None:
        return None
    original_url, item_status = item_row[0], item_row[1]
    blocked_host = None
    blocked_host_reason = None
    blocked_host_approvable = False
    acquisition_scope = None
    if job_row is None:
        try:
            job_row = connection.execute(
                "SELECT status, last_error, retry_at, blocked_host, blocked_host_reason, "
                "blocked_host_approvable, acquisition_scope FROM jobs WHERE item_id = ?",
                (item_id,),
            ).fetchone()
        except sqlite3.OperationalError:
            job_row = connection.execute(
                "SELECT status, last_error, retry_at FROM jobs WHERE item_id = ?",
                (item_id,),
            ).fetchone()
    elif (
        host_approval_override is _UNSET
        and len(job_row) == 3
        and job_row[0] == "needs_owner_action"
    ):
        try:
            extra = connection.execute(
                "SELECT blocked_host, blocked_host_reason, blocked_host_approvable, acquisition_scope "
                "FROM jobs WHERE item_id = ?",
                (item_id,),
            ).fetchone()
        except sqlite3.OperationalError:
            extra = None
        if extra:
            blocked_host, blocked_host_reason, blocked_host_approvable, acquisition_scope = (
                extra[0], extra[1], bool(extra[2]), extra[3]
            )
    job_status = job_row[0] if job_row else None
    raw_error = job_row[1] if job_row else ""
    retry_at = job_row[2] if job_row else None
    if job_row and len(job_row) >= 7:
        blocked_host, blocked_host_reason, blocked_host_approvable, acquisition_scope = (
            job_row[3], job_row[4], bool(job_row[5]), job_row[6]
        )
    if host_approval_override is not _UNSET:
        host_approval = host_approval_override
    else:
        host_approval = (
            acquisition_policy.describe_host_block(
                host=blocked_host,
                reason_code=blocked_host_reason,
                approvable=blocked_host_approvable,
                scope=acquisition_scope,
            )
            if job_status == "needs_owner_action" and blocked_host
            else None
        )

    resolved = source_links.is_resolved(connection, item_id) if resolved_override is _UNSET else resolved_override
    if item_status == "resolved" or job_status == "resolved" or resolved:
        return {
            "is_acquisition_failure": False,
            "stage": "Resolved",
            "category": "Already resolved",
            "detail": "",
            "action_summary": "This capture is already linked to a direct source item.",
            "plain_summary": _plain_failure_summary(
                original_url=original_url,
                stage="Resolved",
                category="Already resolved",
                detail="",
                host_approval=None,
                is_acquisition_failure=False,
            ),
            "retry_at": None,
            "host_approval": None,
        }

    attempt = _latest_attempt(connection, item_id) if attempt_override is _UNSET else attempt_override
    if has_version_override is _UNSET:
        has_version = connection.execute(
            "SELECT 1 FROM source_versions WHERE item_id = ? LIMIT 1",
            (item_id,),
        ).fetchone() is not None
    else:
        has_version = bool(has_version_override)

    detail = redact_text(raw_error or "", max_len=500) or ""
    if not detail and attempt and attempt[3] and attempt[2] in ("needs_owner_action", "retry_at"):
        detail = redact_text(attempt[3], max_len=500) or ""

    is_blocked = item_status in ("needs_owner_action", "retry_at") or job_status in ("needs_owner_action", "retry_at")
    is_inference_failure = False
    if attempt and attempt[0] == "source_analysis":
        is_inference_failure = True
    elif attempt and attempt[1] in ("inference", "authenticate"):
        is_inference_failure = True
    elif has_version and detail.startswith(("Provider HTTP", "Provider pause", "Automatic retry limit")):
        is_inference_failure = True

    is_acquisition_failure = bool(is_blocked and not is_inference_failure)

    if not is_acquisition_failure:
        if social.is_social_host(original_url) and not has_version:
            return {
                "is_acquisition_failure": False,
                "stage": "Source acquisition",
                "category": "Social post discovery",
                "detail": detail,
                "action_summary": (
                    "Open the original social post in your browser to find the intended article or paper "
                    "(including links in comments) or copy the post text you want retained."
                ),
                "plain_summary": _plain_failure_summary(
                    original_url=original_url,
                    stage="Source acquisition",
                    category="Social post discovery",
                    detail=detail,
                    host_approval=None,
                    is_acquisition_failure=False,
                    needs_selection=needs_selection,
                ),
                "retry_at": retry_at,
                "host_approval": None,
            }
        return {
            "is_acquisition_failure": False,
            "stage": "Manual recovery",
            "category": "Optional manual recovery",
            "detail": detail,
            "action_summary": (
                "You can link a direct source URL or paste source text here whenever you want to supply "
                "or replace source material manually."
            ),
            "plain_summary": _plain_failure_summary(
                original_url=original_url,
                stage="Manual recovery",
                category="Optional manual recovery",
                detail=detail,
                host_approval=None,
                is_acquisition_failure=False,
                needs_selection=needs_selection,
            ),
            "retry_at": retry_at,
            "host_approval": None,
        }

    # Determine actual failed stage from recorded stage prefix or error semantics.
    stage = "Source acquisition"
    lowered = detail.lower()
    if host_approval is not None:
        stage = "Source access policy"
    else:
        for prefix, label in _STAGE_PREFIXES:
            if detail.startswith(prefix):
                stage = label
                break
        else:
            if any(
                phrase in lowered
                for phrase in (
                    "approve this publisher host",
                    "host approval required for",
                    "holocron_allowed_hosts",
                    "private address",
                    "port is not allowed",
                    "downgrade from https to http",
                )
            ):
                stage = "Source access policy"
            elif any(
                phrase in lowered
                for phrase in ("too little extractable text", "no source text was extracted")
            ):
                stage = "Content extraction"
            elif "robots.txt" in lowered or "robots rules" in lowered:
                stage = "Publisher robots.txt"
            elif original_url.startswith(("http://", "https://")):
                stage = "Article fetch"

    http_match = _HTTP_CODE_RE.search(detail)
    http_code = int(http_match.group(1)) if http_match else None

    if host_approval is not None:
        category = "Host approval or access policy"
        action_summary = (
            f"{host_approval['host']}: {host_approval['reason']} {host_approval['retention_notice']}"
        )
    elif "robots rules disallow" in lowered or (stage == "Publisher robots.txt" and "disallow" in lowered):
        category = "Robots disallow"
        action_summary = (
            "The publisher's robots.txt explicitly disallows automated fetching for this URL. "
            "Holocron will not bypass robots rules. Open the page in your own browser and return with "
            "a direct allowed source URL and/or pasted source text."
        )
    elif (
        http_code in (401, 403)
        or "access denied" in lowered
        or "without authentication" in lowered
        or "login" in lowered
        or "sign in" in lowered
    ):
        category = "Authentication or access denied"
        action_summary = (
            "The publisher or social platform required sign-in, JavaScript, or denied automated access. "
            "Open the original page in your own browser, locate the underlying article or post text, "
            "and return here to submit the chosen source URL and/or pasted text."
        )
    elif any(
        phrase in lowered
        for phrase in (
            "exceeds the configured size limit",
            "must be an html page",
            "too little extractable text",
            "no source text was extracted",
            "unsupported",
            ".pdf",
        )
    ):
        category = "Oversized or unsupported content"
        action_summary = (
            "The page exceeded Holocron's configured size limit, is not a supported HTML page, or had too "
            "little extractable text. Open the original page in your browser and supply a direct supported "
            "HTML/arXiv URL or paste the text or excerpt you want retained."
        )
    elif any(
        phrase in lowered
        for phrase in (
            "approve this publisher host",
            "holocron_allowed_hosts",
            "private address",
            "port is not allowed",
            "downgrade from https to http",
        )
    ):
        category = "Host approval or access policy"
        action_summary = (
            "Automated fetching was stopped by your host approval or safe-fetch policy. You can approve an "
            "eligible public host in Settings or open the page in your browser and supply a direct allowed "
            "source URL and/or pasted source text."
        )
    elif (
        http_code in (404, 408, 410, 429, 500, 502, 503, 504)
        or (http_code is not None and http_code >= 500)
        or any(
            phrase in lowered
            for phrase in (
                "time budget",
                "timeout",
                "hostname could not be resolved",
                "urlerror",
                "oserror",
                "ssl",
                "connection",
                "incompleteread",
                "redirect",
                "unavailable",
                "temporary",
            )
        )
    ):
        category = "Source unavailable or transport failure"
        action_summary = (
            "Automated acquisition failed due to source unavailability, rate limiting, or a network/transport "
            "error. You can wait for a scheduled retry or open the page in your browser and supply a working "
            "direct URL and/or pasted source text."
        )
    else:
        category = "Source acquisition blocked"
        action_summary = (
            "Automated acquisition could not retrieve readable content for this capture. Open the original "
            "page in your browser and return with a direct source URL and/or pasted source text."
        )

    return {
        "is_acquisition_failure": True,
        "stage": stage,
        "category": category,
        "detail": detail,
        "action_summary": action_summary,
        "plain_summary": _plain_failure_summary(
            original_url=original_url,
            stage=stage,
            category=category,
            detail=detail,
            host_approval=host_approval,
            is_acquisition_failure=True,
            needs_selection=needs_selection,
        ),
        "retry_at": retry_at,
        "host_approval": host_approval,
    }


def get_draft_state(connection, item_id):
    """Return fencing metadata (revision, client_token, client_seq) for the item's draft row."""
    try:
        row = connection.execute(
            "SELECT revision, active, client_token, client_seq FROM recovery_drafts WHERE item_id = ?",
            (item_id,),
        ).fetchone()
    except sqlite3.OperationalError:
        return {"revision": 0, "active": False, "client_token": "", "client_seq": 0}
    if not row:
        return {"revision": 0, "active": False, "client_token": "", "client_seq": 0}
    return {
        "revision": int(row[0]),
        "active": bool(row[1]),
        "client_token": row[2] or "",
        "client_seq": int(row[3] or 0),
    }


def get_draft_revision(connection, item_id):
    """Return the current draft revision integer for fencing writes (0 if never written)."""
    return get_draft_state(connection, item_id)["revision"]


def get_draft(connection, item_id):
    try:
        row = connection.execute(
            "SELECT item_id, target_url, title, attribution, coverage, source_text, note, "
            "updated_at, revision, confirm_token "
            "FROM recovery_drafts WHERE item_id = ? AND active = 1",
            (item_id,),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    if not row:
        return None
    return {
        "item_id": row[0],
        "target_url": row[1],
        "title": row[2],
        "attribution": row[3],
        "coverage": row[4],
        "source_text": row[5],
        "note": row[6],
        "updated_at": row[7],
        "revision": int(row[8]),
        "confirm_token": row[9] or "",
    }


def draft_item_ids(connection, item_ids):
    ids = [int(i) for i in item_ids]
    if not ids:
        return set()
    placeholders = ",".join("?" for _ in ids)
    try:
        return {
            row[0]
            for row in connection.execute(
                f"SELECT item_id FROM recovery_drafts WHERE active = 1 AND item_id IN ({placeholders})",
                tuple(ids),
            )
        }
    except sqlite3.OperationalError:
        return set()


def drafts_for_items(connection, item_ids):
    """Batch-fetch active recovery drafts keyed by item_id."""
    ids = [int(i) for i in item_ids]
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    try:
        rows = connection.execute(
            "SELECT item_id, target_url, title, attribution, coverage, source_text, note, "
            f"updated_at, revision, confirm_token FROM recovery_drafts "
            f"WHERE active = 1 AND item_id IN ({placeholders})",
            tuple(ids),
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {
        row[0]: {
            "item_id": row[0],
            "target_url": row[1],
            "title": row[2],
            "attribution": row[3],
            "coverage": row[4],
            "source_text": row[5],
            "note": row[6],
            "updated_at": row[7],
            "revision": int(row[8]),
            "confirm_token": row[9] or "",
        }
        for row in rows
    }


def draft_states_for_items(connection, item_ids):
    """Batch-fetch draft fencing metadata keyed by item_id."""
    ids = [int(i) for i in item_ids]
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    try:
        rows = connection.execute(
            "SELECT item_id, revision, active, client_token, client_seq FROM recovery_drafts "
            f"WHERE item_id IN ({placeholders})",
            tuple(ids),
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {
        row[0]: {
            "revision": int(row[1]),
            "active": bool(row[2]),
            "client_token": row[3] or "",
            "client_seq": int(row[4] or 0),
        }
        for row in rows
    }


def _deactivate_draft_in_tx(connection, item_id, *, now):
    """Tombstone a draft inside an open transaction so late autosaves cannot resurrect it."""
    existing = connection.execute(
        "SELECT revision, active FROM recovery_drafts WHERE item_id = ?",
        (item_id,),
    ).fetchone()
    if existing:
        was_active = bool(existing[1])
        next_revision = int(existing[0]) + 1
        connection.execute(
            "UPDATE recovery_drafts SET target_url = '', title = '', attribution = '', "
            "coverage = 'excerpt', source_text = '', note = '', updated_at = ?, "
            "revision = ?, active = 0, client_token = '', client_seq = 0, confirm_token = '' "
            "WHERE item_id = ?",
            (now, next_revision, item_id),
        )
        return was_active
    connection.execute(
        "INSERT INTO recovery_drafts "
        "(item_id, target_url, title, attribution, coverage, source_text, note, "
        "updated_at, revision, active, client_token, client_seq, confirm_token) "
        "VALUES (?, '', '', '', 'excerpt', '', '', ?, 1, 0, '', 0, '')",
        (item_id, now),
    )
    return False


def _validate_draft_bounds(*, target_url, title, attribution, coverage, source_text, note):
    if coverage not in VALID_COVERAGES:
        raise ValueError("Choose coverage: full, excerpt, or abstract-only.")
    if not isinstance(target_url, str) or len(target_url) > MAX_URL_LENGTH:
        raise ValueError("Chosen source URL must be 2048 characters or fewer.")
    if not isinstance(title, str) or len(title) > MAX_TITLE_LENGTH:
        raise ValueError("Title must be 300 characters or fewer.")
    if not isinstance(attribution, str) or len(attribution) > MAX_ATTRIBUTION_LENGTH:
        raise ValueError("Attribution must be 200 characters or fewer.")
    if not isinstance(source_text, str) or len(source_text) > MAX_SOURCE_TEXT_LENGTH:
        raise ValueError("Pasted source text must be 40,000 characters or fewer.")
    if not isinstance(note, str) or len(note) > MAX_NOTE_LENGTH:
        raise ValueError("Note must be 4096 characters or fewer.")


def _upsert_draft_in_tx(
    connection,
    item_id,
    *,
    target_url,
    title,
    attribution,
    coverage,
    source_text,
    note,
    now,
    client_revision=None,
    client_token="",
    client_seq=0,
):
    row = connection.execute(
        "SELECT revision, active, client_token, client_seq, confirm_token, "
        "target_url, title, attribution, coverage, source_text, note "
        "FROM recovery_drafts WHERE item_id = ?",
        (item_id,),
    ).fetchone()
    current_revision = int(row[0]) if row else 0
    current_active = bool(row[1]) if row else False
    stored_token = (row[2] or "") if row else ""
    stored_seq = int(row[3]) if row else 0
    stored_confirm = (row[4] or "") if row else ""
    stored_payload = row[5:11] if row else None

    if client_revision is not None:
        same_session_newer = (
            current_active
            and bool(client_token)
            and client_token == stored_token
            and client_seq > stored_seq
        )
        if not same_session_newer:
            if client_revision < current_revision:
                raise StaleDraftError(
                    "A newer draft save, discard, or recovery already completed; reload to see the latest state.",
                    current_revision=current_revision,
                )
            if (
                current_active
                and bool(client_token)
                and client_token == stored_token
                and client_seq > 0
                and client_seq <= stored_seq
            ):
                raise StaleDraftError(
                    "An older edit arrived out of order and was ignored.",
                    current_revision=current_revision,
                )

    next_revision = current_revision + 1
    new_payload = (target_url, title, attribution, coverage, source_text, note)
    if current_active and stored_confirm and stored_payload == new_payload:
        confirm_token = stored_confirm
    else:
        confirm_token = uuid.uuid4().hex
    connection.execute(
        "INSERT INTO recovery_drafts "
        "(item_id, target_url, title, attribution, coverage, source_text, note, "
        "updated_at, revision, active, client_token, client_seq, confirm_token) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?) "
        "ON CONFLICT(item_id) DO UPDATE SET "
        "target_url = excluded.target_url, title = excluded.title, "
        "attribution = excluded.attribution, coverage = excluded.coverage, "
        "source_text = excluded.source_text, note = excluded.note, "
        "updated_at = excluded.updated_at, revision = excluded.revision, "
        "active = 1, client_token = excluded.client_token, "
        "client_seq = excluded.client_seq, confirm_token = excluded.confirm_token",
        (
            item_id,
            target_url,
            title,
            attribution,
            coverage,
            source_text,
            note,
            now,
            next_revision,
            client_token[:MAX_TOKEN_LENGTH],
            int(client_seq),
            confirm_token,
        ),
    )
    return next_revision, confirm_token


def save_draft(
    database,
    item_id,
    *,
    target_url="",
    title="",
    attribution="",
    coverage="excerpt",
    source_text="",
    note="",
    client_revision=None,
    client_token="",
    client_seq=0,
):
    """Durably save an unfinished recovery draft without queuing acquisition or inference."""
    _validate_draft_bounds(
        target_url=target_url,
        title=title,
        attribution=attribution,
        coverage=coverage,
        source_text=source_text,
        note=note,
    )
    if client_revision is not None and (not isinstance(client_revision, int) or client_revision < 0):
        raise ValueError("Invalid draft revision.")
    if not isinstance(client_seq, int) or client_seq < 0:
        raise ValueError("Invalid draft sequence.")
    if not isinstance(client_token, str) or len(client_token) > MAX_TOKEN_LENGTH:
        raise ValueError("Invalid draft session token.")
    now = datetime.now(timezone.utc).isoformat()
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        origin = connection.execute(
            "SELECT id, status FROM source_items WHERE id = ?",
            (item_id,),
        ).fetchone()
        if not origin:
            raise ValueError("Source item not found.")
        if origin[1] == "resolved" or source_links.is_resolved(connection, item_id):
            raise ValueError("This capture is already linked to a direct source item.")
        revision, confirm_token = _upsert_draft_in_tx(
            connection,
            item_id,
            target_url=target_url,
            title=title,
            attribution=attribution,
            coverage=coverage,
            source_text=source_text,
            note=note,
            now=now,
            client_revision=client_revision,
            client_token=client_token,
            client_seq=client_seq,
        )
    return {
        "saved": True,
        "updated_at": now,
        "revision": revision,
        "confirm_token": confirm_token,
    }


def discard_draft(database, item_id):
    """Discard an unfinished recovery draft without deleting the original capture."""
    now = datetime.now(timezone.utc).isoformat()
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        origin = connection.execute(
            "SELECT id FROM source_items WHERE id = ?",
            (item_id,),
        ).fetchone()
        if not origin:
            raise ValueError("Source item not found.")
        return _deactivate_draft_in_tx(connection, item_id, now=now)


def _evaluate_version_reuse(connection, target_item_id, *, fingerprint, coverage, explicit_title, explicit_attribution, passages):
    """Apply existing version/coverage reuse rules while preserving source history and explicit edits."""
    latest = None
    if target_item_id is not None:
        latest = connection.execute(
            "SELECT id, content_fingerprint, coverage, provenance, title, publisher "
            "FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
            (target_item_id,),
        ).fetchone()

    prior_title = ""
    if latest:
        prior_title = latest[4] or ""
    elif target_item_id is not None:
        row = connection.execute(
            "SELECT title FROM discoveries WHERE item_id = ? ORDER BY id LIMIT 1",
            (target_item_id,),
        ).fetchone()
        prior_title = row[0] if row else ""

    resolved_title = explicit_title or prior_title or passages[0][:120]
    default_publisher = (
        f"Owner-supplied ({explicit_attribution})"
        if explicit_attribution
        else "Owner-supplied text (publisher not verified)"
    )

    reused_version_id = None
    resolved_publisher = default_publisher
    if latest and (latest[1], latest[2]) == (fingerprint, coverage):
        latest_id, _fp, _cov, latest_prov, latest_title, latest_pub = latest
        title_compatible = (not explicit_title) or (explicit_title == latest_title)
        if latest_prov == "fetched":
            pub_compatible = (
                (not explicit_attribution)
                or (explicit_attribution == latest_pub)
                or (f"Owner-supplied ({explicit_attribution})" == latest_pub)
            )
        else:
            pub_compatible = (
                (not explicit_attribution)
                or (f"Owner-supplied ({explicit_attribution})" == latest_pub)
            )
        if title_compatible and pub_compatible:
            reused_version_id = latest_id
            resolved_title = latest_title
            resolved_publisher = latest_pub

    reused_analysis = False
    if reused_version_id is not None:
        reused_analysis = connection.execute(
            "SELECT 1 FROM analyses a JOIN proposals p ON p.analysis_id = a.id WHERE a.version_id = ?",
            (reused_version_id,),
        ).fetchone() is not None

    return {
        "reused_version_id": reused_version_id,
        "reused_analysis": reused_analysis,
        "resolved_title": resolved_title,
        "resolved_publisher": resolved_publisher,
    }


def plan_recovery(
    connection,
    origin_item_id,
    *,
    target_url="",
    title="",
    attribution="",
    coverage="excerpt",
    source_text="",
    note="",
):
    """Validate guided recovery inputs and build an explicit, side-effect-free review plan."""
    _validate_draft_bounds(
        target_url=target_url,
        title=title,
        attribution=attribution,
        coverage=coverage,
        source_text=source_text,
        note=note,
    )
    origin = connection.execute(
        "SELECT id, canonical_url, original_url, status FROM source_items WHERE id = ?",
        (origin_item_id,),
    ).fetchone()
    if not origin:
        raise ValueError("Source item not found.")

    raw_url = target_url.strip()
    normalized_text, passages = _normalize_text(source_text)
    has_text = bool(normalized_text)
    if has_text:
        if len(normalized_text) < MIN_SOURCE_TEXT_LENGTH:
            raise ValueError("Pasted source text must contain at least 20 non-whitespace characters.")
        if len(normalized_text) > MAX_SOURCE_TEXT_LENGTH:
            raise ValueError("Pasted source text must be 40,000 characters or fewer.")

    target_identity = canonical_url(raw_url) if raw_url else None
    same_source = (target_identity is None) or (target_identity == origin[1])

    if same_source and not has_text:
        if raw_url:
            raise ValueError(
                "Direct source URL matches this capture's URL. Enter a different linked source URL "
                "or paste source text for this capture."
            )
        raise ValueError("Enter a direct source URL to link, paste source text, or provide both.")

    existing_link = connection.execute(
        "SELECT target_item_id FROM source_associations WHERE origin_item_id = ? "
        f"AND relation IN {source_links.RELATIONS_SQL} ORDER BY id DESC LIMIT 1",
        (origin_item_id,),
    ).fetchone()
    already_resolved_target = (
        source_links.terminal_item(connection, existing_link[0]) if existing_link else None
    )

    if same_source:
        if origin[3] == "resolved" or already_resolved_target is not None:
            raise ValueError("This capture is already linked to a direct source item; supply text there instead.")
        mode = "same_source_text"
        resolved_target_id = origin_item_id
        target_exists = True
        target_display_url = origin[2]
        target_canonical = origin[1]
        already_linked_same = False
    else:
        mode = "linked_with_text" if has_text else "linked_url_only"
        target_canonical = target_identity
        target_display_url = raw_url
        existing_target = connection.execute(
            "SELECT id, original_url FROM source_items WHERE canonical_url = ?",
            (target_identity,),
        ).fetchone()
        if existing_target:
            resolved_target_id = source_links.terminal_item(
                connection, existing_target[0], forbidden=(origin_item_id,)
            )
            target_exists = True
            target_row = connection.execute(
                "SELECT original_url, canonical_url FROM source_items WHERE id = ?",
                (resolved_target_id,),
            ).fetchone()
            if target_row:
                target_display_url = target_row[0] or raw_url
                target_canonical = target_row[1]
        else:
            resolved_target_id = None
            target_exists = False
        if already_resolved_target is not None:
            if resolved_target_id != already_resolved_target:
                raise ValueError("This capture is already linked to a different direct source item.")
            already_linked_same = True
        else:
            already_linked_same = False

    target_existing_title = ""
    target_has_completed_analysis = False
    if resolved_target_id is not None:
        title_row = connection.execute(
            "SELECT COALESCE((SELECT title FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1), "
            "(SELECT title FROM discoveries WHERE item_id = ? ORDER BY id LIMIT 1), "
            "(SELECT original_url FROM source_items WHERE id = ?))",
            (resolved_target_id, resolved_target_id, resolved_target_id),
        ).fetchone()
        target_existing_title = title_row[0] if title_row else ""
        target_has_completed_analysis = connection.execute(
            "SELECT 1 FROM source_versions v JOIN analyses a ON a.version_id = v.id "
            "JOIN proposals p ON p.analysis_id = a.id "
            "WHERE v.item_id = ? AND v.id = (SELECT MAX(id) FROM source_versions WHERE item_id = ?) LIMIT 1",
            (resolved_target_id, resolved_target_id),
        ).fetchone() is not None

    version_plan = None
    fingerprint = None
    if has_text:
        fingerprint = hashlib.sha256(normalized_text.encode()).hexdigest()
        version_plan = _evaluate_version_reuse(
            connection,
            resolved_target_id,
            fingerprint=fingerprint,
            coverage=coverage,
            explicit_title=title.strip(),
            explicit_attribution=attribution.strip(),
            passages=passages,
        )

    return {
        "mode": mode,
        "origin_item_id": origin_item_id,
        "origin_url": origin[2],
        "origin_canonical": origin[1],
        "target_url_input": raw_url,
        "target_canonical": target_canonical,
        "target_display_url": target_display_url,
        "target_item_id": resolved_target_id,
        "target_exists": target_exists,
        "target_existing_title": target_existing_title,
        "target_has_completed_analysis": target_has_completed_analysis,
        "already_linked_same": already_linked_same,
        "has_text": has_text,
        "normalized_text": normalized_text,
        "passages": passages,
        "fingerprint": fingerprint,
        "title_input": title,
        "attribution_input": attribution,
        "coverage": coverage,
        "note": note,
        "version_plan": version_plan,
    }


def save_validated_review_draft(
    database,
    origin_item_id,
    *,
    target_url="",
    title="",
    attribution="",
    coverage="excerpt",
    source_text="",
    note="",
    client_revision=None,
):
    """Validate inputs for review and persist them as the current draft atomically."""
    if client_revision is not None and (not isinstance(client_revision, int) or client_revision < 0):
        raise ValueError("Invalid draft revision.")
    now = datetime.now(timezone.utc).isoformat()
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        plan = plan_recovery(
            connection,
            origin_item_id,
            target_url=target_url,
            title=title,
            attribution=attribution,
            coverage=coverage,
            source_text=source_text,
            note=note,
        )
        _upsert_draft_in_tx(
            connection,
            origin_item_id,
            target_url=target_url,
            title=title,
            attribution=attribution,
            coverage=coverage,
            source_text=source_text,
            note=note,
            now=now,
            client_revision=client_revision,
            client_token="",
            client_seq=0,
        )
    return plan


def _has_active_lease(connection, item_id, now):
    row = connection.execute(
        "SELECT status, lease_until FROM jobs WHERE item_id = ?",
        (item_id,),
    ).fetchone()
    return bool(row and row[0] == "running" and row[1] and row[1] > now)


def commit_recovery(
    database,
    origin_item_id,
    *,
    target_url=None,
    title=None,
    attribution=None,
    coverage=None,
    source_text=None,
    note=None,
    confirm_token=None,
    client_revision=None,
):
    """Atomically commit guided recovery, clear its draft, and return the resulting source item id.

    Repeated confirmations carrying the same durable confirm_token (or replaying an already
    completed draft) return their original result without duplicating associations, captures,
    retained versions, or committed analyses, and without restoring obsolete text. Any failure
    rolls back and leaves any existing saved draft intact.
    """
    now = datetime.now(timezone.utc).isoformat()
    if confirm_token is not None and (not isinstance(confirm_token, str) or len(confirm_token) > MAX_TOKEN_LENGTH):
        raise ValueError("Invalid recovery confirmation token.")
    clean_confirm_token = (confirm_token or "").strip()
    explicit_submission = any(
        value is not None for value in (target_url, title, attribution, coverage, source_text, note)
    )
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        origin = connection.execute(
            "SELECT id, canonical_url, original_url, status FROM source_items WHERE id = ?",
            (origin_item_id,),
        ).fetchone()
        if not origin:
            raise ValueError("Source item not found.")

        # Durable confirmation-identity replay check: returns original result even if newer
        # versions were later confirmed on the same source item.
        if clean_confirm_token:
            prior = connection.execute(
                "SELECT origin_item_id, target_item_id FROM recovery_confirmations WHERE confirm_token = ?",
                (clean_confirm_token,),
            ).fetchone()
            if prior is not None:
                if prior[0] != origin_item_id:
                    raise ValueError("Invalid recovery confirmation token for this capture.")
                return prior[1]

        if client_revision is not None:
            current = get_draft_state(connection, origin_item_id)["revision"]
            if current != client_revision:
                raise StaleDraftError(
                    "Draft changed in another view. Reload to see the latest state.",
                    current_revision=current,
                )
        draft = get_draft(connection, origin_item_id)
        if not explicit_submission:
            if draft is None:
                prior_origin = connection.execute(
                    "SELECT target_item_id FROM recovery_confirmations WHERE origin_item_id = ? "
                    "ORDER BY rowid DESC LIMIT 1",
                    (origin_item_id,),
                ).fetchone()
                if prior_origin is not None:
                    return prior_origin[0]
                resolved = source_links.resolved_target(connection, origin_item_id)
                if resolved is not None:
                    return resolved[0]
                latest_own = connection.execute(
                    "SELECT provenance FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
                    (origin_item_id,),
                ).fetchone()
                if latest_own and latest_own[0] == "owner-supplied":
                    return origin_item_id
                raise ValueError("No saved recovery draft found to confirm.")
            target_url = draft["target_url"]
            title = draft["title"]
            attribution = draft["attribution"]
            coverage = draft["coverage"]
            source_text = draft["source_text"]
            note = draft["note"]
            effective_confirm_token = clean_confirm_token or draft["confirm_token"] or uuid.uuid4().hex
        else:
            target_url = target_url or ""
            title = title or ""
            attribution = attribution or ""
            coverage = coverage or "excerpt"
            source_text = source_text or ""
            note = note or ""
            effective_confirm_token = (
                clean_confirm_token
                or (draft["confirm_token"] if draft and draft["confirm_token"] else "")
                or uuid.uuid4().hex
            )

        plan = plan_recovery(
            connection,
            origin_item_id,
            target_url=target_url,
            title=title,
            attribution=attribution,
            coverage=coverage,
            source_text=source_text,
            note=note,
        )

        # Fallback idempotent replay when no confirm_token was supplied by a direct caller.
        if draft is None and not clean_confirm_token:
            if plan["mode"] == "linked_url_only" and plan["already_linked_same"]:
                return plan["target_item_id"]
            if (
                plan["mode"] == "linked_with_text"
                and plan["already_linked_same"]
                and plan["version_plan"]
                and plan["version_plan"]["reused_version_id"] is not None
            ):
                return plan["target_item_id"]
            if (
                plan["mode"] == "same_source_text"
                and plan["version_plan"]
                and plan["version_plan"]["reused_version_id"] is not None
            ):
                latest_prov = connection.execute(
                    "SELECT provenance FROM source_versions WHERE id = ?",
                    (plan["version_plan"]["reused_version_id"],),
                ).fetchone()
                if latest_prov and latest_prov[0] == "owner-supplied":
                    return origin_item_id

        if plan["mode"] == "linked_with_text" and plan["already_linked_same"]:
            if not (plan["version_plan"] and plan["version_plan"]["reused_version_id"] is not None):
                raise ValueError(
                    "This capture is already linked to a direct source item; supply updated text on that source item instead."
                )

        if _has_active_lease(connection, origin_item_id, now):
            raise ValueError("Source is currently processing; wait for the active worker attempt to finish.")

        if plan["mode"] == "same_source_text":
            target_item_id = origin_item_id
            capture_url = origin[2]
        else:
            if plan["target_item_id"] is None:
                connection.execute(
                    "INSERT OR IGNORE INTO source_items (canonical_url, original_url, created_at) VALUES (?, ?, ?)",
                    (plan["target_canonical"], plan["target_url_input"], now),
                )
                created_id = connection.execute(
                    "SELECT id FROM source_items WHERE canonical_url = ?",
                    (plan["target_canonical"],),
                ).fetchone()[0]
                target_item_id = source_links.terminal_item(
                    connection, created_id, forbidden=(origin_item_id,)
                )
            else:
                target_item_id = plan["target_item_id"]

            if plan["has_text"] and _has_active_lease(connection, target_item_id, now):
                raise ValueError(
                    "Target source is currently processing; wait for the active worker attempt to finish."
                )

            target_item_id = source_links.record_resolution_link(
                connection,
                origin_item_id,
                target_item_id,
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
            capture_url = plan["target_url_input"]

        if not plan["has_text"]:
            if not plan["already_linked_same"]:
                connection.execute(
                    "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) "
                    "VALUES (?, ?, ?, 'direct-source recovery', ?)",
                    (target_item_id, capture_url, note, now),
                )
                connection.execute(
                    "INSERT OR IGNORE INTO jobs (item_id, created_at, acquisition_scope) VALUES (?, ?, 'personal')",
                    (target_item_id, now),
                )
                connection.execute(
                    "UPDATE source_items SET status = 'captured' WHERE id = ? AND status = 'discovered'",
                    (target_item_id,),
                )
        else:
            # Re-evaluate reuse inside the locked write transaction for the resolved target_item_id.
            vplan = _evaluate_version_reuse(
                connection,
                target_item_id,
                fingerprint=plan["fingerprint"],
                coverage=plan["coverage"],
                explicit_title=plan["title_input"].strip(),
                explicit_attribution=plan["attribution_input"].strip(),
                passages=plan["passages"],
            )
            connection.execute(
                "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) "
                "VALUES (?, ?, ?, 'owner-supplied source text', ?)",
                (target_item_id, capture_url, note, now),
            )
            if vplan["reused_version_id"] is not None:
                version_id = vplan["reused_version_id"]
            else:
                latest_row = connection.execute(
                    "SELECT id FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
                    (target_item_id,),
                ).fetchone()
                version_id = source_versions.append_version(
                    connection,
                    target_item_id,
                    previous_version_id=latest_row[0] if latest_row else None,
                    content_fingerprint=plan["fingerprint"],
                    title=vplan["resolved_title"],
                    publisher=vplan["resolved_publisher"],
                    published_at=None,
                    observed_at=now,
                    extraction_version="owner-supplied-v1",
                    coverage=plan["coverage"],
                    provenance="owner-supplied",
                    passages=plan["passages"],
                )
            completed = connection.execute(
                "SELECT 1 FROM analyses a JOIN proposals p ON p.analysis_id = a.id WHERE a.version_id = ?",
                (version_id,),
            ).fetchone()
            existing_job = connection.execute(
                "SELECT id FROM jobs WHERE item_id = ?",
                (target_item_id,),
            ).fetchone()
            if existing_job:
                connection.execute("DELETE FROM automatic_failures WHERE job_id = ?", (existing_job[0],))
            if completed:
                if existing_job:
                    connection.execute(
                        "UPDATE jobs SET status = 'proposed', last_error = NULL, retry_at = NULL, "
                        "refresh_requested = 0, lease_until = NULL, claim_token = NULL, "
                        "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0 WHERE item_id = ?",
                        (target_item_id,),
                    )
                else:
                    connection.execute(
                        "INSERT INTO jobs (item_id, status, created_at, acquisition_scope) VALUES (?, 'proposed', ?, 'personal')",
                        (target_item_id, now),
                    )
                connection.execute(
                    "UPDATE source_items SET status = 'proposed' WHERE id = ?",
                    (target_item_id,),
                )
            else:
                if existing_job:
                    connection.execute(
                        "UPDATE jobs SET status = 'waiting', last_error = NULL, retry_at = NULL, "
                        "refresh_requested = 0, lease_until = NULL, claim_token = NULL, "
                        "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0 WHERE item_id = ?",
                        (target_item_id,),
                    )
                else:
                    connection.execute(
                        "INSERT INTO jobs (item_id, status, created_at, acquisition_scope) VALUES (?, 'waiting', ?, 'personal')",
                        (target_item_id, now),
                    )
                connection.execute(
                    "UPDATE source_items SET status = 'waiting_for_inference' WHERE id = ?",
                    (target_item_id,),
                )
            if plan["mode"] == "same_source_text":
                connection.execute(
                    "UPDATE social_post_contexts SET resolution_state = 'standalone_post', candidates_json = '[]' "
                    "WHERE item_id = ? AND resolution_state = 'needs_selection'",
                    (origin_item_id,),
                )

        connection.execute(
            "INSERT OR IGNORE INTO recovery_confirmations "
            "(confirm_token, origin_item_id, target_item_id, created_at) VALUES (?, ?, ?, ?)",
            (effective_confirm_token, origin_item_id, target_item_id, now),
        )
        _deactivate_draft_in_tx(connection, origin_item_id, now=now)
        return target_item_id

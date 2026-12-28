"""Owner retry and refresh decisions for queued and failed source jobs."""

from dataclasses import dataclass
from datetime import datetime, timezone

from . import acquisition_policy, activity_usage, scheduling, source_links

_UNSET = object()


class LargerDownloadConflictError(ValueError):
    """Raised when a larger-download retry submission is stale or conflicts with an active attempt."""


@dataclass(frozen=True)
class LargerDownloadResult:
    job_id: int
    item_id: int
    status: str
    retry_at: str | None
    max_bytes: int
    applied: bool
    already_queued: bool = False


@dataclass(frozen=True)
class RetryResult:
    job_id: int
    item_id: int | None
    status: str
    retry_at: str | None
    applied: bool


@dataclass(frozen=True)
class RefreshResult:
    job_id: int
    item_id: int
    status: str
    retry_at: str | None


def waiting_item_status(connection, item_id) -> str:
    """Return the source_items status for a waiting job based on unanalyzed versions."""
    has_unanalyzed_version = connection.execute(
        "SELECT 1 FROM source_versions v "
        "WHERE v.item_id = ? "
        "AND v.id = (SELECT MAX(id) FROM source_versions WHERE item_id = v.item_id) "
        "AND NOT EXISTS (SELECT 1 FROM analyses a WHERE a.version_id = v.id)",
        (item_id,),
    ).fetchone() is not None
    return "waiting_for_inference" if has_unanalyzed_version else "captured"


def maybe_upgrade_restricted_scope(connection, job_id, item_id):
    """Promote pre-upgrade manual captures to 'personal' on explicit retry/refresh; never widen discovery."""
    row = connection.execute(
        "SELECT acquisition_scope FROM jobs WHERE id = ?",
        (job_id,),
    ).fetchone()
    if not row or row[0] != "restricted":
        return
    is_discovery = connection.execute(
        "SELECT 1 FROM discoveries WHERE item_id = ? LIMIT 1",
        (item_id,),
    ).fetchone() is not None
    if is_discovery:
        return
    is_manual = connection.execute(
        f"SELECT 1 FROM captures WHERE item_id = ? AND provenance IN {scheduling.MANUAL_PROVENANCES_SQL} LIMIT 1",
        (item_id,),
    ).fetchone() is not None
    if is_manual:
        connection.execute(
            "UPDATE jobs SET acquisition_scope = 'personal' WHERE id = ?",
            (job_id,),
        )


def apply_owner_retry_or_refresh(
    connection,
    job_id,
    item_id,
    *,
    refresh_requested=False,
    existing_refresh_requested=None,
    latest_provenance=_UNSET,
    max_bytes_override=None,
    now=None,
) -> str | None:
    """Update job and source item atomically while preserving active publisher backoff."""
    job_id = int(job_id)
    item_id = int(item_id)
    if latest_provenance is _UNSET:
        latest_version = connection.execute(
            "SELECT provenance FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
            (item_id,),
        ).fetchone()
        provenance = latest_version[0] if latest_version else None
    else:
        provenance = latest_provenance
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
        (effective_refresh_requested or provenance is None)
        and provenance != "owner-supplied"
    )
    if external_fetch_pending:
        now_val = datetime.now(timezone.utc) if now is None else now
        retry_at = activity_usage.observed_source_retry_at(connection, job_id, now_val)
    else:
        retry_at = None

    if retry_at is not None:
        new_status = "retry_at"
        item_status = "retry_at"
    else:
        new_status = "waiting"
        item_status = (
            "captured"
            if (refresh_requested or (max_bytes_override is not None and effective_refresh_requested))
            else waiting_item_status(connection, item_id)
        )

    set_clauses = [
        "status = ?",
        "retry_at = ?",
        "blocked_host = NULL",
        "blocked_host_reason = NULL",
        "blocked_host_approvable = 0",
        "blocked_size_limit = NULL",
        "blocked_size_declared = NULL",
        "next_max_bytes = ?",
    ]
    params = [new_status, retry_at, max_bytes_override]
    if retry_at is None:
        set_clauses.append("last_error = NULL")
    if refresh_requested:
        set_clauses.append("refresh_requested = 1")
    params.append(job_id)
    connection.execute(
        f"UPDATE jobs SET {', '.join(set_clauses)} WHERE id = ?",
        tuple(params),
    )
    connection.execute(
        "UPDATE source_items SET status = ? WHERE id = ?",
        (item_status, item_id),
    )
    return retry_at


def retry_job(connection, job_id, *, now=None) -> RetryResult:
    """Apply an explicit owner retry inside the caller's write transaction."""
    job_id = int(job_id)
    job = connection.execute(
        "SELECT item_id, status, refresh_requested, retry_at FROM jobs WHERE id = ?",
        (job_id,),
    ).fetchone()
    if not job:
        raise ValueError("Job not found.")
    item_id, status, refresh_requested, existing_retry_at = job
    if status in ("running", "proposed", "resolved", "superseded") or source_links.is_resolved(connection, item_id):
        return RetryResult(
            job_id=job_id,
            item_id=item_id,
            status=status,
            retry_at=existing_retry_at,
            applied=False,
        )
    # Unknown reset/auth pauses require an explicit owner retry; a known reset cannot be bypassed.
    connection.execute("DELETE FROM provider_auth_pause")
    connection.execute("DELETE FROM provider_pause WHERE retry_at IS NULL")
    connection.execute("DELETE FROM automatic_failures WHERE job_id = ?", (job_id,))
    if item_id is None:
        connection.execute("UPDATE jobs SET status='waiting', retry_at=NULL, last_error=NULL WHERE id=?", (job_id,))
        return RetryResult(job_id, None, "waiting", None, True)
    maybe_upgrade_restricted_scope(connection, job_id, item_id)
    # Only the latest valid attempt may impose a publisher wait;
    # owner retry can clear our default transient-failure delay.
    retry_at = apply_owner_retry_or_refresh(
        connection,
        job_id,
        item_id,
        refresh_requested=False,
        existing_refresh_requested=bool(refresh_requested),
        now=now,
    )
    return RetryResult(
        job_id=job_id,
        item_id=item_id,
        status="retry_at" if retry_at is not None else "waiting",
        retry_at=retry_at,
        applied=True,
    )


def retry_with_larger_limit(
    connection,
    item_id,
    *,
    expected_attempts=None,
    now=None,
) -> LargerDownloadResult:
    """Queue one bounded larger HTML download attempt for this source item inside the caller's transaction."""
    item_id = int(item_id)
    item = connection.execute(
        "SELECT original_url, status FROM source_items WHERE id = ?",
        (item_id,),
    ).fetchone()
    if not item:
        raise ValueError("Source item not found.")
    original_url, item_status = item
    if item_status == "resolved" or source_links.is_resolved(connection, item_id):
        raise ValueError("This capture is already linked to a direct source item.")
    if not isinstance(original_url, str) or not original_url.startswith(("http://", "https://")):
        raise ValueError("Only public HTTP or HTTPS source items can retry with a larger download limit.")
    job = connection.execute(
        "SELECT id, status, attempts, refresh_requested, retry_at, blocked_size_limit, next_max_bytes "
        "FROM jobs WHERE item_id = ?",
        (item_id,),
    ).fetchone()
    if not job:
        raise ValueError("No download job exists for this source item.")
    job_id, job_status, job_attempts, refresh_requested, existing_retry_at, blocked_size_limit, existing_next_max = job
    latest_prov = connection.execute(
        "SELECT provenance FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
        (item_id,),
    ).fetchone()
    if latest_prov and latest_prov[0] == "owner-supplied":
        raise ValueError(
            "Owner-supplied source text cannot be retried with a larger external download limit."
        )
    if job_status in ("waiting", "retry_at") and existing_next_max is not None:
        if expected_attempts is not None and int(job_attempts or 0) != int(expected_attempts):
            raise LargerDownloadConflictError(
                "This source item has changed since you loaded the page. Reload and check its current status."
            )
        return LargerDownloadResult(
            job_id=int(job_id),
            item_id=item_id,
            status=job_status,
            retry_at=existing_retry_at,
            max_bytes=int(existing_next_max),
            applied=False,
            already_queued=True,
        )
    if job_status == "running":
        raise LargerDownloadConflictError(
            "Source is currently processing; wait for the active worker attempt to finish."
        )
    if expected_attempts is not None and int(job_attempts or 0) != int(expected_attempts):
        raise LargerDownloadConflictError(
            "This source item has changed since you loaded the page. Reload and check its current status."
        )
    if job_status != "needs_owner_action" or blocked_size_limit is None:
        raise ValueError(
            "This source item is not currently blocked by an eligible HTML download size limit."
        )
    if int(blocked_size_limit) >= acquisition_policy.HARD_MAX_DOWNLOAD_BYTES:
        raise ValueError(
            f"This page already reached the maximum {acquisition_policy.HARD_MAX_DOWNLOAD_BYTES:,}-byte "
            "(4 MiB) hard download limit. Open the original page in your browser and paste the text "
            "or link a lighter HTML page instead."
        )
    max_bytes = acquisition_policy.LARGER_DOWNLOAD_MAX_BYTES
    connection.execute("DELETE FROM automatic_failures WHERE job_id = ?", (job_id,))
    maybe_upgrade_restricted_scope(connection, job_id, item_id)
    retry_at = apply_owner_retry_or_refresh(
        connection,
        job_id,
        item_id,
        refresh_requested=False,
        existing_refresh_requested=bool(refresh_requested),
        latest_provenance=latest_prov[0] if latest_prov else None,
        max_bytes_override=max_bytes,
        now=now,
    )
    return LargerDownloadResult(
        job_id=int(job_id),
        item_id=item_id,
        status="retry_at" if retry_at is not None else "waiting",
        retry_at=retry_at,
        max_bytes=max_bytes,
        applied=True,
        already_queued=False,
    )


def request_refresh(connection, item_id, *, now=None) -> RefreshResult:
    """Queue an external source revision check inside the caller's write transaction."""
    item_id = int(item_id)
    job = connection.execute("SELECT status, id FROM jobs WHERE item_id = ?", (item_id,)).fetchone()
    if not job or job[0] in ("running", "resolved") or source_links.is_resolved(connection, item_id):
        raise ValueError("Source does not exist, is currently processing, or is already resolved to another source.")
    job_id = int(job[1])
    latest_prov = connection.execute(
        "SELECT provenance FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
        (item_id,),
    ).fetchone()
    orig = connection.execute("SELECT original_url FROM source_items WHERE id = ?", (item_id,)).fetchone()
    if (latest_prov and latest_prov[0] == "owner-supplied") or not (orig and orig[0].startswith(("http://", "https://"))):
        raise ValueError(
            "Owner-supplied source text cannot be refreshed from an external URL; "
            "submit updated pasted text or link a direct source URL instead."
        )
    maybe_upgrade_restricted_scope(connection, job_id, item_id)
    retry_at = apply_owner_retry_or_refresh(
        connection,
        job_id,
        item_id,
        refresh_requested=True,
        latest_provenance=latest_prov[0] if latest_prov else None,
        now=now,
    )
    return RefreshResult(
        job_id=job_id,
        item_id=item_id,
        status="retry_at" if retry_at is not None else "waiting",
        retry_at=retry_at,
    )

"""Owner retry and refresh decisions for queued and failed source jobs."""

from dataclasses import dataclass
from datetime import datetime, timezone

from . import activity_usage, scheduling, source_links


@dataclass(frozen=True)
class RetryResult:
    job_id: int
    item_id: int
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
    now=None,
) -> str | None:
    """Update job and source item atomically while preserving active publisher backoff."""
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
        retry_at = activity_usage.observed_source_retry_at(connection, job_id, now_val)
    else:
        retry_at = None

    if retry_at is not None:
        if refresh_requested:
            connection.execute(
                "UPDATE jobs SET status = 'retry_at', retry_at = ?, refresh_requested = 1, "
                "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0 WHERE id = ?",
                (retry_at, job_id),
            )
        else:
            connection.execute(
                "UPDATE jobs SET status = 'retry_at', retry_at = ?, "
                "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0 WHERE id = ?",
                (retry_at, job_id),
            )
        connection.execute(
            "UPDATE source_items SET status = 'retry_at' WHERE id = ?",
            (item_id,),
        )
    else:
        if refresh_requested:
            connection.execute(
                "UPDATE jobs SET status = 'waiting', retry_at = NULL, last_error = NULL, refresh_requested = 1, "
                "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0 WHERE id = ?",
                (job_id,),
            )
            item_status = "captured"
        else:
            connection.execute(
                "UPDATE jobs SET status = 'waiting', retry_at = NULL, last_error = NULL, "
                "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0 WHERE id = ?",
                (job_id,),
            )
            item_status = waiting_item_status(connection, item_id)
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
    if status in ("running", "proposed", "resolved") or source_links.is_resolved(connection, item_id):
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
        now=now,
    )
    return RefreshResult(
        job_id=job_id,
        item_id=item_id,
        status="retry_at" if retry_at is not None else "waiting",
        retry_at=retry_at,
    )

"""Atomic queue selection and lease admission; no network or HTTP dependencies."""

from dataclasses import dataclass

from . import activity_usage as activity, scheduling, source_links


@dataclass(frozen=True)
class ClaimedJob:
    job_id: int
    item_id: int | None
    url: str | None
    refresh_requested: bool
    attempt_id: int
    policy: dict
    topic: str | None
    inputs: str | None
    acquisition_scope: str = "restricted"
    consultation_id: int | None = None
    exercise_id: int | None = None
    max_bytes_override: int | None = None


def claim_next(connection, *, started, token, lease_until, acquire_only, app_managed):
    now = started.isoformat()
    connection.execute("BEGIN IMMEDIATE")
    # Clean up any legacy prepare-stage admissions whose worker lease expired.
    connection.execute("DELETE FROM analysis_admissions WHERE claim_token IN ("
                       "SELECT a.claim_token FROM processing_attempts a WHERE a.stage='prepare' "
                       "AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.claim_token=a.claim_token "
                       "AND j.status='running' AND j.lease_until>?))", (now,))
    if not acquire_only:
        connection.execute("DELETE FROM provider_pause WHERE retry_at IS NOT NULL AND retry_at <= ?", (now,))
    snapshot = scheduling.load_snapshot(connection, started)
    if snapshot.active_lease:
        return None
    if not acquire_only:
        if snapshot.auth_pause or snapshot.provider_pause:
            return None
        if app_managed:
            if not snapshot.policy["analysis_enabled"] or snapshot.cap_reset is not None:
                return None
            if not snapshot.allowed_now and not snapshot.process_now_ids:
                return None
    rows = connection.execute(
        "SELECT j.id, j.item_id, i.canonical_url, j.refresh_requested, "
        "j.status, j.retry_at, j.lease_until, j.attempts, j.last_error, j.acquisition_scope, j.topic, j.inputs, j.consultation_id, j.exercise_id, j.next_max_bytes "
        "FROM jobs j LEFT JOIN source_items i ON i.id = j.item_id "
        "WHERE ((j.status IN ('waiting', 'retry_at') AND (j.retry_at IS NULL OR j.retry_at <= ?)) "
        "OR (j.status = 'running' AND j.lease_until <= ?)) "
        "AND (j.topic IS NOT NULL OR j.consultation_id IS NOT NULL OR j.exercise_id IS NOT NULL OR i.status <> 'resolved') AND NOT EXISTS (SELECT 1 FROM source_associations sa "
        f"WHERE sa.origin_item_id=i.id AND sa.relation IN {source_links.RELATIONS_SQL}) "
        + ("AND j.item_id IS NOT NULL AND (j.refresh_requested=1 OR j.status='running' OR NOT EXISTS (SELECT 1 FROM source_versions WHERE item_id=j.item_id)) " if acquire_only else "") +
        "ORDER BY j.priority DESC, EXISTS(SELECT 1 FROM captures c WHERE c.item_id = j.item_id "
        f"AND c.provenance IN {scheduling.MANUAL_PROVENANCES_SQL}) DESC, j.id",
        (now, now),
    ).fetchall()
    row = next(
        (
            candidate for candidate in rows
            if not app_managed or acquire_only or scheduling.eligibility(
                connection,
                candidate[0],
                started,
                snapshot=snapshot,
                job_row=scheduling.JobState(item_id=candidate[1], status=candidate[4], retry_at=candidate[5], lease_until=candidate[6], attempts=candidate[7], last_error=candidate[8]),
                resolved=False,
            ).eligible
        ),
        None,
    )
    if not row:
        return None
    job_id, item_id, url, refresh_requested = row[:4]
    acquisition_scope = row[9] or "restricted"
    next_max_bytes = int(row[14]) if row[14] is not None else None
    connection.execute("UPDATE jobs SET status = 'running', lease_until = ?, claim_token = ?, "
                       "attempts = attempts + 1, retry_at = NULL, "
                       "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0, "
                       "blocked_size_limit = NULL, blocked_size_declared = NULL, next_max_bytes = NULL "
                       "WHERE id = ?", (lease_until, token, job_id))
    connection.execute("UPDATE source_items SET status = 'preparing' WHERE id = ?", (item_id,))
    task_type = (
        "source_acquisition" if acquire_only
        else "topic_compilation" if row[10] is not None
        else "consultation" if row[12] is not None
        else "exercise" if row[13] is not None
        else "source_analysis"
    )
    attempt_id = activity.start_attempt(
        connection,
        job_id=job_id,
        item_id=item_id,
        task_type=task_type,
        stage="prepare",
        provider=None,
        model=None,
        billing_mode="local_no_inference",
        started_at=now,
        claim_token=token,
    )
    return ClaimedJob(job_id, item_id, url, refresh_requested, attempt_id, snapshot.policy, row[10], row[11], acquisition_scope, row[12], row[13], next_max_bytes)

"""Fenced worker state transitions inside explicit caller-owned transactions."""

import json
from dataclasses import dataclass

from . import activity_usage as activity, compilation, duplicates, exercises
from .db import connect
from .review import propose


@dataclass(frozen=True)
class Attempt:
    job_id: int
    item_id: int | None
    attempt_id: int
    claim_token: str
    provider: str | None
    model: str
    billing_mode: str
    consultation_id: int | None = None
    exercise_id: int | None = None


def _special_task(attempt):
    """Task type for jobs without a source item that are not topic compilations."""
    if attempt.consultation_id is not None:
        return "consultation"
    if attempt.exercise_id is not None:
        return "exercise"
    return None


def owns_lease(connection, attempt, now):
    return connection.execute(
        "SELECT 1 FROM jobs WHERE id=? AND status='running' AND claim_token=? AND lease_until>?",
        (attempt.job_id, attempt.claim_token, now.isoformat()),
    ).fetchone()


def commit_draft(database, attempt, claimed, claims, observation, clock):
    """Fence both the worker lease and the comparison's original inputs."""
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        owned = owns_lease(connection, attempt, clock())
        committed = False
        if owned and compilation.inputs(connection, claimed.topic) == claimed.inputs:
            committed = connection.execute(
                "INSERT OR IGNORE INTO topic_drafts(topic,inputs,claims,created_at) VALUES (?,?,?,?)",
                (claimed.topic, claimed.inputs, claims, clock().isoformat())).rowcount
        status = "proposed" if committed else "superseded"
        if owned:
            connection.execute("UPDATE jobs SET status=?,lease_until=NULL,claim_token=NULL,last_error=NULL "
                               "WHERE id=?", (status, attempt.job_id))
            connection.execute("DELETE FROM automatic_failures WHERE job_id=?", (attempt.job_id,))
        activity.finish_attempt(
            connection, attempt.attempt_id, status=status, ended_at=clock(), observation=observation,
            outcome="Generated unpublished topic draft." if committed else "Stale or duplicate draft discarded.")
        return status


def commit_consultation(database, attempt, validated, observation, clock):
    """Commit a validated consultation answer only while this attempt owns its lease."""
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        if not owns_lease(connection, attempt, clock()):
            activity.finish_attempt(
                connection, attempt.attempt_id, status="superseded", ended_at=clock(),
                task_type="consultation", observation=observation,
                outcome="Worker lease expired before commit; stale consultation discarded.",
            )
            return "superseded"
        now_iso = clock().isoformat()
        observed_model = (observation or {}).get("model") or attempt.model
        connection.execute(
            "UPDATE consultations SET status=?, answer=?, uncertainty=?, citations_json=?, "
            "disagreement=?, weak_evidence=?, model=?, answered_at=? WHERE id=?",
            (
                validated["status"],
                validated["answer"],
                validated["uncertainty"],
                json.dumps(validated["citations"], ensure_ascii=False),
                int(validated["disagreement"]),
                int(validated["weak_evidence"]),
                observed_model,
                now_iso,
                attempt.consultation_id,
            ),
        )
        connection.execute(
            "UPDATE jobs SET status='proposed', lease_until=NULL, claim_token=NULL, last_error=NULL, retry_at=NULL "
            "WHERE id=?",
            (attempt.job_id,),
        )
        connection.execute("DELETE FROM automatic_failures WHERE job_id=?", (attempt.job_id,))
        activity.finish_attempt(
            connection, attempt.attempt_id, status="proposed", ended_at=clock(),
            task_type="consultation", provider=attempt.provider, model=attempt.model,
            billing_mode=attempt.billing_mode, observation=observation,
            outcome=(
                "Consultation answered with verifiable citations."
                if validated["status"] == "answered"
                else "Consultation abstained due to insufficient evidence."
            ),
        )
    return "proposed"


def commit_exercise(database, attempt, validated, observation, clock):
    """Commit a validated exercise suggestion only while this attempt owns its lease."""
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        if not owns_lease(connection, attempt, clock()):
            activity.finish_attempt(
                connection, attempt.attempt_id, status="superseded", ended_at=clock(),
                task_type="exercise", observation=observation,
                outcome="Worker lease expired before commit; stale exercise discarded.",
            )
            return "superseded"
        observed_model = (observation or {}).get("model") or attempt.model
        exercises.commit(connection, attempt.exercise_id, validated, model=observed_model, now=clock().isoformat())
        connection.execute(
            "UPDATE jobs SET status='proposed', lease_until=NULL, claim_token=NULL, last_error=NULL, retry_at=NULL "
            "WHERE id=?",
            (attempt.job_id,),
        )
        connection.execute("DELETE FROM automatic_failures WHERE job_id=?", (attempt.job_id,))
        activity.finish_attempt(
            connection, attempt.attempt_id, status="proposed", ended_at=clock(),
            task_type="exercise", provider=attempt.provider, model=attempt.model,
            billing_mode=attempt.billing_mode, observation=observation,
            outcome=(
                "Exercise suggested with verifiable citations."
                if validated["status"] == "suggested"
                else "Exercise withheld due to insufficient evidence."
            ),
        )
    return "proposed"


def commit_analysis(database, attempt, *, version_id, result, passage_count,
                    requested_depth, created_at, observation, clock, primary_source=None):
    """Commit validated output only while this attempt still owns its lease."""
    job_id, item_id, attempt_id = attempt.job_id, attempt.item_id, attempt.attempt_id
    inferred_provider, model, inferred_billing = attempt.provider, attempt.model, attempt.billing_mode
    now = created_at
    primary_source_json = json.dumps(primary_source, ensure_ascii=False) if primary_source else None
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        if not owns_lease(connection, attempt, clock()):
            activity.finish_attempt(
                connection, attempt_id, status="superseded",
                outcome="Worker lease expired before commit; stale result discarded.",
                ended_at=clock(), source_version_id=version_id,
                provider=inferred_provider, model=model, billing_mode=inferred_billing,
                observation=observation,
            )
            return "superseded"
        observed_model = (observation or {}).get("model") or model
        inserted = connection.execute("INSERT OR IGNORE INTO analyses "
                           "(version_id, brief_summary, detailed_summary, model, prompt_version, created_at, explanation_depth, primary_source_json) "
                           "VALUES (?, ?, ?, ?, 'analysis-v4', ?, ?, ?)",
                           (version_id, result["brief_summary"], result["detailed_summary"],
                            observed_model, now, requested_depth, primary_source_json)).rowcount
        analysis_id = connection.execute("SELECT id FROM analyses WHERE version_id = ?", (version_id,)).fetchone()[0]
        if inserted:
            for ordinal, takeaway in enumerate(result["takeaways"], 1):
                connection.execute("INSERT INTO takeaways (analysis_id, ordinal, kind, text) VALUES (?, ?, ?, ?)",
                                   (analysis_id, ordinal, takeaway["kind"], takeaway["text"]))
            for claim in result["claims"]:
                passage_id = claim["passage_id"]
                connection.execute("INSERT INTO claims (analysis_id, text, passage_ordinal, supported) VALUES (?, ?, ?, ?)",
                                   (analysis_id, claim["text"], passage_id, 1 <= passage_id <= passage_count))
        propose(connection, analysis_id, version_id, result)
        if inserted:
            compilation.refresh_analysis(connection, item_id, version_id)
        connection.execute("DELETE FROM automatic_failures WHERE job_id=?", (job_id,))
        connection.execute("UPDATE jobs SET status = 'proposed', refresh_requested = 0, lease_until = NULL, claim_token = NULL, last_error = NULL, retry_at = NULL, blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0, blocked_size_limit = NULL, blocked_size_declared = NULL WHERE id = ?", (job_id,))
        connection.execute("UPDATE source_items SET status = 'proposed' WHERE id = ?", (item_id,))
        duplicates.evaluate_duplicates(
            connection,
            item_id,
            now=now,
            exempt_item_id=item_id,
        )
        activity.finish_attempt(
            connection, attempt_id, status="proposed",
            outcome="Analysis committed and proposal queued.",
            ended_at=clock(), source_version_id=version_id,
            provider=inferred_provider, model=model, billing_mode=inferred_billing,
            observation=observation,
        )
    return "proposed"


def record_failure(database, attempt, decision, *, error, stage, version_id,
                   ended_dt, app_managed, admission_id, clock):
    """Persist one classified failure without allowing a stale worker to mutate the job."""
    job_id, item_id, attempt_id = attempt.job_id, attempt.item_id, attempt.attempt_id
    state, reason, retry_at = decision.state, decision.reason, decision.retry_at
    source_retry_at = decision.source_retry_at
    provider_error, pause_reason = decision.provider_error, decision.pause_reason
    observed_backoff, err_code = decision.observed_backoff, decision.error_code
    special = _special_task(attempt)
    is_topic = item_id is None and special is None
    final_task = (
        special if special
        else "topic_compilation" if is_topic
        else decision.task_type
    )
    final_provider = decision.provider
    final_model, final_billing, final_obs = decision.model, decision.billing_mode, decision.observation
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        if getattr(error, "no_inference", False):
            if admission_id is not None:
                connection.execute("DELETE FROM analysis_admissions WHERE id=?", (admission_id,))
        if not owns_lease(connection, attempt, clock()):
            activity.finish_attempt(
                connection, attempt_id, status="superseded", outcome=reason, ended_at=ended_dt,
                task_type=final_task, stage="authenticate" if getattr(error, "no_inference", False) else stage, source_version_id=version_id,
                provider=final_provider, model=final_model, billing_mode=final_billing,
                observation=final_obs, retry_at=retry_at, observed_retry_at=source_retry_at,
            )
            return "superseded"
        provider_reset = observed_backoff or retry_at
        if is_topic:
            topic, inputs = connection.execute("SELECT topic, inputs FROM jobs WHERE id=?", (job_id,)).fetchone()
            if compilation.inputs(connection, topic) != inputs:
                state, retry_at = "superseded", None
        if (app_managed and stage == "inference" and (not provider_error or item_id is None)
                and not getattr(error, "no_inference", False) and state == "retry_at"):
            connection.execute("INSERT INTO automatic_failures(job_id,failures) VALUES (?,1) ON CONFLICT(job_id) DO UPDATE SET failures=failures+1", (job_id,))
            failures = connection.execute("SELECT failures FROM automatic_failures WHERE job_id=?", (job_id,)).fetchone()[0]
            if failures >= 3:
                state, retry_at = "needs_owner_action", None
                reason = "Automatic retry limit reached (3 failed analysis admissions); capacity unknown. Resolve the provider/source issue, then Retry job."
            else:
                reason += f" Automatic retry {failures}/3; next attempt after " + ("observed reset." if observed_backoff or provider_error else "15 minutes.")
        if provider_error and (
            getattr(error, "code", None) in (401, 403)
            or getattr(error, "authentication_refused", False)
            or err_code == "subscription_sharing_user_not_eligible"
        ):
            connection.execute("INSERT OR REPLACE INTO provider_auth_pause(id,reason) VALUES (1,?)", (pause_reason or reason,))
        if provider_error or observed_backoff:
            connection.execute("INSERT OR REPLACE INTO provider_pause (id, reason, retry_at) VALUES (1, ?, ?)",
                               (pause_reason or reason, provider_reset))
        connection.execute("UPDATE jobs SET status = ?, lease_until = NULL, claim_token = NULL, "
                           "last_error = ?, retry_at = ?, "
                           "blocked_host = ?, blocked_host_reason = ?, blocked_host_approvable = ?, "
                           "blocked_size_limit = ?, blocked_size_declared = ? "
                           "WHERE id = ?", (state, reason, retry_at, decision.blocked_host,
                                            decision.blocked_host_reason, int(decision.blocked_host_approvable),
                                            decision.blocked_size_limit, decision.blocked_size_declared, job_id))
        connection.execute("UPDATE source_items SET status = ? WHERE id = ?", (state, item_id))
        activity.finish_attempt(
            connection, attempt_id, status=state, outcome=reason, ended_at=ended_dt,
            task_type=final_task, stage="authenticate" if getattr(error, "no_inference", False) else stage, source_version_id=version_id,
            provider=final_provider, model=final_model, billing_mode=final_billing,
            observation=final_obs, retry_at=retry_at, observed_retry_at=source_retry_at,
        )
    return state


def finish_acquisition(connection, attempt, vid, *, clock):
    """Leave retained content readable, preserving any committed analysis."""
    job_id, item_id, attempt_id = attempt.job_id, attempt.item_id, attempt.attempt_id
    completed = connection.execute(
        "SELECT 1 FROM analyses a JOIN proposals p ON p.analysis_id=a.id WHERE a.version_id=?",
        (vid,),
    ).fetchone()
    connection.execute(
        "UPDATE jobs SET status=?,refresh_requested=0,lease_until=NULL,claim_token=NULL,last_error=NULL,"
        "blocked_host=NULL,blocked_host_reason=NULL,blocked_host_approvable=0,"
        "blocked_size_limit=NULL,blocked_size_declared=NULL WHERE id=?",
        ("proposed" if completed else "waiting", job_id),
    )
    connection.execute(
        "UPDATE source_items SET status=? WHERE id=?",
        ("proposed" if completed else "waiting_for_inference", item_id),
    )
    if completed:
        connection.execute("DELETE FROM process_now WHERE job_id = ?", (job_id,))
    activity.finish_attempt(
        connection, attempt_id,
        status="proposed" if completed else "acquired",
        outcome=(
            "Unchanged source already analyzed; no inference call made."
            if completed
            else "Source acquired; waiting for inference."
        ),
        ended_at=clock(), task_type="source_acquisition", stage="prepare",
        source_version_id=vid, provider=None, model=None, billing_mode="local_no_inference",
        observation={
            "usage_origin": "not_applicable",
            "usage_note": (
                "Existing committed analysis preserved during acquisition; no inference call made."
                if completed
                else "Local source acquisition only; no inference call made."
            ),
        },
    )
    return "proposed" if completed else "acquired"




def admit_inference(database, attempt, *, version_id, payload, app_managed, clock, inputs=None):
    """Fence reusable results and reserve an admission immediately before inference."""
    job_id, item_id, attempt_id = attempt.job_id, attempt.item_id, attempt.attempt_id
    token = attempt.claim_token
    inferred_provider, model, inferred_billing = attempt.provider, attempt.model, attempt.billing_mode
    admission_id = None
    with connect(database) as connection:
        connection.execute("BEGIN IMMEDIATE")
        special = _special_task(attempt)
        is_topic = item_id is None and special is None
        if not owns_lease(connection, attempt, clock()):
            task_type = (
                special if special
                else "topic_compilation" if is_topic
                else "source_acquisition"
            )
            activity.finish_attempt(
                connection, attempt_id, status="superseded",
                outcome="Worker lease expired before inference; work discarded.",
                ended_at=clock(), task_type=task_type,
                stage="prepare", source_version_id=version_id, provider=None, model=None, billing_mode="local_no_inference",
                observation={"usage_origin": "not_applicable", "usage_note": "Superseded before inference."},
            )
            return "superseded", None
        if is_topic and compilation.inputs(connection, payload["topic"]) != inputs:
            connection.execute("UPDATE jobs SET status='superseded', claim_token=NULL, lease_until=NULL "
                               "WHERE id=?", (job_id,))
            connection.execute("DELETE FROM process_now WHERE job_id=?", (job_id,))
            activity.finish_attempt(connection, attempt_id, status="superseded", ended_at=clock(),
                                    outcome="Topic evidence changed before inference.",
                                    observation={"usage_origin": "not_applicable"})
            return "superseded", None
        if item_id is not None and connection.execute(
            "SELECT 1 FROM analyses a JOIN proposals p ON p.analysis_id = a.id WHERE a.version_id = ?",
            (version_id,),
        ).fetchone():
            connection.execute(
                "UPDATE jobs SET status = 'proposed', refresh_requested = 0, lease_until = NULL, "
                "claim_token = NULL, last_error = NULL, retry_at = NULL WHERE id = ?",
                (job_id,),
            )
            connection.execute("UPDATE source_items SET status = 'proposed' WHERE id = ?", (item_id,))
            connection.execute("DELETE FROM process_now WHERE job_id = ?", (job_id,))
            activity.finish_attempt(
                connection, attempt_id, status="proposed",
                outcome="Reused existing committed analysis; no inference call made.",
                ended_at=clock(), task_type="source_acquisition",
                stage="prepare", source_version_id=version_id, provider=None, model=None, billing_mode="local_no_inference",
                observation={"usage_origin": "not_applicable", "usage_note": "Existing committed analysis reused; no inference call made."},
            )
            return "proposed", None
        if item_id is not None:
            payload['existing_topics'] = [row[0] for row in connection.execute('SELECT topic FROM knowledge_pages ORDER BY topic LIMIT 100')]
        if app_managed:
            admission_id = connection.execute(
                "INSERT INTO analysis_admissions(job_id, admitted_at, claim_token) VALUES (?, ?, ?)",
                (job_id, clock().isoformat(), token),
            ).lastrowid
            connection.execute("DELETE FROM process_now WHERE job_id = ?", (job_id,))
        connection.execute("UPDATE source_items SET status='analyzing' WHERE id=?", (item_id,))
        activity.mark_inference_started(
            connection, attempt_id, source_version_id=version_id,
            provider=inferred_provider, model=model, billing_mode=inferred_billing,
        )
    return None, admission_id

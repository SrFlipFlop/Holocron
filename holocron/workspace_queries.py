"""Batched source-library metadata and search queries."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import Any
from urllib.parse import urlsplit
from . import acquisition_policy, activity_queries, recovery, scheduling, social, source_links
from .redaction import redact_text
from .scheduling import JobState

LATEST_EDGE = (
    f'sa.relation IN {source_links.RELATIONS_SQL} AND sa.id=(SELECT MAX(id) '
    f'FROM source_associations WHERE origin_item_id=sa.origin_item_id AND relation IN {source_links.RELATIONS_SQL})'
)
LATEST_EDGES = 'SELECT origin_item_id,target_item_id FROM source_associations sa WHERE ' + LATEST_EDGE
ANCESTORS = (
    'WITH RECURSIVE latest_edges AS (' + LATEST_EDGES + '), '
    'ancestors(target,origin) AS (SELECT target_item_id,origin_item_id FROM latest_edges UNION '
    'SELECT a.target,e.origin_item_id FROM ancestors a JOIN latest_edges e ON e.target_item_id=a.origin) '
)
TITLE = ('COALESCE((SELECT title FROM source_versions WHERE item_id=i.id ORDER BY id DESC LIMIT 1),'
         '(SELECT title FROM discoveries WHERE item_id=i.id ORDER BY id LIMIT 1),i.original_url)')

_RESOLVED_SQL = (
    "(i.status = 'resolved' OR EXISTS("
    "SELECT 1 FROM source_associations sa WHERE sa.origin_item_id = i.id "
    f"AND sa.relation IN {source_links.RELATIONS_SQL}))"
)
# Match recovery.explain_acquisition_failure, using the job index for the
# latest attempt and retained-source diagnostics for pre-attempt history.
_FAILED_SQL = (
    "(i.status IN ('needs_owner_action','retry_at') "
    "OR COALESCE(j.status IN ('needs_owner_action','retry_at'), 0))"
)
ANALYSIS_FAILURE_SQL = (
    f"(CASE WHEN {_FAILED_SQL} THEN ("
    "COALESCE((SELECT a.task_type='source_analysis' OR a.stage IN ('inference','authenticate') "
    "FROM processing_attempts a WHERE a.job_id=j.id ORDER BY a.id DESC LIMIT 1), 0) "
    "OR (COALESCE(j.last_error,'') GLOB 'Provider HTTP*' "
    "OR COALESCE(j.last_error,'') GLOB 'Provider pause*' "
    "OR COALESCE(j.last_error,'') GLOB 'Automatic retry limit*') "
    "AND EXISTS(SELECT 1 FROM source_versions v WHERE v.item_id=i.id)"
    ") ELSE 0 END)"
)
BLOCKED_SQL = (
    f"(NOT {_RESOLVED_SQL} AND ("
    f"({_FAILED_SQL} AND NOT {ANALYSIS_FAILURE_SQL}) "
    "OR EXISTS(SELECT 1 FROM recovery_drafts rd WHERE rd.item_id = i.id AND rd.active = 1) "
    "OR EXISTS(SELECT 1 FROM social_post_contexts spc WHERE spc.item_id = i.id AND spc.resolution_state = 'needs_selection')"
    "))"
)
_READY_SQL = (
    f"(NOT {_RESOLVED_SQL} AND NOT {BLOCKED_SQL} AND ("
    "i.status = 'proposed' OR j.status = 'proposed'"
    "))"
)
_WORKING_SQL = (
    f"(NOT {_RESOLVED_SQL} AND NOT {BLOCKED_SQL} AND NOT {_READY_SQL} AND ("
    "i.status IN ('captured','preparing','waiting_for_inference','analyzing') "
    "OR j.status IN ('waiting','preparing','running')"
    "))"
)
_STATUS_SQL = {
    'blocked': BLOCKED_SQL,
    'ready': _READY_SQL,
    'working': _WORKING_SQL,
}

def _usage_rollup(connection, now_iso):
    """Combine provider aggregate buckets while keeping measured, estimated, and unavailable separate."""
    buckets = activity_queries.aggregates(connection, None, None, now_iso, "provider")
    rollup: dict[str, Any] = {
        "total_attempts": 0,
        "measured_attempts": 0,
        "estimated_attempts": 0,
        "unavailable_attempts": 0,
        "no_inference_attempts": 0,
        "partial_measured": 0,
        "in_qty": None,
        "in_known": 0,
        "out_qty": None,
        "out_known": 0,
        "tot_qty": None,
        "tot_known": 0,
        "est_in": None,
        "est_in_known": 0,
        "est_out": None,
        "est_out_known": 0,
        "units": set(),
        "est_units": set(),
        "billing_modes": set(),
    }
    for bucket in buckets.values():
        rollup["total_attempts"] += bucket["attempts"] or 0
        rollup["measured_attempts"] += bucket["measured_attempts"] or 0
        rollup["estimated_attempts"] += bucket["estimated_attempts"] or 0
        rollup["unavailable_attempts"] += bucket["unavailable_attempts"] or 0
        rollup["no_inference_attempts"] += bucket["no_inference_attempts"] or 0
        rollup["partial_measured"] += bucket["partial_measured"] or 0
        for qty_key, known_key in (
            ("in_qty", "in_known"),
            ("out_qty", "out_known"),
            ("tot_qty", "tot_known"),
            ("est_in", "est_in_known"),
            ("est_out", "est_out_known"),
        ):
            qty = bucket.get(qty_key)
            known = bucket.get(known_key) or 0
            if known and qty is not None:
                rollup[qty_key] = (rollup[qty_key] or 0) + qty
                rollup[known_key] += known
        rollup["units"].update(bucket["units"])
        rollup["est_units"].update(bucket["est_units"])
        rollup["billing_modes"].update(bucket["billing_modes"])
    rollup["units"] = sorted(rollup["units"])
    rollup["est_units"] = sorted(rollup["est_units"])
    rollup["billing_modes"] = sorted(rollup["billing_modes"])
    return rollup


def shell_summary(connection, *, now=None):
    """Return bounded aggregate counts, topics, and engine status for the workspace shell."""
    now_dt = now or datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    total_items, blocked_count, ready_count, working_count = connection.execute(
        f"SELECT COUNT(*), "
        f"COALESCE(SUM(CASE WHEN {BLOCKED_SQL} THEN 1 ELSE 0 END), 0), "
        f"COALESCE(SUM(CASE WHEN {_READY_SQL} THEN 1 ELSE 0 END), 0), "
        f"COALESCE(SUM(CASE WHEN {_WORKING_SQL} THEN 1 ELSE 0 END), 0) "
        "FROM source_items i LEFT JOIN jobs j ON j.item_id = i.id"
    ).fetchone()
    waiting_count, running_count = connection.execute(
        "SELECT "
        "COALESCE(SUM(CASE WHEN status = 'waiting' THEN 1 ELSE 0 END), 0), "
        "COALESCE(SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END), 0) "
        "FROM jobs"
    ).fetchone()
    sources_count = connection.execute("SELECT COUNT(*) FROM discovery_sources").fetchone()[0]
    priorities_count = connection.execute("SELECT COUNT(*) FROM priorities WHERE archived_at IS NULL").fetchone()[0]
    topic_rows = connection.execute(
        "SELECT topic, COUNT(DISTINCT item_id) FROM topic_memberships "
        "WHERE TRIM(topic) <> '' "
        "GROUP BY topic ORDER BY LOWER(topic), topic LIMIT 20"
    ).fetchall()
    snapshot = scheduling.load_snapshot(connection, now_dt)
    policy = snapshot.policy
    cutoff = (now_dt - timedelta(hours=24)).isoformat()
    admitted_24h = connection.execute(
        "SELECT COUNT(*) FROM analysis_admissions WHERE admitted_at > ?",
        (cutoff,),
    ).fetchone()[0]
    auth_pause = redact_text(snapshot.auth_pause) if snapshot.auth_pause else None
    provider_pause = (
        (redact_text(snapshot.provider_pause[0]), snapshot.provider_pause[1])
        if snapshot.provider_pause
        else None
    )
    last_error = redact_text(policy["last_analysis_error"]) if policy["last_analysis_error"] else None
    return {
        "total_items": total_items,
        "blocked_count": blocked_count,
        "ready_count": ready_count,
        "working_count": working_count,
        "waiting_count": waiting_count,
        "running_count": running_count,
        "sources_count": sources_count,
        "priorities_count": priorities_count,
        "topics": [(topic, count) for topic, count in topic_rows],
        "analysis_enabled": bool(policy["analysis_enabled"]),
        "discovery_enabled": bool(policy["discovery_enabled"]),
        "auto_approve_personal_links": bool(policy["auto_approve_personal_links"]),
        "respect_personal_robots": bool(policy["respect_personal_robots"]),
        "explanation_depth": policy["explanation_depth"],
        "provider": policy["provider"],
        "model": policy["model"],
        "agy_model": policy["agy_model"],
        "plan_consented_at": policy["plan_consented_at"],
        "agy_consented_at": policy["agy_consented_at"],
        "personal_approved_hosts": list(policy.get("personal_approved_hosts") or []),
        "workload_cap": policy["workload_cap"],
        "admitted_24h": admitted_24h,
        "has_pause": bool(snapshot.auth_pause or snapshot.provider_pause),
        "auth_pause": auth_pause,
        "provider_pause": provider_pause,
        "last_analysis_status": policy["last_analysis_status"],
        "last_analysis_at": policy["last_analysis_at"],
        "last_analysis_error": last_error,
        "usage": _usage_rollup(connection, now_iso),
    }


def live_state_version(connection, *, item_id=None, status_data=None):
    """Return an opaque digest representing current workspace and optional item state."""
    digest = hashlib.sha256()

    def feed(label, value):
        digest.update(label.encode("utf-8"))
        digest.update(b":")
        digest.update(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8"))
        digest.update(b"\n")

    if status_data is not None:
        feed("status", {k: v for k, v in status_data.items() if k != "state_version"})
    feed(
        "item_counts",
        connection.execute(
            "SELECT status, COUNT(*), COALESCE(MAX(id), 0) FROM source_items GROUP BY status ORDER BY status"
        ).fetchall(),
    )
    feed(
        "active_items",
        connection.execute(
            "SELECT id, status FROM source_items WHERE status NOT IN ('proposed', 'resolved') "
            "ORDER BY id DESC LIMIT 200"
        ).fetchall(),
    )
    feed(
        "job_counts",
        connection.execute(
            "SELECT COUNT(*), COALESCE(MAX(id), 0), COALESCE(SUM(attempts), 0) FROM jobs"
        ).fetchone(),
    )
    feed(
        "active_jobs",
        connection.execute(
            "SELECT id, item_id, status, attempts, retry_at, lease_until, priority, refresh_requested, "
            "LENGTH(COALESCE(last_error, '')), COALESCE(blocked_host, ''), "
            "blocked_size_limit, blocked_size_declared, next_max_bytes "
            "FROM jobs WHERE status NOT IN ('proposed', 'resolved', 'superseded') "
            "ORDER BY id DESC LIMIT 200"
        ).fetchall(),
    )
    feed(
        "attempts",
        connection.execute(
            "SELECT id, job_id, stage, status, ended_at, total_quantity "
            "FROM processing_attempts ORDER BY id DESC LIMIT 20"
        ).fetchall(),
    )
    feed(
        "versions",
        connection.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM source_versions").fetchone(),
    )
    feed(
        "analyses",
        connection.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM analyses").fetchone(),
    )
    feed(
        "proposals",
        connection.execute(
            "SELECT COUNT(*), COALESCE(MAX(id), 0), "
            "COALESCE(SUM(CASE WHEN status='pending' THEN 1 ELSE 0 END), 0) FROM proposals"
        ).fetchone(),
    )
    feed(
        "drafts",
        connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(revision), 0), "
            "COALESCE(SUM(CASE WHEN active=1 THEN 1 ELSE 0 END), 0) FROM recovery_drafts"
        ).fetchone(),
    )
    feed(
        "associations",
        connection.execute(
            "SELECT COUNT(*), COALESCE(MAX(id), 0), "
            f"COALESCE(SUM(CASE WHEN relation IN {source_links.RELATIONS_SQL} THEN 1 ELSE 0 END), 0) "
            "FROM source_associations"
        ).fetchone(),
    )
    feed(
        "duplicate_candidates",
        connection.execute(
            "SELECT COUNT(*), COALESCE(MAX(id), 0), "
            "COALESCE(SUM(CASE WHEN status='pending' THEN 1 ELSE 0 END), 0) "
            "FROM duplicate_candidates"
        ).fetchone(),
    )
    feed(
        "duplicate_convergences",
        connection.execute(
            "SELECT COUNT(*), COALESCE(MAX(id), 0), "
            "COALESCE(SUM(CASE WHEN reverted_at IS NULL THEN 1 ELSE 0 END), 0) "
            "FROM duplicate_convergences"
        ).fetchone(),
    )
    feed(
        "topics",
        connection.execute("SELECT COUNT(*), COUNT(DISTINCT topic) FROM topic_memberships").fetchone(),
    )
    feed(
        "topic_choices",
        connection.execute(
            "SELECT item_id, topic FROM topic_choices ORDER BY item_id"
        ).fetchall(),
    )
    feed(
        "topic_aliases",
        connection.execute(
            "SELECT original, topic FROM topic_aliases ORDER BY original"
        ).fetchall(),
    )
    feed(
        "priorities",
        connection.execute(
            "SELECT id, kind, title, description, updated_at, archived_at "
            "FROM priorities ORDER BY id"
        ).fetchall(),
    )
    feed(
        "rating_corrections",
        connection.execute(
            "SELECT COUNT(*), COALESCE(MAX(corrected_at), ''), "
            "COALESCE(SUM(item_id * 31 + score), 0) FROM rating_corrections"
        ).fetchone(),
    )
    feed(
        "rating_assessments",
        connection.execute(
            "SELECT COUNT(*), COALESCE(MAX(computed_at), ''), "
            "COALESCE(SUM(item_id * 31 + COALESCE(score, 0)), 0) FROM rating_assessments"
        ).fetchone(),
    )
    feed(
        "social_select",
        connection.execute(
            "SELECT COUNT(*) FROM social_post_contexts WHERE resolution_state='needs_selection'"
        ).fetchone(),
    )
    if isinstance(item_id, int) and 0 < item_id <= 2**63 - 1:
        feed(
            "item_row",
            connection.execute("SELECT status FROM source_items WHERE id=?", (item_id,)).fetchone(),
        )
        feed(
            "item_job",
            connection.execute(
                "SELECT status, attempts, retry_at, lease_until, priority, refresh_requested, "
                "LENGTH(COALESCE(last_error, '')), COALESCE(blocked_host, ''), "
                "blocked_size_limit, blocked_size_declared, next_max_bytes "
                "FROM jobs WHERE item_id=?",
                (item_id,),
            ).fetchone(),
        )
        feed(
            "item_version",
            connection.execute(
                "SELECT id FROM source_versions WHERE item_id=? ORDER BY id DESC LIMIT 1",
                (item_id,),
            ).fetchone(),
        )
        feed(
            "item_analysis",
            connection.execute(
                "SELECT a.id FROM analyses a JOIN source_versions v ON v.id=a.version_id "
                "WHERE v.item_id=? ORDER BY a.id DESC LIMIT 1",
                (item_id,),
            ).fetchone(),
        )
        feed(
            "item_attempt",
            connection.execute(
                "SELECT id, stage, status, ended_at FROM processing_attempts "
                "WHERE item_id=? ORDER BY id DESC LIMIT 1",
                (item_id,),
            ).fetchone(),
        )
        feed(
            "item_draft",
            connection.execute(
                "SELECT revision FROM recovery_drafts WHERE item_id=? AND active=1",
                (item_id,),
            ).fetchone(),
        )
        feed(
            "item_proposals",
            connection.execute(
                "SELECT p.id, p.status FROM proposals p "
                "JOIN analyses a ON a.id=p.analysis_id "
                "JOIN source_versions v ON v.id=a.version_id "
                "WHERE v.item_id=? ORDER BY p.id DESC LIMIT 20",
                (item_id,),
            ).fetchall(),
        )
        feed(
            "item_duplicates",
            connection.execute(
                "SELECT id, status, primary_item_id FROM duplicate_candidates "
                "WHERE item_a_id=? OR item_b_id=? ORDER BY id DESC LIMIT 20",
                (item_id, item_id),
            ).fetchall(),
        )
    return digest.hexdigest()[:24]


def matching_source_ids(connection, query, *, limit=None, offset=0):
    """Find source identities using retained explanations and attributed discovery context."""
    connection.create_function('casefold', 1, lambda value: (value or '').casefold(), deterministic=True)
    terms = [
        TITLE,
        '(SELECT group_concat(title || char(10) || COALESCE(a.brief_summary,\'\') || char(10) || COALESCE(a.detailed_summary,\'\'),char(10)) '
        'FROM source_versions v LEFT JOIN analyses a ON a.version_id=v.id WHERE v.item_id=i.id)',
        '(SELECT group_concat(t.text,char(10)) FROM takeaways t JOIN analyses a ON a.id=t.analysis_id JOIN source_versions v ON v.id=a.version_id WHERE v.item_id=i.id)',
        '(SELECT group_concat(c.text,char(10)) FROM claims c JOIN analyses a ON a.id=c.analysis_id JOIN source_versions v ON v.id=a.version_id WHERE v.item_id=i.id)',
        '(SELECT group_concat(topic,char(10)) FROM grouped_proposals WHERE item_id=i.id)',
        '(SELECT group_concat(commentary,char(10)) FROM social_post_contexts WHERE item_id IN (SELECT origin FROM ancestors WHERE target=i.id))',
    ]
    tail, params = '', [query.casefold()] * len(terms)
    if limit is not None:
        tail = ' LIMIT ? OFFSET ?'
        params.extend((limit, offset))
    return [row[0] for row in connection.execute(
        ANCESTORS + 'SELECT i.id FROM source_items i WHERE (' +
        ' OR '.join('instr(casefold(' + term + '),?)>0' for term in terms) +
        ") AND NOT EXISTS (SELECT 1 FROM source_associations sa "
        "WHERE sa.origin_item_id=i.id AND sa.relation='duplicate_convergence')"
        ' ORDER BY i.id DESC' + tail,
        params,
    )]


def extract_host(original_url):
    """Return a display hostname for http(s) URLs or 'Owner text' otherwise."""
    if not isinstance(original_url, str) or not original_url.startswith(('http://', 'https://')):
        return 'Owner text'
    try:
        hostname = (urlsplit(original_url).hostname or '').lower().rstrip('.')
    except ValueError:
        return ''
    if hostname.startswith('www.'):
        hostname = hostname[4:]
    return hostname


def estimate_read_time(char_count):
    """Estimate reading duration from retained passage character count."""
    if not char_count or char_count <= 0:
        return ''
    minutes = max(1, round(char_count / 1100))
    return f'{minutes} min'


def card_status(item):
    """Classify a source item into one calm display status key and label."""
    if item.get('resolved'):
        return 'resolved', 'Resolved'
    if item.get('analysis_failure') and not (item.get('has_recovery_draft') or item.get('needs_selection')):
        return 'analysis', 'Retry scheduled' if item['job'] == 'retry_at' else 'Analysis paused'
    if (
        item['status'] in ('needs_owner_action', 'retry_at')
        or item['job'] in ('needs_owner_action', 'retry_at')
        or item.get('has_recovery_draft')
        or item.get('needs_selection')
    ):
        return 'blocked', '5s fix'
    if item['status'] == 'discovered' and not item['job']:
        return 'discovered', 'Discovered'
    if item['status'] == 'proposed' or item['job'] == 'proposed':
        return 'ready', 'Ready'
    return 'working', 'Working'


def plain_blocker(item):
    """Return one plain-English sentence describing why acquisition stopped."""
    if item.get('needs_selection'):
        return 'Multiple plausible source links found — pick the one you want Holocron to read.'
    if item.get('has_recovery_draft'):
        return 'You have an unfinished recovery draft saved locally for this capture.'
    host = (item.get('host') or '').lower()
    is_linkedin = host in ('lnkd.in', 'linkedin.com') or host.endswith('.linkedin.com')
    is_x = host in ('x.com', 'twitter.com') or host.endswith(('.x.com', '.twitter.com'))
    err = (item.get('error') or '').lower()
    if item.get('blocked_host') and item.get('blocked_host_approvable'):
        return f"{item['blocked_host']} needs your approval before Holocron reads it automatically."
    if 'robots rules disallow' in err or ('robots.txt' in err and 'disallow' in err):
        return "This publisher's robots rules block automated fetching — open it to add a direct link or paste text."
    if (
        'http 401' in err or 'http 403' in err or 'http error 401' in err or 'http error 403' in err
        or 'access denied' in err or 'without authentication' in err
        or 'login' in err or 'sign in' in err
        or item.get('blocked_host_reason') == 'login_wall'
    ):
        if is_linkedin:
            return "LinkedIn requires sign-in, so Holocron couldn't read this post automatically."
        if is_x:
            return "X requires sign-in, so Holocron couldn't read this post automatically."
        return "This site requires sign-in or blocked automated access — open it to paste the link or text."
    if 'exceeds the configured size limit' in err or 'too large' in err:
        if 'robots.txt' in err:
            return f"This site's robots.txt exceeded the {acquisition_policy.ROBOTS_MAX_BYTES:,}-byte limit — open it and paste the text."
        if item.get('blocked_size_limit'):
            limit_val = int(item['blocked_size_limit'])
            if limit_val >= acquisition_policy.HARD_MAX_DOWNLOAD_BYTES:
                return f"This page exceeded the {limit_val:,}-byte (4 MiB) hard download limit — open it and paste the text."
            return (
                f"This page exceeded the {limit_val:,}-byte HTML download limit — retry once up to "
                f"{acquisition_policy.LARGER_DOWNLOAD_MAX_BYTES:,} bytes (4 MiB) or paste the text."
            )
        return "This page was too large to fetch automatically — open it and paste the text or a direct HTML link."
    if any(p in err for p in (
        'must be an html page',
        'too little extractable text', 'no source text was extracted', 'unsupported', '.pdf',
    )):
        return "This page couldn't be read cleanly automatically — open it and paste the text or a direct HTML link."
    if any(p in err for p in (
        'approve this publisher host', 'host approval required', 'holocron_allowed_hosts',
        'private address', 'port is not allowed', 'downgrade from https to http',
    )):
        return "Automated fetching was stopped by your host approval or safe-fetch policy."
    if '429' in err or 'rate limit' in err:
        return "The publisher asked Holocron to slow down — retry later or paste the text now."
    if '404' in err or '410' in err:
        return "This page wasn't found at the publisher — check the link or paste the text directly."
    if any(p in err for p in (
        'time budget', 'timeout', 'could not be resolved', 'urlerror', 'oserror',
        'ssl', 'connection', 'incompleteread', 'redirect', 'unavailable', 'temporary',
        'http 500', 'http 502', 'http 503', 'http 504', 'http error 50',
    )):
        return "The publisher timed out or was temporarily unavailable — retry later or paste the text now."
    if is_linkedin:
        return "LinkedIn couldn't be read automatically — open the post to add the direct link or paste text."
    if is_x:
        return "X couldn't be read automatically — open the post to add the direct link or paste text."
    if item['status'] == 'retry_at' or item['job'] == 'retry_at':
        return "Holocron is waiting to retry this source automatically — or open it to paste the text now."
    return "Holocron couldn't read this source automatically — open it to add a direct link or paste text."


def analysis_failure_summary(job_status):
    if job_status == 'retry_at':
        return 'Analysis will retry automatically when eligible. The source is already retained.'
    return 'Analysis stopped. Check Processing & usage, then retry the job from the source item.'


def working_summary(item):
    """Describe processing or the next action for a non-ready source."""
    if item.get('analysis_failure'):
        return analysis_failure_summary(item['job'])
    if item['status'] == 'discovered' and not item['job']:
        return 'Open the full source item and choose Promote for analysis to start reading it.'
    if item['status'] == 'preparing':
        return 'Acquiring readable source content in the background…'
    if item['status'] == 'analyzing' or item['job'] == 'running':
        return 'Analysis in progress — extracting summary and key takeaways…'
    if item['status'] == 'waiting_for_inference':
        return 'Source retained — waiting for analysis to extract summary and takeaways…'
    if item.get('next_max_bytes'):
        return (
            f'One-time larger download queued (up to {int(item["next_max_bytes"]):,} bytes / 4 MiB); '
            'ordinary limits apply afterward.'
        )
    return 'Waiting for analysis in the background…'


def source_items(
    connection,
    *,
    item_ids=None,
    status_filter=None,
    topic_filter=None,
    limit=None,
    offset=0,
    include_card_metadata=False,
    include_takeaway_counts=False,
    exclude_converged_duplicates=False,
):
    clauses, params = [], []
    if exclude_converged_duplicates:
        clauses.append(
            "NOT EXISTS (SELECT 1 FROM source_associations sa "
            "WHERE sa.origin_item_id = i.id AND sa.relation = 'duplicate_convergence')"
        )
    if item_ids is not None:
        if not item_ids:
            return []
        clauses.append('i.id IN (' + ','.join('?' for _ in item_ids) + ')')
        params.extend(item_ids)
    if status_filter in _STATUS_SQL:
        clauses.append(_STATUS_SQL[status_filter])
    if topic_filter:
        clauses.append(
            'EXISTS(SELECT 1 FROM topic_memberships ti WHERE ti.item_id = i.id AND ti.topic = ?)'
        )
        params.append(topic_filter)
    where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
    tail = ' ORDER BY i.id DESC'
    if limit is not None:
        tail += ' LIMIT ? OFFSET ?'
        params.extend((limit, offset))
    rows = connection.execute(
        'SELECT i.id,' + TITLE + ',i.original_url,i.status,i.created_at,'
        'j.status,j.last_error,j.id,j.retry_at,j.lease_until,j.attempts,'
        'j.blocked_host,j.blocked_host_reason,'
        "(j.status='needs_owner_action' AND j.acquisition_scope='personal' AND j.blocked_host_approvable), "
        f'{ANALYSIS_FAILURE_SQL}, '
        'j.blocked_size_limit,j.blocked_size_declared,j.next_max_bytes '
        'FROM source_items i LEFT JOIN jobs j ON j.item_id=i.id' + where + tail, params,
    ).fetchall()
    if not rows:
        return []
    ids = {row[0] for row in rows}
    placeholders = ','.join('?' for _ in ids)
    # Walk only ancestors and successors of displayed sources. Keep the latest
    # edge check inside each indexed step rather than hydrating the whole graph.
    edges = dict(connection.execute(
        'WITH RECURSIVE ancestors(origin,target) AS ('
        'SELECT sa.origin_item_id,sa.target_item_id FROM source_associations sa WHERE ' + LATEST_EDGE +
        f' AND sa.target_item_id IN ({placeholders}) UNION '
        'SELECT sa.origin_item_id,sa.target_item_id FROM source_associations sa JOIN ancestors a '
        'ON sa.target_item_id=a.origin WHERE ' + LATEST_EDGE + '), '
        'successors(origin,target) AS ('
        'SELECT sa.origin_item_id,sa.target_item_id FROM source_associations sa WHERE ' + LATEST_EDGE +
        f' AND sa.origin_item_id IN ({placeholders}) UNION '
        'SELECT sa.origin_item_id,sa.target_item_id FROM source_associations sa JOIN successors s '
        'ON sa.origin_item_id=s.target WHERE ' + LATEST_EDGE + ') '
        'SELECT origin,target FROM ancestors UNION SELECT origin,target FROM successors',
        [*ids, *ids],
    ))
    reverse = defaultdict(list)
    for origin, target in edges.items():
        reverse[target].append(origin)
    origins = {}
    terminals = {}
    for item_id in ids:
        seen, pending = {item_id}, list(reverse[item_id])
        found = []
        while pending:
            origin = pending.pop()
            if origin in seen:
                continue
            seen.add(origin)
            found.append(origin)
            pending.extend(reverse[origin])
        origins[item_id] = sorted(found)
        seen, target = set(), item_id
        while target in edges:
            if target in seen:
                raise ValueError('Direct source link would create a circular reference.')
            seen.add(target)
            target = edges[target]
        if target != item_id:
            terminals[item_id] = target
    context_ids = ids.union(origin for values in origins.values() for origin in values)
    placeholders = ','.join('?' for _ in context_ids)
    notes = defaultdict(list)
    for item_id, note in connection.execute(
        f"SELECT item_id,note FROM captures WHERE item_id IN ({placeholders}) AND note<>'' ORDER BY id", tuple(context_ids),
    ):
        notes[item_id].append((note,))
    contexts = social.linked_contexts(connection, context_ids)
    labels = social.pasted_labels(connection, context_ids) if include_card_metadata else {}
    draft_ids = recovery.draft_item_ids(connection, ids)
    targets = {}
    if terminals:
        placeholders = ','.join('?' for _ in set(terminals.values()))
        targets = {row[0]: row[:2] for row in connection.execute(
            f'SELECT i.id,{TITLE} FROM source_items i WHERE i.id IN ({placeholders})', tuple(set(terminals.values())),
        )}
    meta_by_item = {}
    topic_by_item = {}
    takeaway_counts = {}
    if include_card_metadata:
        id_placeholders = ','.join('?' for _ in ids)
        id_tuple = tuple(ids)
        analysis_ids = []
        for (
            m_item_id,
            version_id,
            publisher,
            published_at,
            observed_at,
            coverage,
            provenance,
            analysis_id,
            brief_summary,
            char_count,
        ) in connection.execute(
            'SELECT v.item_id, v.id, v.publisher, v.published_at, v.observed_at, '
            'v.coverage, v.provenance, a.id, a.brief_summary, '
            'COALESCE((SELECT SUM(LENGTH(p.text)) FROM passages p WHERE p.version_id = v.id), 0) '
            'FROM source_versions v '
            'LEFT JOIN analyses a ON a.version_id = v.id '
            f'WHERE v.id IN (SELECT MAX(id) FROM source_versions WHERE item_id IN ({id_placeholders}) GROUP BY item_id)',
            id_tuple,
        ):
            meta_by_item[m_item_id] = {
                'version_id': version_id,
                'publisher': publisher,
                'published_at': published_at,
                'observed_at': observed_at,
                'coverage': coverage,
                'provenance': provenance,
                'analysis_id': analysis_id,
                'brief_summary': brief_summary or '',
                'read_time': estimate_read_time(char_count),
            }
            if analysis_id is not None:
                analysis_ids.append(analysis_id)
        # Batch 2: latest effective topic per item (owner grouping takes precedence),
        # falling back to published knowledge_pages.topic for cited items without a proposal topic.
        for t_item_id, t_name in connection.execute(
            f'SELECT item_id, topic FROM grouped_proposals WHERE item_id IN ({id_placeholders}) '
            'ORDER BY id DESC',
            id_tuple,
        ):
            cleaned = (t_name or '').strip()
            if cleaned and t_item_id not in topic_by_item:
                topic_by_item[t_item_id] = cleaned
        missing_topic_ids = tuple(item_id for item_id in ids if item_id not in topic_by_item)
        if missing_topic_ids:
            mt_placeholders = ','.join('?' for _ in missing_topic_ids)
            for t_item_id, t_name in connection.execute(
                'SELECT sv.item_id, kp.topic '
                'FROM grouped_pages kp '
                'JOIN page_versions pv ON pv.id = (SELECT id FROM page_versions WHERE page_id = kp.id ORDER BY id DESC LIMIT 1) '
                'JOIN json_each(pv.citations) c '
                "JOIN source_versions sv ON sv.id = json_extract(c.value, '$.version') "
                f'WHERE sv.item_id IN ({mt_placeholders}) '
                'ORDER BY pv.id DESC',
                missing_topic_ids,
            ):
                cleaned = (t_name or '').strip()
                if cleaned and t_item_id not in topic_by_item:
                    topic_by_item[t_item_id] = cleaned
        if include_takeaway_counts and analysis_ids:
            a_placeholders = ','.join('?' for _ in analysis_ids)
            for aid, count in connection.execute(
                f'SELECT analysis_id, COUNT(*) FROM takeaways WHERE analysis_id IN ({a_placeholders}) GROUP BY analysis_id',
                tuple(analysis_ids),
            ):
                takeaway_counts[aid] = count
            for aid in analysis_ids:
                takeaway_counts.setdefault(aid, 0)
    result = []
    for (
        i,
        t,
        url,
        status,
        created_at,
        job,
        error,
        jid,
        retry,
        lease,
        attempts,
        blocked_host,
        blocked_host_reason,
        blocked_host_approvable,
        analysis_failure,
        blocked_size_limit,
        blocked_size_declared,
        next_max_bytes,
    ) in rows:
        meta = meta_by_item.get(i, {})
        analysis_id = meta.get('analysis_id')
        takeaway_count = (
            takeaway_counts.get(analysis_id, 0)
            if (include_card_metadata and include_takeaway_counts and analysis_id is not None)
            else None
        )
        result.append(dict(
            id=i, title=t, original_url=url, status=status, created_at=created_at,
            job=job, job_id=jid, error=error,
            job_row=JobState(item_id=i, status=job, retry_at=retry, lease_until=lease, attempts=attempts, last_error=error),
            analysis_failure=bool(analysis_failure),
            blocked_host=blocked_host, blocked_host_reason=blocked_host_reason,
            blocked_host_approvable=bool(blocked_host_approvable),
            blocked_size_limit=blocked_size_limit,
            blocked_size_declared=blocked_size_declared,
            next_max_bytes=next_max_bytes,
            resolved=status == "resolved" or i in edges,
            resolved_target=targets.get(terminals.get(i)),
            needs_selection=bool(contexts.get(i, {}).get('resolution_state') == 'needs_selection' and contexts[i]['candidates']),
            has_recovery_draft=i in draft_ids,
            notes=notes[i], linked_notes=[note for origin in origins[i] for note in notes[origin]],
            post_label=max((labels[key] for key in (i, *origins[i]) if key in labels),
                           default=(0, ""))[1],
            linked_commentary=[contexts[origin]['commentary'] for origin in origins[i]
                               if origin in contexts and contexts[origin]['commentary']],
            host=extract_host(url),
            publisher=meta.get('publisher', ''),
            published_at=meta.get('published_at'),
            observed_at=meta.get('observed_at'),
            coverage=meta.get('coverage'),
            provenance=meta.get('provenance'),
            brief_summary=meta.get('brief_summary', ''),
            read_time=meta.get('read_time', ''),
            topic=topic_by_item.get(i, ''),
            takeaway_count=takeaway_count,
        ))
    return result


def matching_page_ids(connection, query, *, limit, offset):
    """Search current pages with historical contribution titles."""
    connection.create_function('casefold', 1, lambda value: (value or '').casefold(), deterministic=True)
    terms = [
        'p.topic', 'p.title', 'pv.body',
        '(SELECT group_concat(v.title,char(10)) FROM page_sources ps JOIN source_versions v ON v.id=ps.version_id WHERE ps.page_id=p.id)',
    ]
    return [row[0] for row in connection.execute(
        'WITH current_pages AS (SELECT p.id,p.topic,p.title,pv.body,pv.citations FROM grouped_pages p '
        'JOIN page_versions pv ON pv.id=(SELECT id FROM page_versions WHERE page_id=p.id ORDER BY id DESC LIMIT 1)), '
        'page_sources(page_id,version_id) AS ('
        'SELECT pv.page_id,a.version_id FROM page_versions pv JOIN proposals p ON p.id=pv.proposal_id JOIN analyses a ON a.id=p.analysis_id '
        "UNION SELECT p.id,json_extract(c.value,'$.version') FROM current_pages p,json_each(p.citations) c) "
        'SELECT p.id FROM current_pages p JOIN current_pages pv ON pv.id=p.id WHERE ' +
        ' OR '.join('instr(casefold(' + term + '),?)>0' for term in terms) + ' ORDER BY p.topic, p.id LIMIT ? OFFSET ?',
        [query.casefold()] * len(terms) + [limit, offset],
    )]

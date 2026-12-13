"""Durable app-managed admission policy; all instants are UTC, hours are civil time."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import re

COLUMNS = {'timezone': "TEXT NOT NULL DEFAULT 'UTC'", 'hours_start': "TEXT NOT NULL DEFAULT '00:00'",
           'hours_end': "TEXT NOT NULL DEFAULT '00:00'", 'workload_cap': 'INTEGER'}


def initialize(connection):
    present = {row[1] for row in connection.execute('PRAGMA table_info(runtime_settings)')}
    for name, definition in COLUMNS.items():
        if name not in present:
            connection.execute(f'ALTER TABLE runtime_settings ADD COLUMN {name} {definition}')
    new_auth_pause = not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='provider_auth_pause'").fetchone()
    connection.execute('CREATE TABLE IF NOT EXISTS provider_auth_pause (id INTEGER PRIMARY KEY CHECK(id=1), reason TEXT NOT NULL)')
    if new_auth_pause and connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='provider_pause'").fetchone():
        connection.execute("INSERT OR IGNORE INTO provider_auth_pause(id,reason) SELECT id,reason FROM provider_pause WHERE reason LIKE 'Provider HTTP 401%' OR reason LIKE 'Provider HTTP 403%'")
    connection.execute('CREATE TABLE IF NOT EXISTS process_now (job_id INTEGER PRIMARY KEY REFERENCES jobs(id))')
    connection.execute('CREATE TABLE IF NOT EXISTS analysis_admissions (id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id), admitted_at TEXT NOT NULL)')
    if 'claim_token' not in {row[1] for row in connection.execute('PRAGMA table_info(analysis_admissions)')}:
        connection.execute('ALTER TABLE analysis_admissions ADD COLUMN claim_token TEXT')
    connection.execute('CREATE INDEX IF NOT EXISTS admission_time ON analysis_admissions(admitted_at)')
    connection.execute('CREATE TABLE IF NOT EXISTS automatic_failures (job_id INTEGER PRIMARY KEY REFERENCES jobs(id), failures INTEGER NOT NULL)')


def validate(fields, current):
    values = {name: fields.get(name, current[name]) for name in COLUMNS}
    try:
        ZoneInfo(values['timezone'])
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError('Enter an IANA timezone such as Europe/Madrid or UTC.') from None
    for name in ('hours_start', 'hours_end'):
        if not isinstance(values[name], str) or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', values[name]):
            raise ValueError('Enter allowed hours in HH:MM (00:00–23:59).')
    cap = values['workload_cap']
    if cap in ('', None):
        values['workload_cap'] = None
    else:
        if not str(cap).isascii() or not str(cap).isdigit() or not 1 <= int(cap) <= 10000:
            raise ValueError('Workload cap must be blank or 1–10000 analysis admissions per rolling 24 hours.')
        values['workload_cap'] = int(cap)
    return values


def format_time(value, policy):
    if not value:
        return 'owner action required'
    instant = datetime.fromisoformat(value) if isinstance(value, str) else value
    return instant.astimezone(ZoneInfo(policy['timezone'])).strftime('%Y-%m-%d %H:%M %z') + ' ' + policy['timezone']


def allowed(now, policy):
    wall = now.astimezone(ZoneInfo(policy['timezone'])).strftime('%H:%M')
    start, end = policy['hours_start'], policy['hours_end']
    return start == end or (start <= wall < end if start < end else wall >= start or wall < end)


def next_window(now, policy):
    # Scan real UTC minutes: gaps are skipped and both folds can admit work.
    cursor = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    for _ in range(3 * 24 * 60):
        if allowed(cursor, policy):
            return cursor
        cursor += timedelta(minutes=1)
    raise ValueError('No allowed processing time within three days.')


def eligibility(connection, job_id, now=None):
    """Return the same admission decision used by the worker and private views."""
    from . import source_links
    from .runtime import settings
    policy = settings(connection)
    now = now or datetime.now(timezone.utc)
    row = connection.execute('SELECT item_id,status,retry_at,lease_until,attempts,last_error FROM jobs WHERE id=?', (job_id,)).fetchone()
    if not row:
        return False, 'Work not found', None
    item_id, status, retry, lease, attempts, error = row
    if status == 'proposed':
        return False, 'Completed', None
    if status == 'resolved' or source_links.is_resolved(connection, item_id):
        return False, 'Linked to direct source; no further work on this capture', None
    if status == 'running' and lease and datetime.fromisoformat(lease) >= now:
        return False, 'Running; an active call may finish after pause', lease
    if not policy['analysis_enabled']:
        reason = 'Background analysis paused in Settings; enable analysis to resume'
        return False, ('Worker has not claimed this job; ' + reason if not attempts else reason), None
    pause = connection.execute('SELECT reason,retry_at FROM provider_pause WHERE id=1').fetchone()
    selected = bool(connection.execute('SELECT 1 FROM process_now WHERE job_id=?', (job_id,)).fetchone())
    cap = policy['workload_cap']
    times = connection.execute('SELECT admitted_at FROM analysis_admissions WHERE admitted_at > ? ORDER BY admitted_at DESC LIMIT ?',
                               ((now-timedelta(hours=24)).isoformat(), cap)).fetchall() if cap else []
    cap_reset = datetime.fromisoformat(times[-1][0]) + timedelta(hours=24) if cap and len(times) >= cap else None

    def next_eligible(at):
        if not at:
            return None
        instant = datetime.fromisoformat(at) if isinstance(at, str) else at
        candidates = [now, instant]
        if cap_reset:
            candidates.append(cap_reset)
        if retry:
            candidates.append(datetime.fromisoformat(retry))
        if pause and pause[1]:
            candidates.append(datetime.fromisoformat(pause[1]))
        instant = max(candidates)
        if not selected and not allowed(instant, policy):
            instant = next_window(instant, policy)
        return instant.isoformat()
    auth = connection.execute('SELECT reason FROM provider_auth_pause WHERE id=1').fetchone()
    if auth:
        return False, auth[0] + ' Owner action required for the entire backlog; reconnect or resolve eligibility, then Retry job.', None
    if status == 'needs_owner_action':
        from .activity import redact_text
        diagnostic = redact_text(error) if error else 'Resolve the reported source/provider problem.'
        return False, 'Owner action required: ' + diagnostic + ' Then Retry job; any observed provider reset still applies.', None
    if pause and (not pause[1] or datetime.fromisoformat(pause[1]) > now):
        return False, 'Provider pause: ' + pause[0], next_eligible(pause[1])
    if retry and datetime.fromisoformat(retry) > now:
        return False, 'Retry backoff; capacity unknown unless reported by provider', next_eligible(retry)
    live = connection.execute("SELECT lease_until FROM jobs WHERE status='running' AND lease_until >= ? LIMIT 1", (now.isoformat(),)).fetchone()
    if live:
        return False, 'Another job has an active lease; sequential processing', next_eligible(datetime.fromisoformat(live[0]) + timedelta(microseconds=1))
    if cap_reset:
        return False, 'Workload cap reached (analysis admissions per rolling 24 hours)', next_eligible(cap_reset)
    if not connection.execute('SELECT 1 FROM process_now WHERE job_id=?', (job_id,)).fetchone() and not allowed(now, policy):
        return False, 'Scheduled wait (' + policy['hours_start'] + '–' + policy['hours_end'] + ' ' + policy['timezone'] + ')', next_eligible(now)
    selected = connection.execute('SELECT 1 FROM process_now WHERE job_id=?', (job_id,)).fetchone()
    return True, ('Process now requested; hours bypassed once' if selected else 'Eligible for analysis') + '; provider capacity unknown', now.isoformat()


def description(connection, job_id, now=None):
    from .runtime import settings
    _, reason, next_at = eligibility(connection, job_id, now)
    if reason == 'Completed':
        return 'Completed; no further analysis queued'
    if reason == 'Linked to direct source; no further work on this capture':
        return reason
    if reason.startswith('Running;'):
        return reason + ' · Lease until: ' + format_time(next_at, settings(connection))
    return reason + ' · Next eligible: ' + format_time(next_at, settings(connection))

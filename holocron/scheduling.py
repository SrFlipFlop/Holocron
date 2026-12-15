"""Durable app-managed admission policy; all instants are UTC, hours are civil time."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import re
import sqlite3

_REAL_DATETIME = datetime
_UTC_MAX = _REAL_DATETIME.max.replace(tzinfo=timezone.utc)
_UTC_MIN = _REAL_DATETIME.min.replace(tzinfo=timezone.utc)


def _to_utc(instant):
    try:
        return instant.astimezone(timezone.utc)
    except OverflowError:
        return _UTC_MAX if instant.year >= 5000 else _UTC_MIN


def _parse_utc(value):
    instant = datetime.fromisoformat(value) if isinstance(value, str) else value
    return _to_utc(instant)


def _safe_add(instant, delta):
    try:
        return instant + delta
    except OverflowError:
        return _UTC_MAX if delta >= timedelta(0) else _UTC_MIN

COLUMNS = {'timezone': "TEXT NOT NULL DEFAULT 'UTC'", 'hours_start': "TEXT NOT NULL DEFAULT '00:00'",
           'hours_end': "TEXT NOT NULL DEFAULT '00:00'", 'workload_cap': 'INTEGER'}

MANUAL_PROVENANCES = (
    "manual capture",
    "owner-supplied source text",
    "direct-source recovery",
    "social post resolution",
    "owner-selected social link",
    "redirect resolution",
)
MANUAL_PROVENANCES_SQL = "(" + ", ".join(f"'{p}'" for p in MANUAL_PROVENANCES) + ")"


def initialize(connection):
    nested = connection.in_transaction
    if nested:
        connection.execute('SAVEPOINT scheduling_initialize')
    else:
        connection.execute('BEGIN IMMEDIATE')
    try:
        present = {row[1] for row in connection.execute('PRAGMA table_info(runtime_settings)')}
        for name, definition in COLUMNS.items():
            if name not in present:
                connection.execute(f'ALTER TABLE runtime_settings ADD COLUMN {name} {definition}')
        new_auth_pause = not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='provider_auth_pause'"
        ).fetchone()
        connection.execute(
            'CREATE TABLE IF NOT EXISTS provider_auth_pause (id INTEGER PRIMARY KEY CHECK(id=1), reason TEXT NOT NULL)'
        )
        if new_auth_pause and connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='provider_pause'"
        ).fetchone():
            connection.execute(
                "INSERT OR IGNORE INTO provider_auth_pause(id,reason) "
                "SELECT id,reason FROM provider_pause "
                "WHERE reason LIKE 'Provider HTTP 401%' OR reason LIKE 'Provider HTTP 403%'"
            )
        connection.execute('CREATE TABLE IF NOT EXISTS process_now (job_id INTEGER PRIMARY KEY REFERENCES jobs(id))')
        connection.execute(
            'CREATE TABLE IF NOT EXISTS analysis_admissions '
            '(id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id), admitted_at TEXT NOT NULL)'
        )
        if 'claim_token' not in {row[1] for row in connection.execute('PRAGMA table_info(analysis_admissions)')}:
            connection.execute('ALTER TABLE analysis_admissions ADD COLUMN claim_token TEXT')
        connection.execute('CREATE INDEX IF NOT EXISTS admission_time ON analysis_admissions(admitted_at)')
        connection.execute(
            'CREATE INDEX IF NOT EXISTS idx_analysis_admissions_claim_token '
            'ON analysis_admissions(claim_token) WHERE claim_token IS NOT NULL'
        )
        connection.execute(
            'CREATE TABLE IF NOT EXISTS automatic_failures '
            '(job_id INTEGER PRIMARY KEY REFERENCES jobs(id), failures INTEGER NOT NULL)'
        )
        if nested:
            connection.execute('RELEASE SAVEPOINT scheduling_initialize')
        else:
            connection.commit()
    except Exception:
        if nested:
            connection.execute('ROLLBACK TO SAVEPOINT scheduling_initialize')
            connection.execute('RELEASE SAVEPOINT scheduling_initialize')
        elif connection.in_transaction:
            connection.rollback()
        raise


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


def active_pauses(connection, now=None):
    """Return {'auth_pause': str | None, 'provider_pause': (reason, retry_at) | None}."""
    now = now or datetime.now(timezone.utc)
    now_utc = _to_utc(now)
    auth_pause = None
    try:
        row = connection.execute('SELECT reason FROM provider_auth_pause WHERE id=1').fetchone()
        if row:
            auth_pause = row[0]
    except sqlite3.OperationalError:
        auth_pause = None
    provider_pause = None
    try:
        row = connection.execute('SELECT reason, retry_at FROM provider_pause WHERE id=1').fetchone()
        if row and (row[1] is None or _parse_utc(row[1]) > now_utc):
            provider_pause = (row[0], row[1])
    except sqlite3.OperationalError:
        provider_pause = None
    return {'auth_pause': auth_pause, 'provider_pause': provider_pause}


def format_time(value, policy, *, tz=None):
    if not value:
        return 'owner action required'
    instant = datetime.fromisoformat(value) if isinstance(value, str) else value
    tz = tz or ZoneInfo(policy['timezone'])
    try:
        return instant.astimezone(tz).strftime('%Y-%m-%d %H:%M %z') + ' ' + policy['timezone']
    except OverflowError:
        return _to_utc(instant).strftime('%Y-%m-%d %H:%M %z') + ' UTC'


def allowed(now, policy, *, tz=None):
    start, end = policy['hours_start'], policy['hours_end']
    if start == end:
        return True
    tz = tz or ZoneInfo(policy['timezone'])
    try:
        wall = now.astimezone(tz).strftime('%H:%M')
    except OverflowError:
        wall = _to_utc(now).strftime('%H:%M')
    return start <= wall < end if start < end else wall >= start or wall < end


def _find_transition_minute(lo_utc, hi_utc, tz):
    lo_off = lo_utc.astimezone(tz).utcoffset()
    lo_m = 0
    hi_m = int((hi_utc - lo_utc).total_seconds() // 60)
    while lo_m < hi_m:
        mid = (lo_m + hi_m) // 2
        if (lo_utc + timedelta(minutes=mid)).astimezone(tz).utcoffset() == lo_off:
            lo_m = mid + 1
        else:
            hi_m = mid
    return lo_utc + timedelta(minutes=lo_m)


def next_window(now, policy, *, tz=None):
    # O(1) civil-date arithmetic: skips DST spring-forward gaps and checks both fall-back folds.
    tz = tz or ZoneInfo(policy['timezone'])
    now_utc = _to_utc(now)
    try:
        cursor = now_utc.replace(second=0, microsecond=0) + timedelta(minutes=1)
    except OverflowError:
        return now_utc
    if policy['hours_start'] == policy['hours_end'] or allowed(cursor, policy, tz=tz):
        return cursor
    clamped = False
    try:
        limit = cursor + timedelta(days=3)
    except OverflowError:
        limit = _UTC_MAX
        clamped = True
    sh, sm = map(int, policy['hours_start'].split(':'))
    eh, em = map(int, policy['hours_end'].split(':'))
    try:
        base_date = cursor.astimezone(tz).date()
    except OverflowError:
        base_date = cursor.date()
    candidates = []
    for delta_days in range(-1, 5):
        try:
            day = base_date + timedelta(days=delta_days)
        except OverflowError:
            continue
        try:
            u0 = _REAL_DATETIME(day.year, day.month, day.day, sh, sm, tzinfo=tz, fold=0).astimezone(timezone.utc)
            u1 = _REAL_DATETIME(day.year, day.month, day.day, sh, sm, tzinfo=tz, fold=1).astimezone(timezone.utc)
            candidates.append(u0)
            if u1 != u0:
                candidates.append(u1)
                if u0 > u1:
                    candidates.append(_find_transition_minute(u1, u0, tz))
        except OverflowError:
            pass
        try:
            e0 = _REAL_DATETIME(day.year, day.month, day.day, eh, em, tzinfo=tz, fold=0).astimezone(timezone.utc)
            e1 = _REAL_DATETIME(day.year, day.month, day.day, eh, em, tzinfo=tz, fold=1).astimezone(timezone.utc)
            if e0 < e1:
                candidates.append(_find_transition_minute(e0, e1, tz))
        except OverflowError:
            pass
    best = None
    for cand in candidates:
        if cursor <= cand < limit and allowed(cand, policy, tz=tz):
            if best is None or cand < best:
                best = cand
    if best is not None:
        return best
    if clamped:
        return cursor
    raise ValueError('No allowed processing time within three days.')


@dataclass
class SchedulingSnapshot:
    now: _REAL_DATETIME
    now_iso: str
    policy: dict
    tz: ZoneInfo
    auth_pause: str | None
    provider_pause: tuple[str, str | None] | None
    active_lease: str | None
    cap_reset: _REAL_DATETIME | None
    process_now_ids: frozenset[int]
    allowed_now: bool
    _next_window_from_now: _REAL_DATETIME | None = field(default=None, repr=False)

    def next_window_from_now(self):
        if self._next_window_from_now is None:
            self._next_window_from_now = next_window(self.now, self.policy, tz=self.tz)
        return self._next_window_from_now


def load_snapshot(connection, now=None):
    """Load shared scheduling state once for batch eligibility checks."""
    from .runtime import settings
    now = now or datetime.now(timezone.utc)
    now_utc = _to_utc(now)
    now_iso = now.isoformat()
    policy = settings(connection)
    tz = ZoneInfo(policy['timezone'])
    pauses = active_pauses(connection, now)
    live = connection.execute(
        "SELECT lease_until FROM jobs WHERE status='running' AND lease_until > ? LIMIT 1",
        (now_iso,),
    ).fetchone()
    cap = policy['workload_cap']
    cap_reset = None
    if cap:
        window_start = _safe_add(now_utc, -timedelta(hours=24)).isoformat()
        boundary = connection.execute(
            'SELECT admitted_at FROM analysis_admissions WHERE admitted_at > ? '
            'ORDER BY admitted_at DESC LIMIT 1 OFFSET ?',
            (window_start, cap - 1),
        ).fetchone()
        if boundary:
            cap_reset = _safe_add(_parse_utc(boundary[0]), timedelta(hours=24))
    process_now_ids = frozenset(
        row[0] for row in connection.execute('SELECT job_id FROM process_now').fetchall()
    )
    allowed_now = allowed(now, policy, tz=tz)
    return SchedulingSnapshot(
        now=now,
        now_iso=now_iso,
        policy=policy,
        tz=tz,
        auth_pause=pauses['auth_pause'],
        provider_pause=pauses['provider_pause'],
        active_lease=live[0] if live else None,
        cap_reset=cap_reset,
        process_now_ids=process_now_ids,
        allowed_now=allowed_now,
    )


def eligibility(connection, job_id, now=None, *, snapshot=None, job_row=None, resolved=None):
    """Return the same admission decision used by the worker and private views."""
    from . import source_links
    if snapshot is None:
        snapshot = load_snapshot(connection, now)
    now = snapshot.now
    now_utc = _to_utc(now)
    policy = snapshot.policy
    tz = snapshot.tz
    if job_row is None:
        job_row = connection.execute(
            'SELECT item_id,status,retry_at,lease_until,attempts,last_error FROM jobs WHERE id=?',
            (job_id,),
        ).fetchone()
    if not job_row:
        return False, 'Work not found', None
    item_id, status, retry, lease, attempts, error = job_row
    if status == 'proposed':
        return False, 'Completed', None
    if status == 'resolved' or (source_links.is_resolved(connection, item_id) if resolved is None else resolved):
        return False, 'Linked to direct source; no further work on this capture', None
    if status == 'running' and lease and _parse_utc(lease) > now_utc:
        return False, 'Running; an active call may finish after pause', lease
    if not policy['analysis_enabled']:
        reason = 'Background analysis paused in Settings; enable analysis to resume'
        return False, ('Worker has not claimed this job; ' + reason if not attempts else reason), None
    pause = snapshot.provider_pause
    selected = job_id in snapshot.process_now_ids
    cap_reset = snapshot.cap_reset

    def next_eligible(at):
        if not at:
            return None
        instant = _parse_utc(at)
        candidates = [now_utc, instant]
        if cap_reset:
            candidates.append(_to_utc(cap_reset))
        if retry:
            candidates.append(_parse_utc(retry))
        if pause and pause[1]:
            candidates.append(_parse_utc(pause[1]))
        instant = max(candidates)
        if not selected:
            if instant == now_utc:
                if not snapshot.allowed_now:
                    instant = snapshot.next_window_from_now()
            elif not allowed(instant, policy, tz=tz):
                instant = next_window(instant, policy, tz=tz)
        return instant.isoformat()

    if snapshot.auth_pause:
        return False, snapshot.auth_pause + ' Owner action required for the entire backlog; reconnect or resolve eligibility, then Retry job.', None
    if status == 'needs_owner_action':
        from .activity import redact_text
        diagnostic = redact_text(error) if error else 'Resolve the reported source/provider problem.'
        return False, 'Owner action required: ' + diagnostic + ' Then Retry job; any observed provider reset still applies.', None
    if pause:
        return False, 'Provider pause: ' + pause[0], next_eligible(pause[1])
    if retry and _parse_utc(retry) > now_utc:
        return False, 'Retry backoff; capacity unknown unless reported by provider', next_eligible(retry)
    if snapshot.active_lease:
        return False, 'Another job has an active lease; sequential processing', next_eligible(_parse_utc(snapshot.active_lease))
    if cap_reset:
        return False, 'Workload cap reached (analysis admissions per rolling 24 hours)', next_eligible(cap_reset)
    if not selected and not snapshot.allowed_now:
        return False, 'Scheduled wait (' + policy['hours_start'] + '–' + policy['hours_end'] + ' ' + policy['timezone'] + ')', next_eligible(now)
    return True, ('Process now requested; hours bypassed once' if selected else 'Eligible for analysis') + '; provider capacity unknown', now.isoformat()


def description(connection, job_id, now=None, *, snapshot=None):
    if snapshot is None:
        snapshot = load_snapshot(connection, now)
    _, reason, next_at = eligibility(connection, job_id, snapshot.now, snapshot=snapshot)
    if reason == 'Completed':
        return 'Completed; no further analysis queued'
    if reason == 'Linked to direct source; no further work on this capture':
        return reason
    if reason.startswith('Running;'):
        return reason + ' · Lease until: ' + format_time(next_at, snapshot.policy, tz=snapshot.tz)
    return reason + ' · Next eligible: ' + format_time(next_at, snapshot.policy, tz=snapshot.tz)

"""Durable runtime settings, status rendering, and background supervision."""

import html
import ipaddress
import re
import threading
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from . import explanation_depth

DEFAULT_MODEL = "gpt-6.2-sol"
_FORM_FIELDS = frozenset({
    "timezone", "hours_start", "hours_end", "workload_cap",
    "model", "explanation_depth",
    "allowed_hosts",
    "analysis_enabled",
    "discovery_enabled",
    "plan_consent",
    "hosts_consent",
})
_MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,99}")
_DNS_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")

_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS runtime_settings (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    analysis_enabled INTEGER NOT NULL DEFAULT 0,
    discovery_enabled INTEGER NOT NULL DEFAULT 0,
    model TEXT NOT NULL DEFAULT 'gpt-6.2-sol',
    allowed_hosts TEXT NOT NULL DEFAULT '',
    plan_consented_at TEXT,
    hosts_approved_at TEXT,
    updated_at TEXT,
    last_analysis_at TEXT,
    last_analysis_status TEXT,
    last_analysis_error TEXT,
    last_discovery_at TEXT,
    last_discovery_status TEXT,
    last_discovery_error TEXT
)
"""

_SETTINGS_COLUMNS = (
    "analysis_enabled",
    "discovery_enabled",
    "model", "explanation_depth",
    "allowed_hosts",
    "plan_consented_at",
    "hosts_approved_at",
    "updated_at",
    "last_analysis_at",
    "last_analysis_status",
    "last_analysis_error",
    "last_discovery_at",
    "last_discovery_status",
    "last_discovery_error",
)


_ALL_SETTINGS_COLUMNS = _SETTINGS_COLUMNS + (
    "timezone",
    "hours_start",
    "hours_end",
    "workload_cap",
)
_SELECT_SETTINGS_SQL = f"SELECT {', '.join(_ALL_SETTINGS_COLUMNS)} FROM runtime_settings WHERE id = 1"


def initialize(connection):
    """Ensure durable runtime settings and status storage exists with safe defaults."""
    connection.execute(_TABLE_SQL)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(runtime_settings)")}
    if "explanation_depth" not in columns:
        connection.execute("ALTER TABLE runtime_settings ADD COLUMN explanation_depth TEXT NOT NULL DEFAULT 'fuller'")
    connection.execute("INSERT OR IGNORE INTO runtime_settings (id) VALUES (1)")
    from . import scheduling
    scheduling.initialize(connection)


def settings(connection):
    """Return durable runtime configuration and observed status as a dictionary."""
    row = connection.execute(_SELECT_SETTINGS_SQL).fetchone()
    record = dict(zip(_ALL_SETTINGS_COLUMNS, row))
    record["analysis_enabled"] = bool(record["analysis_enabled"])
    record["discovery_enabled"] = bool(record["discovery_enabled"])
    return record


def _credentials_present(credentials):
    if not credentials:
        return False
    try:
        return Path(credentials).is_file()
    except OSError:
        return False


def _checkbox(fields, name):
    value = fields.get(name, "")
    if value not in ("", "yes", "no"):
        raise ValueError(f"Invalid value for {name}.")
    return value == "yes"


def _validate_model(value):
    model = value.strip()
    if not model or len(model) > 100 or not _MODEL_RE.fullmatch(model):
        raise ValueError("Enter a valid model slug (1–100 safe characters).")
    return model


def _normalize_hosts(raw):
    if len(raw) > 2048:
        raise ValueError("Approved publisher hosts list exceeds 2048 characters.")
    unique = []
    seen = set()
    for part in raw.split(","):
        item = part.strip()
        if not item:
            continue
        if any(char.isspace() for char in item) or any(ch in item for ch in ("/", ":", "@", "*", "?", "#")):
            raise ValueError("Enter comma-separated exact public DNS hostnames without URLs, ports, or wildcards.")
        host = item.lower().rstrip(".")
        if not host or len(host) > 253:
            raise ValueError("Each approved publisher host must be a valid public DNS hostname.")
        if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
            raise ValueError("Localhost and .local hostnames are not allowed.")
        try:
            ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            pass
        else:
            raise ValueError("Use exact public DNS hostnames, not IP literals.")
        labels = host.split(".")
        if len(labels) < 2 or labels[-1].isdigit() or any(not _DNS_LABEL_RE.fullmatch(label) for label in labels):
            raise ValueError("Each approved publisher host must be an exact public DNS hostname.")
        if host not in seen:
            seen.add(host)
            unique.append(host)
    if len(unique) > 50:
        raise ValueError("Approve at most 50 publisher hosts.")
    return ",".join(unique)


def save(connection, fields, credentials):
    """Validate and durably persist owner runtime settings in a transaction."""
    if not isinstance(fields, dict):
        raise ValueError("Submit runtime settings as form fields.")
    unknown = set(fields) - _FORM_FIELDS
    if unknown:
        raise ValueError("Unknown runtime settings field.")
    if any(not isinstance(value, str) for value in fields.values()):
        raise ValueError("Submit each runtime settings field as text.")

    initialize(connection)
    manage_tx = not connection.in_transaction
    if manage_tx:
        connection.execute("BEGIN IMMEDIATE")
    try:
        current = settings(connection)
        from . import scheduling
        policy = scheduling.validate(fields, current)
        analysis_enabled = _checkbox(fields, "analysis_enabled")
        discovery_enabled = _checkbox(fields, "discovery_enabled")
        plan_consent = _checkbox(fields, "plan_consent")
        hosts_consent = _checkbox(fields, "hosts_consent")
        model = _validate_model(fields["model"] if "model" in fields else current["model"])
        depth = fields.get("explanation_depth", current["explanation_depth"])
        if depth not in explanation_depth.PROFILES:
            raise ValueError("Choose a valid explanation depth: Modest, Fuller, or Deep.")
        allowed_hosts = _normalize_hosts(
            fields["allowed_hosts"] if "allowed_hosts" in fields else current["allowed_hosts"]
        )

        if analysis_enabled and not _credentials_present(credentials):
            raise ValueError("ChatGPT credential file is not configured; sign in before enabling analysis.")
        if analysis_enabled and not current["analysis_enabled"] and not plan_consent:
            raise ValueError("Confirm explicit ChatGPT plan usage consent before enabling analysis.")
        if allowed_hosts and allowed_hosts != current["allowed_hosts"] and not hosts_consent:
            raise ValueError("Confirm publisher retention and access approval for the updated approved hosts.")

        now = datetime.now(timezone.utc).isoformat()
        plan_consented_at = now if (analysis_enabled and plan_consent) else current["plan_consented_at"]
        hosts_approved_at = now if (allowed_hosts and hosts_consent) else current["hosts_approved_at"]

        connection.execute(
            "UPDATE runtime_settings SET analysis_enabled = ?, discovery_enabled = ?, model = ?, explanation_depth = ?, "
            "allowed_hosts = ?, plan_consented_at = ?, hosts_approved_at = ?, updated_at = ? WHERE id = 1",
            (
                int(analysis_enabled),
                int(discovery_enabled),
                model,
                depth,
                allowed_hosts,
                plan_consented_at,
                hosts_approved_at,
                now,
            ),
        )
        connection.execute("UPDATE runtime_settings SET timezone=?,hours_start=?,hours_end=?,workload_cap=? WHERE id=1", tuple(policy[name] for name in scheduling.COLUMNS))
        if manage_tx:
            connection.commit()
    except Exception:
        if manage_tx and connection.in_transaction:
            connection.rollback()
        raise
    return settings(connection)


def render(connection, credentials, supervisor=None, *, error=None):
    """Render the /settings HTML body fragment for the parent shell."""
    from . import scheduling

    current = settings(connection)
    connected = _credentials_present(credentials)
    pauses = scheduling.active_pauses(connection)
    auth_pause = pauses["auth_pause"]
    pause = pauses["provider_pause"]

    analysis_state = "Enabled" if current["analysis_enabled"] else "Disabled"
    discovery_state = "Enabled" if current["discovery_enabled"] else "Disabled"
    cred_state = "Connected (credential file present)" if connected else "Not configured"
    if supervisor is None:
        runtime_state = "Manual / external"
    elif getattr(supervisor, "running", False):
        runtime_state = "Running"
    else:
        runtime_state = "Stopped"

    analysis_checked = " checked" if current["analysis_enabled"] else ""
    discovery_checked = " checked" if current["discovery_enabled"] else ""

    error_banner = (
        f'<p class="rt-alert" role="alert">{html.escape(str(error))}</p>'
        if error
        else ""
    )
    pause_rows = []
    if auth_pause:
        pause_rows.append(
            f'<p class="rt-alert">Provider authentication pause: {html.escape(auth_pause)} '
            "· Owner action required (reconnect or resolve eligibility, then Retry job).</p>"
        )
    if pause:
        pause_reason = html.escape(pause[0])
        pause_until = html.escape(pause[1] or "not supplied; owner retry required")
        pause_rows.append(
            f'<p class="rt-alert">Provider pause: {pause_reason} · Observed provider reset (UTC): {pause_until}</p>'
        )
    pause_row = "".join(pause_rows)

    last_analysis_at = html.escape(current["last_analysis_at"] or "Never")
    last_analysis_status = html.escape(current["last_analysis_status"] or "Idle")
    last_analysis_error = (
        f'<p class="rt-err">Last analysis error: {html.escape(current["last_analysis_error"])}</p>'
        if current["last_analysis_error"]
        else ""
    )
    last_discovery_at = html.escape(current["last_discovery_at"] or "Never")
    last_discovery_status = html.escape(current["last_discovery_status"] or "Idle")
    last_discovery_error = (
        f'<p class="rt-err">Last discovery error: {html.escape(current["last_discovery_error"])}</p>'
        if current["last_discovery_error"]
        else ""
    )

    depth_options = "".join(
        f'<option value="{key}"{" selected" if key == current["explanation_depth"] else ""}>{label}</option>'
        for key, (label, _) in explanation_depth.PROFILES.items()
    )
    return (
        "<style>"
        ".rt-wrap{display:grid;gap:1.25rem;max-width:48rem}"
        ".rt-card{background:var(--panel,#141922);border:1px solid var(--line,#273142);border-radius:.75rem;padding:1.1rem 1.25rem;color:var(--ink,#e8edf5)}"
        ".rt-card h2,.rt-card h3{margin-top:0;color:var(--ink,#e8edf5)}"
        ".rt-meta{display:grid;grid-template-columns:repeat(auto-fit,minmax(12rem,1fr));gap:.75rem;margin:.75rem 0}"
        ".rt-stat{background:var(--bg,#0d1117);border:1px solid var(--line,#273142);border-radius:.5rem;padding:.65rem .8rem}"
        ".rt-stat small{display:block;color:var(--muted,#9aa7b8);margin-bottom:.2rem}"
        ".rt-stat strong{color:var(--ink,#e8edf5)}"
        ".rt-badge-on{color:var(--accent,#5ea8ff)}.rt-badge-warn{color:var(--gold,#e0b45c)}"
        ".rt-muted{color:var(--muted,#9aa7b8);font-size:.92rem}"
        ".rt-alert{border:1px solid var(--gold,#e0b45c);background:var(--bg,#0d1117);color:var(--gold,#e0b45c);padding:.65rem .8rem;border-radius:.5rem}"
        ".rt-err{color:var(--gold,#e0b45c);margin:.35rem 0 0}"
        ".rt-form{display:grid;gap:.9rem}"
        ".rt-field label{display:block;font-weight:600;margin-bottom:.25rem}"
        ".rt-check{display:flex;align-items:flex-start;gap:.55rem;cursor:pointer}"
        ".rt-check input[type=checkbox]{width:auto;margin:.25rem 0 0;flex:0 0 auto}"
        "</style>"
        '<section class="rt-wrap">'
        '<div class="rt-card">'
        "<h2>Runtime status</h2>"
        f"{error_banner}{pause_row}"
        '<div class="rt-meta">'
        f'<div class="rt-stat"><small>Background runtime</small><strong>{html.escape(runtime_state)}</strong></div>'
        f'<div class="rt-stat"><small>ChatGPT credentials</small><strong class="{"rt-badge-on" if connected else "rt-badge-warn"}">{html.escape(cred_state)}</strong></div>'
        f'<div class="rt-stat"><small>Background analysis</small><strong class="{"rt-badge-on" if current["analysis_enabled"] else "rt-badge-warn"}">{analysis_state}</strong></div>'
        f'<div class="rt-stat"><small>Scheduled discovery</small><strong class="{"rt-badge-on" if current["discovery_enabled"] else "rt-badge-warn"}">{discovery_state}</strong></div>'
        "</div>"
        f'<p class="rt-muted">Analysis tick: {last_analysis_at} ({last_analysis_status}) · '
        f"Discovery tick: {last_discovery_at} ({last_discovery_status})</p>"
        f"{last_analysis_error}{last_discovery_error}"
        "</div>"
        '<div class="rt-card">'
        "<h2>Runtime settings</h2>"
        '<form class="rt-form" method="post" action="/settings">'
        '<div class="rt-field">'
        '<label for="rt-model">ChatGPT model</label>'
        f'<input id="rt-model" name="model" type="text" required maxlength="100" value="{html.escape(current["model"], quote=True)}">'
        "</div>"
        '<div class="rt-field">'
        '<label for="rt-depth">Explanation depth for new analyses</label>'
        f'<select id="rt-depth" name="explanation_depth">{depth_options}</select>'
        '<p class="rt-muted">Modest: 200–300 words and two-sentence takeaways. Fuller (default): 300–500 words and 3–5 takeaways of 2–4 sentences. Deep: 700–1000 words and expanded takeaways. Brief summaries aim for 60–100 words. Soft targets depend on retained source material; thin sources may be shorter. Changes apply to future analyses; existing explanations stay as generated.</p>'
        '</div><div class="rt-field">'
        '<label for="rt-hosts">Approved publisher hosts (comma-separated public DNS hostnames)</label>'
        f'<input id="rt-hosts" name="allowed_hosts" type="text" maxlength="2048" placeholder="example.com, docs.example.org" value="{html.escape(current["allowed_hosts"], quote=True)}">'
        "</div>"
        '<label class="rt-check">'
        f'<input type="checkbox" name="hosts_consent" value="yes">'
        "<span>I have checked retention and access rules for any new or changed publisher hosts above and accept responsibility for fetching public pages from them.</span>"
        "</label>"
        '<label class="rt-check">'
        f'<input type="checkbox" name="analysis_enabled" value="yes"{analysis_checked}>'
        "<span>Enable background ChatGPT analysis (sequential, one job at a time). Disabling stops new analysis admissions; source acquisition can continue and an active call may finish.</span>"
        "</label>"
        '<label class="rt-check">'
        f'<input type="checkbox" name="plan_consent" value="yes">'
        "<span>I authorize sending retained public source text to the selected ChatGPT model using my configured ChatGPT plan credentials. Private notes are excluded, and plan limits depend on your account.</span>"
        "</label>"
        '<label class="rt-check">'
        f'<input type="checkbox" name="discovery_enabled" value="yes"{discovery_checked}>'
        "<span>Enable independent scheduled discovery for already-approved feed, arXiv, CISA KEV, and Hacker News sources.</span>"
        "</label>"
        '<label>Timezone (IANA name)<input name="timezone" required value="' + html.escape(current['timezone'], quote=True) + '"></label>'
        '<label>Allowed hours start<input type="time" name="hours_start" required value="' + current['hours_start'] + '"></label>'
        '<label>Allowed hours end<input type="time" name="hours_end" required value="' + current['hours_end'] + '"></label>'
        '<p>Start is included; end is excluded. Equal times allow all day. Overnight windows and daylight saving time use the selected timezone.</p>'
        '<label>Optional workload cap<input type="number" name="workload_cap" min="1" max="10000" value="' + str(current['workload_cap'] or '') + '"></label>'
        '<p>Maximum analysis admissions in any rolling 24 hours, including retries. Blank means uncapped. This is your workload setting, not a provider allowance. Process now bypasses hours only, once on the next admission.</p>'
        '<button type="submit">Save runtime settings</button>'
        "</form>"
        "</div>"
        "</section>"
    )


def _safe_error(error):
    from .activity import redact_text

    return redact_text(str(error), max_len=200) or type(error).__name__


def _default_analyzer(database, *, model, credentials, allowed_hosts):
    from . import worker

    # The worker snapshots saved policy/model/hosts in the atomic claim transaction.
    return worker.process_next(database, app_managed=True, runtime_credentials=credentials)



def _default_pollers():
    from . import arxiv, discovery, hn, kev

    return (discovery.poll_next, arxiv.poll_next, kev.poll_next, hn.poll_next)


class Supervisor:
    """App-managed background runtime with independent analysis and discovery threads."""

    def __init__(
        self,
        database,
        credentials,
        interval=5,
        discovery_interval=60,
        analyzer=None,
        pollers=None,
    ):
        self.database = Path(database)
        self.credentials = Path(credentials)
        self.interval = max(0.01, float(interval))
        self.discovery_interval = max(0.01, float(discovery_interval))
        self._analyzer = analyzer
        self._pollers = tuple(pollers) if pollers is not None else None
        self._stop = threading.Event()
        self._lifecycle_lock = threading.Lock()
        self._analysis_lock = threading.Lock()
        self._discovery_lock = threading.Lock()
        self._analysis_thread = None
        self._discovery_thread = None

    @property
    def running(self):
        return bool(
            (self._analysis_thread and self._analysis_thread.is_alive())
            or (self._discovery_thread and self._discovery_thread.is_alive())
        )

    def start(self):
        """Start independent analysis and discovery loops; idempotent."""
        from .app import connect, initialize as initialize_app

        with self._lifecycle_lock:
            if self.running:
                return
            initialize_app(self.database)
            with connect(self.database) as connection:
                initialize(connection)
            self._stop.clear()
            self._analysis_thread = threading.Thread(
                target=self._run_analysis_loop,
                name="holocron-analysis",
                daemon=True,
            )
            self._discovery_thread = threading.Thread(
                target=self._run_discovery_loop,
                name="holocron-discovery",
                daemon=True,
            )
            self._analysis_thread.start()
            self._discovery_thread.start()

    def stop(self, timeout=None):
        """Signal both loops to stop starting new work and wait for active calls to finish."""
        with self._lifecycle_lock:
            self._stop.set()
            threads = (self._analysis_thread, self._discovery_thread)
        for thread in threads:
            if thread is not None and thread.is_alive():
                thread.join(timeout=timeout)

    def _run_analysis_loop(self):
        while not self._stop.is_set():
            try:
                self.tick_analysis()
            except Exception:
                pass
            if self._stop.wait(self.interval):
                break

    def _run_discovery_loop(self):
        while not self._stop.is_set():
            try:
                self.tick_discovery()
            except Exception:
                pass
            if self._stop.wait(self.discovery_interval):
                break

    def _record_status(self, *, column_prefix, status, error):
        from .app import connect

        now = datetime.now(timezone.utc).isoformat()
        try:
            with connect(self.database) as connection:
                connection.execute(
                    f"UPDATE runtime_settings SET last_{column_prefix}_at = ?, "
                    f"last_{column_prefix}_status = ?, last_{column_prefix}_error = ? WHERE id = 1",
                    (now, status, error),
                )
        except Exception:
            pass

    def tick_analysis(self):
        """Run at most one sequential analysis job if analysis is enabled."""
        from .app import connect
        from . import scheduling

        if not self._analysis_lock.acquire(blocking=False):
            return "busy"
        try:
            with connect(self.database) as connection:
                snapshot = scheduling.load_snapshot(connection)
                current = snapshot.policy
                provider_paused = bool(snapshot.auth_pause or snapshot.provider_pause)
                policy_wait = False
                if current["analysis_enabled"] and not provider_paused and (snapshot.cap_reset or not snapshot.allowed_now):
                    waiting_rows = connection.execute(
                        "SELECT id, item_id, status, retry_at, lease_until, attempts, last_error "
                        "FROM jobs WHERE status IN ('waiting','retry_at')"
                    ).fetchall()
                    policy_wait = any(
                        scheduling.eligibility(
                            connection, row[0], snapshot.now, snapshot=snapshot, job_row=row[1:]
                        )[1].startswith(('Scheduled wait', 'Workload cap'))
                        for row in waiting_rows
                    )
            allowed_hosts = frozenset(
                host for host in current["allowed_hosts"].split(",") if host
            )
            with self._lifecycle_lock:
                if self._stop.is_set():
                    return "stopped"
            if allowed_hosts and (not current["analysis_enabled"] or provider_paused or policy_wait):
                from . import worker
                acquired = worker.process_next(self.database,
                    acquire_only=True, app_managed=True, runtime_credentials=self.credentials)
                if acquired != "idle":
                    self._record_status(column_prefix="analysis", status=acquired, error=None)
            if not current["analysis_enabled"]:
                return "disabled"
            if provider_paused:
                return "idle"
            runner = self._analyzer or _default_analyzer
            # Admission is this check, serialized with stop(). Once admitted,
            # the runner may finish without holding the lifecycle lock.
            with self._lifecycle_lock:
                if self._stop.is_set():
                    return "stopped"
            outcome = runner(
                self.database,
                model=current["model"],
                credentials=self.credentials,
                allowed_hosts=allowed_hosts,
            )
            status = str(outcome or "idle")[:60]
            self._record_status(column_prefix="analysis", status=status, error=None)
            return outcome
        except Exception as error:
            self._record_status(
                column_prefix="analysis",
                status="error",
                error=_safe_error(error),
            )
            return "error"
        finally:
            self._analysis_lock.release()

    def tick_discovery(self):
        """Run bounded discovery pollers independently if discovery is enabled."""
        from .app import connect

        if not self._discovery_lock.acquire(blocking=False):
            return "busy"
        try:
            with connect(self.database) as connection:
                current = settings(connection)
            if not current["discovery_enabled"]:
                return "disabled"
            pollers = self._pollers if self._pollers is not None else _default_pollers()
            outcomes = []
            errors = []
            for poller in pollers:
                with connect(self.database) as connection:
                    current = settings(connection)
                if not current["discovery_enabled"]:
                    break
                with self._lifecycle_lock:
                    if self._stop.is_set():
                        break
                try:
                    outcomes.append(str(poller(self.database) or "idle"))
                except Exception as error:
                    errors.append(_safe_error(error))
            if errors and not any(outcome == "polled" for outcome in outcomes):
                status = "error"
            elif "polled" in outcomes:
                status = "polled"
            elif "retry scheduled" in outcomes:
                status = "retry scheduled"
            elif "not modified" in outcomes:
                status = "not modified"
            else:
                status = "idle"
            error_text = "; ".join(errors)[:200] if errors else None
            self._record_status(column_prefix="discovery", status=status, error=error_text)
            return status
        except Exception as error:
            self._record_status(
                column_prefix="discovery",
                status="error",
                error=_safe_error(error),
            )
            return "error"
        finally:
            self._discovery_lock.release()

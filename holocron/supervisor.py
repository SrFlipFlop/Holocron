"""Background supervision, separate from settings forms and HTTP rendering."""
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from .db import connect, initialize as initialize_app
from .settings_store import settings
from .redaction import redact_text
from . import scheduling, worker, arxiv, discovery, hn, kev
from .agy_provider import AgyConfig

def _safe_error(error):
    return redact_text(str(error), max_len=200) or type(error).__name__


def _default_analyzer(database, *, model, credentials, allowed_hosts, agy_config=None, cancel_event=None):
    # The worker snapshots saved policy/model/hosts in the atomic claim transaction.
    return worker.process_next(
        database,
        app_managed=True,
        runtime_credentials=credentials,
        agy_config=agy_config,
        cancel_event=cancel_event,
    )


def _default_pollers():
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
        agy_config=None,
    ):
        self.database = Path(database)
        self.credentials = Path(credentials)
        self.agy_config = agy_config or AgyConfig()
        self.interval = max(0.01, float(interval))
        self.discovery_interval = max(0.01, float(discovery_interval))
        self._analyzer = analyzer
        self._pollers = tuple(pollers) if pollers is not None else None
        self._last_status = {}
        self._status_lock = threading.Lock()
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
        with self._lifecycle_lock:
            if self.running:
                return
            initialize_app(self.database)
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
        stamp = time.monotonic()
        with self._status_lock:
            previous = self._last_status.get(column_prefix)
            if status == "idle" and previous and previous[:2] == (status, error) and stamp - previous[2] < 60:
                return
            now = datetime.now(timezone.utc).isoformat()
            try:
                with connect(self.database) as connection:
                    connection.execute(
                        f"UPDATE runtime_settings SET last_{column_prefix}_at = ?, "
                        f"last_{column_prefix}_status = ?, last_{column_prefix}_error = ? WHERE id = 1",
                        (now, status, error),
                    )
                self._last_status[column_prefix] = (status, error, stamp)
            except Exception:
                pass

    def tick_analysis(self):
        """Run at most one sequential analysis job if analysis is enabled."""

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
                            connection, row[0], snapshot.now, snapshot=snapshot, job_row=scheduling.JobState(*row[1:])
                        ).code in ('hours', 'cap')
                        for row in waiting_rows
                    )
            allowed_hosts = frozenset(
                host for host in current["allowed_hosts"].split(",") if host
            )
            with self._lifecycle_lock:
                if self._stop.is_set():
                    return "stopped"
            if not current["analysis_enabled"] or provider_paused or policy_wait:
                acquired = worker.process_next(self.database,
                    acquire_only=True, app_managed=True, runtime_credentials=self.credentials,
                    agy_config=self.agy_config)
                if acquired != "idle":
                    self._record_status(column_prefix="analysis", status=acquired, error=None)
            if not current["analysis_enabled"]:
                return "disabled"
            if provider_paused:
                return "idle"
            runner = self._analyzer or _default_analyzer
            active_model = current["agy_model"] if current.get("provider") == "agy" else current["model"]
            # Admission is this check, serialized with stop(). Once admitted,
            # the runner may finish without holding the lifecycle lock.
            with self._lifecycle_lock:
                if self._stop.is_set():
                    return "stopped"
            if self._analyzer is not None:
                outcome = runner(
                    self.database,
                    model=active_model,
                    credentials=self.credentials,
                    allowed_hosts=allowed_hosts,
                )
            else:
                outcome = runner(
                    self.database,
                    model=active_model,
                    credentials=self.credentials,
                    allowed_hosts=allowed_hosts,
                    agy_config=self.agy_config,
                    cancel_event=self._stop,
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

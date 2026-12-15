"""Read durable processing policy without depending on workers or views."""
from .schema import initialize_runtime as initialize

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

def settings(connection):
    """Return durable runtime configuration and observed status as a dictionary."""
    row = connection.execute(_SELECT_SETTINGS_SQL).fetchone()
    record = dict(zip(_ALL_SETTINGS_COLUMNS, row))
    record["analysis_enabled"] = bool(record["analysis_enabled"])
    record["discovery_enabled"] = bool(record["discovery_enabled"])
    return record


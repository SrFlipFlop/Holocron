"""Read durable processing policy without depending on workers or views."""
import sqlite3
from .schema import initialize_runtime as initialize

_SETTINGS_COLUMNS = (
    "analysis_enabled",
    "discovery_enabled",
    "auto_approve_personal_links",
    "respect_personal_robots",
    "model", "explanation_depth",
    "provider",
    "agy_model",
    "agy_consented_at",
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
    "mcp_enabled",
)

_SELECT_SETTINGS_SQL = f"SELECT {', '.join(_ALL_SETTINGS_COLUMNS)} FROM runtime_settings WHERE id = 1"

def mcp_token_hash(connection):
    """Return the stored SHA-256 hex digest for the local MCP bearer token, or ''."""
    row = connection.execute("SELECT mcp_token_hash FROM runtime_settings WHERE id = 1").fetchone()
    return row[0] if row and isinstance(row[0], str) else ""

def settings(connection):
    """Return durable runtime configuration and observed status as a dictionary."""
    row = connection.execute(_SELECT_SETTINGS_SQL).fetchone()
    record = dict(zip(_ALL_SETTINGS_COLUMNS, row))
    record["analysis_enabled"] = bool(record["analysis_enabled"])
    record["discovery_enabled"] = bool(record["discovery_enabled"])
    record["auto_approve_personal_links"] = bool(record["auto_approve_personal_links"])
    record["respect_personal_robots"] = bool(record["respect_personal_robots"])
    record["mcp_enabled"] = bool(record["mcp_enabled"])
    record["mcp_token_configured"] = bool(mcp_token_hash(connection))
    try:
        host_rows = connection.execute(
            "SELECT host, approved_at, reason FROM personal_approved_hosts ORDER BY host"
        ).fetchall()
    except sqlite3.OperationalError:
        host_rows = []
    record["personal_approved_hosts"] = [
        {"host": host, "approved_at": approved_at, "reason": reason}
        for host, approved_at, reason in host_rows
    ]
    return record


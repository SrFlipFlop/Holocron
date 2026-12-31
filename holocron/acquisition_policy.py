"""Deterministic local acquisition policy for personal captures and isolated discovery jobs.

Leaf module: depends only on stdlib and ``.urls`` so module imports stay acyclic.
"""

from dataclasses import dataclass
import ipaddress
import re
import sqlite3
from urllib.parse import urlsplit

from .urls import is_public_ip, validate_public_url

VALID_SCOPES = ("personal", "discovery", "restricted")

ROBOTS_MAX_BYTES = 128_000
GENERIC_MAX_BYTES = 512_000
ARXIV_HTML_MAX_BYTES = 4 * 1024 * 1024
LARGER_DOWNLOAD_MAX_BYTES = ARXIV_HTML_MAX_BYTES
HARD_MAX_DOWNLOAD_BYTES = ARXIV_HTML_MAX_BYTES
EXTRACTION_MAX_CHARS = 40_000

_ORDINARY_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_REVIEW_LABEL_RE = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?")
_SPECIAL_USE_TLDS = frozenset({
    "local",
    "localhost",
    "internal",
    "arpa",
    "localdomain",
    "home",
    "lan",
    "corp",
})

REASON_MESSAGES = {
    "plain_http": "Unfamiliar plain HTTP host requires explicit approval before fetching.",
    "public_ip_literal": "Direct public IP literal host requires explicit approval before fetching.",
    "internationalized_host": (
        "Internationalized (Unicode or punycode) hostname requires explicit approval before fetching."
    ),
    "non_standard_port": "HTTPS URL on a non-standard port requires explicit approval before fetching.",
    "uncertain_host": "Hostname classification is uncertain and requires explicit approval before fetching.",
    "auto_approve_disabled": (
        "Automatic approval for personal links is turned off; approve this exact host before fetching."
    ),
    "discovery_host_not_approved": (
        "Promoted discovery items require an explicitly approved publisher host in Settings."
    ),
    "restricted_host_not_approved": (
        "Pre-upgrade queued work retains previous host restrictions until explicitly retried "
        "or approved in Settings."
    ),
}


@dataclass(frozen=True)
class HostKind:
    is_ip: bool = False
    is_idn: bool = False
    is_ordinary_dns: bool = False


def retention_notice(host):
    """Explain the access and local retention effect of approving one exact host."""
    return (
        f"Approving {host} allows Holocron to fetch public pages from this exact host for "
        "personal captures and retain extracted text locally. A public response or missing "
        "robots.txt does not establish copyright or retention rights."
    )


class HostApprovalRequiredError(ValueError):
    """Raised before any HTTP/robots request when host policy requires owner approval."""

    def __init__(
        self,
        *,
        host,
        reason_code,
        personal_approvable,
        scope,
    ):
        self.host = host
        self.reason_code = reason_code
        self.reason = REASON_MESSAGES.get(
            reason_code,
            REASON_MESSAGES["restricted_host_not_approved"],
        )
        self.retention_notice = retention_notice(host)
        self.personal_approvable = bool(personal_approvable)
        self.scope = scope
        if scope == "unmanaged":
            message = (
                f"Add this publisher host ({host}) to HOLOCRON_ALLOWED_HOSTS "
                "after checking retention rights."
            )
        elif not self.personal_approvable:
            message = (
                f"Approve this publisher host ({host}) in Settings (/settings) after checking "
                "retention rights, then retry this job in Work backlog (/backlog)."
            )
        else:
            message = (
                f"Host approval required for {host}: {self.reason} "
                f"Approve {host} for personal captures or approve this publisher host in "
                "Settings (/settings) after checking retention rights, then retry this job."
            )
        super().__init__(message)


def normalize_host(raw_host):
    """Normalize a single hostname or public IP literal and classify it deterministically."""
    if not isinstance(raw_host, str):
        raise ValueError("Enter a valid public hostname or IP address.")
    raw = raw_host.strip()
    if not raw:
        raise ValueError("Enter a valid public hostname or IP address.")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise ValueError("Enter a valid public hostname without whitespace or control characters.")
    if any(ch in raw for ch in ("/", "@", "*", "?", "#", ",", "%")):
        raise ValueError("Enter an exact public hostname without URLs, wildcards, or paths.")

    # IP literal check (supports raw IPv6 or bracketed IPv6 without port).
    candidate_ip = raw[1:-1] if raw.startswith("[") and raw.endswith("]") else raw
    if "[" in candidate_ip or "]" in candidate_ip:
        raise ValueError("Enter a valid public hostname or IP address.")
    try:
        ip = ipaddress.ip_address(candidate_ip)
    except ValueError:
        if ":" in raw or "[" in raw or "]" in raw:
            raise ValueError("Enter an exact public hostname without a port or scheme.") from None
    else:
        normalized_ip = str(ip)
        if not is_public_ip(normalized_ip):
            raise ValueError("Private, loopback, link-local, or reserved IP addresses are not allowed.")
        return normalized_ip, HostKind(is_ip=True, is_idn=False, is_ordinary_dns=False)

    stripped = raw.rstrip(".")
    if not stripped:
        raise ValueError("Enter a valid public hostname.")
    raw_lower = stripped.lower()
    if raw_lower == "localhost" or raw_lower.endswith(".localhost") or raw_lower.endswith(".local"):
        raise ValueError("Localhost and .local hostnames are not allowed.")

    has_non_ascii = not raw_lower.isascii()
    raw_labels = raw_lower.split(".")
    if any(not label for label in raw_labels):
        raise ValueError("Enter a valid public hostname.")
    has_punycode = any(label.startswith("xn--") for label in raw_labels)
    is_idn = has_non_ascii or has_punycode

    try:
        ascii_host = raw_lower.encode("idna").decode("ascii").lower().rstrip(".")
    except UnicodeError:
        raise ValueError("Enter a valid public hostname.") from None

    if not ascii_host or len(ascii_host) > 253:
        raise ValueError("Enter a valid public hostname (up to 253 characters).")
    if ascii_host == "localhost" or ascii_host.endswith(".localhost") or ascii_host.endswith(".local"):
        raise ValueError("Localhost and .local hostnames are not allowed.")

    labels = ascii_host.split(".")
    if len(labels) < 2 or any(not label for label in labels):
        raise ValueError("Enter a valid public hostname.")
    if any(label.startswith("xn--") for label in labels):
        is_idn = True

    # If IDNA produced an IP literal (unlikely, defensive), enforce public IP check.
    try:
        ip_after = ipaddress.ip_address(ascii_host)
    except ValueError:
        pass
    else:
        normalized_ip = str(ip_after)
        if not is_public_ip(normalized_ip):
            raise ValueError("Private, loopback, link-local, or reserved IP addresses are not allowed.")
        return normalized_ip, HostKind(is_ip=True, is_idn=False, is_ordinary_dns=False)

    # Some resolvers interpret shortened, octal or hex components as IPv4.
    # Require canonical IP spelling. Underscores remain review-only hosts.
    if all(re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]+)", label) for label in labels):
        raise ValueError("Enter a public IP address in canonical form.")
    if any(not _REVIEW_LABEL_RE.fullmatch(label) for label in labels):
        raise ValueError("Enter a valid public hostname.")

    tld = labels[-1]
    is_ordinary_dns = (
        not is_idn
        and all(_ORDINARY_LABEL_RE.fullmatch(label) for label in labels)
        and not any(len(label) >= 4 and label[2:4] == "--" for label in labels)
        and tld.isascii()
        and tld.isalpha()
        and len(tld) >= 2
        and tld not in _SPECIAL_USE_TLDS
    )
    return ascii_host, HostKind(is_ip=False, is_idn=is_idn, is_ordinary_dns=is_ordinary_dns)


def normalize_personal_host(raw_host):
    """Strict single-host normalizer for /hosts/approve and /hosts/revoke."""
    if not isinstance(raw_host, str):
        raise ValueError("Enter an exact public hostname or public IP address.")
    trimmed = raw_host.strip()
    if not trimmed or len(trimmed) > 253:
        raise ValueError("Enter an exact public hostname or public IP address (up to 253 characters).")
    if "://" in trimmed or any(ch in trimmed for ch in (",", "/", "@", "*", "?", "#")):
        raise ValueError("Enter one exact public host without schemes, paths, wildcards, or commas.")
    normalized, _kind = normalize_host(trimmed)
    return normalized


def normalize_allowed_set(hosts):
    """Normalize an iterable of host entries into a frozenset of exact normalized hosts."""
    if not hosts:
        return frozenset()
    result = set()
    for entry in hosts:
        if not entry or not str(entry).strip():
            continue
        normalized, _kind = normalize_host(str(entry))
        result.add(normalized)
    return frozenset(result)


def require_host_access(url, *, allowed_hosts, auto_approve=False, scope="restricted", managed=True):
    """Evaluate host approval policy locally before any HTTP or robots request.

    Returns ``{"decision": "approved_host" | "auto_approved", "host": normalized_host}``
    or raises ``HostApprovalRequiredError`` (or ``ValueError`` for unsafe destinations).
    """
    canonical = validate_public_url(url)
    parts = urlsplit(canonical)
    scheme = parts.scheme.lower()
    port = parts.port if parts.port is not None else (443 if scheme == "https" else 80)
    normalized_host, kind = normalize_host(parts.hostname or "")

    if normalized_host in allowed_hosts:
        return {"decision": "approved_host", "host": normalized_host}

    if scope == "personal":
        if not auto_approve:
            raise HostApprovalRequiredError(
                host=normalized_host,
                reason_code="auto_approve_disabled",
                personal_approvable=True,
                scope="personal",
            )
        if kind.is_ip:
            raise HostApprovalRequiredError(
                host=normalized_host,
                reason_code="public_ip_literal",
                personal_approvable=True,
                scope="personal",
            )
        if kind.is_idn:
            raise HostApprovalRequiredError(
                host=normalized_host,
                reason_code="internationalized_host",
                personal_approvable=True,
                scope="personal",
            )
        if scheme != "https":
            raise HostApprovalRequiredError(
                host=normalized_host,
                reason_code="plain_http",
                personal_approvable=True,
                scope="personal",
            )
        if port != 443:
            raise HostApprovalRequiredError(
                host=normalized_host,
                reason_code="non_standard_port",
                personal_approvable=True,
                scope="personal",
            )
        if not kind.is_ordinary_dns:
            raise HostApprovalRequiredError(
                host=normalized_host,
                reason_code="uncertain_host",
                personal_approvable=True,
                scope="personal",
            )
        return {"decision": "auto_approved", "host": normalized_host}

    if scope == "discovery":
        raise HostApprovalRequiredError(
            host=normalized_host,
            reason_code="discovery_host_not_approved",
            personal_approvable=False,
            scope="discovery",
        )
    if scope == "unmanaged" or not managed:
        raise HostApprovalRequiredError(
            host=normalized_host,
            reason_code="restricted_host_not_approved",
            personal_approvable=False,
            scope="unmanaged",
        )
    raise HostApprovalRequiredError(
        host=normalized_host,
        reason_code="restricted_host_not_approved",
        personal_approvable=False,
        scope="restricted",
    )


def describe_host_block(*, host, reason_code, approvable, scope):
    """Build structured actionable status metadata for #33 and #34 UI integration."""
    code = reason_code or "restricted_host_not_approved"
    # Promotion can change the job scope after a personal fetch was blocked.
    if scope != "personal":
        code = "discovery_host_not_approved" if scope == "discovery" else "restricted_host_not_approved"
    can_approve = scope == "personal" and approvable is True
    return {
        "host": host,
        "reason_code": code,
        "reason": REASON_MESSAGES.get(code, REASON_MESSAGES["restricted_host_not_approved"]),
        "retention_notice": retention_notice(host),
        "approvable": can_approve,
        "scope": scope or "restricted",
        "approve_action": "/hosts/approve" if can_approve else None,
    }


def blocked_host_summary(connection, item_id):
    """Return structured host-approval block data for one item, or None."""
    try:
        row = connection.execute(
            "SELECT status, blocked_host, blocked_host_reason, blocked_host_approvable, acquisition_scope "
            "FROM jobs WHERE item_id = ?",
            (item_id,),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    if not row or row[0] != "needs_owner_action" or not row[1]:
        return None
    return describe_host_block(
        host=row[1],
        reason_code=row[2],
        approvable=bool(row[3]),
        scope=row[4],
    )


def blocked_host_summaries(connection, item_ids):
    """Batch-fetch structured host-approval block data for many item IDs."""
    ids = [int(i) for i in item_ids]
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    try:
        rows = connection.execute(
            "SELECT item_id, status, blocked_host, blocked_host_reason, blocked_host_approvable, acquisition_scope "
            f"FROM jobs WHERE item_id IN ({placeholders}) AND status = 'needs_owner_action' "
            "AND blocked_host IS NOT NULL AND blocked_host <> ''",
            tuple(ids),
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {
        row[0]: describe_host_block(
            host=row[2],
            reason_code=row[3],
            approvable=bool(row[4]),
            scope=row[5],
        )
        for row in rows
    }


def is_download_url(original_url):
    """The retained capture preserves the original scheme's casing."""
    return isinstance(original_url, str) and original_url.lower().startswith(("http://", "https://"))


def describe_size_limit_block(
    *,
    limit_bytes,
    declared_bytes,
    job_status,
    attempts,
    original_url,
    resolved=False,
    next_max_bytes=None,
):
    """Build structured metadata for an HTML download size-limit failure."""
    if resolved or job_status != "needs_owner_action" or limit_bytes is None:
        return None
    if not is_download_url(original_url):
        return None
    limit_val = int(limit_bytes)
    declared_val = int(declared_bytes) if declared_bytes is not None else None
    already_at_hard_bound = limit_val >= HARD_MAX_DOWNLOAD_BYTES
    eligible = (not already_at_hard_bound) and (next_max_bytes is None)
    return {
        "limit_bytes": limit_val,
        "declared_bytes": declared_val,
        "proposed_max_bytes": None if already_at_hard_bound else LARGER_DOWNLOAD_MAX_BYTES,
        "hard_max_bytes": HARD_MAX_DOWNLOAD_BYTES,
        "already_at_hard_bound": already_at_hard_bound,
        "eligible": eligible,
        "expected_attempts": int(attempts or 0),
    }


def larger_download_summary(connection, item_id):
    """Return structured size-limit block metadata for one item, or None."""
    try:
        row = connection.execute(
            "SELECT j.status, j.attempts, j.blocked_size_limit, j.blocked_size_declared, "
            "j.next_max_bytes, i.original_url, i.status "
            "FROM jobs j JOIN source_items i ON i.id = j.item_id WHERE j.item_id = ?",
            (item_id,),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    if not row:
        return None
    job_status, attempts, limit_bytes, declared_bytes, next_max_bytes, original_url, item_status = row
    return describe_size_limit_block(
        limit_bytes=limit_bytes,
        declared_bytes=declared_bytes,
        job_status=job_status,
        attempts=attempts,
        original_url=original_url,
        resolved=(item_status == "resolved"),
        next_max_bytes=next_max_bytes,
    )


def larger_download_summaries(connection, item_ids):
    """Batch-fetch structured size-limit block metadata for many item IDs."""
    ids = [int(i) for i in item_ids]
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    try:
        rows = connection.execute(
            "SELECT j.item_id, j.status, j.attempts, j.blocked_size_limit, j.blocked_size_declared, "
            "j.next_max_bytes, i.original_url, i.status "
            f"FROM jobs j JOIN source_items i ON i.id = j.item_id "
            f"WHERE j.item_id IN ({placeholders}) AND j.status = 'needs_owner_action' "
            "AND j.blocked_size_limit IS NOT NULL",
            tuple(ids),
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    summaries = {}
    for item_id, job_status, attempts, limit_bytes, declared_bytes, next_max_bytes, original_url, item_status in rows:
        info = describe_size_limit_block(
            limit_bytes=limit_bytes,
            declared_bytes=declared_bytes,
            job_status=job_status,
            attempts=attempts,
            original_url=original_url,
            resolved=(item_status == "resolved"),
            next_max_bytes=next_max_bytes,
        )
        if info is not None:
            summaries[item_id] = info
    return summaries

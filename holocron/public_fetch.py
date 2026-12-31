"""Validated direct public HTTP/HTTPS transport with bounded redirects and elapsed deadline."""

import codecs
import contextlib
from collections import OrderedDict
from enum import Enum
import http.client
import json
import os
import re
import socket
import ssl
import subprocess
import sys
from pathlib import Path
import threading
import time
import urllib.error
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from . import acquisition_policy
from .urls import is_public_ip, parse_arxiv_url, validate_public_url

DEFAULT_TIMEOUT_SECONDS = 20.0
DEFAULT_MAX_REDIRECTS = 5
DEFAULT_ALLOWED_PORTS = (80, 443)
ROBOTS_MAX_REDIRECTS = 3
ROBOTS_MAX_BYTES = acquisition_policy.ROBOTS_MAX_BYTES
GENERIC_MAX_BYTES = acquisition_policy.GENERIC_MAX_BYTES
ARXIV_HTML_MAX_BYTES = acquisition_policy.ARXIV_HTML_MAX_BYTES
LARGER_DOWNLOAD_MAX_BYTES = acquisition_policy.LARGER_DOWNLOAD_MAX_BYTES
HARD_MAX_DOWNLOAD_BYTES = acquisition_policy.HARD_MAX_DOWNLOAD_BYTES
_READ_CHUNK_BYTES = 16_384
_DNS_ENV_KEYS = ("PATH", "SYSTEMROOT", "WINDIR", "RES_OPTIONS", "HOSTALIASES", "LOCALDOMAIN", "TZ")
_REAL_SOCKET_CLASS = socket.socket
_SSL_CONTEXT = ssl.create_default_context()

_BUDGET_LOCAL = threading.local()
# Keep robots decisions briefly, bounded by authority and the caller's access policy.
ROBOTS_CACHE_TTL_SECONDS = 60.0
ROBOTS_CACHE_MAX_ENTRIES = 128
_ROBOTS_CACHE = OrderedDict()
_ROBOTS_CACHE_LOCK = threading.Lock()


def _cached_robots(key):
    now = _monotonic()
    with _ROBOTS_CACHE_LOCK:
        cached = _ROBOTS_CACHE.get(key)
        if cached is None:
            return None
        expires, parser = cached
        if expires <= now:
            del _ROBOTS_CACHE[key]
            return None
        _ROBOTS_CACHE.move_to_end(key)
        return parser


def _remember_robots(key, parser):
    with _ROBOTS_CACHE_LOCK:
        _ROBOTS_CACHE[key] = (_monotonic() + ROBOTS_CACHE_TTL_SECONDS, parser)
        _ROBOTS_CACHE.move_to_end(key)
        while len(_ROBOTS_CACHE) > ROBOTS_CACHE_MAX_ENTRIES:
            _ROBOTS_CACHE.popitem(last=False)



class FetchStage(Enum):
    ROBOTS = "robots"
    ARTICLE = "document"


def _monotonic():
    return time.monotonic()


class HopRedirect(ValueError):
    """Single-hop HTTP redirect requiring hop-by-hop validation before following."""

    def __init__(self, location, *, status=302):
        super().__init__(f"Source redirected (HTTP {status}) to another URL.")
        self.location = location
        self.status = status


class NonHtmlSourceError(ValueError):
    """Raised when an HTML-only fetch receives a non-HTML Content-Type."""


_MAX_SQLITE_INT = 2**63 - 1


def _normalize_declared_length(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (ValueError, TypeError):
        return None
    if not 0 <= parsed <= _MAX_SQLITE_INT:
        return None
    return parsed


class SourceSizeLimitError(ValueError):
    """Raised when a response exceeds the configured byte limit before or during streaming."""

    def __init__(self, *, limit_bytes, declared_bytes=None):
        self.limit_bytes = int(limit_bytes)
        self.declared_bytes = _normalize_declared_length(declared_bytes)
        if self.declared_bytes is not None:
            message = (
                f"Source exceeds the configured size limit of {self.limit_bytes:,} bytes "
                f"(server declared {self.declared_bytes:,} bytes)."
            )
        else:
            message = (
                f"Source exceeds the configured size limit of {self.limit_bytes:,} bytes "
                "(response length unknown or exceeded while streaming)."
            )
        super().__init__(message)


def _dns_child_env():
    """Minimal non-secret environment for the isolated DNS resolver child."""
    return {
        key: value
        for key, value in os.environ.items()
        if key in _DNS_ENV_KEYS and not key.startswith("HOLOCRON_")
    }


def _resolve_dns(host, port, deadline):
    """Run the uncancellable OS resolver in a disposable, reaped child.

    Isolated interpreter startup avoids forking application threads/state into Python
    execution. The child emits at most 256 records and never opens a connection.
    """
    _remaining_timeout(deadline)
    command = [sys.executable, "-I", str(Path(__file__).with_name("_dns_resolver.py")), host, str(port)]
    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=_dns_child_env(),
    ) as child:
        try:
            output, _ = child.communicate(timeout=_remaining_timeout(deadline))
        except (subprocess.TimeoutExpired, TimeoutError) as exc:
            child.kill()
            child.communicate()
            raise TimeoutError("Source fetch exceeded the configured time budget.") from exc
        if child.returncode:
            raise socket.gaierror("Source hostname could not be resolved.")
    _remaining_timeout(deadline)
    return json.loads(output)


def resolve_public_addresses(host, port, *, deadline=None):
    """Resolve once within the elapsed budget; reject unless every address is public."""
    if deadline is None:
        deadline = _monotonic() + DEFAULT_TIMEOUT_SECONDS
    infos = _resolve_dns(host, port, deadline)
    pinned = []
    seen = set()
    for family, socktype, proto, _canon, sockaddr in infos:
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        if not is_public_ip(sockaddr[0]):
            raise ValueError("Source hostname resolves to a private address.")
        key = (family, socktype, proto, tuple(sockaddr))
        if key not in seen:
            seen.add(key)
            pinned.append(key)
    if not pinned:
        raise ValueError("Source hostname could not be resolved to a public address.")
    return pinned


def _remaining_timeout(deadline):
    remaining = deadline - _monotonic()
    if remaining <= 0:
        raise TimeoutError("Source fetch exceeded the configured time budget.")
    return remaining


remaining_timeout = _remaining_timeout


def _connect_pinned(pinned_addresses, deadline):
    last_error = None
    for family, socktype, proto, sockaddr in pinned_addresses:
        remaining = _remaining_timeout(deadline)
        sock = socket.socket(family, socktype, proto)
        try:
            sock.settimeout(remaining)
            sock.connect(sockaddr)
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            return sock
        except TimeoutError:
            sock.close()
            raise
        except OSError as exc:
            sock.close()
            last_error = exc
    if last_error is not None:
        raise last_error
    raise OSError("Unable to connect to resolved public address.")


def _shutdown_socket(sock):
    with contextlib.suppress(OSError):
        if isinstance(sock, _REAL_SOCKET_CLASS):
            # Call the base socket shutdown so SSLSocket._sslobj is not mutated cross-thread.
            _REAL_SOCKET_CLASS.shutdown(sock, socket.SHUT_RDWR)
        else:
            sock.shutdown(socket.SHUT_RDWR)


class _SocketTracker:
    """Thread-safe holder so the deadline timer can interrupt raw or TLS-wrapped sockets."""

    def __init__(self):
        self._lock = threading.Lock()
        self._sockets = []
        self.expired = threading.Event()

    def register(self, sock):
        if sock is None:
            return
        with self._lock:
            if sock not in self._sockets:
                self._sockets.append(sock)
            should_shutdown = self.expired.is_set()
        if should_shutdown:
            _shutdown_socket(sock)

    def interrupt(self):
        with self._lock:
            self.expired.set()
            sockets = list(self._sockets)
        for sock in reversed(sockets):
            _shutdown_socket(sock)

    def check_deadline(self, deadline):
        if self.expired.is_set():
            raise TimeoutError("Source fetch exceeded the configured time budget.")
        return _remaining_timeout(deadline)

    def close_all(self):
        with self._lock:
            sockets = list(self._sockets)
            self._sockets.clear()
        for sock in reversed(sockets):
            with contextlib.suppress(OSError):
                sock.close()


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """Direct HTTP connection to pre-validated public IPs (never re-resolves DNS, never uses proxies)."""

    def __init__(self, host, port, *, pinned_addresses, deadline, socket_tracker=None):
        super().__init__(host, port, timeout=_remaining_timeout(deadline))
        self._pinned_addresses = pinned_addresses
        self._deadline = deadline
        self._socket_tracker = socket_tracker

    def connect(self):
        raw_sock = _connect_pinned(self._pinned_addresses, self._deadline)
        try:
            if self._socket_tracker is not None:
                self._socket_tracker.register(raw_sock)
                self._socket_tracker.check_deadline(self._deadline)
            self.sock = raw_sock
        except Exception:
            raw_sock.close()
            raise


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Direct HTTPS connection to pre-validated public IPs with full Host/SNI/cert verification."""

    def __init__(self, host, port, *, pinned_addresses, deadline, context=None, socket_tracker=None):
        ctx = context if context is not None else _SSL_CONTEXT
        super().__init__(host, port, timeout=_remaining_timeout(deadline), context=ctx)
        self._pinned_addresses = pinned_addresses
        self._deadline = deadline
        self._socket_tracker = socket_tracker

    def connect(self):
        raw_sock = _connect_pinned(self._pinned_addresses, self._deadline)
        wrapped = None
        try:
            if self._socket_tracker is not None:
                self._socket_tracker.register(raw_sock)
                remaining = self._socket_tracker.check_deadline(self._deadline)
            else:
                remaining = _remaining_timeout(self._deadline)
            raw_sock.settimeout(remaining)
            wrapped = self._context.wrap_socket(
                raw_sock,
                server_hostname=self.host,
                do_handshake_on_connect=False,
            )
            if self._socket_tracker is not None:
                self._socket_tracker.register(wrapped)
                remaining = self._socket_tracker.check_deadline(self._deadline)
            else:
                remaining = _remaining_timeout(self._deadline)
            wrapped.settimeout(remaining)
            wrapped.do_handshake()
            self.sock = wrapped
        except Exception:
            if wrapped is not None:
                with contextlib.suppress(OSError):
                    wrapped.close()
            with contextlib.suppress(OSError):
                raw_sock.close()
            raise


@contextlib.contextmanager
def _document_addresses():
    """Keep one validated DNS snapshot per authority during one document fetch."""
    previous = getattr(_BUDGET_LOCAL, "addresses", None)
    _BUDGET_LOCAL.addresses = {}
    try:
        yield
    finally:
        _BUDGET_LOCAL.addresses = previous


@contextlib.contextmanager
def _shared_deadline(timeout):
    previous = getattr(_BUDGET_LOCAL, "deadline", None)
    deadline = _monotonic() + float(timeout)
    if previous is not None:
        deadline = min(deadline, previous)
    _BUDGET_LOCAL.deadline = deadline
    try:
        yield deadline
    finally:
        _BUDGET_LOCAL.deadline = previous


shared_deadline = _shared_deadline


def _resolve_allowed_port(parts, allowed_ports=DEFAULT_ALLOWED_PORTS):
    scheme = parts.scheme.lower()
    port = parts.port if parts.port is not None else (443 if scheme == "https" else 80)
    if port not in allowed_ports:
        raise ValueError("Source URL port is not allowed.")
    return port


def _decode_response_bytes(data, headers):
    charset = headers.get_content_charset() or "utf-8"
    try:
        codec = codecs.lookup(charset)
        if not getattr(codec, "_is_text_encoding", True):
            charset = "utf-8"
    except LookupError:
        charset = "utf-8"
    return data.decode(charset, errors="replace")


def read_public_bytes(
    url,
    max_bytes,
    *,
    headers=None,
    user_agent="Holocron/0.1",
    allow_not_modified=False,
    html_only=False,
    deadline=None,
    timeout=DEFAULT_TIMEOUT_SECONDS,
    allowed_ports=DEFAULT_ALLOWED_PORTS,
):
    """Fetch a single validated public HTTP(S) response without redirects, proxies, or DNS re-resolution.

    Returns (status, response_headers, data). Raises HopRedirect (a ValueError) on 301/302/303/307/308,
    urllib.error.HTTPError on 4xx/5xx, TimeoutError when the elapsed deadline expires, or ValueError
    on policy/size violations.
    """
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("Download size limit must be a positive integer.")
    canonical = validate_public_url(url)
    parts = urlsplit(canonical)
    scheme = parts.scheme.lower()
    host = parts.hostname
    wire_host = host if host.isascii() else host.encode("idna").decode("ascii")
    port = _resolve_allowed_port(parts, allowed_ports)
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")

    active_deadline = deadline
    if active_deadline is None:
        active_deadline = getattr(_BUDGET_LOCAL, "deadline", None)
    if active_deadline is None:
        active_deadline = _monotonic() + float(timeout)

    _remaining_timeout(active_deadline)
    addresses = getattr(_BUDGET_LOCAL, "addresses", None)
    key = (wire_host, port)
    if addresses is not None and key in addresses:
        pinned = addresses[key]
    else:
        pinned = resolve_public_addresses(wire_host, port, deadline=active_deadline)
        if addresses is not None:
            addresses[key] = pinned
    _remaining_timeout(active_deadline)

    tracker = _SocketTracker()
    if scheme == "https":
        conn = _PinnedHTTPSConnection(
            wire_host,
            port,
            pinned_addresses=pinned,
            deadline=active_deadline,
            socket_tracker=tracker,
        )
    else:
        conn = _PinnedHTTPConnection(
            wire_host,
            port,
            pinned_addresses=pinned,
            deadline=active_deadline,
            socket_tracker=tracker,
        )

    request_headers = {
        "User-Agent": user_agent,
        "Accept-Encoding": "identity",
        "Connection": "close",
    }
    if headers:
        for name, value in headers.items():
            if name.lower() in ("host", "connection", "accept-encoding"):
                continue
            request_headers[name] = value

    response = None
    active_sock = None
    abort = None
    try:
        # Arm before connect() so trickled TLS handshakes cannot outlive the budget.
        abort = threading.Timer(_remaining_timeout(active_deadline), tracker.interrupt)
        abort.start()
        conn.connect()
        active_sock = conn.sock
        tracker.register(active_sock)

        active_sock.settimeout(tracker.check_deadline(active_deadline))
        conn.request("GET", target, headers=request_headers)
        active_sock.settimeout(tracker.check_deadline(active_deadline))
        response = conn.getresponse()
        tracker.check_deadline(active_deadline)
        status = response.status
        response_headers = response.headers

        if status in (301, 302, 303, 307, 308):
            location = response_headers.get("Location")
            if not location or not location.strip():
                raise ValueError("Source returned a redirect without a destination URL.")
            next_url = urljoin(canonical, location.strip())
            raise HopRedirect(next_url, status=status)

        if status == 304 and allow_not_modified:
            return 304, response_headers, b""

        if status >= 400:
            raise urllib.error.HTTPError(canonical, status, response.reason, response_headers, None)

        if status != 200:
            raise ValueError(f"Source returned unexpected HTTP status {status}.")

        if html_only and response_headers.get_content_type() != "text/html":
            raise NonHtmlSourceError("Source must be an HTML page.")

        raw_length = response_headers.get("Content-Length")
        if raw_length is not None:
            try:
                raw_declared = int(raw_length.strip())
            except ValueError:
                raw_declared = None
            if raw_declared is not None and raw_declared > max_bytes:
                raise SourceSizeLimitError(
                    limit_bytes=max_bytes,
                    declared_bytes=_normalize_declared_length(raw_declared),
                )

        chunks = []
        total = 0
        # A completed framed response can close the socket owned by its file.
        while not response.isclosed():
            remaining = tracker.check_deadline(active_deadline)
            if active_sock is not None:
                active_sock.settimeout(remaining)
            to_read = min(_READ_CHUNK_BYTES, max_bytes - total + 1)
            chunk = response.read(to_read)
            tracker.check_deadline(active_deadline)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise SourceSizeLimitError(limit_bytes=max_bytes, declared_bytes=None)
            chunks.append(chunk)

        tracker.check_deadline(active_deadline)
        data = b"".join(chunks)
        if response.length:
            raise http.client.IncompleteRead(data, response.length)
        return status, response_headers, data
    except Exception as exc:
        if tracker.expired.is_set() or isinstance(exc, socket.timeout):
            raise TimeoutError("Source fetch exceeded the configured time budget.") from exc
        raise
    finally:
        if abort is not None:
            abort.cancel()
            abort.join()
        if response is not None:
            response.close()
        conn.close()
        tracker.close_all()


def read_public_hop(
    url,
    max_bytes,
    *,
    html_only=True,
    deadline=None,
    timeout=DEFAULT_TIMEOUT_SECONDS,
    allowed_ports=DEFAULT_ALLOWED_PORTS,
):
    """Fetch a single validated public HTTP(S) hop without proxies or DNS re-resolution.

    Raises HopRedirect on 301/302/303/307/308, urllib.error.HTTPError on 4xx/5xx,
    TimeoutError when the elapsed deadline expires, or ValueError on policy/size violations.
    """
    _status, response_headers, data = read_public_bytes(
        url,
        max_bytes,
        html_only=html_only,
        deadline=deadline,
        timeout=timeout,
        allowed_ports=allowed_ports,
    )
    return _decode_response_bytes(data, response_headers)


def _normalize_allowed_hosts(allowed_hosts):
    if allowed_hosts is None:
        return {
            name.strip().lower()
            for name in os.environ.get("HOLOCRON_ALLOWED_HOSTS", "").split(",")
            if name.strip()
        }, False
    return {name.strip().lower() for name in allowed_hosts if name and name.strip()}, True


def default_max_bytes_for_url(url):
    parts = urlsplit(url)
    if parts.hostname == "arxiv.org" and not parts.path.endswith("/"):
        ref = parse_arxiv_url(url)
        if ref is not None and ref.variant == "html":
            return ARXIV_HTML_MAX_BYTES
    return GENERIC_MAX_BYTES


@contextlib.contextmanager
def _resource_stage(stage):
    """Keep the failing resource without changing transport exception semantics."""
    try:
        yield
    except Exception as exc:
        exc.public_fetch_stage = stage
        raise


def fetch_public_document(
    url,
    *,
    allowed_hosts=None,
    auto_approve=False,
    respect_robots=True,
    acquisition_scope=None,
    read_hop=None,
    max_redirects=DEFAULT_MAX_REDIRECTS,
    timeout=DEFAULT_TIMEOUT_SECONDS,
    max_bytes_for_url=default_max_bytes_for_url,
    max_bytes_override=None,
    html_only=True,
    allowed_ports=DEFAULT_ALLOWED_PORTS,
):
    """Fetch a public document across bounded validated redirects with shared time/robots/host policy."""
    if max_bytes_override is not None:
        if (
            isinstance(max_bytes_override, bool)
            or not isinstance(max_bytes_override, int)
            or not 0 < max_bytes_override <= HARD_MAX_DOWNLOAD_BYTES
        ):
            raise ValueError(
                f"Download size override must be between 1 and {HARD_MAX_DOWNLOAD_BYTES:,} bytes."
            )
    raw_allowed, managed = _normalize_allowed_hosts(allowed_hosts)
    allowed = acquisition_policy.normalize_allowed_set(raw_allowed)
    effective_scope = (
        acquisition_scope
        if acquisition_scope is not None
        else ("restricted" if managed else "unmanaged")
    )
    if effective_scope != "personal":
        auto_approve = False
        respect_robots = True
    if read_hop is not None:
        reader = read_hop
    else:
        def reader(target_url, limit, *, html_only=True):
            return read_public_hop(
                target_url,
                limit,
                html_only=html_only,
                allowed_ports=allowed_ports,
            )
    robots_cache = {}

    def _reject_https_downgrade(current_scheme, next_url):
        next_scheme = urlsplit(next_url).scheme.lower()
        if current_scheme == "https" and next_scheme == "http":
            raise ValueError("Source redirect cannot downgrade from HTTPS to HTTP.")

    def _load_robots(origin_scheme, origin_netloc):
        key = (origin_scheme, origin_netloc)
        if key in robots_cache:
            return robots_cache[key]
        # A rules decision is reusable only with the same host, port, and approval policy.
        # Fixture/custom readers have independent trust and freshness boundaries.
        shared_key = (
            origin_scheme,
            origin_netloc,
            frozenset(allowed),
            tuple(sorted(allowed_ports)),
            managed,
            effective_scope,
            bool(auto_approve),
        )
        if read_hop is None:
            cached = _cached_robots(shared_key)
            if cached is not None:
                robots_cache[key] = cached
                return cached
        robots_url = f"{origin_scheme}://{origin_netloc}/robots.txt"
        visited_robots = set()
        current_robots = robots_url
        hops = 0
        while True:
            current_robots = validate_public_url(current_robots)
            if current_robots in visited_robots:
                raise ValueError("Publisher robots.txt redirect loop detected.")
            visited_robots.add(current_robots)
            robots_parts = urlsplit(current_robots)
            _resolve_allowed_port(robots_parts, allowed_ports)
            acquisition_policy.require_host_access(
                current_robots,
                allowed_hosts=allowed,
                auto_approve=auto_approve,
                scope=effective_scope,
                managed=managed,
            )
            try:
                body = reader(current_robots, ROBOTS_MAX_BYTES, html_only=False)
                break
            except HopRedirect as redir:
                hops += 1
                if hops > ROBOTS_MAX_REDIRECTS:
                    raise ValueError("Publisher robots.txt exceeded the maximum redirect limit.") from None
                next_robots = validate_public_url(redir.location)
                _reject_https_downgrade(robots_parts.scheme.lower(), next_robots)
                current_robots = next_robots
            except urllib.error.HTTPError as exc:
                if exc.code not in (404, 410):
                    raise
                # Only a validated missing robots resource means no published rules.
                # Cache under the original authority, never the redirect destination.
                body = "User-agent: *\nAllow: /\n"
                break
        parser = RobotFileParser()
        parser.parse(body.splitlines())
        robots_cache[key] = parser
        if read_hop is None:
            _remember_robots(shared_key, parser)
        return parser

    with _shared_deadline(timeout), _document_addresses():
        visited = set()
        current = url
        hops = 0
        while True:
            current = validate_public_url(current)
            if current in visited:
                raise ValueError("Source redirect loop detected.")
            visited.add(current)
            parts = urlsplit(current)
            _resolve_allowed_port(parts, allowed_ports)
            acquisition_policy.require_host_access(
                current,
                allowed_hosts=allowed,
                auto_approve=auto_approve,
                scope=effective_scope,
                managed=managed,
            )
            if respect_robots:
                with _resource_stage(FetchStage.ROBOTS):
                    robots = _load_robots(parts.scheme, parts.netloc)
                    if not robots.can_fetch("Holocron", current):
                        raise ValueError("Publisher robots rules disallow this URL.")
            default_limit = max_bytes_for_url(current)
            limit = min(
                HARD_MAX_DOWNLOAD_BYTES,
                max(default_limit, max_bytes_override) if max_bytes_override is not None else default_limit,
            )
            try:
                with _resource_stage(FetchStage.ARTICLE):
                    raw = reader(current, limit, html_only=html_only)
                return {
                    "url": url,
                    "final_url": current,
                    "body": raw,
                    "hops": hops,
                }
            except HopRedirect as redir:
                with _resource_stage(FetchStage.ARTICLE):
                    hops += 1
                    if hops > max_redirects:
                        raise ValueError("Source exceeded the maximum redirect limit.") from None
                    next_url = validate_public_url(redir.location)
                    _reject_https_downgrade(parts.scheme.lower(), next_url)
                current = next_url

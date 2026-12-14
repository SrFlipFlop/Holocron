"""Validated direct public HTTP/HTTPS transport with bounded redirects and elapsed deadline."""

import contextlib
import http.client
import ipaddress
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

from .app import canonical_url

DEFAULT_TIMEOUT_SECONDS = 20.0
DEFAULT_MAX_REDIRECTS = 5
ROBOTS_MAX_REDIRECTS = 3
ROBOTS_MAX_BYTES = 128_000
GENERIC_MAX_BYTES = 512_000
ARXIV_HTML_MAX_BYTES = 4 * 1024 * 1024
_READ_CHUNK_BYTES = 16_384
_ARXIV_PAPER_HTML_RE = re.compile(r"/html/[0-9]{4}\.[0-9]{4,5}(?:v[1-9][0-9]*)?")

_BUDGET_LOCAL = threading.local()


def _monotonic():
    return time.monotonic()


class HopRedirect(ValueError):
    """Single-hop HTTP redirect requiring hop-by-hop validation before following."""

    def __init__(self, location, *, status=302):
        super().__init__(f"Source redirected (HTTP {status}) to another URL.")
        self.location = location
        self.status = status


def is_public_ip(address_text):
    """Return True only for globally routable unicast addresses (rejecting private/loopback/mapped)."""
    try:
        ip = ipaddress.ip_address(address_text)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def _resolve_dns(host, port, deadline):
    """Run the uncancellable OS resolver in a disposable, reaped child.

    Isolated interpreter startup avoids forking application threads/state into Python
    execution. The child emits at most 256 records and never opens a connection.
    """
    _remaining_timeout(deadline)
    command = [sys.executable, "-I", str(Path(__file__).with_name("_dns_resolver.py")), host, str(port)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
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


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """Direct HTTP connection to pre-validated public IPs (never re-resolves DNS, never uses proxies)."""

    def __init__(self, host, port, *, pinned_addresses, deadline):
        super().__init__(host, port, timeout=_remaining_timeout(deadline))
        self._pinned_addresses = pinned_addresses
        self._deadline = deadline

    def connect(self):
        self.sock = _connect_pinned(self._pinned_addresses, self._deadline)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Direct HTTPS connection to pre-validated public IPs with full Host/SNI/cert verification."""

    def __init__(self, host, port, *, pinned_addresses, deadline, context=None):
        ctx = context if context is not None else ssl.create_default_context()
        super().__init__(host, port, timeout=_remaining_timeout(deadline), context=ctx)
        self._pinned_addresses = pinned_addresses
        self._deadline = deadline

    def connect(self):
        raw_sock = _connect_pinned(self._pinned_addresses, self._deadline)
        try:
            raw_sock.settimeout(_remaining_timeout(self._deadline))
            self.sock = self._context.wrap_socket(raw_sock, server_hostname=self.host)
        except Exception:
            raw_sock.close()
            raise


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


def read_public_hop(url, max_bytes, *, html_only=True, deadline=None, timeout=DEFAULT_TIMEOUT_SECONDS):
    """Fetch a single validated public HTTP(S) hop without proxies or DNS re-resolution.

    Raises HopRedirect on 301/302/303/307/308, urllib.error.HTTPError on 4xx/5xx,
    TimeoutError when the elapsed deadline expires, or ValueError on policy/size violations.
    """
    canonical = canonical_url(url)
    parts = urlsplit(canonical)
    scheme = parts.scheme.lower()
    host = parts.hostname
    port = parts.port or (443 if scheme == "https" else 80)
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")

    active_deadline = deadline
    if active_deadline is None:
        active_deadline = getattr(_BUDGET_LOCAL, "deadline", None)
    if active_deadline is None:
        active_deadline = _monotonic() + float(timeout)

    _remaining_timeout(active_deadline)
    pinned = resolve_public_addresses(host, port, deadline=active_deadline)
    _remaining_timeout(active_deadline)

    if scheme == "https":
        conn = _PinnedHTTPSConnection(host, port, pinned_addresses=pinned, deadline=active_deadline)
    else:
        conn = _PinnedHTTPConnection(host, port, pinned_addresses=pinned, deadline=active_deadline)

    response = None
    active_sock = None
    abort = None
    expired = threading.Event()
    try:
        conn.connect()
        active_sock = conn.sock

        def interrupt():
            expired.set()
            # close alone leaves HTTPResponse.makefile() owning the descriptor.
            # shutdown wakes its blocked buffered reads, including TLS reads.
            with contextlib.suppress(OSError):
                active_sock.shutdown(socket.SHUT_RDWR)

        abort = threading.Timer(_remaining_timeout(active_deadline), interrupt)
        abort.start()
        active_sock.settimeout(_remaining_timeout(active_deadline))
        conn.request(
            "GET",
            target,
            headers={
                "User-Agent": "Holocron/0.1",
                "Accept-Encoding": "identity",
                "Connection": "close",
            },
        )
        active_sock.settimeout(_remaining_timeout(active_deadline))
        response = conn.getresponse()
        _remaining_timeout(active_deadline)
        status = response.status
        headers = response.headers

        if status in (301, 302, 303, 307, 308):
            location = headers.get("Location")
            if not location or not location.strip():
                raise ValueError("Source returned a redirect without a destination URL.")
            next_url = urljoin(canonical, location.strip())
            raise HopRedirect(next_url, status=status)

        if status >= 400:
            raise urllib.error.HTTPError(canonical, status, response.reason, headers, None)

        if status != 200:
            raise ValueError(f"Source returned unexpected HTTP status {status}.")

        if html_only and headers.get_content_type() != "text/html":
            raise ValueError("Source must be an HTML page.")

        raw_length = headers.get("Content-Length")
        if raw_length is not None:
            try:
                declared = int(raw_length.strip())
            except ValueError:
                declared = None
            if declared is not None and declared > max_bytes:
                raise ValueError("Source exceeds the configured size limit.")

        chunks = []
        total = 0
        # A completed framed response can close the socket owned by its file.
        while not response.isclosed():
            remaining = _remaining_timeout(active_deadline)
            if active_sock is not None:
                active_sock.settimeout(remaining)
            to_read = min(_READ_CHUNK_BYTES, max_bytes - total + 1)
            chunk = response.read(to_read)
            _remaining_timeout(active_deadline)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("Source exceeds the configured size limit.")
            chunks.append(chunk)

        data = b"".join(chunks)
        if response.length:
            raise http.client.IncompleteRead(data, response.length)
        return data.decode(headers.get_content_charset() or "utf-8", errors="replace")
    except Exception as exc:
        if expired.is_set() or isinstance(exc, socket.timeout):
            raise TimeoutError("Source fetch exceeded the configured time budget.") from exc
        raise
    finally:
        if abort is not None:
            abort.cancel()
            abort.join()
        if response is not None:
            response.close()
        conn.close()
        if active_sock is not None:
            active_sock.close()


def _normalize_allowed_hosts(allowed_hosts):
    if allowed_hosts is None:
        return {
            name.strip().lower()
            for name in os.environ.get("HOLOCRON_ALLOWED_HOSTS", "").split(",")
            if name.strip()
        }, False
    return {name.strip().lower() for name in allowed_hosts if name and name.strip()}, True


def _require_allowed_host(host, allowed, managed):
    if host not in allowed:
        if managed:
            raise ValueError(
                "Approve this publisher host in Settings (/settings) after checking retention rights, "
                "then retry this job in Work backlog (/backlog)."
            )
        raise ValueError("Add this publisher host to HOLOCRON_ALLOWED_HOSTS after checking retention rights.")


def default_max_bytes_for_url(url):
    parts = urlsplit(url)
    if parts.hostname == "arxiv.org" and _ARXIV_PAPER_HTML_RE.fullmatch(parts.path):
        return ARXIV_HTML_MAX_BYTES
    return GENERIC_MAX_BYTES


def fetch_public_document(
    url,
    *,
    allowed_hosts=None,
    read_hop=None,
    max_redirects=DEFAULT_MAX_REDIRECTS,
    timeout=DEFAULT_TIMEOUT_SECONDS,
    max_bytes_for_url=default_max_bytes_for_url,
    html_only=True,
):
    """Fetch a public document across bounded validated redirects with shared time/robots/host policy."""
    allowed, managed = _normalize_allowed_hosts(allowed_hosts)
    reader = read_hop if read_hop is not None else read_public_hop
    robots_cache = {}

    def _load_robots(origin_scheme, origin_netloc):
        key = (origin_scheme, origin_netloc)
        if key in robots_cache:
            return robots_cache[key]
        robots_url = f"{origin_scheme}://{origin_netloc}/robots.txt"
        visited_robots = set()
        current_robots = robots_url
        hops = 0
        while True:
            current_robots = canonical_url(current_robots)
            if current_robots in visited_robots:
                raise ValueError("Publisher robots.txt redirect loop detected.")
            visited_robots.add(current_robots)
            _require_allowed_host(urlsplit(current_robots).hostname, allowed, managed)
            try:
                body = reader(current_robots, ROBOTS_MAX_BYTES, html_only=False)
                break
            except HopRedirect as redir:
                hops += 1
                if hops > ROBOTS_MAX_REDIRECTS:
                    raise ValueError("Publisher robots.txt exceeded the maximum redirect limit.") from None
                current_robots = redir.location
        parser = RobotFileParser()
        parser.parse(body.splitlines())
        robots_cache[key] = parser
        return parser

    with _shared_deadline(timeout):
        visited = set()
        current = url
        hops = 0
        while True:
            current = canonical_url(current)
            if current in visited:
                raise ValueError("Source redirect loop detected.")
            visited.add(current)
            parts = urlsplit(current)
            _require_allowed_host(parts.hostname, allowed, managed)
            robots = _load_robots(parts.scheme, parts.netloc)
            if not robots.can_fetch("Holocron", current):
                raise ValueError("Publisher robots rules disallow this URL.")
            limit = max_bytes_for_url(current)
            try:
                raw = reader(current, limit, html_only=html_only)
                return {
                    "url": url,
                    "final_url": current,
                    "body": raw,
                    "hops": hops,
                }
            except HopRedirect as redir:
                hops += 1
                if hops > max_redirects:
                    raise ValueError("Source exceeded the maximum redirect limit.") from None
                current = redir.location

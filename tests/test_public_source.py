"""Bounded public HTML fetching through the real validated HTTP/TLS/DNS boundary."""

from datetime import datetime, timedelta, timezone
from collections import OrderedDict
from email.message import Message
from email.utils import format_datetime
import io
import os
from pathlib import Path
import socket
import ssl
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlsplit

from holocron.app import connect, initialize
from holocron.public_fetch import FetchStage
from holocron.worker import (
    MAX_PROVIDER_RETRY_DELAY,
    MAX_SOURCE_RETRY_DELAY,
    MIN_SOURCE_RETRY_DELAY,
    _observed_retry_at,
    fetch_public_source,
    process_next,
)


class _FakeClock:
    def __init__(self, start=100.0):
        self.now = float(start)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class _ChunkedStream(io.RawIOBase):
    """Stream fake HTTP wire bytes chunk-by-chunk with optional deterministic clock steps."""

    def __init__(self, chunks, *, on_read=None):
        self._chunks = list(chunks)
        self._buf = bytearray()
        self._on_read = on_read

    def readable(self):
        return True

    def readinto(self, target):
        if not self._buf:
            if not self._chunks:
                return 0
            if self._on_read is not None:
                self._on_read()
            self._buf.extend(self._chunks.pop(0))
        n = min(len(target), len(self._buf))
        target[:n] = self._buf[:n]
        del self._buf[:n]
        return n


class _FakeSocket:
    def __init__(self, family, socktype, proto, harness):
        self.family = family
        self.socktype = socktype
        self.proto = proto
        self.harness = harness
        self.timeout = None
        self.timeouts = []
        self.connected_to = None
        self.sent = bytearray()
        self.closed = False
        self.tls_wrapped = False
        self.server_hostname = None
        self._response_chunks = None
        self._on_read = None

    def settimeout(self, value):
        self.timeout = value
        self.timeouts.append(value)

    def gettimeout(self):
        return self.timeout

    def setsockopt(self, *args, **kwargs):
        pass

    def connect(self, address):
        self.connected_to = address
        self.harness.connections.append(self)

    def sendall(self, data):
        self.sent.extend(data)
        if self._response_chunks is None and b"\r\n\r\n" in self.sent:
            raw_req = bytes(self.sent)
            self.harness.requests.append((self, raw_req))
            head = raw_req.split(b"\r\n\r\n", 1)[0].decode("iso-8859-1")
            lines = head.split("\r\n")
            _method, target, _version = lines[0].split(" ", 2)
            headers = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            spec = self.harness.responder(self, target, headers)
            if isinstance(spec, tuple):
                self._response_chunks, self._on_read = spec
            else:
                self._response_chunks = [spec]

    def makefile(self, mode="rb", buffering=-1):
        assert "r" in mode
        stream = _ChunkedStream(self._response_chunks or [b""], on_read=self._on_read)
        return io.BufferedReader(stream)

    def close(self):
        self.closed = True

    def do_handshake(self):
        pass


class _FakeSSLContext:
    def __init__(self, harness):
        self.harness = harness
        self.verify_mode = ssl.CERT_REQUIRED
        self.check_hostname = True

    def wrap_socket(self, sock, *, server_hostname=None, do_handshake_on_connect=True):
        sock.tls_wrapped = True
        sock.server_hostname = server_hostname
        self.harness.tls_handshakes.append((sock.connected_to, server_hostname, self.verify_mode, self.check_hostname))
        return sock


class _NetworkHarness:
    def __init__(self, dns_map, responder, *, clock=None):
        self.robots_cache = OrderedDict()
        self.dns_map = dns_map
        self.responder = responder
        self.clock = clock or _FakeClock()
        self.dns_calls = []
        self.connections = []
        self.requests = []
        self.tls_handshakes = []

    def getaddrinfo(self, host, port, *args, **kwargs):
        self.dns_calls.append((host, port))
        entry = self.dns_map[host]
        ips = entry() if callable(entry) else entry
        result = []
        for ip in ips:
            family = socket.AF_INET6 if ":" in ip else socket.AF_INET
            sockaddr = (ip, port or 0, 0, 0) if family == socket.AF_INET6 else (ip, port or 0)
            result.append((family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr))
        return result

    def make_socket(self, family=socket.AF_INET, socktype=socket.SOCK_STREAM, proto=0, *args, **kwargs):
        return _FakeSocket(family, socktype, proto, self)

    def make_ssl_context(self, *args, **kwargs):
        return _FakeSSLContext(self)


def _http_response(status, reason, body=b"", *, content_type="text/html; charset=utf-8", extra_headers=None):
    headers = []
    if content_type is not None:
        headers.append(f"Content-Type: {content_type}")
    headers.append(f"Content-Length: {len(body)}")
    for k, v in (extra_headers or {}).items():
        headers.append(f"{k}: {v}")
    head = f"HTTP/1.1 {status} {reason}\r\n" + "\r\n".join(headers) + "\r\n\r\n"
    return head.encode("iso-8859-1") + body


class PublicSourceTransportTest(unittest.TestCase):
    def fetch(self, url, article, *, robots=b"User-agent: *\nAllow: /\n", extra_dns=None):
        host = urlsplit(url).hostname
        dns_map = {host: ["93.184.216.34"]}
        if extra_dns:
            dns_map.update(extra_dns)

        def responder(_sock, target, _headers):
            if target == "/robots.txt":
                return _http_response(200, "OK", robots, content_type="text/plain; charset=utf-8")
            return _http_response(200, "OK", article)

        harness = _NetworkHarness(dns_map, responder)
        with patch("holocron.public_fetch._resolve_dns", side_effect=harness.getaddrinfo), \
             patch("socket.socket", side_effect=harness.make_socket), \
             patch("holocron.public_fetch._SSL_CONTEXT", harness.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness.robots_cache):
            source = fetch_public_source(url, allowed_hosts={host})
        return source, harness

    def test_redirected_missing_robots_only_relaxes_original_authority(self):
        for status in (404, 410):
            with self.subTest(status=status):
                def responder(_sock, target, headers):
                    if headers['host'] == 'start.example' and target == '/robots.txt':
                        return _http_response(302, 'Found', extra_headers={'Location': 'https://rules.example/missing'})
                    if target == '/missing':
                        return _http_response(status, 'Missing')
                    if headers['host'] == 'rules.example' and target == '/robots.txt':
                        return _http_response(200, 'OK', b'User-agent: *\nDisallow: /\n')
                    if target == '/readable':
                        return _http_response(200, 'OK', b'<p>' + b'Readable public evidence. ' * 10 + b'</p>')
                    return _http_response(302, 'Found', extra_headers={'Location': 'https://rules.example/article'})
                harness = _NetworkHarness({'start.example': ['93.184.216.34'], 'rules.example': ['93.184.216.35']}, responder)
                with patch('holocron.public_fetch._resolve_dns', side_effect=harness.getaddrinfo), patch('socket.socket', side_effect=harness.make_socket), patch("holocron.public_fetch._SSL_CONTEXT", harness.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness.robots_cache):
                    source = fetch_public_source('https://start.example/readable', allowed_hosts={'start.example', 'rules.example'})
                    self.assertIn('Readable public evidence.', source['text'])
                    with self.assertRaisesRegex(ValueError, 'robots rules disallow'):
                        fetch_public_source('https://start.example/go', allowed_hosts={'start.example', 'rules.example'})
                self.assertFalse(any(b'GET /article ' in request for _, request in harness.requests))

    def test_missing_robots_redirect_must_pass_host_and_network_checks(self):
        for approved, addresses, message in (
            (False, ['93.184.216.35'], 'Approve this publisher host'),
            (True, ['10.0.0.1'], 'private address'),
        ):
            with self.subTest(approved=approved):
                def responder(_sock, target, _headers):
                    if target == '/robots.txt':
                        return _http_response(302, 'Found', extra_headers={'Location': 'https://rules.example/missing'})
                    return _http_response(404, 'Missing')
                harness = _NetworkHarness({'start.example': ['93.184.216.34'], 'rules.example': addresses}, responder)
                allowed = {'start.example', 'rules.example'} if approved else {'start.example'}
                with patch('holocron.public_fetch._resolve_dns', side_effect=harness.getaddrinfo), patch('socket.socket', side_effect=harness.make_socket), patch("holocron.public_fetch._SSL_CONTEXT", harness.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness.robots_cache):
                    with self.assertRaisesRegex(ValueError, message):
                        fetch_public_source('https://start.example/article', allowed_hosts=allowed)
                self.assertEqual(len(harness.requests), 1)

    def test_arxiv_paper_html_accepts_four_mebibytes_and_caps_extracted_text(self):
        body = b"<title>Paper</title><p>" + b"Evidence. " * 5000 + b"</p>"
        article = body + b" " * (4 * 1024 * 1024 - len(body))
        source, _ = self.fetch("https://arxiv.org/html/2612.02442v1", article)
        self.assertEqual(source["title"], "Paper")
        self.assertEqual(source["text"], "Evidence. " * 4000)
        self.assertEqual(source["coverage"], "truncated")

    def test_full_article_and_arxiv_abstract_have_explicit_coverage(self):
        article, _ = self.fetch("https://publisher.example/article", b"<title>Article</title><p>" + b"Evidence. " * 12 + b"</p>")
        self.assertEqual(article["coverage"], "full")
        abstract, _ = self.fetch("https://arxiv.org/abs/2612.02442v1",
            b'<title>Paper</title><meta name="citation_title" content="The paper">'
            b'<meta name="citation_abstract" content="' + b'Abstract evidence. ' * 10 + b'">'
            b'<p>Navigation and submission footer are not paper evidence.</p>')
        self.assertEqual(abstract["coverage"], "abstract-only")
        self.assertEqual(abstract["title"], "The paper")
        self.assertNotIn("Navigation", abstract["text"])

    def test_arxiv_paper_html_rejects_more_than_four_mebibytes(self):
        with self.assertRaisesRegex(ValueError, "configured size limit"):
            self.fetch("https://arxiv.org/html/2612.02442v1", b"x" * (4 * 1024 * 1024 + 1))

    def test_larger_limit_is_specific_to_exact_arxiv_paper_html_routes(self):
        for url in (
            "https://publisher.example/html/2612.02442v1",
            "https://export.arxiv.org/html/2612.02442v1",
            "https://arxiv.org.example/html/2612.02442v1",
            "https://arxiv.org/abs/2612.02442v1",
            "https://arxiv.org/html/",
            "https://arxiv.org/html/not-a-paper",
            "https://arxiv.org/html/2612.02442v1/extra",
        ):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "configured size limit"):
                self.fetch(url, b"x" * 512_001)

    def test_boolean_class_attribute_does_not_block_readable_article(self):
        source, _ = self.fetch("https://publisher.example/article", b'<title>Readable</title><blockquote class>' + b'Retained evidence. ' * 10 + b'</blockquote>')
        self.assertIn("Retained evidence.", source["text"])
        self.assertEqual(source["coverage"], "full")

    def test_generic_source_still_accepts_512000_bytes(self):
        source, _ = self.fetch("https://publisher.example/article", b"<p>" + b"x" * 511_993 + b"</p>")
        self.assertEqual(source["text"], "x" * 40_000)

    def test_arxiv_robots_still_rejects_more_than_128000_bytes(self):
        with self.assertRaisesRegex(ValueError, "configured size limit"):
            self.fetch("https://arxiv.org/html/2612.02442v1", b"<p>" + b"x" * 100 + b"</p>",
                       robots=b"User-agent: *\nAllow: /\n" + b" " * 128_000)

    def test_pinned_https_preserves_host_sni_cert_checks_and_ignores_proxy_env(self):
        article = b"<title>Pinned</title><p>" + b"Pinned transport evidence. " * 6 + b"</p>"
        with patch.dict(os.environ, {
            "HTTP_PROXY": "http://127.0.0.1:9999",
            "HTTPS_PROXY": "http://127.0.0.1:9999",
            "ALL_PROXY": "http://127.0.0.1:9999",
        }, clear=False):
            source, harness = self.fetch("https://publisher.example/article", article)
        self.assertEqual(source["title"], "Pinned")
        # Connected strictly to resolved public IP, never proxy 127.0.0.1:9999.
        self.assertEqual([c.connected_to for c in harness.connections], [("93.184.216.34", 443), ("93.184.216.34", 443)])
        # TLS verified with SNI = original hostname and CERT_REQUIRED + check_hostname.
        self.assertEqual(harness.tls_handshakes, [
            (("93.184.216.34", 443), "publisher.example", ssl.CERT_REQUIRED, True),
            (("93.184.216.34", 443), "publisher.example", ssl.CERT_REQUIRED, True),
        ])
        # Host header preserved with origin-form target (not proxy URI).
        article_req = harness.requests[1][1].decode("iso-8859-1")
        self.assertTrue(article_req.startswith("GET /article HTTP/1.1\r\n"))
        self.assertIn("Host: publisher.example\r\n", article_req)
        self.assertIn("Accept-Encoding: identity\r\n", article_req)
        # Non-standard ports are rejected by default.
        with self.assertRaisesRegex(ValueError, "port is not allowed"):
            self.fetch("https://publisher.example:8443/article", article)

    def test_dns_rebinding_cannot_redirect_connection_to_private_ip(self):
        # One public DNS snapshot serves robots and article. A second lookup
        # within the document would see a rebound private address.
        lookups = iter([["93.184.216.34"], ["127.0.0.1"]])
        harness = _NetworkHarness(
            {"rebind.example": lambda: next(lookups)},
            lambda _s, target, _h: _http_response(
                200, "OK",
                b"User-agent: *\nAllow: /\n" if target == "/robots.txt"
                else b"<title>Pinned</title><p>" + b"Single lookup evidence. " * 6 + b"</p>",
                content_type="text/plain" if target == "/robots.txt" else "text/html; charset=utf-8",
            ),
        )
        with patch("holocron.public_fetch._resolve_dns", side_effect=harness.getaddrinfo), \
             patch("socket.socket", side_effect=harness.make_socket), \
             patch("holocron.public_fetch._SSL_CONTEXT", harness.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness.robots_cache):
            source = fetch_public_source("https://rebind.example/page", allowed_hosts={"rebind.example"})
        self.assertEqual(source["title"], "Pinned")
        # One lookup for this authority across both robots and article.
        self.assertEqual(len(harness.dns_calls), 1)
        self.assertTrue(all(c.connected_to == ("93.184.216.34", 443) for c in harness.connections))

    def test_mixed_or_ipv4_mapped_private_dns_results_are_rejected_before_connect(self):
        for ips in (
            ["127.0.0.1"],
            ["93.184.216.34", "10.0.0.5"],
            ["::1"],
            ["::ffff:127.0.0.1"],
            ["169.254.169.254"],
            ["fe80::1"],
        ):
            with self.subTest(ips=ips):
                harness = _NetworkHarness(
                    {"private.example": ips},
                    lambda *_a: self.fail("must never send request to private IP"),
                )
                with patch("holocron.public_fetch._resolve_dns", side_effect=harness.getaddrinfo), \
                     patch("socket.socket", side_effect=harness.make_socket):
                    with self.assertRaisesRegex(ValueError, "private address"):
                        fetch_public_source("https://private.example/page", allowed_hosts={"private.example"})
                self.assertEqual(harness.connections, [])

    def test_bounded_validated_redirects_succeed_for_approved_public_targets_and_reject_unsafe_hops(self):
        # 1. Validated redirect from approved host A -> approved host B succeeds and enforces B's robots + size.
        def valid_responder(_sock, target, headers):
            host = headers["host"]
            if target == "/robots.txt":
                return _http_response(200, "OK", b"User-agent: *\nAllow: /\n", content_type="text/plain")
            if host == "start.example" and target == "/go":
                return _http_response(302, "Found", b"", content_type="text/plain",
                                      extra_headers={"Location": "https://dest.example/article"})
            if host == "dest.example" and target == "/article":
                return _http_response(200, "OK", b"<title>Redirected</title><p>" + b"Final destination evidence. " * 6 + b"</p>")
            return _http_response(404, "Not Found", b"")

        harness = _NetworkHarness({"start.example": ["93.184.216.34"], "dest.example": ["93.184.216.35"]}, valid_responder)
        with patch("holocron.public_fetch._resolve_dns", side_effect=harness.getaddrinfo), \
             patch("socket.socket", side_effect=harness.make_socket), \
             patch("holocron.public_fetch._SSL_CONTEXT", harness.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness.robots_cache):
            source = fetch_public_source("https://start.example/go", allowed_hosts={"start.example", "dest.example"})
        self.assertEqual(source["title"], "Redirected")
        self.assertEqual(source["final_url"], "https://dest.example/article")

        # 2. Redirect to unapproved host is rejected before contacting destination.
        harness2 = _NetworkHarness({"arxiv.org": ["93.184.216.34"], "publisher.example": ["93.184.216.35"]}, lambda _s, target, headers: (
            _http_response(200, "OK", b"User-agent: *\nAllow: /\n", content_type="text/plain")
            if target == "/robots.txt"
            else _http_response(302, "Found", b"", extra_headers={"Location": "https://publisher.example/large"})
        ))
        with patch("holocron.public_fetch._resolve_dns", side_effect=harness2.getaddrinfo), \
             patch("socket.socket", side_effect=harness2.make_socket), \
             patch("holocron.public_fetch._SSL_CONTEXT", harness2.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness2.robots_cache):
            with self.assertRaisesRegex(ValueError, "Approve this publisher host"):
                fetch_public_source("https://arxiv.org/html/2612.02442v1", allowed_hosts={"arxiv.org"})
        self.assertNotIn("publisher.example", [h for h, _ in harness2.dns_calls])

        # 3. Redirect to private IP / localhost is rejected before connect.
        for bad_location in ("http://127.0.0.1/secret", "http://localhost/admin", "https://rebind-hop.example/internal"):
            with self.subTest(bad_location=bad_location):
                harness3 = _NetworkHarness(
                    {"start.example": ["93.184.216.34"], "rebind-hop.example": ["10.0.0.9"]},
                    lambda _s, target, _h, loc=bad_location: (
                        _http_response(200, "OK", b"User-agent: *\nAllow: /\n", content_type="text/plain")
                        if target == "/robots.txt"
                        else _http_response(302, "Found", b"", extra_headers={"Location": loc})
                    ),
                )
                with patch("holocron.public_fetch._resolve_dns", side_effect=harness3.getaddrinfo), \
                     patch("socket.socket", side_effect=harness3.make_socket), \
                     patch("holocron.public_fetch._SSL_CONTEXT", harness3.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness3.robots_cache):
                    with self.assertRaises(ValueError):
                        fetch_public_source("https://start.example/go", allowed_hosts={"start.example", "rebind-hop.example"})
                self.assertTrue(all(c.connected_to[0] == "93.184.216.34" for c in harness3.connections))

        # 4. Redirect to robots-disallowed target on approved host is rejected.
        def robots_deny_responder(_s, target, headers):
            if target == "/robots.txt":
                if headers["host"] == "dest.example":
                    return _http_response(200, "OK", b"User-agent: *\nDisallow: /private\n", content_type="text/plain")
                return _http_response(200, "OK", b"User-agent: *\nAllow: /\n", content_type="text/plain")
            return _http_response(302, "Found", b"", extra_headers={"Location": "https://dest.example/private"})

        harness4 = _NetworkHarness({"start.example": ["93.184.216.34"], "dest.example": ["93.184.216.35"]}, robots_deny_responder)
        with patch("holocron.public_fetch._resolve_dns", side_effect=harness4.getaddrinfo), \
             patch("socket.socket", side_effect=harness4.make_socket), \
             patch("holocron.public_fetch._SSL_CONTEXT", harness4.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness4.robots_cache):
            with self.assertRaisesRegex(ValueError, "robots rules disallow"):
                fetch_public_source("https://start.example/go", allowed_hosts={"start.example", "dest.example"})

    def test_redirect_cycle_and_max_hops_fail_safely(self):
        # Cycle: /a -> /b -> /a
        def cycle_responder(_s, target, _h):
            if target == "/robots.txt":
                return _http_response(200, "OK", b"User-agent: *\nAllow: /\n", content_type="text/plain")
            nxt = "/b" if target == "/a" else "/a"
            return _http_response(302, "Found", b"", extra_headers={"Location": f"https://loop.example{nxt}"})

        harness = _NetworkHarness({"loop.example": ["93.184.216.34"]}, cycle_responder)
        with patch("holocron.public_fetch._resolve_dns", side_effect=harness.getaddrinfo), \
             patch("socket.socket", side_effect=harness.make_socket), \
             patch("holocron.public_fetch._SSL_CONTEXT", harness.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness.robots_cache):
            with self.assertRaisesRegex(ValueError, "redirect loop"):
                fetch_public_source("https://loop.example/a", allowed_hosts={"loop.example"})

        # Max hops exceeded: /hop-0 -> /hop-1 -> ... -> /hop-10
        def hop_responder(_s, target, _h):
            if target == "/robots.txt":
                return _http_response(200, "OK", b"User-agent: *\nAllow: /\n", content_type="text/plain")
            n = int(target.rsplit("-", 1)[1])
            return _http_response(302, "Found", b"", extra_headers={"Location": f"https://chain.example/hop-{n + 1}"})

        harness2 = _NetworkHarness({"chain.example": ["93.184.216.34"]}, hop_responder)
        with patch("holocron.public_fetch._resolve_dns", side_effect=harness2.getaddrinfo), \
             patch("socket.socket", side_effect=harness2.make_socket), \
             patch("holocron.public_fetch._SSL_CONTEXT", harness2.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness2.robots_cache):
            with self.assertRaisesRegex(ValueError, "redirect limit"):
                fetch_public_source("https://chain.example/hop-0", allowed_hosts={"chain.example"})

    def test_streaming_oversize_without_content_length_is_rejected(self):
        def chunked_oversize(_s, target, _h):
            if target == "/robots.txt":
                return _http_response(200, "OK", b"User-agent: *\nAllow: /\n", content_type="text/plain")
            # No Content-Length header; streams > 512_000 bytes in bounded chunks.
            head = b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nConnection: close\r\n\r\n"
            chunks = [head] + [b"a" * 65536] * 9
            return (chunks, None)

        harness = _NetworkHarness({"stream.example": ["93.184.216.34"]}, chunked_oversize)
        with patch("holocron.public_fetch._resolve_dns", side_effect=harness.getaddrinfo), \
             patch("socket.socket", side_effect=harness.make_socket), \
             patch("holocron.public_fetch._SSL_CONTEXT", harness.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness.robots_cache):
            with self.assertRaisesRegex(ValueError, "configured size limit"):
                fetch_public_source("https://stream.example/huge", allowed_hosts={"stream.example"})

    def test_shared_elapsed_deadline_bounds_slow_body_and_redirect_chains(self):
        clock = _FakeClock(1000.0)

        def slow_body_responder(_s, target, _h):
            if target == "/robots.txt":
                return _http_response(200, "OK", b"User-agent: *\nAllow: /\n", content_type="text/plain")
            head = b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nConnection: close\r\n\r\n"
            chunks = [head, b"<p>chunk 1</p>", b"<p>chunk 2</p>", b"<p>chunk 3</p>"]
            return (chunks, lambda: clock.advance(8.0))

        harness = _NetworkHarness({"slow.example": ["93.184.216.34"]}, slow_body_responder, clock=clock)
        with patch("holocron.public_fetch._resolve_dns", side_effect=harness.getaddrinfo), \
             patch("socket.socket", side_effect=harness.make_socket), \
             patch("holocron.public_fetch._SSL_CONTEXT", harness.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness.robots_cache), \
             patch("holocron.public_fetch._monotonic", side_effect=clock):
            with self.assertRaisesRegex(TimeoutError, "time budget"):
                fetch_public_source("https://slow.example/drip", allowed_hosts={"slow.example"})
        # Socket timeouts decreased as elapsed budget was consumed.
        article_sock = harness.connections[-1]
        self.assertTrue(len(article_sock.timeouts) >= 2)
        self.assertLess(article_sock.timeouts[-1], article_sock.timeouts[0])

        # Shared budget also bounds multi-hop redirect chains.
        clock2 = _FakeClock(2000.0)

        def slow_redirect_responder(_s, target, _h):
            if target == "/robots.txt":
                return _http_response(200, "OK", b"User-agent: *\nAllow: /\n", content_type="text/plain")
            clock2.advance(9.0)
            n = int(target.rsplit("-", 1)[1])
            return _http_response(302, "Found", b"", extra_headers={"Location": f"https://slow-redir.example/hop-{n + 1}"})

        harness2 = _NetworkHarness({"slow-redir.example": ["93.184.216.34"]}, slow_redirect_responder, clock=clock2)
        with patch("holocron.public_fetch._resolve_dns", side_effect=harness2.getaddrinfo), \
             patch("socket.socket", side_effect=harness2.make_socket), \
             patch("holocron.public_fetch._SSL_CONTEXT", harness2.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness2.robots_cache), \
             patch("holocron.public_fetch._monotonic", side_effect=clock2):
            with self.assertRaisesRegex(TimeoutError, "time budget"):
                fetch_public_source("https://slow-redir.example/hop-0", allowed_hosts={"slow-redir.example"})
        # Should stop after budget exhaustion instead of running all 5 redirects.
        self.assertLessEqual(len(harness2.connections), 4)

    def test_fetch_stage_uses_domain_tokens(self):
        self.assertEqual(FetchStage.ROBOTS.value, "robots")
        self.assertEqual(FetchStage.ARTICLE.value, "document")

    def test_article_redirect_errors_carry_article_fetch_stage(self):
        def downgrade_responder(_s, target, _h):
            if target == "/robots.txt":
                return _http_response(200, "OK", b"User-agent: *\nAllow: /\n", content_type="text/plain")
            return _http_response(302, "Found", b"", extra_headers={"Location": "http://publisher.example/article"})

        harness = _NetworkHarness({"publisher.example": ["93.184.216.34"]}, downgrade_responder)
        with patch("holocron.public_fetch._resolve_dns", side_effect=harness.getaddrinfo), \
             patch("socket.socket", side_effect=harness.make_socket), \
             patch("holocron.public_fetch._SSL_CONTEXT", harness.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness.robots_cache):
            with self.assertRaisesRegex(ValueError, "downgrade from HTTPS to HTTP") as ctx:
                fetch_public_source("https://publisher.example/article", allowed_hosts={"publisher.example"})
        self.assertEqual(getattr(ctx.exception, "public_fetch_stage", None), FetchStage.ARTICLE)

        def hop_responder(_s, target, _h):
            if target == "/robots.txt":
                return _http_response(200, "OK", b"User-agent: *\nAllow: /\n", content_type="text/plain")
            n = int(target.rsplit("-", 1)[1])
            return _http_response(302, "Found", b"", extra_headers={"Location": f"https://chain.example/hop-{n + 1}"})

        harness2 = _NetworkHarness({"chain.example": ["93.184.216.34"]}, hop_responder)
        with patch("holocron.public_fetch._resolve_dns", side_effect=harness2.getaddrinfo), \
             patch("socket.socket", side_effect=harness2.make_socket), \
             patch("holocron.public_fetch._SSL_CONTEXT", harness2.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness2.robots_cache):
            with self.assertRaisesRegex(ValueError, "redirect limit") as ctx2:
                fetch_public_source("https://chain.example/hop-0", allowed_hosts={"chain.example"})
        self.assertEqual(getattr(ctx2.exception, "public_fetch_stage", None), FetchStage.ARTICLE)

    def test_robots_redirect_downgrade_and_disallowed_port_are_rejected_and_tagged(self):
        for location, pattern in (
            ("http://start.example/robots.txt", "downgrade from HTTPS to HTTP"),
            ("https://start.example:8443/robots.txt", "port is not allowed"),
        ):
            with self.subTest(location=location):
                def responder(_s, target, _h, loc=location):
                    if target == "/robots.txt":
                        return _http_response(301, "Moved", b"", extra_headers={"Location": loc})
                    self.fail(f"must not fetch {target} after unsafe robots redirect")

                harness = _NetworkHarness({"start.example": ["93.184.216.34"]}, responder)
                with patch("holocron.public_fetch._resolve_dns", side_effect=harness.getaddrinfo), \
                     patch("socket.socket", side_effect=harness.make_socket), \
                     patch("holocron.public_fetch._SSL_CONTEXT", harness.make_ssl_context()), patch("holocron.public_fetch._ROBOTS_CACHE", harness.robots_cache):
                    with self.assertRaisesRegex(ValueError, pattern) as ctx:
                        fetch_public_source("https://start.example/article", allowed_hosts={"start.example"})
                self.assertEqual(getattr(ctx.exception, "public_fetch_stage", None), FetchStage.ROBOTS)
                self.assertEqual(len(harness.requests), 1)

    def test_observed_retry_at_validates_and_bounds_retry_after_headers(self):
        now = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)
        for bad_headers in (
            None,
            {},
            {"Retry-After": ""},
            {"Retry-After": "   "},
            {"Retry-After": 60},
            {"Retry-After": "0"},
            {"Retry-After": "000"},
            {"Retry-After": "-5"},
            {"Retry-After": "+5"},
            {"Retry-After": "\u0665"},
            {"Retry-After": "not-a-date"},
            {"Retry-After": "Wed, 21 Oct 2026 07:28:00"},
            {"Retry-After": format_datetime(now - timedelta(seconds=10), usegmt=True)},
            {"Retry-After": format_datetime(now, usegmt=True)},
        ):
            with self.subTest(headers=bad_headers):
                self.assertIsNone(
                    _observed_retry_at(
                        bad_headers,
                        now,
                        min_delay=MIN_SOURCE_RETRY_DELAY,
                        max_delay=MAX_SOURCE_RETRY_DELAY,
                    )
                )

        # Source bounds clamp small positive values up to 60s and huge values down to 7d.
        self.assertEqual(
            _observed_retry_at({"Retry-After": " 5 "}, now, min_delay=MIN_SOURCE_RETRY_DELAY, max_delay=MAX_SOURCE_RETRY_DELAY),
            (now + MIN_SOURCE_RETRY_DELAY).isoformat(),
        )
        self.assertEqual(
            _observed_retry_at({"Retry-After": "999999999999999"}, now, min_delay=MIN_SOURCE_RETRY_DELAY, max_delay=MAX_SOURCE_RETRY_DELAY),
            (now + MAX_SOURCE_RETRY_DELAY).isoformat(),
        )
        self.assertEqual(
            _observed_retry_at({"Retry-After": "9" * 5000}, now, min_delay=MIN_SOURCE_RETRY_DELAY, max_delay=MAX_SOURCE_RETRY_DELAY),
            (now + MAX_SOURCE_RETRY_DELAY).isoformat(),
        )
        self.assertIsNone(_observed_retry_at({"Retry-After": "999999999999999"}, now))

        # Provider bounds preserve exact small positive delays and cap huge values at 30d.
        self.assertEqual(
            _observed_retry_at({"Retry-After": "60"}, now, max_delay=MAX_PROVIDER_RETRY_DELAY),
            (now + timedelta(seconds=60)).isoformat(),
        )
        self.assertEqual(
            _observed_retry_at({"Retry-After": "999999999999999"}, now, max_delay=MAX_PROVIDER_RETRY_DELAY),
            (now + MAX_PROVIDER_RETRY_DELAY).isoformat(),
        )

        # Future HTTP-date respects min and max bounds.
        soon = format_datetime(now + timedelta(seconds=10), usegmt=True)
        self.assertEqual(
            _observed_retry_at({"Retry-After": soon}, now, min_delay=MIN_SOURCE_RETRY_DELAY, max_delay=MAX_SOURCE_RETRY_DELAY),
            (now + MIN_SOURCE_RETRY_DELAY).isoformat(),
        )
        far_future = format_datetime(now + timedelta(days=365), usegmt=True)
        self.assertEqual(
            _observed_retry_at({"Retry-After": far_future}, now, min_delay=MIN_SOURCE_RETRY_DELAY, max_delay=MAX_SOURCE_RETRY_DELAY),
            (now + MAX_SOURCE_RETRY_DELAY).isoformat(),
        )
        within = format_datetime(now + timedelta(hours=2), usegmt=True)
        self.assertEqual(
            _observed_retry_at({"Retry-After": within}, now, min_delay=MIN_SOURCE_RETRY_DELAY, max_delay=MAX_SOURCE_RETRY_DELAY),
            (now + timedelta(hours=2)).isoformat(),
        )

    def test_prepare_http_error_caps_long_reason_preserves_guidance_and_records_rate_limit_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "holocron.sqlite3"
            initialize(db)
            now = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)
            with connect(db) as conn:
                conn.execute(
                    "INSERT INTO source_items (canonical_url, original_url, created_at) VALUES (?, ?, ?)",
                    ("https://publisher.example/denied", "https://publisher.example/denied", now.isoformat()),
                )
                conn.execute("INSERT INTO jobs (item_id, created_at) VALUES (1, ?)", (now.isoformat(),))
                conn.execute(
                    "INSERT INTO source_items (canonical_url, original_url, created_at) VALUES (?, ?, ?)",
                    ("https://publisher.example/limited", "https://publisher.example/limited", now.isoformat()),
                )
                conn.execute("INSERT INTO jobs (item_id, created_at) VALUES (2, ?)", (now.isoformat(),))

            long_reason = "Access restricted " + ("X" * 600)

            def denied_fetch(_url):
                err = HTTPError("https://publisher.example/robots.txt", 403, long_reason, {}, None)
                err.public_fetch_stage = FetchStage.ROBOTS
                raise err

            def limited_fetch(_url):
                headers = Message()
                headers["Retry-After"] = "120"
                err = HTTPError("https://publisher.example/robots.txt", 429, long_reason, headers, None)
                err.public_fetch_stage = FetchStage.ROBOTS
                raise err

            with self.assertRaises(HTTPError):
                process_next(db, fetcher=denied_fetch, acquire_only=True)
            with self.assertRaises(HTTPError):
                process_next(db, fetcher=limited_fetch, acquire_only=True)

            with connect(db) as conn:
                job1_status, job1_error = conn.execute("SELECT status, last_error FROM jobs WHERE id = 1").fetchone()
                att1_outcome = conn.execute("SELECT outcome FROM processing_attempts WHERE job_id = 1").fetchone()[0]
                job2_status, job2_error = conn.execute("SELECT status, last_error FROM jobs WHERE id = 2").fetchone()
                att2_outcome, att2_rl, att2_obs = conn.execute(
                    "SELECT outcome, rate_limit_note, observed_retry_at FROM processing_attempts WHERE job_id = 2"
                ).fetchone()

            self.assertEqual(job1_status, "needs_owner_action")
            self.assertTrue(job1_error.startswith("Publisher robots.txt: HTTPError: "))
            self.assertIn("; access denied; resolve publisher access before retrying.", job1_error)
            self.assertIn("; access denied; resolve publisher access before retrying.", att1_outcome)

            self.assertEqual(job2_status, "retry_at")
            self.assertTrue(job2_error.startswith("Publisher robots.txt: HTTPError: "))
            self.assertIn("; wait/backoff before retrying.", job2_error)
            self.assertIn("; wait/backoff before retrying.", att2_outcome)
            self.assertEqual(att2_rl, "retry-after=120")
            self.assertIsNotNone(att2_obs)


if __name__ == "__main__":
    unittest.main()

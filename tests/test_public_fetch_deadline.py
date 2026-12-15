"""Elapsed acquisition bounds at the agreed local wire boundary; no TCP/IP."""

import contextlib
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from holocron import public_fetch as pf


class PublicFetchDeadlineTest(unittest.TestCase):
    BUDGET = 0.15

    def setUp(self):
        real_socket = socket.socket

        def no_tcp(family=socket.AF_INET, *args, **kwargs):
            if family in (socket.AF_INET, socket.AF_INET6):
                raise AssertionError("TCP/IP forbidden in deadline fixtures")
            return real_socket(family, *args, **kwargs)

        self.guard = patch.object(socket, 'socket', side_effect=no_tcp)
        self.guard.start()
        self.addCleanup(self.guard.stop)

    def wire_timeout(self, chunks, *, tls=False):
        client, server = socket.socketpair()
        stop = threading.Event()
        peer_closed = threading.Event()

        cert = Path(__file__).with_name('fixtures') / 'deadline-tls.pem'
        if tls:
            server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server_context.load_cert_chain(cert)
            client_context = ssl.create_default_context(cafile=str(cert))

        def feed():
            peer = server
            try:
                if tls:
                    peer = server_context.wrap_socket(server, server_side=True)
                request = b''
                while b'\r\n\r\n' not in request:
                    chunk = peer.recv(4096)
                    if not chunk:
                        return
                    request += chunk
                for chunk in chunks:
                    peer.sendall(chunk)
                    if stop.wait(0.025):
                        break
                peer.settimeout(1)
                while peer.recv(4096):
                    pass
                peer_closed.set()
            except (BrokenPipeError, ConnectionResetError):
                peer_closed.set()
            finally:
                peer.close()

        feeder = threading.Thread(target=feed)
        feeder.start()
        started = time.monotonic()
        try:
            with patch.object(pf, 'resolve_public_addresses', return_value=[]), \
                 patch.object(pf, '_connect_pinned', return_value=client), \
                 (patch.object(ssl, 'create_default_context', return_value=client_context) if tls else contextlib.nullcontext()):
                with self.assertRaisesRegex(TimeoutError, 'time budget'):
                    pf.read_public_hop(('https' if tls else 'http') + '://publisher.example/article',
                                       512000, timeout=self.BUDGET)
            elapsed = time.monotonic() - started
            # Finite fixture lasts 1.5 s without active interruption; allow scheduling grace.
            self.assertLess(elapsed, 0.65, f'worker blocked for {elapsed:.3f}s')
            self.assertEqual(client.fileno(), -1, 'client socket leaked')
        finally:
            stop.set()
            client.close()
            feeder.join(2)
        self.assertFalse(feeder.is_alive(), 'wire feeder leaked')
        self.assertTrue(peer_closed.is_set(), 'peer did not observe transport cleanup')

    def test_body_trickle_releases_worker_and_closes_transport(self):
        head = b'HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 60\r\n\r\n'
        self.wire_timeout([head] + [b'x'] * 60)

    def test_chunked_body_trickle_releases_worker_and_closes_transport(self):
        head = b'HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nTransfer-Encoding: chunked\r\n\r\n'
        self.wire_timeout([head] + [b'1\r\nx\r\n'] * 60 + [b'0\r\n\r\n'])

    def test_verified_tls_body_trickle_releases_worker_and_closes_transport(self):
        head = b'HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 60\r\n\r\n'
        self.wire_timeout([head] + [b'x'] * 60, tls=True)

    def test_header_trickle_releases_worker_and_closes_transport(self):
        self.wire_timeout([b'HTTP/1.1 200 OK\r\nX-Slow: '] + [b'x'] * 60 +
                          [b'\r\nContent-Length: 0\r\n\r\n'])

    def test_eof_delimited_body_trickle_is_not_misread_as_clean_eof(self):
        head = b'HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n'
        self.wire_timeout([head] + [b'x'] * 60)

    def test_stalled_tls_handshake_releases_worker_and_closes_transport(self):
        client, server = socket.socketpair()
        started = time.monotonic()
        try:
            with patch.object(pf, 'resolve_public_addresses', return_value=[]), \
                 patch.object(pf, '_connect_pinned', return_value=client):
                with self.assertRaisesRegex(TimeoutError, 'time budget'):
                    pf.read_public_hop('https://publisher.example/article', 512000, timeout=self.BUDGET)
            self.assertLess(time.monotonic() - started, 0.65)
            self.assertEqual(client.fileno(), -1)
            server.settimeout(0.65)
            while server.recv(4096):
                pass
        finally:
            client.close()
            server.close()

    def test_trickled_tls_handshake_releases_worker_and_closes_transport(self):
        client, server = socket.socketpair()
        stop = threading.Event()
        peer_closed = threading.Event()

        def trickle_tls():
            try:
                server.settimeout(1.0)
                client_hello = server.recv(4096)
                if not client_hello:
                    return
                # TLS 1.2 handshake record header claiming 80 bytes, then trickle 1 byte/25ms (2.0s total).
                server.sendall(b'\x16\x03\x03\x00\x50')
                for _ in range(80):
                    if stop.wait(0.025):
                        break
                    server.sendall(b'\x02')
                server.settimeout(1.0)
                while server.recv(4096):
                    pass
                peer_closed.set()
            except (BrokenPipeError, ConnectionResetError, OSError):
                peer_closed.set()
            finally:
                server.close()

        feeder = threading.Thread(target=trickle_tls)
        feeder.start()
        started = time.monotonic()
        try:
            with patch.object(pf, 'resolve_public_addresses', return_value=[]), \
                 patch.object(pf, '_connect_pinned', return_value=client):
                with self.assertRaisesRegex(TimeoutError, 'time budget'):
                    pf.read_public_hop('https://publisher.example/article', 512000, timeout=self.BUDGET)
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 0.65, f'trickled TLS handshake blocked for {elapsed:.3f}s')
            self.assertEqual(client.fileno(), -1, 'client socket leaked')
        finally:
            stop.set()
            client.close()
            feeder.join(2)
        self.assertFalse(feeder.is_alive(), 'wire feeder leaked')
        self.assertTrue(peer_closed.is_set(), 'peer did not observe transport cleanup')

    def test_stalled_request_send_releases_worker_and_closes_transport(self):
        client, server = socket.socketpair()
        try:
            client.setblocking(False)
            # Fill the local send queue to model a peer that stops accepting data.
            with self.assertRaises(BlockingIOError):
                while True:
                    client.send(b'x' * 65536)
            started = time.monotonic()
            with patch.object(pf, 'resolve_public_addresses', return_value=[]), \
                 patch.object(pf, '_connect_pinned', return_value=client):
                with self.assertRaisesRegex(TimeoutError, 'time budget'):
                    pf.read_public_hop('http://publisher.example/article', 512000, timeout=self.BUDGET)
            self.assertLess(time.monotonic() - started, 0.65)
            self.assertEqual(client.fileno(), -1)
        finally:
            client.close()
            server.close()

    def test_robots_and_redirects_consume_one_elapsed_wire_budget(self):
        stop = threading.Event()
        clients = []
        feeders = []

        def connect(*_args):
            client, server = socket.socketpair()
            clients.append(client)

            def feed():
                try:
                    request = b''
                    while b'\r\n\r\n' not in request:
                        chunk = server.recv(4096)
                        if not chunk:
                            return
                        request += chunk
                    if stop.wait(0.06):
                        return
                    if b'GET /robots.txt ' in request:
                        body = b'User-agent: *\nAllow: /\n'
                        response = b'HTTP/1.1 200 OK\r\nContent-Length: ' + str(len(body)).encode() + b'\r\n\r\n' + body
                    else:
                        response = (b'HTTP/1.1 302 Found\r\nLocation: /hop-' +
                                    str(len(clients)).encode() + b'\r\nContent-Length: 0\r\n\r\n')
                    server.sendall(response)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    server.close()

            feeder = threading.Thread(target=feed)
            feeders.append(feeder)
            feeder.start()
            return client

        started = time.monotonic()
        try:
            with patch.object(pf, 'resolve_public_addresses', return_value=[]), \
                 patch.object(pf, '_connect_pinned', side_effect=connect):
                with self.assertRaisesRegex(TimeoutError, 'time budget'):
                    pf.fetch_public_document('http://publisher.example/article',
                                             allowed_hosts={'publisher.example'}, timeout=self.BUDGET)
            self.assertLess(time.monotonic() - started, 0.65)
            self.assertGreaterEqual(len(clients), 2)
            self.assertLess(len(clients), 6)
            self.assertTrue(all(client.fileno() == -1 for client in clients))
        finally:
            stop.set()
            for client in clients:
                client.close()
            for feeder in feeders:
                feeder.join(2)
        self.assertTrue(all(not feeder.is_alive() for feeder in feeders))

    def test_disposable_resolver_protocol_keeps_public_addresses_pinned(self):
        real_popen = subprocess.Popen
        # Execute the actual isolated resolver helper with an OS-resolver fixture.
        # No DNS query or IP socket can occur in either process.
        fixture = ("import runpy,socket,sys; "
                   "socket.socket=lambda *a,**k: (_ for _ in ()).throw(AssertionError('network forbidden')); "
                   "socket.getaddrinfo=lambda *a,**k: [(2,1,6,'',('93.184.216.34',80))]; "
                   "sys.argv=sys.argv[1:]; runpy.run_path(sys.argv[0],run_name='__main__')")

        def resolve_fixture(command, **kwargs):
            return real_popen([sys.executable, '-I', '-c', fixture] + command[2:], **kwargs)

        with patch.object(subprocess, 'Popen', side_effect=resolve_fixture):
            addresses = pf.resolve_public_addresses('publisher.example', 80,
                                                     deadline=time.monotonic() + 1)
        self.assertEqual(addresses, [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP,
                                      ('93.184.216.34', 80))])

    def test_stalled_dns_is_terminated_and_reaped_before_worker_returns(self):
        real_popen = subprocess.Popen
        children = []

        def stalled_resolver(*args, **kwargs):
            child = real_popen([sys.executable, '-I', '-c', 'import time; time.sleep(10)'], **kwargs)
            children.append(child)
            return child

        started = time.monotonic()
        with patch.object(subprocess, 'Popen', side_effect=stalled_resolver), \
             patch.object(socket, 'getaddrinfo', side_effect=AssertionError('in-process DNS forbidden')), \
             patch.object(pf, '_connect_pinned', side_effect=AssertionError('network forbidden')):
            with self.assertRaisesRegex(TimeoutError, 'time budget'):
                pf.read_public_hop('http://publisher.example/article', 512000, timeout=self.BUDGET)
        self.assertLess(time.monotonic() - started, 0.65)
        self.assertEqual(len(children), 1)
        self.assertIsNotNone(children[0].poll(), 'resolver was abandoned')
        self.assertTrue(children[0].stdout.closed)


if __name__ == '__main__':
    unittest.main()

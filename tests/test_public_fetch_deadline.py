"""Elapsed acquisition bounds at the agreed local wire boundary; no TCP/IP."""

import socket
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

    def wire_timeout(self, chunks):
        client, server = socket.socketpair()
        stop = threading.Event()
        peer_closed = threading.Event()

        def feed():
            try:
                request = b''
                while b'\r\n\r\n' not in request:
                    chunk = server.recv(4096)
                    if not chunk:
                        return
                    request += chunk
                for chunk in chunks:
                    server.sendall(chunk)
                    if stop.wait(0.025):
                        break
                server.settimeout(1)
                while server.recv(4096):
                    pass
                peer_closed.set()
            except (BrokenPipeError, ConnectionResetError):
                peer_closed.set()
            finally:
                server.close()

        feeder = threading.Thread(target=feed)
        feeder.start()
        started = time.monotonic()
        try:
            with patch.object(pf, 'resolve_public_addresses', return_value=[]), \
                 patch.object(pf, '_connect_pinned', return_value=client):
                with self.assertRaisesRegex(TimeoutError, 'time budget'):
                    pf.read_public_hop('http://publisher.example/article', 512000, timeout=self.BUDGET)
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

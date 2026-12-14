"""Completed public responses at the agreed local wire boundary; no TCP/IP."""

import contextlib
import http.client
from pathlib import Path
import socket
import ssl
import threading
import unittest
from unittest.mock import patch

from holocron import public_fetch as pf


class PublicFetchBodyTest(unittest.TestCase):
    def read_wire(self, headers, body, *, tls=False):
        client, server = socket.socketpair()
        if tls:
            cert = Path(__file__).with_name("fixtures") / "deadline-tls.pem"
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
                peer.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n' +
                               headers + b'Connection: close\r\n\r\n' + body)
            finally:
                peer.close()

        feeder = threading.Thread(target=feed)
        feeder.start()
        try:
            with patch.object(pf, 'resolve_public_addresses', return_value=[]), \
                 patch.object(pf, '_connect_pinned', return_value=client), \
                 patch.object(socket, 'socket', side_effect=AssertionError('network forbidden')), \
                 (patch.object(ssl, 'create_default_context', return_value=client_context) if tls else contextlib.nullcontext()):
                return pf.read_public_hop(('https' if tls else 'http') + '://publisher.example/article', 512000)
        finally:
            client.close()
            feeder.join(2)
            self.assertFalse(feeder.is_alive(), 'wire feeder leaked')
            self.assertEqual(client.fileno(), -1, 'client socket leaked')

    def test_completed_declared_length_response_returns_body(self):
        self.assertEqual(self.read_wire(b'Content-Length: 12\r\n', b'<p>hello</p>'),
                         '<p>hello</p>')

    def test_verified_tls_declared_length_response_returns_body(self):
        self.assertEqual(self.read_wire(b'Content-Length: 12\r\n', b'<p>hello</p>', tls=True),
                         '<p>hello</p>')

    def test_empty_declared_length_response_returns_empty_body(self):
        self.assertEqual(self.read_wire(b'Content-Length: 0\r\n', b''), '')

    def test_completed_chunked_response_returns_body(self):
        self.assertEqual(self.read_wire(b'Transfer-Encoding: chunked\r\n',
                                        b'c\r\n<p>hello</p>\r\n0\r\n\r\n'),
                         '<p>hello</p>')

    def test_eof_delimited_response_returns_body(self):
        self.assertEqual(self.read_wire(b'', b'<p>hello</p>'), '<p>hello</p>')

    def test_incomplete_chunked_response_is_rejected(self):
        with self.assertRaises(http.client.IncompleteRead):
            self.read_wire(b'Transfer-Encoding: chunked\r\n', b'c\r\n<p>hello</p>\r\n')

    def test_incomplete_declared_length_response_is_rejected(self):
        with self.assertRaises(http.client.IncompleteRead):
            self.read_wire(b'Content-Length: 20\r\n', b'<p>hello</p>')


if __name__ == '__main__':
    unittest.main()

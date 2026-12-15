"""Completed public responses at the agreed local wire boundary; no TCP/IP."""

import contextlib
import http.client
import os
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


class PublicFetchBodyTest(unittest.TestCase):
    def read_wire(self, headers, body, *, tls=False, content_type=b'text/html'):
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
                peer.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: ' + content_type + b'\r\n' +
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

    def test_unknown_http_charset_falls_back_to_utf8_with_replacement(self):
        body = b'<p>caf\xc3\xa9 \xff</p>'
        decoded = self.read_wire(
            b'Content-Length: ' + str(len(body)).encode() + b'\r\n',
            body,
            content_type=b'text/html; charset=bogus-unknown-charset',
        )
        self.assertEqual(decoded, '<p>café \ufffd</p>')

    def test_non_text_http_charset_codec_falls_back_to_utf8(self):
        body = b'<p>hello</p>'
        decoded = self.read_wire(
            b'Content-Length: ' + str(len(body)).encode() + b'\r\n',
            body,
            content_type=b'text/html; charset=hex',
        )
        self.assertEqual(decoded, '<p>hello</p>')

    def test_disallowed_ports_including_zero_are_rejected(self):
        bad_urls = (
            ('https://publisher.example:8443/article', 'port'),
            ('http://publisher.example:8080/article', 'port'),
            ('http://publisher.example:0/article', 'port|valid public URL'),
            ('https://publisher.example:0/article', 'port|valid public URL'),
        )
        with patch.object(pf, 'resolve_public_addresses', side_effect=AssertionError('must reject before DNS')), \
             patch.object(pf, '_connect_pinned', side_effect=AssertionError('must reject before connect')):
            for bad_url, pattern in bad_urls:
                with self.subTest(url=bad_url):
                    with self.assertRaisesRegex(ValueError, pattern):
                        pf.read_public_hop(bad_url, 512000)
                    with self.assertRaisesRegex(ValueError, pattern):
                        pf.read_public_bytes(bad_url, 512000)
                    with self.assertRaisesRegex(ValueError, pattern):
                        pf.fetch_public_document(bad_url, allowed_hosts={'publisher.example'})

    def test_document_redirect_rejects_https_to_http_downgrade_and_disallowed_port(self):
        def downgrade_reader(url, _limit, *, html_only=True):
            if url.endswith('/robots.txt'):
                return 'User-agent: *\nAllow: /\n'
            raise pf.HopRedirect('http://publisher.example/article', status=302)

        with self.assertRaisesRegex(ValueError, 'downgrade from HTTPS to HTTP'):
            pf.fetch_public_document(
                'https://publisher.example/article',
                allowed_hosts={'publisher.example'},
                read_hop=downgrade_reader,
            )

        def bad_port_reader(url, _limit, *, html_only=True):
            if url.endswith('/robots.txt'):
                return 'User-agent: *\nAllow: /\n'
            raise pf.HopRedirect('https://publisher.example:8443/article', status=302)

        with self.assertRaisesRegex(ValueError, 'port'):
            pf.fetch_public_document(
                'https://publisher.example/article',
                allowed_hosts={'publisher.example'},
                read_hop=bad_port_reader,
            )

    def test_robots_redirect_rejects_https_to_http_downgrade_and_disallowed_port(self):
        def robots_downgrade_reader(url, _limit, *, html_only=True):
            if url == 'https://publisher.example/robots.txt':
                raise pf.HopRedirect('http://publisher.example/robots.txt', status=301)
            self.fail(f'unexpected fetch after robots downgrade: {url}')

        with self.assertRaisesRegex(ValueError, 'downgrade from HTTPS to HTTP'):
            pf.fetch_public_document(
                'https://publisher.example/article',
                allowed_hosts={'publisher.example'},
                read_hop=robots_downgrade_reader,
            )

        def robots_bad_port_reader(url, _limit, *, html_only=True):
            if url == 'https://publisher.example/robots.txt':
                raise pf.HopRedirect('https://publisher.example:8443/robots.txt', status=301)
            self.fail(f'unexpected fetch after robots bad port: {url}')

        with self.assertRaisesRegex(ValueError, 'port'):
            pf.fetch_public_document(
                'https://publisher.example/article',
                allowed_hosts={'publisher.example'},
                read_hop=robots_bad_port_reader,
            )

    def test_document_redirect_allows_http_to_https_upgrade(self):
        def upgrade_reader(url, _limit, *, html_only=True):
            if url.endswith('/robots.txt'):
                return 'User-agent: *\nAllow: /\n'
            if url == 'http://publisher.example/article':
                raise pf.HopRedirect('https://publisher.example/article', status=301)
            return '<p>upgraded</p>'

        doc = pf.fetch_public_document(
            'http://publisher.example/article',
            allowed_hosts={'publisher.example'},
            read_hop=upgrade_reader,
        )
        self.assertEqual(doc['final_url'], 'https://publisher.example/article')
        self.assertEqual(doc['body'], '<p>upgraded</p>')
        self.assertEqual(doc['hops'], 1)

    def test_resolve_dns_strips_holocron_env_from_child_process(self):
        real_popen = subprocess.Popen
        captured_envs = []
        fixture = (
            "import json, os; "
            "assert 'HOLOCRON_PASSWORD' not in os.environ; "
            "assert 'HOLOCRON_ALLOWED_HOSTS' not in os.environ; "
            "assert not any(k.startswith('HOLOCRON_') for k in os.environ); "
            "print(json.dumps([[2, 1, 6, '', ['93.184.216.34', 443]]]))"
        )

        def inspect_popen(command, **kwargs):
            captured_envs.append(dict(kwargs.get('env') or {}))
            return real_popen([sys.executable, '-I', '-c', fixture], **kwargs)

        with patch.dict(
            os.environ,
            {
                'HOLOCRON_PASSWORD': 'super-secret-password',
                'HOLOCRON_ALLOWED_HOSTS': 'publisher.example',
                'HOLOCRON_OPENAI_API_KEY': 'sk-secret',
            },
            clear=False,
        ), patch.object(subprocess, 'Popen', side_effect=inspect_popen):
            addresses = pf.resolve_public_addresses(
                'publisher.example',
                443,
                deadline=time.monotonic() + 5,
            )

        self.assertEqual(
            addresses,
            [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, ('93.184.216.34', 443))],
        )
        self.assertEqual(len(captured_envs), 1)
        self.assertNotIn('HOLOCRON_PASSWORD', captured_envs[0])
        self.assertNotIn('HOLOCRON_ALLOWED_HOSTS', captured_envs[0])
        self.assertNotIn('HOLOCRON_OPENAI_API_KEY', captured_envs[0])
        self.assertFalse(any(k.startswith('HOLOCRON_') for k in captured_envs[0]))


if __name__ == '__main__':
    unittest.main()

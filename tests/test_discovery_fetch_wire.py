"""Non-mocked wire smoke tests for discovery default fetchers; no TCP/IP."""

import contextlib
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import socket
import ssl
import tempfile
import threading
import unittest
from unittest.mock import patch

from holocron import app, arxiv, discovery, hn, kev, public_fetch as pf


class DiscoveryFetchWireTest(unittest.TestCase):
    def setUp(self):
        real_socket = socket.socket

        def no_tcp(family=socket.AF_INET, *args, **kwargs):
            if family in (socket.AF_INET, socket.AF_INET6):
                raise AssertionError('TCP/IP forbidden in discovery wire tests')
            return real_socket(family, *args, **kwargs)

        guard = patch.object(socket, 'socket', side_effect=no_tcp)
        guard.start()
        self.addCleanup(guard.stop)

    def serve_once(self, raw_response, *, tls=True):
        """Return a context manager supplying one local socketpair wire exchange."""
        client, server = socket.socketpair()
        captured = {'request': b'', 'sni': None}
        cert = Path(__file__).with_name('fixtures') / 'deadline-tls.pem'
        if tls:
            server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server_context.load_cert_chain(cert)

            def on_sni(_ssl_sock, server_name, _ctx):
                captured['sni'] = server_name

            server_context.sni_callback = on_sni
            client_context = ssl.create_default_context(cafile=str(cert))
            # Fixture cert is for publisher.example; keep CA verification and assert SNI separately.
            client_context.check_hostname = False
        else:
            client_context = None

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
                captured['request'] = request
                peer.sendall(raw_response)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                peer.close()

        feeder = threading.Thread(target=feed)
        feeder.start()

        @contextlib.contextmanager
        def wire():
            try:
                with patch.object(
                    pf,
                    'resolve_public_addresses',
                    return_value=[(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, ('93.184.216.34', 443 if tls else 80))],
                ), patch.object(pf, '_connect_pinned', return_value=client), (
                    patch.object(ssl, 'create_default_context', return_value=client_context)
                    if tls
                    else contextlib.nullcontext()
                ):
                    yield captured
            finally:
                client.close()
                feeder.join(2)
                self.assertFalse(feeder.is_alive(), 'wire feeder leaked')
                self.assertEqual(client.fileno(), -1, 'client socket leaked')

        return wire()

    def test_discovery_fetch_feed_200_304_redirect_and_private_dns(self):
        rss = b'<rss version="2.0"><channel><item><guid>1</guid><link>https://publisher.example/a</link><title>Hi</title></item></channel></rss>'
        ok_response = (
            b'HTTP/1.1 200 OK\r\n'
            b'Content-Type: application/rss+xml\r\n'
            b'ETag: "feed-v1"\r\n'
            b'Content-Length: ' + str(len(rss)).encode() + b'\r\n'
            b'Connection: close\r\n\r\n' + rss
        )
        with self.serve_once(ok_response, tls=True) as wire:
            status, headers, data = discovery.fetch_feed(
                'https://publisher.example/feed.xml',
                {'If-None-Match': '"old"'},
            )
        self.assertEqual(status, 200)
        self.assertEqual(headers.get('ETag'), '"feed-v1"')
        self.assertEqual(data, rss)
        self.assertEqual(wire['sni'], 'publisher.example')
        self.assertIn(b'User-Agent: Holocron/0.1 (owner-approved feed reader)\r\n', wire['request'])
        self.assertIn(b'If-None-Match: "old"\r\n', wire['request'])

        not_modified = b'HTTP/1.1 304 Not Modified\r\nETag: "feed-v1"\r\nConnection: close\r\n\r\n'
        with self.serve_once(not_modified, tls=True):
            status, headers, data = discovery.fetch_feed(
                'https://publisher.example/feed.xml',
                {'If-None-Match': '"feed-v1"'},
            )
        self.assertEqual(status, 304)
        self.assertEqual(headers.get('ETag'), '"feed-v1"')
        self.assertEqual(data, b'')

        for code in (301, 302):
            redirect = (
                f'HTTP/1.1 {code} Redirect\r\n'
                'Location: https://other.example/feed.xml\r\n'
                'Content-Length: 0\r\nConnection: close\r\n\r\n'
            ).encode()
            with self.serve_once(redirect, tls=True):
                with self.assertRaises(ValueError):
                    discovery.fetch_feed('https://publisher.example/feed.xml', {})

        with patch.object(
            pf,
            '_resolve_dns',
            return_value=[[socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', ['127.0.0.1', 443]]],
        ), patch.object(pf, '_connect_pinned', side_effect=AssertionError('must reject private DNS before connect')):
            with self.assertRaisesRegex(ValueError, 'private address'):
                discovery.fetch_feed('https://publisher.example/feed.xml', {})

    def test_hn_fetch_json_200_redirect_and_private_dns(self):
        payload = json.dumps([101, 102]).encode()
        ok_response = (
            b'HTTP/1.1 200 OK\r\n'
            b'Content-Type: application/json\r\n'
            b'Content-Length: ' + str(len(payload)).encode() + b'\r\n'
            b'Connection: close\r\n\r\n' + payload
        )
        with self.serve_once(ok_response, tls=True) as wire:
            result = hn.fetch_json(hn.API + 'newstories.json')
        self.assertEqual(result, [101, 102])
        self.assertEqual(wire['sni'], 'hacker-news.firebaseio.com')
        self.assertIn(b'User-Agent: Holocron/0.1 (HN metadata discovery)\r\n', wire['request'])

        with self.assertRaisesRegex(ValueError, 'official Hacker News API'):
            hn.fetch_json('https://evil.example/v0/newstories.json')

        redirect = (
            b'HTTP/1.1 302 Found\r\n'
            b'Location: https://evil.example/newstories.json\r\n'
            b'Content-Length: 0\r\nConnection: close\r\n\r\n'
        )
        with self.serve_once(redirect, tls=True):
            with self.assertRaises(ValueError):
                hn.fetch_json(hn.API + 'newstories.json')

        with patch.object(
            pf,
            '_resolve_dns',
            return_value=[[socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', ['10.0.0.5', 443]]],
        ), patch.object(pf, '_connect_pinned', side_effect=AssertionError('must reject private DNS before connect')):
            with self.assertRaisesRegex(ValueError, 'private address'):
                hn.fetch_json(hn.API + 'newstories.json')

    def test_kev_fetch_catalog_200_304_redirect_and_private_dns(self):
        payload = json.dumps({'catalogVersion': '2026.12.14', 'dateReleased': '2026-12-14T00:00:00Z', 'count': 0, 'vulnerabilities': []}).encode()
        ok_response = (
            b'HTTP/1.1 200 OK\r\n'
            b'Content-Type: application/json\r\n'
            b'ETag: "kev-1"\r\n'
            b'Content-Length: ' + str(len(payload)).encode() + b'\r\n'
            b'Connection: close\r\n\r\n' + payload
        )
        with self.serve_once(ok_response, tls=True) as wire:
            status, headers, data = kev.fetch_catalog(kev.DATA, {'If-None-Match': '"kev-0"'})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get('ETag'), '"kev-1"')
        self.assertEqual(data, payload)
        self.assertEqual(wire['sni'], 'raw.githubusercontent.com')
        self.assertIn(b'User-Agent: Holocron/0.1 (CISA KEV reader)\r\n', wire['request'])
        self.assertIn(b'If-None-Match: "kev-0"\r\n', wire['request'])

        not_modified = b'HTTP/1.1 304 Not Modified\r\nETag: "kev-1"\r\nConnection: close\r\n\r\n'
        with self.serve_once(not_modified, tls=True):
            status, headers, data = kev.fetch_catalog(kev.DATA, {'If-None-Match': '"kev-1"'})
        self.assertEqual(status, 304)
        self.assertEqual(headers.get('ETag'), '"kev-1"')
        self.assertEqual(data, b'')

        redirect = (
            b'HTTP/1.1 301 Moved Permanently\r\n'
            b'Location: https://evil.example/kev.json\r\n'
            b'Content-Length: 0\r\nConnection: close\r\n\r\n'
        )
        with self.serve_once(redirect, tls=True):
            with self.assertRaises(ValueError):
                kev.fetch_catalog(kev.DATA, {})

        with patch.object(
            pf,
            '_resolve_dns',
            return_value=[[socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', ['192.168.1.10', 443]]],
        ), patch.object(pf, '_connect_pinned', side_effect=AssertionError('must reject private DNS before connect')):
            with self.assertRaisesRegex(ValueError, 'private address'):
                kev.fetch_catalog(kev.DATA, {})

    def test_arxiv_default_fetcher_polls_200_304_and_rejects_redirect(self):
        atom = (
            b'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/elements/1.1/">'
            b'<entry><id>oai:arXiv.org:2612.01234v1</id><title>Wire test paper</title>'
            b'<link href="https://arxiv.org/abs/2612.01234" rel="alternate"/>'
            b'<summary>arXiv:2612.01234v1 Announce Type: new Abstract: Verified over wire.</summary>'
            b'<dc:creator>Ada</dc:creator>'
            b'<published>2026-12-10T00:00:00Z</published><updated>2026-12-10T05:00:00Z</updated>'
            b'</entry></feed>'
        )
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / 'holocron.sqlite3'
            app.initialize(database)
            with app.connect(database) as conn:
                arxiv.post(conn, {'subject': ['cs.AI'], 'approved': ['yes']})

            now = datetime.now(timezone.utc) + timedelta(seconds=1)
            ok_response = (
                b'HTTP/1.1 200 OK\r\n'
                b'Content-Type: application/atom+xml\r\n'
                b'ETag: "arxiv-v1"\r\n'
                b'Content-Length: ' + str(len(atom)).encode() + b'\r\n'
                b'Connection: close\r\n\r\n' + atom
            )
            with self.serve_once(ok_response, tls=True) as wire:
                self.assertEqual(arxiv.poll_next(database, now=now), 'polled')
            self.assertEqual(wire['sni'], 'rss.arxiv.org')
            self.assertIn(b'GET /atom/cs.AI HTTP/1.1\r\n', wire['request'])

            not_modified = b'HTTP/1.1 304 Not Modified\r\nETag: "arxiv-v1"\r\nConnection: close\r\n\r\n'
            with self.serve_once(not_modified, tls=True) as wire:
                self.assertEqual(arxiv.poll_next(database, now=now + timedelta(days=1)), 'not modified')
            self.assertIn(b'If-None-Match: "arxiv-v1"\r\n', wire['request'])

            redirect = (
                b'HTTP/1.1 302 Found\r\n'
                b'Location: https://evil.example/atom/cs.AI\r\n'
                b'Content-Length: 0\r\nConnection: close\r\n\r\n'
            )
            with self.serve_once(redirect, tls=True):
                self.assertEqual(arxiv.poll_next(database, now=now + timedelta(days=2)), 'retry scheduled')
            with app.connect(database) as conn:
                last_error = conn.execute("SELECT last_error FROM discovery_sources WHERE kind='arxiv'").fetchone()[0]
                self.assertIn('redirected', last_error)

    def test_discoveries_item_id_index_exists_after_initialize(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / 'holocron.sqlite3'
            app.initialize(database)
            with app.connect(database) as conn:
                indexes = {row[1] for row in conn.execute("PRAGMA index_list(discoveries)").fetchall()}
                self.assertIn('idx_discoveries_item_id', indexes)
                columns = [row[2] for row in conn.execute("PRAGMA index_info(idx_discoveries_item_id)").fetchall()]
                self.assertEqual(columns, ['item_id', 'id'])


if __name__ == '__main__':
    unittest.main()

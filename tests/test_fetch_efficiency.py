"""Document acquisition at the local wire boundary, with no external network."""

import contextlib
import socket
import threading
import unittest
from unittest.mock import patch

from holocron import public_fetch as pf


class FetchEfficiencyTest(unittest.TestCase):
    @contextlib.contextmanager
    def publisher(self, responses):
        requests = []
        threads = []
        errors = []

        def connect(_addresses, _deadline):
            client, server = socket.socketpair()

            def serve():
                try:
                    request = b''
                    while b'\r\n\r\n' not in request:
                        chunk = server.recv(4096)
                        if not chunk:
                            return
                        request += chunk
                    lines = request.decode().split('\r\n')
                    path = lines[0].split()[1]
                    host = next(line[6:] for line in lines if line.lower().startswith('host: '))
                    requests.append((host, path))
                    status, headers, body = responses(host, path)
                    body = body.encode()
                    server.sendall((f'HTTP/1.1 {status} Fixture\r\nContent-Type: text/html\r\n'
                                    f'Content-Length: {len(body)}\r\nConnection: close\r\n' +
                                    headers + '\r\n').encode() + body)
                except Exception as error:
                    errors.append(error)
                finally:
                    server.close()

            thread = threading.Thread(target=serve)
            thread.start()
            threads.append(thread)
            return client

        def dns(host, port, _deadline):
            return [[socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', ['93.184.216.34', port]]]

        try:
            with patch.object(pf, '_resolve_dns', side_effect=dns) as resolver, \
                 patch.object(pf, '_connect_pinned', side_effect=connect):
                yield requests, resolver
        finally:
            for thread in threads:
                thread.join(2)
                self.assertFalse(thread.is_alive(), 'wire thread leaked')
            self.assertEqual(errors, [])

    def test_document_uses_one_dns_snapshot_for_robots_and_article(self):
        def response(host, path):
            return 200, '', 'User-agent: *\nAllow: /\n' if path == '/robots.txt' else '<p>Readable source</p>'

        with self.publisher(response) as (requests, resolver):
            document = pf.fetch_public_document('http://dns-sharing.example/article', allowed_hosts={'dns-sharing.example'})
        self.assertEqual(document['body'], '<p>Readable source</p>')
        self.assertEqual(requests, [('dns-sharing.example', '/robots.txt'), ('dns-sharing.example', '/article')])
        self.assertEqual(resolver.call_count, 1)

    def test_repeated_documents_reuse_authority_rules_but_resolve_dns_again(self):
        def response(host, path):
            return 200, '', 'User-agent: *\nDisallow: /private\n' if path == '/robots.txt' else '<p>Public</p>'

        with self.publisher(response) as (requests, resolver):
            for path in ('/one', '/two'):
                pf.fetch_public_document('http://rules-reuse.example' + path, allowed_hosts={'rules-reuse.example'})
            with self.assertRaisesRegex(ValueError, 'robots rules disallow'):
                pf.fetch_public_document('http://rules-reuse.example/private', allowed_hosts={'rules-reuse.example'})
        self.assertEqual(requests, [('rules-reuse.example', '/robots.txt'),
                                    ('rules-reuse.example', '/one'), ('rules-reuse.example', '/two')])
        self.assertEqual(resolver.call_count, 2)

    def test_expired_rules_are_refetched_and_new_disallow_is_observed(self):
        rules = ['User-agent: *\nAllow: /\n']

        def response(host, path):
            return 200, '', rules[0] if path == '/robots.txt' else '<p>Public</p>'

        with self.publisher(response) as (requests, _), patch.object(pf.time, 'monotonic', return_value=100) as clock:
            pf.fetch_public_document('http://rules-expiry.example/one', allowed_hosts={'rules-expiry.example'})
            rules[0] = 'User-agent: *\nDisallow: /\n'
            clock.return_value = 161
            with self.assertRaisesRegex(ValueError, 'robots rules disallow'):
                pf.fetch_public_document('http://rules-expiry.example/two', allowed_hosts={'rules-expiry.example'})
        self.assertEqual(requests, [('rules-expiry.example', '/robots.txt'),
                                    ('rules-expiry.example', '/one'), ('rules-expiry.example', '/robots.txt')])

    def test_cached_redirected_rules_do_not_bypass_changed_host_approval(self):
        def response(host, path):
            if host == 'rules-policy.example' and path == '/robots.txt':
                return 302, 'Location: http://rules-delegate.example/robots.txt\r\n', ''
            return 200, '', 'User-agent: *\nAllow: /\n' if path == '/robots.txt' else '<p>Public</p>'

        with self.publisher(response) as (requests, _):
            pf.fetch_public_document('http://rules-policy.example/one',
                                     allowed_hosts={'rules-policy.example', 'rules-delegate.example'})
            with self.assertRaisesRegex(ValueError, 'Approve'):
                pf.fetch_public_document('http://rules-policy.example/two', allowed_hosts={'rules-policy.example'})
        self.assertNotIn(('rules-policy.example', '/two'), requests)

    def test_failed_robots_fetch_is_not_cached(self):
        from urllib.error import HTTPError
        rules_status = [503]

        def response(host, path):
            if path == '/robots.txt':
                return rules_status[0], '', 'User-agent: *\nAllow: /\n'
            return 200, '', '<p>Recovered</p>'

        with self.publisher(response) as (requests, _):
            with self.assertRaises(HTTPError):
                pf.fetch_public_document('http://rules-recovery.example/one', allowed_hosts={'rules-recovery.example'})
            rules_status[0] = 200
            document = pf.fetch_public_document('http://rules-recovery.example/two', allowed_hosts={'rules-recovery.example'})
        self.assertEqual(document['body'], '<p>Recovered</p>')
        self.assertEqual(requests.count(('rules-recovery.example', '/robots.txt')), 2)

    def test_cache_eviction_refetches_oldest_authority(self):
        def response(host, path):
            return 200, '', 'User-agent: *\nAllow: /\n' if path == '/robots.txt' else '<p>Public</p>'

        with self.publisher(response) as (requests, _), patch.object(pf, 'ROBOTS_CACHE_MAX_ENTRIES', 3):
            for host in ('oldest-cap.example', 'second-cap.example', 'third-cap.example', 'fourth-cap.example', 'oldest-cap.example'):
                pf.fetch_public_document('http://' + host + '/article', allowed_hosts={host})
        self.assertEqual(requests.count(('oldest-cap.example', '/robots.txt')), 2)

    def test_cached_rules_never_reuse_dns_across_documents(self):
        def response(host, path):
            return 200, '', 'User-agent: *\nAllow: /\n' if path == '/robots.txt' else '<p>Public</p>'

        with self.publisher(response) as (requests, resolver):
            pf.fetch_public_document('http://rules-rebinding.example/one', allowed_hosts={'rules-rebinding.example'})
            resolver.return_value = [[socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', ['127.0.0.1', 80]]]
            resolver.side_effect = None
            with self.assertRaisesRegex(ValueError, 'private address'):
                pf.fetch_public_document('http://rules-rebinding.example/two', allowed_hosts={'rules-rebinding.example'})
        self.assertNotIn(('rules-rebinding.example', '/two'), requests)


if __name__ == '__main__':
    unittest.main()

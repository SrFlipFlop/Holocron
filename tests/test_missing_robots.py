"""Missing-robots policy at the private HTTP and background-worker boundary."""
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from holocron import runtime
import test_source_library
import unittest


class MissingRobotsTest(unittest.TestCase):
    setUp = test_source_library.SourceLibraryTest.setUp
    tearDown = test_source_library.SourceLibraryTest.tearDown
    start_server = test_source_library.SourceLibraryTest.start_server
    stop_server = test_source_library.SourceLibraryTest.stop_server
    request = test_source_library.SourceLibraryTest.request

    def test_missing_robots_retains_sources_before_permitted_analysis(self):
        self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes'})
        for path in ('missing', 'gone'):
            self.request('/capture', data={'url': 'https://example.com/' + path, 'note': 'PRIVATE-NOTE'})
        credentials = Path(self.directory.name) / 'credentials.json'
        credentials.write_text('{}')
        self.server.credentials = credentials
        supervisor = runtime.Supervisor(self.database, credentials)
        codes = iter((404, 410))
        def read(url, *_args, **_kwargs):
            if url.endswith('/robots.txt'):
                raise HTTPError(url, next(codes), 'Not published', {}, None)
            return '<title>Readable</title><p>' + 'Retained public evidence. ' * 10 + '</p>'
        result = {'brief_summary': 'Normal explanation.', 'detailed_summary': 'Source details.',
                  'takeaways': [], 'claims': [], 'topic': 'Robots'}
        with patch('holocron.worker._read_public', side_effect=read), patch(
                'holocron.worker.chatgpt_analysis', return_value=result) as inference:
            for item in (1, 2):
                self.assertEqual(supervisor.tick_analysis(), 'disabled')
                document = self.request(f'/items/{item}')[1]
                self.assertIn('Retained public evidence.', document)
                self.assertIn('Analysis is paused', document)
            inference.assert_not_called()
            self.stop_server()
            self.start_server()
            self.server.credentials = credentials
            self.assertIn('Retained public evidence.', self.request('/items/2')[1])
            self.request('/settings', data={'analysis_enabled': 'yes', 'plan_consent': 'yes'})
            for item in (1, 2):
                self.assertEqual(supervisor.tick_analysis(), 'proposed')
                self.assertIn('Normal explanation.', self.request(f'/items/{item}')[1])
            self.assertEqual(inference.call_count, 2)
            self.assertNotIn('PRIVATE-NOTE', str(inference.call_args_list))
            self.assertEqual(supervisor.tick_analysis(), 'idle')
            self.assertEqual(inference.call_count, 2)

    def test_failed_resource_and_retry_policy_are_visible_without_inference(self):
        import socket
        import ssl
        cases = [
            ('article', HTTPError('https://example.com/article', 404, 'Not Found', {}, None), 'Article fetch', 'HTTP Error 404', 'needs_owner_action'),
            ('article', HTTPError('https://example.com/article', 410, 'Gone', {}, None), 'Article fetch', 'HTTP Error 410', 'needs_owner_action'),
            ('robots', HTTPError('https://example.com/robots.txt', 451, 'Unavailable For Legal Reasons', {}, None), 'Publisher robots.txt', 'HTTP Error 451', 'needs_owner_action'),
            ('robots', HTTPError('https://example.com/robots.txt', 401, 'Unauthorized', {}, None), 'Publisher robots.txt', 'access denied', 'needs_owner_action'),
            ('robots', HTTPError('https://example.com/robots.txt', 403, 'Forbidden', {}, None), 'Publisher robots.txt', 'access denied', 'needs_owner_action'),
            ('robots', HTTPError('https://example.com/robots.txt', 429, 'Too Many Requests', {'Retry-After': '7200'}, None), 'Publisher robots.txt', 'wait/backoff', 'retry_at'),
            ('robots', HTTPError('https://example.com/robots.txt', 503, 'Unavailable', {}, None), 'Publisher robots.txt', 'HTTP Error 503', 'retry_at'),
            ('robots', TimeoutError('configured time budget'), 'Publisher robots.txt', 'TimeoutError', 'retry_at'),
            ('robots', socket.gaierror('hostname could not be resolved'), 'Publisher robots.txt', 'gaierror', 'retry_at'),
            ('robots', ssl.SSLCertVerificationError('certificate verify failed'), 'Publisher robots.txt', 'SSLCertVerificationError', 'needs_owner_action'),
            ('robots', ssl.SSLError('TLS handshake failed'), 'Publisher robots.txt', 'SSLError', 'retry_at'),
            ('robots', 'User-agent: *\nDisallow: /\n', 'Publisher robots.txt', 'disallow', 'needs_owner_action'),
        ]
        self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes'})
        supervisor = runtime.Supervisor(self.database, Path(self.directory.name) / 'unused.json')
        for item, (failed_stage, failure, label, detail, expected_state) in enumerate(cases, 1):
            with self.subTest(stage=failed_stage, detail=detail):
                self.request('/capture', data={'url': f'https://example.com/case-{item}'})
                articles = []
                def read(url, *_args, **_kwargs):
                    if url.endswith('/robots.txt'):
                        if failed_stage == 'robots':
                            if isinstance(failure, Exception):
                                raise failure
                            return failure
                        return 'User-agent: *\nAllow: /\n'
                    articles.append(url)
                    raise failure
                from datetime import datetime, timezone
                started = datetime.now(timezone.utc)
                with patch('holocron.worker._read_public', side_effect=read), patch(
                        'holocron.worker.chatgpt_analysis') as inference:
                    self.assertEqual(supervisor.tick_analysis(), 'error')
                    inference.assert_not_called()
                for path in (f'/items/{item}', '/processing'):
                    page = self.request(path)[1]
                    self.assertIn(label, page)
                    self.assertIn(detail, page)
                self.assertEqual(len(articles), int(failed_stage == 'article'))
                self.assertIn(expected_state, self.request(f'/processing/attempts/{item}')[1])
                if detail == 'wait/backoff':
                    from datetime import datetime, timedelta, timezone
                    # Inspect the public attempt view rather than database status.
                    expected_hour = (started + timedelta(hours=2)).strftime('%Y-%m-%dT%H:')
                    ended_hour = (datetime.now(timezone.utc) + timedelta(hours=2)).strftime('%Y-%m-%dT%H:')
                    detail_page = self.request(f'/processing/attempts/{item}')[1]
                    self.assertTrue(expected_hour in detail_page or ended_hour in detail_page)

    def test_prior_missing_robots_block_can_be_retried_after_restart(self):
        self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes'})
        self.request('/capture', data={'url': 'https://example.com/retry', 'note': 'Original capture'})
        supervisor = runtime.Supervisor(self.database, Path(self.directory.name) / 'unused.json')
        # Reproduce the pre-upgrade public fetch failure, without editing durable status.
        old_failure = HTTPError('https://example.com/robots.txt', 404, 'Not Found', {}, None)
        from holocron.worker import process_next
        def legacy_fetcher(_url):
            raise old_failure
        with self.assertRaises(HTTPError):
            process_next(self.database, fetcher=legacy_fetcher, acquire_only=True)
        self.stop_server()
        self.start_server()
        self.assertIn('Original capture', self.request('/items/1')[1])
        self.assertIn('HTTP Error 404', self.request('/processing/attempts/1')[1])
        self.assertEqual(self.request('/jobs/1/retry', data={})[0], 200)
        def read(url, *_args, **_kwargs):
            if url.endswith('/robots.txt'):
                raise HTTPError(url, 404, 'Not Found', {}, None)
            return '<title>Recovered</title><p>' + 'Recovered public content. ' * 10 + '</p>'
        with patch('holocron.worker._read_public', side_effect=read), patch('holocron.worker.chatgpt_analysis') as inference:
            self.assertEqual(supervisor.tick_analysis(), 'disabled')
            inference.assert_not_called()
        self.assertIn('Recovered public content.', self.request('/items/1')[1])
        self.assertIn('HTTP Error 404', self.request('/processing/attempts/1')[1])
        self.assertIn('source_acquisition', self.request('/processing/attempts/2')[1])
        self.assertEqual(self.request('/processing/attempts/3')[0], 404)

    def test_ui_retry_preserves_observed_robots_backoff(self):
        from datetime import datetime, timedelta, timezone
        self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes'})
        self.request('/capture', data={'url': 'https://example.com/limited'})
        supervisor = runtime.Supervisor(self.database, Path(self.directory.name) / 'unused.json')
        failure = HTTPError('https://example.com/robots.txt', 429, 'Limited', {'Retry-After': '7200'}, None)
        with patch('holocron.worker._read_public', side_effect=failure) as network:
            self.assertEqual(supervisor.tick_analysis(), 'error')
            self.stop_server()
            self.start_server()
            self.request('/jobs/1/retry', data={})
            self.request('/jobs/1/process-now', data={})
            self.request('/items/1/refresh', data={})
            self.assertEqual(supervisor.tick_analysis(), 'disabled')
            self.assertEqual(network.call_count, 1)
            self.assertEqual(self.request('/processing/attempts/2')[0], 404)
            future = datetime.now(timezone.utc) + timedelta(hours=3)
            with patch('holocron.worker.datetime') as clock:
                clock.now.return_value = future
                self.assertEqual(supervisor.tick_analysis(), 'error')
            self.assertEqual(network.call_count, 2)

    def test_superseded_source_wait_does_not_block_retry_of_later_analysis(self):
        from datetime import datetime, timedelta, timezone
        from holocron.worker import process_next
        from test_backlog import SOURCE, RESULT
        self.request('/capture', data={'url': 'https://example.com/lease'})
        now = datetime.now(timezone.utc)
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = now
            def interrupted_fetch(_url):
                clock.now.return_value = now + timedelta(minutes=6)
                def interrupted_analysis(_payload):
                    raise RuntimeError('Model interrupted')
                with self.assertRaises(RuntimeError):
                    process_next(self.database, lambda _: SOURCE, interrupted_analysis)
                raise HTTPError('https://example.com/robots.txt', 429, 'Limited', {'Retry-After': '7200'}, None)
            self.assertEqual(process_next(self.database, interrupted_fetch, lambda _: RESULT), 'superseded')
            self.assertIn('superseded', self.request('/processing/attempts/1')[1])
            self.assertIn('source_analysis', self.request('/processing/attempts/2')[1])
            self.request('/jobs/1/retry', data={})
            self.assertEqual(process_next(self.database, lambda _: SOURCE, lambda _: RESULT), 'proposed')
        self.assertIn('One committed report.', self.request('/items/1')[1])
        self.assertEqual(self.request('/processing/attempts/4')[0], 404)

"""Missing-robots policy at the private HTTP and background-worker boundary."""
from datetime import datetime, timedelta, timezone
from email.message import Message
from email.utils import format_datetime
from pathlib import Path
import sqlite3
import tempfile
from unittest.mock import patch
from urllib.error import HTTPError

from holocron import activity, app, runtime, worker
import test_source_library
import unittest


def _http_headers(**values):
    headers = Message()
    for key, value in values.items():
        headers[key] = value
    return headers


class MissingRobotsTest(unittest.TestCase):
    setUp = test_source_library.SourceLibraryTest.setUp
    tearDown = test_source_library.SourceLibraryTest.tearDown
    start_server = test_source_library.SourceLibraryTest.start_server
    stop_server = test_source_library.SourceLibraryTest.stop_server
    request = test_source_library.SourceLibraryTest.request

    def test_missing_robots_retains_sources_before_permitted_analysis(self):
        self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes', 'respect_personal_robots': 'yes'})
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
        self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes', 'respect_personal_robots': 'yes'})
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
        self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes', 'respect_personal_robots': 'yes'})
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
        self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes', 'respect_personal_robots': 'yes'})
        self.request('/capture', data={'url': 'https://example.com/limited'})
        supervisor = runtime.Supervisor(self.database, Path(self.directory.name) / 'unused.json')
        failure = HTTPError(
            'https://example.com/robots.txt',
            429,
            'Limited',
            _http_headers(**{'Retry-After': '7200'}),
            None,
        )
        with patch('holocron.worker._read_public', side_effect=failure) as network:
            self.assertEqual(supervisor.tick_analysis(), 'error')
            self.assertEqual(network.call_count, 1)
            self.stop_server()
            self.start_server()
            attempt_page = self.request('/processing/attempts/1')[1]
            self.assertIn('retry-after=7200', attempt_page)
            self.assertIn('Observed publisher wait', attempt_page)
            for action in ('/jobs/1/retry', '/jobs/1/process-now', '/items/1/refresh'):
                with self.subTest(action=action):
                    self.assertEqual(self.request(action, data={})[0], 200)
                    self.assertEqual(supervisor.tick_analysis(), 'disabled')
                    self.assertEqual(network.call_count, 1)
                    self.assertEqual(self.request('/processing/attempts/2')[0], 404)
                    for path in ('/items/1', '/processing'):
                        page = self.request(path)[1]
                        self.assertIn('Publisher robots.txt', page)
                        self.assertIn('wait/backoff', page)
            future = datetime.now(timezone.utc) + timedelta(hours=3)
            with patch('holocron.worker.datetime') as clock:
                clock.now.return_value = future
                self.assertEqual(supervisor.tick_analysis(), 'error')
            self.assertEqual(network.call_count, 2)
            self.assertEqual(self.request('/processing/attempts/2')[0], 200)

    def test_invalid_zero_negative_and_past_retry_after_use_fallback_and_allow_owner_retry(self):
        self.assertEqual(
            self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes', 'respect_personal_robots': 'yes'})[0],
            200,
        )
        supervisor = runtime.Supervisor(self.database, Path(self.directory.name) / 'unused.json')
        cases = (
            '0',
            '-10',
            'not-a-date',
            'Thu, 01 Jan 1970 00:00:00 GMT',
        )
        for item_id, header_value in enumerate(cases, 1):
            with self.subTest(retry_after=header_value):
                self.assertEqual(
                    self.request('/capture', data={'url': f'https://example.com/bad-retry-{item_id}'})[0],
                    200,
                )
                robots_calls = 0

                def read(url, *_args, **_kwargs):
                    nonlocal robots_calls
                    if url.endswith('/robots.txt'):
                        robots_calls += 1
                        if robots_calls == 1:
                            raise HTTPError(
                                url,
                                429,
                                'Limited',
                                _http_headers(**{'Retry-After': header_value}),
                                None,
                            )
                        raise HTTPError(url, 404, 'Not Found', _http_headers(), None)
                    return '<title>Recovered</title><p>' + f'Recovered fallback item {item_id}. ' * 10 + '</p>'

                started = datetime.now(timezone.utc)
                with patch('holocron.worker._read_public', side_effect=read) as network, patch(
                    'holocron.worker.chatgpt_analysis'
                ) as inference:
                    self.assertEqual(supervisor.tick_analysis(), 'error')
                    ended = datetime.now(timezone.utc)
                    inference.assert_not_called()
                    self.assertEqual(network.call_count, 1)

                    with app.connect(self.database) as connection:
                        job_status, retry_at = connection.execute(
                            'SELECT status, retry_at FROM jobs WHERE id = ?',
                            (item_id,),
                        ).fetchone()
                        attempt_id, observed_retry_at = connection.execute(
                            'SELECT id, observed_retry_at FROM processing_attempts WHERE job_id = ? ORDER BY id DESC LIMIT 1',
                            (item_id,),
                        ).fetchone()
                    self.assertEqual(job_status, 'retry_at')
                    self.assertIsNotNone(retry_at)
                    retry_dt = datetime.fromisoformat(retry_at)
                    self.assertGreaterEqual(retry_dt, started + timedelta(minutes=15))
                    self.assertLessEqual(retry_dt, ended + timedelta(minutes=15))
                    self.assertIsNone(observed_retry_at)
                    self.assertNotIn('Observed publisher wait', self.request(f'/processing/attempts/{attempt_id}')[1])

                    # Immediate tick and 5s supervisor poll must not re-contact the publisher.
                    self.assertEqual(supervisor.tick_analysis(), 'disabled')
                    self.assertEqual(network.call_count, 1)
                    with patch('holocron.worker.datetime') as clock:
                        clock.now.return_value = ended + timedelta(seconds=5)
                        self.assertEqual(supervisor.tick_analysis(), 'disabled')
                    self.assertEqual(network.call_count, 1)

                    # Because no observed wait was recorded, owner Retry overrides the 15m default wait.
                    self.assertEqual(self.request(f'/jobs/{item_id}/retry', data={})[0], 200)
                    self.assertEqual(supervisor.tick_analysis(), 'disabled')
                    self.assertEqual(network.call_count, 3)
                    inference.assert_not_called()
                self.assertIn(f'Recovered fallback item {item_id}.', self.request(f'/items/{item_id}')[1])

    def test_small_positive_retry_after_enforces_minimum_backoff_floor(self):
        self.assertEqual(
            self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes', 'respect_personal_robots': 'yes'})[0],
            200,
        )
        self.assertEqual(self.request('/capture', data={'url': 'https://example.com/small-retry'})[0], 200)
        supervisor = runtime.Supervisor(self.database, Path(self.directory.name) / 'unused.json')
        failure = HTTPError(
            'https://example.com/robots.txt',
            429,
            'Limited',
            _http_headers(**{'Retry-After': '5'}),
            None,
        )
        started = datetime.now(timezone.utc)
        with patch('holocron.worker._read_public', side_effect=failure) as network, patch(
            'holocron.worker.chatgpt_analysis'
        ) as inference:
            self.assertEqual(supervisor.tick_analysis(), 'error')
            ended = datetime.now(timezone.utc)
            inference.assert_not_called()
            self.assertEqual(network.call_count, 1)

            with app.connect(self.database) as connection:
                job_status, retry_at = connection.execute(
                    'SELECT status, retry_at FROM jobs WHERE id = 1'
                ).fetchone()
                observed_retry_at = connection.execute(
                    'SELECT observed_retry_at FROM processing_attempts WHERE id = 1'
                ).fetchone()[0]
            self.assertEqual(job_status, 'retry_at')
            self.assertEqual(observed_retry_at, retry_at)
            retry_dt = datetime.fromisoformat(retry_at)
            self.assertGreaterEqual(retry_dt, started + worker.MIN_SOURCE_RETRY_DELAY)
            self.assertLessEqual(retry_dt, ended + worker.MIN_SOURCE_RETRY_DELAY)

            attempt_page = self.request('/processing/attempts/1')[1]
            self.assertIn('Observed publisher wait', attempt_page)
            self.assertIn('retry-after=5', attempt_page)

            # Ticks past 5s (and even after Retry job) must still respect the 60s minimum floor.
            self.assertEqual(self.request('/jobs/1/retry', data={})[0], 200)
            with patch('holocron.worker.datetime') as clock:
                clock.now.return_value = ended + timedelta(seconds=10)
                self.assertEqual(supervisor.tick_analysis(), 'disabled')
                self.assertEqual(network.call_count, 1)
                clock.now.return_value = ended + worker.MIN_SOURCE_RETRY_DELAY + timedelta(seconds=5)
                self.assertEqual(supervisor.tick_analysis(), 'error')
                self.assertEqual(network.call_count, 2)

    def test_extreme_future_retry_after_is_bounded_and_views_do_not_overflow(self):
        credentials = Path(self.directory.name) / 'credentials.json'
        credentials.write_text('{}')
        self.server.credentials = credentials
        self.assertEqual(
            self.request(
                '/settings',
                data={
                    'allowed_hosts': 'example.com',
                    'hosts_consent': 'yes',
                    'analysis_enabled': 'yes',
                    'plan_consent': 'yes',
                    'respect_personal_robots': 'yes',
                    'timezone': 'Europe/Madrid',
                    'hours_start': '09:00',
                    'hours_end': '17:00',
                },
            )[0],
            200,
        )
        supervisor = runtime.Supervisor(self.database, credentials)
        extreme_values = (
            'Fri, 31 Dec 9999 23:59:59 GMT',
            '999999999999',
        )
        for idx, header_value in enumerate(extreme_values, 1):
            with self.subTest(retry_after=header_value):
                self.assertEqual(
                    self.request('/capture', data={'url': f'https://example.com/extreme-{idx}'})[0],
                    200,
                )
                failure = HTTPError(
                    'https://example.com/robots.txt',
                    429,
                    'Limited',
                    _http_headers(**{'Retry-After': header_value}),
                    None,
                )
                started = datetime.now(timezone.utc)
                with patch('holocron.worker._read_public', side_effect=failure) as network, patch(
                    'holocron.worker.chatgpt_analysis'
                ) as inference:
                    self.assertEqual(supervisor.tick_analysis(), 'error')
                    ended = datetime.now(timezone.utc)
                    inference.assert_not_called()
                    self.assertEqual(network.call_count, 1)

                    with app.connect(self.database) as connection:
                        job_status, retry_at = connection.execute(
                            'SELECT status, retry_at FROM jobs WHERE id = ?',
                            (idx,),
                        ).fetchone()
                        observed_retry_at = connection.execute(
                            'SELECT observed_retry_at FROM processing_attempts WHERE job_id = ? ORDER BY id DESC LIMIT 1',
                            (idx,),
                        ).fetchone()[0]
                    self.assertEqual(job_status, 'retry_at')
                    self.assertEqual(observed_retry_at, retry_at)
                    retry_dt = datetime.fromisoformat(retry_at)
                    self.assertLess(retry_dt.year, 9999)
                    self.assertGreaterEqual(retry_dt, started + worker.MAX_SOURCE_RETRY_DELAY)
                    self.assertLessEqual(retry_dt, ended + worker.MAX_SOURCE_RETRY_DELAY)

                    for route in ('/inbox', '/processing', '/backlog', f'/items/{idx}', f'/processing/attempts/{idx}'):
                        status, page, _ = self.request(route)
                        self.assertEqual(status, 200, f'Expected HTTP 200 on {route}')
                        if route == '/processing':
                            self.assertIn('Europe/Madrid', page)
                        if route == f'/processing/attempts/{idx}':
                            self.assertIn('Observed publisher wait', page)

                    # Subsequent supervisor tick must succeed without OverflowError or re-fetching.
                    self.assertEqual(supervisor.tick_analysis(), 'idle')
                    self.assertEqual(network.call_count, 1)
                    inference.assert_not_called()

    def test_429_pasted_text_recovery_and_retry_proceeds_to_proposed_without_refetch(self):
        credentials = Path(self.directory.name) / 'credentials.json'
        credentials.write_text('{}')
        self.server.credentials = credentials
        self.assertEqual(
            self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes', 'respect_personal_robots': 'yes'})[0],
            200,
        )
        self.assertEqual(self.request('/capture', data={'url': 'https://example.com/blocked-429'})[0], 200)
        supervisor = runtime.Supervisor(self.database, credentials)
        failure = HTTPError(
            'https://example.com/robots.txt',
            429,
            'Limited',
            _http_headers(**{'Retry-After': '7200'}),
            None,
        )
        analysis_result = {
            'brief_summary': 'Recovered owner-supplied explanation.',
            'detailed_summary': 'Detailed analysis of pasted source text.',
            'takeaways': [{'kind': 'claim', 'text': 'Owner-supplied evidence was analyzed.'}],
            'claims': [{'text': 'Owner-supplied passage one.', 'passage_id': 1}],
            'topic': 'Recovery',
        }
        with patch('holocron.worker._read_public', side_effect=failure) as network, patch(
            'holocron.worker.chatgpt_analysis', return_value=analysis_result
        ) as inference:
            self.assertEqual(supervisor.tick_analysis(), 'error')
            self.assertEqual(network.call_count, 1)
            inference.assert_not_called()
            self.assertIn('Observed publisher wait', self.request('/processing/attempts/1')[1])

            status, recovered_page, _ = self.request(
                '/items/1/recover/text',
                data={
                    'title': 'Owner Pasted Source',
                    'attribution': 'Example Publisher',
                    'coverage': 'full',
                    'source_text': (
                        'Owner-supplied passage one with retained public evidence.\n'
                        'Owner-supplied passage two confirming the full context.'
                    ),
                    'note': 'PRIVATE-RECOVERY-NOTE',
                },
            )
            self.assertEqual(status, 200)
            self.assertIn('Owner Pasted Source', recovered_page)

            # Clicking Retry job after pasting text must NOT re-block the item in retry_at.
            self.assertEqual(self.request('/jobs/1/retry', data={})[0], 200)
            with app.connect(self.database) as connection:
                job_status, retry_at = connection.execute(
                    'SELECT status, retry_at FROM jobs WHERE id = 1'
                ).fetchone()
            self.assertEqual(job_status, 'waiting')
            self.assertIsNone(retry_at)

            self.assertEqual(
                self.request('/settings', data={'analysis_enabled': 'yes', 'plan_consent': 'yes'})[0],
                200,
            )
            processing_page = self.request('/processing')[1]
            self.assertIn('Eligible for analysis', processing_page)
            self.assertNotIn('Retry backoff', processing_page)

            self.assertEqual(supervisor.tick_analysis(), 'proposed')
            self.assertEqual(network.call_count, 1)
            self.assertEqual(inference.call_count, 1)
            self.assertNotIn('PRIVATE-RECOVERY-NOTE', str(inference.call_args_list))

        item_page = self.request('/items/1')[1]
        self.assertIn('Recovered owner-supplied explanation.', item_page)
        self.assertIn('Owner Pasted Source', item_page)

    def test_future_http_date_retry_after_and_503_default_wait_override(self):
        self.assertEqual(
            self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes', 'respect_personal_robots': 'yes'})[0],
            200,
        )
        supervisor = runtime.Supervisor(self.database, Path(self.directory.name) / 'unused.json')

        # Part 1: Future RFC 9110 HTTP-date Retry-After is honored across Retry job and retried after expiry.
        self.assertEqual(self.request('/capture', data={'url': 'https://example.com/http-date'})[0], 200)
        target_dt = (datetime.now(timezone.utc) + timedelta(hours=2)).replace(microsecond=0)
        http_date = format_datetime(target_dt, usegmt=True)
        date_calls = 0

        def read_http_date(url, *_args, **_kwargs):
            nonlocal date_calls
            if url.endswith('/robots.txt'):
                date_calls += 1
                if date_calls == 1:
                    raise HTTPError(
                        url,
                        429,
                        'Limited',
                        _http_headers(**{'Retry-After': http_date}),
                        None,
                    )
                raise HTTPError(url, 404, 'Not Found', _http_headers(), None)
            return '<title>After Date</title><p>' + 'Retried after HTTP-date passed. ' * 10 + '</p>'

        with patch('holocron.worker._read_public', side_effect=read_http_date) as network, patch(
            'holocron.worker.chatgpt_analysis'
        ) as inference:
            self.assertEqual(supervisor.tick_analysis(), 'error')
            self.assertEqual(network.call_count, 1)
            with app.connect(self.database) as connection:
                job_status, retry_at = connection.execute(
                    'SELECT status, retry_at FROM jobs WHERE id = 1'
                ).fetchone()
                observed_retry_at = connection.execute(
                    'SELECT observed_retry_at FROM processing_attempts WHERE id = 1'
                ).fetchone()[0]
            self.assertEqual(job_status, 'retry_at')
            self.assertEqual(retry_at, target_dt.isoformat())
            self.assertEqual(observed_retry_at, target_dt.isoformat())
            attempt_page = self.request('/processing/attempts/1')[1]
            self.assertIn('Observed publisher wait', attempt_page)
            self.assertIn(target_dt.isoformat(), attempt_page)

            # Retry job must preserve the observed HTTP-date wait.
            self.assertEqual(self.request('/jobs/1/retry', data={})[0], 200)
            self.assertEqual(supervisor.tick_analysis(), 'disabled')
            self.assertEqual(network.call_count, 1)

            # Once the HTTP-date passes, the worker retries and acquires the source.
            with patch('holocron.worker.datetime') as clock:
                clock.now.return_value = target_dt + timedelta(minutes=1)
                self.assertEqual(supervisor.tick_analysis(), 'disabled')
            self.assertEqual(network.call_count, 3)
            inference.assert_not_called()
        self.assertIn('Retried after HTTP-date passed.', self.request('/items/1')[1])

        # Part 2: HTTP 503 without Retry-After uses default 15m wait and IS overridden by Retry job.
        self.assertEqual(self.request('/capture', data={'url': 'https://example.com/service-503'})[0], 200)
        unavailable_calls = 0

        def read_503(url, *_args, **_kwargs):
            nonlocal unavailable_calls
            if url.endswith('/robots.txt'):
                unavailable_calls += 1
                if unavailable_calls == 1:
                    raise HTTPError(url, 503, 'Service Unavailable', _http_headers(), None)
                raise HTTPError(url, 404, 'Not Found', _http_headers(), None)
            return '<title>Back Online</title><p>' + 'Recovered after 503 retry override. ' * 10 + '</p>'

        started = datetime.now(timezone.utc)
        with patch('holocron.worker._read_public', side_effect=read_503) as network, patch(
            'holocron.worker.chatgpt_analysis'
        ) as inference:
            self.assertEqual(supervisor.tick_analysis(), 'error')
            ended = datetime.now(timezone.utc)
            self.assertEqual(network.call_count, 1)
            with app.connect(self.database) as connection:
                job_status, retry_at = connection.execute(
                    'SELECT status, retry_at FROM jobs WHERE id = 2'
                ).fetchone()
                attempt_id, observed_retry_at = connection.execute(
                    'SELECT id, observed_retry_at FROM processing_attempts WHERE job_id = 2 ORDER BY id DESC LIMIT 1'
                ).fetchone()
            self.assertEqual(job_status, 'retry_at')
            self.assertIsNotNone(retry_at)
            retry_dt = datetime.fromisoformat(retry_at)
            self.assertGreaterEqual(retry_dt, started + timedelta(minutes=15))
            self.assertLessEqual(retry_dt, ended + timedelta(minutes=15))
            self.assertIsNone(observed_retry_at)
            self.assertNotIn('Observed publisher wait', self.request(f'/processing/attempts/{attempt_id}')[1])

            # Immediate tick does not retry while default 15m wait is active.
            self.assertEqual(supervisor.tick_analysis(), 'disabled')
            self.assertEqual(network.call_count, 1)

            # Retry job overrides the default 503 wait so the next tick retries immediately.
            self.assertEqual(self.request('/jobs/2/retry', data={})[0], 200)
            self.assertEqual(supervisor.tick_analysis(), 'disabled')
            self.assertEqual(network.call_count, 3)
            inference.assert_not_called()
        self.assertIn('Recovered after 503 retry override.', self.request('/items/2')[1])

    def test_social_host_robots_denial_vs_post_inaccessible_attribution(self):
        self.assertEqual(
            self.request('/settings', data={'allowed_hosts': 'x.com', 'hosts_consent': 'yes', 'respect_personal_robots': 'yes'})[0],
            200,
        )
        supervisor = runtime.Supervisor(self.database, Path(self.directory.name) / 'unused.json')

        # /robots.txt returning 401 or 403 must be attributed to Publisher robots.txt, not post-inaccessible.
        for item_id, code, reason_phrase in ((1, 401, 'Unauthorized'), (2, 403, 'Forbidden')):
            with self.subTest(robots_code=code):
                post_url = f'https://x.com/alice/status/100{item_id}'
                self.assertEqual(self.request('/capture', data={'url': post_url})[0], 200)
                post_fetches = []

                def read_robots_denied(url, *_args, **_kwargs):
                    if url.endswith('/robots.txt'):
                        raise HTTPError(url, code, reason_phrase, _http_headers(), None)
                    post_fetches.append(url)
                    return '<html><body>Unreachable</body></html>'

                with patch('holocron.worker._read_public', side_effect=read_robots_denied), patch(
                    'holocron.worker.chatgpt_analysis'
                ) as inference:
                    self.assertEqual(supervisor.tick_analysis(), 'error')
                    inference.assert_not_called()
                self.assertEqual(post_fetches, [])
                for path in (f'/items/{item_id}', '/processing', f'/processing/attempts/{item_id}'):
                    page = self.request(path)[1]
                    self.assertIn('Publisher robots.txt', page)
                    self.assertIn('access denied', page)
                    self.assertNotIn('post is inaccessible', page)

        # /robots.txt returning 404 followed by post URL returning 404 IS rewritten to X post-inaccessible.
        post_url = 'https://x.com/alice/status/1003'
        self.assertEqual(self.request('/capture', data={'url': post_url})[0], 200)
        post_fetches = []

        def read_post_404(url, *_args, **_kwargs):
            if url.endswith('/robots.txt'):
                raise HTTPError(url, 404, 'Not Found', _http_headers(), None)
            post_fetches.append(url)
            raise HTTPError(url, 404, 'Not Found', _http_headers(), None)

        with patch('holocron.worker._read_public', side_effect=read_post_404), patch(
            'holocron.worker.chatgpt_analysis'
        ) as inference:
            self.assertEqual(supervisor.tick_analysis(), 'error')
            inference.assert_not_called()
        self.assertEqual(post_fetches, [post_url])
        for path in ('/items/3', '/processing', '/processing/attempts/3'):
            page = self.request(path)[1]
            self.assertIn('X post is inaccessible (HTTP 404)', page)
        self.assertNotIn('Publisher robots.txt', self.request('/items/3')[1])
        self.assertNotIn('Publisher robots.txt', self.request('/processing/attempts/3')[1])

    def test_superseded_source_wait_does_not_block_retry_of_later_analysis(self):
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


class ActivityMigrationTest(unittest.TestCase):
    def test_activity_initialize_upgrades_legacy_processing_attempts_table(self):
        legacy_schema = """
        CREATE TABLE source_items (
            id INTEGER PRIMARY KEY,
            canonical_url TEXT NOT NULL UNIQUE,
            original_url TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'captured',
            created_at TEXT NOT NULL
        );
        CREATE TABLE jobs (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL UNIQUE REFERENCES source_items(id),
            status TEXT NOT NULL DEFAULT 'waiting',
            created_at TEXT NOT NULL,
            lease_until TEXT,
            last_error TEXT
        );
        CREATE TABLE source_versions (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES source_items(id),
            title TEXT NOT NULL,
            publisher TEXT NOT NULL,
            published_at TEXT,
            observed_at TEXT NOT NULL,
            fingerprint TEXT NOT NULL,
            extraction_version TEXT NOT NULL,
            UNIQUE(item_id, fingerprint)
        );
        CREATE TABLE processing_attempts (
            id INTEGER PRIMARY KEY,
            job_id INTEGER REFERENCES jobs(id),
            item_id INTEGER REFERENCES source_items(id),
            source_version_id INTEGER REFERENCES source_versions(id),
            task_type TEXT NOT NULL,
            stage TEXT NOT NULL DEFAULT 'inference',
            status TEXT NOT NULL,
            outcome TEXT,
            provider TEXT,
            model TEXT,
            billing_mode TEXT NOT NULL DEFAULT 'unknown',
            started_at TEXT NOT NULL,
            ended_at TEXT,
            claim_token TEXT,
            provider_event_id TEXT,
            usage_origin TEXT NOT NULL DEFAULT 'unavailable',
            usage_unit TEXT,
            input_quantity INTEGER,
            output_quantity INTEGER,
            total_quantity INTEGER,
            cached_input_quantity INTEGER,
            reasoning_output_quantity INTEGER,
            estimate_input_quantity INTEGER,
            estimate_output_quantity INTEGER,
            estimate_unit TEXT,
            cost_usd REAL,
            cost_origin TEXT NOT NULL DEFAULT 'unavailable',
            usage_note TEXT,
            rate_limit_note TEXT,
            retry_at TEXT
        );
        """
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / 'legacy.sqlite3'
            with sqlite3.connect(db_path) as conn:
                conn.executescript(legacy_schema)
                conn.execute(
                    "INSERT INTO source_items (id, canonical_url, original_url, created_at) VALUES (1, ?, ?, ?)",
                    ('https://example.com/legacy', 'https://example.com/legacy', '2026-12-10T00:00:00+00:00'),
                )
                conn.execute(
                    "INSERT INTO jobs (id, item_id, status, created_at, last_error) VALUES (1, 1, 'retry_at', ?, ?)",
                    ('2026-12-10T00:00:00+00:00', 'Publisher robots.txt: HTTPError: HTTP Error 503'),
                )
                conn.execute(
                    "INSERT INTO processing_attempts "
                    "(id, job_id, item_id, task_type, stage, status, outcome, billing_mode, started_at, ended_at, usage_origin, retry_at) "
                    "VALUES (1, 1, 1, 'source_acquisition', 'prepare', 'retry_at', 'HTTP Error 503', 'local_no_inference', ?, ?, 'not_applicable', ?)",
                    (
                        '2026-12-10T00:00:00+00:00',
                        '2026-12-10T00:00:01+00:00',
                        '2026-12-10T00:15:00+00:00',
                    ),
                )
                before_cols = {row[1] for row in conn.execute('PRAGMA table_info(processing_attempts)')}
                self.assertNotIn('observed_retry_at', before_cols)

                activity.initialize(conn)
                after_cols = {row[1] for row in conn.execute('PRAGMA table_info(processing_attempts)')}
                self.assertIn('observed_retry_at', after_cols)

                existing = conn.execute(
                    'SELECT id, job_id, task_type, status, outcome, retry_at, observed_retry_at '
                    'FROM processing_attempts WHERE id = 1'
                ).fetchone()
                self.assertEqual(
                    existing,
                    (1, 1, 'source_acquisition', 'retry_at', 'HTTP Error 503', '2026-12-10T00:15:00+00:00', None),
                )
                now = datetime(2026, 12, 10, 0, 5, tzinfo=timezone.utc)
                self.assertIsNone(activity.observed_source_retry_at(conn, 1, now))

                observed_until = '2026-12-10T02:00:00+00:00'
                activity.record_attempt(
                    conn,
                    job_id=1,
                    item_id=1,
                    task_type='source_acquisition',
                    stage='prepare',
                    status='retry_at',
                    outcome='Publisher robots.txt: HTTPError: HTTP Error 429',
                    billing_mode='local_no_inference',
                    started_at=now,
                    ended_at=now,
                    observation={'usage_origin': 'not_applicable', 'rate_limit_note': 'retry-after=7200'},
                    retry_at=observed_until,
                    observed_retry_at=observed_until,
                )
                self.assertEqual(activity.observed_source_retry_at(conn, 1, now), observed_until)
                self.assertIsNone(
                    activity.observed_source_retry_at(conn, 1, datetime(2026, 12, 10, 2, 1, tzinfo=timezone.utc))
                )

            # Full app.initialize() on the upgraded DB must be idempotent and preserve existing rows.
            app.initialize(db_path)
            with app.connect(db_path) as conn:
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM processing_attempts').fetchone()[0], 2)
                self.assertEqual(
                    activity.observed_source_retry_at(conn, 1, datetime(2026, 12, 10, 0, 5, tzinfo=timezone.utc)),
                    observed_until,
                )

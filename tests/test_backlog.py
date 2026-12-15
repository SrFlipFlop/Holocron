"""Owner actions followed by durable backlog and source read-back."""
import unittest
from urllib.error import HTTPError
from email.message import Message
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from unittest.mock import patch

import test_capture
from holocron.worker import process_next
from holocron.app import connect

SOURCE = {"title": "Report", "publisher": "Example", "text": "A retained passage supporting the report."}
RESULT = {"brief_summary": "One committed report.", "detailed_summary": "The report describes a retained passage.",
          "takeaways": [], "claims": [{"text": "A retained passage", "passage_id": 1}]}


class BacklogFlowTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def test_capture_during_worker_downtime_has_inspectable_backlog_and_controls(self):
        self.request('/capture', data={'url': 'https://example.com/wait', 'note': 'Keep this'})
        status, backlog, _ = self.request('/backlog')
        self.assertEqual(status, 200)
        self.assertIn('Worker has not claimed this job', backlog)
        self.assertIn('Attempts: 0', backlog)
        self.assertIn('Next eligible: owner action required', backlog)
        self.assertIn('Background analysis paused in Settings', backlog)
        self.assertIn('action="/jobs/1/priority"', backlog)
        self.request('/jobs/1/priority', data={'priority': '9'})
        self.stop_server()
        self.start_server()
        self.assertIn('Priority: 9', self.request('/backlog')[1])
        self.assertIn('Keep this', self.request('/items/1')[1])

    def test_observed_provider_reset_survives_restart_and_resumes_once(self):
        self.request('/capture', data={'url': 'https://example.com/quota', 'note': 'Never discard'})
        headers = Message()
        headers['Retry-After'] = '60'
        now = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
        class _FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now
        with patch('holocron.worker.datetime') as clock, patch('holocron.activity.datetime', _FixedDateTime):
            clock.now.return_value = now
            with self.assertRaises(HTTPError):
                process_next(self.database, lambda _: SOURCE,
                             lambda _: (_ for _ in ()).throw(HTTPError('https://provider.test', 429, 'Limit', headers, None)))
            self.stop_server()
            self.start_server()
            backlog = self.request('/backlog')[1]
            self.assertIn('2026-12-10T10:01:00+00:00', backlog)
            self.assertIn('Attempts: 1', backlog)
            self.assertIn('provider', backlog.lower())
            self.assertEqual(self.request('/jobs/1/retry', data={})[0], 200)
            self.assertEqual(process_next(self.database, lambda _: SOURCE, lambda _: RESULT), 'idle')
            clock.now.return_value = now + timedelta(seconds=61)
            self.assertEqual(process_next(self.database, lambda _: (_ for _ in ()).throw(RuntimeError('Publisher offline')), lambda _: RESULT), 'proposed')
            self.assertEqual(process_next(self.database, lambda _: SOURCE, lambda _: RESULT), 'idle')
        page = self.request('/items/1')[1]
        self.assertIn('Never discard', page)
        self.assertEqual(page.count('One committed report.'), 1)
        self.assertIn('Attempts: 2', self.request('/backlog')[1])

    def test_expired_worker_cannot_overwrite_reclaimed_result(self):
        self.request('/capture', data={'url': 'https://example.com/interrupted'})
        self.request('/capture', data={'url': 'https://example.com/other'})
        now = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = now

            def interrupted(_):
                self.assertEqual(process_next(self.database, lambda _: SOURCE, lambda _: RESULT), 'idle')
                clock.now.return_value = now + timedelta(minutes=6)
                self.assertEqual(process_next(self.database, lambda _: SOURCE, lambda _: RESULT), 'proposed')
                return dict(RESULT, brief_summary='Stale worker output')

            self.assertEqual(process_next(self.database, lambda _: SOURCE, interrupted), 'superseded')
        self.stop_server()
        self.start_server()
        page = self.request('/items/1')[1]
        self.assertIn('One committed report.', page)
        self.assertNotIn('Stale worker output', page)
        self.assertIn('State: waiting', self.request('/backlog')[1])
        self.assertIn('Attempts: 2', self.request('/backlog')[1])

    def test_owner_retry_unblocks_unknown_reset_without_losing_source(self):
        self.request('/capture', data={'url': 'https://example.com/unknown-reset'})
        with self.assertRaises(HTTPError):
            process_next(self.database, lambda _: SOURCE,
                         lambda _: (_ for _ in ()).throw(HTTPError('https://provider.test', 429, 'Limit', {}, None)))
        self.request('/capture', data={'url': 'https://example.com/new-capture'})
        self.assertEqual(process_next(self.database, lambda _: SOURCE, lambda _: RESULT), 'idle')
        self.assertIn('owner retry required', self.request('/backlog')[1])
        self.assertEqual(self.request('/jobs/1/retry', data={})[0], 200)
        self.assertEqual(process_next(self.database, lambda _: SOURCE, lambda _: RESULT), 'proposed')
        self.assertIn('One committed report.', self.request('/items/1')[1])

    def test_stream_quota_signal_pauses_other_jobs_until_owner_retry(self):
        import io
        from pathlib import Path
        from holocron.worker import chatgpt_analysis
        self.request('/capture', data={'url': 'https://example.com/stream-limit'})
        events = b'data: {"type":"response.failed","response":{"error":{"code":"rate_limit_exceeded"}}}\n\n'
        with patch('holocron.chatgpt_auth.access_token', return_value='fixture-token'), patch(
            'holocron.worker.urllib.request.urlopen', return_value=io.BytesIO(events)
        ):
            with self.assertRaises(RuntimeError):
                process_next(self.database, lambda _: SOURCE,
                             lambda payload: chatgpt_analysis(payload, Path('unused'), 'fixture'))
        self.assertEqual(process_next(self.database, lambda _: SOURCE, lambda _: RESULT), 'idle')
        self.assertIn('rate_limit_exceeded', self.request('/backlog')[1])

    def test_manual_capture_precedes_discovery_and_owner_can_override_order(self):
        # Feed intake belongs to #7; this fixture represents its durable hand-off.
        with connect(self.database) as connection:
            connection.execute("INSERT INTO source_items (canonical_url, original_url, created_at) VALUES (?, ?, ?)",
                               ('https://feed.example/older', 'https://feed.example/older', '2026-01-01T00:00:00+00:00'))
            connection.execute("INSERT INTO jobs (item_id, created_at) VALUES (1, ?)", ('2026-01-01T00:00:00+00:00',))
        self.request('/capture', data={'url': 'https://example.com/manual'})
        self.assertEqual(process_next(self.database, lambda _: SOURCE, lambda _: RESULT), 'proposed')
        self.assertIn('One committed report.', self.request('/items/2')[1])
        self.assertNotIn('One committed report.', self.request('/items/1')[1])
        self.request('/capture', data={'url': 'https://example.com/another-manual'})
        self.request('/jobs/1/priority', data={'priority': '10'})
        self.assertEqual(process_next(self.database, lambda _: SOURCE, lambda _: RESULT), 'proposed')
        self.assertIn('One committed report.', self.request('/items/1')[1])
        self.assertNotIn('One committed report.', self.request('/items/3')[1])

    def test_source_failure_does_not_starve_later_capture_and_owner_can_retry(self):
        self.request('/capture', data={'url': 'https://example.com/offline'})
        self.request('/capture', data={'url': 'https://example.com/available'})
        with self.assertRaises(OSError):
            process_next(self.database, lambda _: (_ for _ in ()).throw(OSError('Publisher offline')), lambda _: RESULT)
        self.stop_server()
        self.start_server()
        self.assertIn('retry_at', self.request('/backlog')[1])
        self.assertEqual(process_next(self.database, lambda _: SOURCE, lambda _: RESULT), 'proposed')
        self.assertIn('One committed report.', self.request('/items/2')[1])
        self.assertNotIn('One committed report.', self.request('/items/1')[1])
        self.request('/jobs/1/retry', data={})
        with self.assertRaises(ValueError):
            process_next(self.database, lambda _: (_ for _ in ()).throw(ValueError('Robots disallow source')), lambda _: RESULT)
        blocked = self.request('/items/1')[1]
        self.assertIn('Status: Blocked', blocked)
        self.assertIn('Robots disallow source', blocked)
        self.assertIn('action="/jobs/1/retry"', blocked)
        self.request('/jobs/1/retry', data={})
        self.assertEqual(process_next(self.database, lambda _: SOURCE, lambda _: RESULT), 'proposed')

    def test_invalid_model_result_does_not_starve_later_capture(self):
        self.request('/capture', data={'url': 'https://example.com/invalid-analysis'})
        self.request('/capture', data={'url': 'https://example.com/later-analysis'})
        with self.assertRaises(ValueError):
            process_next(self.database, lambda _: SOURCE, lambda _: dict(RESULT, brief_summary=None))
        self.stop_server()
        self.start_server()
        self.assertIn('retry_at', self.request('/backlog')[1])
        self.assertEqual(process_next(self.database, lambda _: SOURCE, lambda _: RESULT), 'proposed')
        self.assertIn('One committed report.', self.request('/items/2')[1])
        self.assertNotIn('One committed report.', self.request('/items/1')[1])
        self.request('/jobs/1/retry', data={})
        self.assertEqual(process_next(self.database, lambda _: SOURCE, lambda _: RESULT), 'proposed')


if __name__ == '__main__':
    unittest.main()

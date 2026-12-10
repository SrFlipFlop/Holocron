"""Owner actions followed by durable backlog and source read-back."""
import unittest
from urllib.error import HTTPError
from email.message import Message
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from unittest.mock import patch

import test_capture
from holocron.worker import process_next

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
        self.assertIn('Next eligible: now', backlog)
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
        with patch('holocron.worker.datetime') as clock:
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


if __name__ == '__main__':
    unittest.main()

"""Owner actions followed by durable backlog and source read-back."""
import unittest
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


if __name__ == '__main__':
    unittest.main()

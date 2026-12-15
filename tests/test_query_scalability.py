"""Bounded private lists retain navigation and search semantics."""
import unittest
import test_capture


class QueryScalabilityTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def test_inbox_and_library_paginate_without_losing_search(self):
        urls = '\n'.join(f'https://example.com/report-{i:03d}' for i in range(51))
        self.assertEqual(self.request('/capture', data={'url': urls})[0], 200)
        for route in ('/inbox', '/library?q=report'):
            with self.subTest(route=route):
                first = self.request(route)[1]
                self.assertIn('href="/items/51"', first)
                self.assertNotIn('href="/items/1"', first)
                self.assertIn('Next page', first)
                second = self.request(route + ('&' if '?' in route else '?') + 'page=2')[1]
                self.assertIn('href="/items/1"', second)
                self.assertNotIn('href="/items/51"', second)
                self.assertIn('Previous page', second)
                if 'q=' in route:
                    self.assertIn('q=report', second)

    def test_scheduler_exposes_stable_decision_code(self):
        from holocron import app, scheduling
        self.request('/capture', data={'url': 'https://example.com/decision'})
        with app.connect(self.database) as connection:
            decision = scheduling.eligibility(connection, 1)
        self.assertFalse(decision.eligible)
        self.assertEqual(decision.code, 'paused')
        self.assertIsNone(decision.next_at)

    def test_backlog_keeps_every_job_reachable(self):
        urls = '\n'.join(f'https://example.com/queued-{i:03d}' for i in range(51))
        self.request('/capture', data={'url': urls})
        first = self.request('/backlog')[1]
        self.assertIn('action="/jobs/1/priority"', first)
        self.assertNotIn('action="/jobs/51/priority"', first)
        self.assertIn('Next page', first)
        second = self.request('/backlog?page=2')[1]
        self.assertIn('action="/jobs/51/priority"', second)
        self.assertNotIn('action="/jobs/1/priority"', second)

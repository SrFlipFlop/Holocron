"""Private source-library read-back through HTTP and durable work boundaries."""
import unittest
import test_capture
from holocron.worker import process_next


class SourceLibraryTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def test_unpublished_explanation_and_retained_content_are_searchable_after_restart(self):
        self.request('/capture', data={'url': 'https://example.com/paper', 'note': 'Private <question>'})
        process_next(self.database, lambda _: {
            'title': 'Planning experiment', 'publisher': 'Example Lab', 'coverage': 'full',
            'text': 'A retained passage without a generated claim.\nThe experiment retains evidence.'},
            lambda _: {'brief_summary': 'A durable planning explanation.',
                       'detailed_summary': 'Unique retrieval phrase: amber lantern.',
                       'takeaways': [{'kind': 'application', 'text': 'Try retaining observations.'}],
                       'claims': [{'text': 'Evidence is retained.', 'passage_id': 2}], 'topic': 'Planning'})
        self.stop_server()
        self.start_server()
        document = self.request('/items/1')[1]
        for value in ('Retained readable content', 'Coverage: full',
                      'A retained passage without a generated claim.', 'amber lantern',
                      '/sources/1#passage-2', 'application', 'Private &lt;question&gt;'):
            self.assertIn(value, document)
        for query in ('Planning+experiment', 'amber+lantern'):
            document = self.request('/library?q=' + query)[1]
            self.assertIn('href="/items/1"', document)
            self.assertIn('Source library', document)
            self.assertNotIn('href="/pages/1"', document)
        self.assertIn('href="/items/1"', self.request('/topics?name=Planning')[1])
        self.assertIn('TOPIC MEMBERSHIP', self.request('/')[1])
        self.assertEqual(self.request('/library?q=amber', password=None)[0], 401)

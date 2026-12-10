"""Owner review through HTTP, followed by durable read-back."""
import unittest
import test_capture
from holocron.worker import process_next


class ReviewFlowTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def propose(self, url='https://example.com/advisory', text='Versions 1.0–1.4 are affected.', claim=None):
        self.request('/capture', data={'url': url})
        process_next(self.database, lambda _: {'title': 'Advisory', 'publisher': 'Example', 'text': text},
                     lambda _: {'brief_summary': text, 'detailed_summary': text, 'takeaways': [],
                                'claims': [{'text': claim or text, 'passage_id': 1}],
                                'topic': 'Security', 'page_change': claim or text})

    def test_owner_accepts_then_corrects_with_citations_and_prior_versions_after_restart(self):
        self.propose()
        proposal = self.request('/proposals/1')[1]
        self.assertIn('Proposed diff', proposal)
        self.assertIn('Verifier findings', proposal)
        self.assertIn('Versions 1.0–1.4', proposal)
        self.assertEqual(self.request('/pages/1')[0], 404)
        self.assertEqual(self.request('/proposals/1/review', data={'decision': 'accept'})[0], 200)
        self.propose('https://other.example/advisory', 'Version 1.5 is unaffected.')
        self.assertEqual(self.request('/proposals/2/review', data={
            'decision': 'correct', 'topic': 'Security', 'body': 'Owner correction: investigate before applying.',
            'acknowledge': 'yes'})[0], 200)
        self.stop_server()
        self.start_server()
        page = self.request('/pages/1')[1]
        self.assertIn('Versions 1.0–1.4', page)
        self.assertIn('Owner correction: investigate', page)
        self.assertIn('/sources/1', page)
        self.assertIn('/sources/2', page)
        self.assertIn('Previous versions', page)
        prior = self.request('/pages/1/versions/1')[1]
        self.assertIn('Versions 1.0–1.4', prior)
        self.assertNotIn('Owner correction: investigate', prior)
        audit = self.request('/proposals/2')[1]
        self.assertIn('correct', audit)
        self.assertIn('Reviewed example', audit)

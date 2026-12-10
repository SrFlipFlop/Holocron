"""arXiv owner actions, bounded polling and durable evidence read-back."""
from test_capture import CaptureFlowTest


class ArxivFlowTest(CaptureFlowTest):
    def register(self, **changes):
        fields = {'subject': 'cs.AI', 'approved': 'yes'}
        fields.update(changes)
        return self.request('/sources/arxiv', data=fields)

    def test_owner_selects_one_official_subject_and_registration_survives_restart(self):
        self.assertIn('arXiv subject', self.request('/sources')[1])
        self.assertEqual(self.register(approved='')[0], 400)
        self.assertEqual(self.register(subject='../cs')[0], 400)
        self.assertEqual(self.register()[0], 200)
        self.assertEqual(self.register()[0], 200)
        self.assertEqual(self.register(subject='cs.CR')[0], 400)
        self.stop_server()
        self.start_server()
        body = self.request('/sources')[1]
        self.assertIn('https://rss.arxiv.org/atom/cs.AI', body)
        self.assertIn('86400 seconds', body)
        self.assertIn('https://info.arxiv.org/help/api/tou.html', body)

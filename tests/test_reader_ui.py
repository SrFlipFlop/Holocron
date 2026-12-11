"""Production reader at the approved public rendering and HTTP seams."""
import unittest
import test_capture
from holocron.app import connect
from holocron.worker import process_next
from holocron import reader_ui


class ReaderFlowTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def read(self, path):
        with connect(self.database) as connection:
            rendered = reader_ui.render(connection, path)
        return rendered[1] if rendered else None

    def analyze(self, title='Planning with evidence', text='The planner retains evidence.'):
        return process_next(self.database, lambda _: {
            'title': title, 'publisher': 'Research Lab', 'published_at': '2026-12-01', 'text': text},
            lambda _: {'brief_summary': 'A brief account of ' + text,
                       'detailed_summary': 'Details: ' + text,
                       'takeaways': [{'kind': 'interpretation', 'text': 'A possible planning implication.'}],
                       'claims': [{'text': text, 'passage_id': 1}], 'topic': 'Planning'})

    def test_retained_reader_keeps_notes_citations_and_historical_analysis(self):
        self.request('/capture', data={'url': 'https://example.com/paper', 'note': 'My private question <why?>'})
        waiting = self.read('/items/1')
        self.assertIn('Waiting for analysis', waiting)
        self.assertIn('Manual capture', waiting)
        self.assertIn('My private question &lt;why?&gt;', waiting)
        self.analyze()
        body = self.read('/items/1')
        for value in ['Planning with evidence', 'Research Lab', '2026-12-01', 'Brief summary',
                      'Detailed summary', 'Takeaways', 'interpretation', '/sources/1#passage-1',
                      '/proposals/1', 'My private question &lt;why?&gt;']:
            self.assertIn(value, body)
        self.assertIn('hr-paper', body)
        self.request('/items/1/refresh', data={})
        self.analyze('Revised planning paper', 'The planner now retains two records.')
        self.stop_server()
        self.start_server()
        old = self.read('/analyses/1')
        self.assertIn('Planning with evidence', old)
        self.assertNotIn('Revised planning paper', old)
        self.assertIn('The planner retains evidence.', old)
        self.assertIn('/sources/1', old)
        self.assertIn('Revised planning paper', self.read('/items/1'))
        self.assertIsNone(self.read('/items/999'))

    def test_review_form_corrects_cited_claim_and_keeps_actions_before_evidence(self):
        self.request('/capture', data={'url': 'https://example.com/paper'})
        self.analyze()
        proposal = self.read('/proposals/1')
        self.assertIn('action="/proposals/1/review"', proposal)
        self.assertIn('name="claim_0"', proposal)
        self.assertIn('name="acknowledge" value="yes"', proposal)
        for decision in ('accept', 'correct', 'reject', 'defer'):
            self.assertIn(f'name="decision" value="{decision}"', proposal)
        self.assertLess(proposal.index('value="accept"'), proposal.index('id="proposal-evidence"'))
        self.assertIn('Verifier findings', proposal)
        self.assertNotIn('<details open>', proposal)
        self.assertIn('Proposed diff', proposal)
        self.assertIn('Retained source', proposal)
        self.assertEqual(self.request('/proposals/1/review', data={
            'decision': 'correct', 'topic': 'Evidence planning', 'claim_0': 'The planner retains evidence.',
            'body': '', 'acknowledge': 'yes'})[0], 200)
        self.stop_server()
        self.start_server()
        published = self.read('/pages/1')
        for value in ['The planner retains evidence.', '/sources/1#passage-1', 'Previous versions']:
            self.assertIn(value, published)
        reviewed = self.read('/proposals/1')
        self.assertIn('Reviewed example: correct', reviewed)
        self.assertNotIn('name="decision"', reviewed)
        self.assertIn('href="/pages/1">Published page', reviewed)
        self.assertIn('id="passage-1"', self.read('/sources/1'))

    def test_final_corrected_review_uses_reviewed_topic_and_recorded_findings(self):
        self.request('/capture', data={'url': 'https://example.com/first'})
        self.analyze()
        self.request('/proposals/1/review', data={'decision': 'correct', 'topic': 'Evidence planning',
                     'claim_0': 'Corrected retained wording.', 'body': 'My recorded owner contribution.',
                     'acknowledge': 'yes'})
        self.request('/capture', data={'url': 'https://example.com/later'})
        self.analyze('Later planning paper', 'Unrelated original-topic evidence.')
        self.request('/proposals/2/review', data={'decision': 'accept', 'acknowledge': 'yes'})
        self.stop_server()
        self.start_server()
        status, document, _ = self.request('/proposals/1')
        self.assertEqual(status, 200)
        self.assertIn('<title>Review: Evidence planning', document)
        self.assertIn('<h2>Evidence planning</h2>', document)
        self.assertIn('Original proposed topic: Planning', document)
        self.assertNotIn('Page changed since proposal', document)
        self.assertNotIn('Unrelated original-topic evidence.', document)
        self.assertIn('Corrected retained wording.', document)
        self.assertIn('My recorded owner contribution.', document)
        self.assertIn('href="/pages/1">Published page', document)
        queue = self.request('/review')[1]
        self.assertIn('href="/proposals/1">Evidence planning</a>', queue)
        page = self.request('/pages/1')[1]
        self.assertIn('Corrected retained wording.', page)
        self.assertIn('My recorded owner contribution.', page)
        # Correcting another proposal into the existing destination records its
        # changed-base finding at decision time; read it back without recomputing.
        self.request('/capture', data={'url': 'https://example.com/third'})
        self.analyze('Third planning paper')
        self.request('/proposals/3/review', data={'decision': 'correct', 'topic': 'Evidence planning',
                     'body': '', 'acknowledge': 'yes'})
        final = self.request('/proposals/3')[1]
        self.assertIn('Page changed since proposal: prior versions and human edits will be retained.', final)
        self.assertNotIn('Page changed since proposal: inspect current evidence', final)
        self.assertIn('href="/pages/1">Published page', final)

    def test_pending_and_deferred_reviews_still_notice_later_owner_changes(self):
        for number in range(1, 4):
            self.request('/capture', data={'url': f'https://example.com/change-{number}'})
            self.analyze(f'Planning source {number}')
        self.request('/proposals/2/review', data={'decision': 'defer'})
        self.request('/proposals/3/review', data={'decision': 'correct',
                     'body': 'Protected owner revision.', 'acknowledge': 'yes'})
        for pid in (1, 2):
            document = self.request(f'/proposals/{pid}')[1]
            self.assertIn('Page changed since proposal: inspect current evidence and protected human edits', document)
            self.assertIn('Protected owner revision.', document)
            self.assertIn('name="decision"', document)
        self.assertNotIn('Page changed since proposal', self.request('/proposals/3')[1])

    def test_missing_citation_is_visible_and_cannot_publish(self):
        self.request('/capture', data={'url': 'https://example.com/missing'})
        process_next(self.database, lambda _: {'title': 'Uncertain report', 'publisher': 'Lab', 'text': 'A retained excerpt.'},
                     lambda _: {'brief_summary': 'Uncertain', 'detailed_summary': 'Uncertain details',
                                'takeaways': [], 'claims': [{'text': 'An unsupported claim', 'passage_id': 99}],
                                'topic': 'Planning'})
        proposal = self.read('/proposals/1')
        self.assertIn('Missing retained passage', proposal)
        self.assertIn('Unsupported: passage missing', self.read('/items/1'))
        self.assertEqual(self.request('/proposals/1/review', data={'decision': 'accept', 'acknowledge': 'yes'})[0], 400)
        self.assertIsNone(self.read('/pages/1'))
        self.assertEqual(self.request('/proposals/1/review', data={'decision': 'defer'})[0], 200)
        self.assertIn('Reviewed example: defer', self.read('/proposals/1'))
        self.assertIn('name="decision"', self.read('/proposals/1'))

    def test_knowledge_page_versions_keep_exact_citations_and_paper_hierarchy(self):
        self.request('/capture', data={'url': 'https://example.com/paper'})
        self.analyze()
        self.request('/proposals/1/review', data={'decision': 'accept'})
        self.request('/capture', data={'url': 'https://example.com/second'})
        self.analyze('A second paper', 'Another planner retains evidence.')
        self.request('/proposals/2/review', data={'decision': 'correct', 'topic': 'Planning',
                     'body': 'My own interpretation.', 'acknowledge': 'yes'})
        self.stop_server()
        self.start_server()
        current = self.read('/pages/1')
        self.assertIn('class="hr-paper"', current)
        for value in ['My own interpretation.', '/sources/1#passage-1', '/sources/2#passage-2',
                      '/pages/1/versions/1', 'Semantic support has not been verified']:
            self.assertIn(value, current)
        prior = self.read('/pages/1/versions/1')
        self.assertIn('The planner retains evidence.', prior)
        self.assertNotIn('My own interpretation.', prior)
        self.assertNotIn('/sources/2#passage-2', prior)
        self.assertIsNone(self.read('/pages/1/versions/999'))

    def test_metadata_only_discovery_exposes_real_promotion_and_provenance(self):
        from holocron.discovery import poll_next
        self.request('/sources/register', data={'name': 'Example publisher', 'url': 'https://publisher.example/feed',
                     'terms_url': 'https://publisher.example/terms', 'interval': '3600',
                     'keywords': 'planning', 'approved': 'yes'})
        rss = b'''<rss version="2.0"><channel><title>Publisher</title><item>
        <guid>paper-1</guid><link>https://publisher.example/paper</link><title>Planning study</title>
        <description>A retained abstract.</description><author>Ada</author></item></channel></rss>'''
        self.assertEqual(poll_next(self.database, lambda *_: (200, {}, rss)), 'polled')
        item = self.read('/items/1')
        for value in ['Planning study', 'A retained abstract.', 'Ada', 'paper-1', 'Metadata only',
                      'action="/items/1/promote"', 'Promote for analysis']:
            self.assertIn(value, item)
        self.assertEqual(self.request('/items/1/promote', data={})[0], 200)
        self.assertIn('Waiting for analysis', self.read('/items/1'))
        self.assertIn('Publisher feed: Example publisher', self.read('/items/1'))

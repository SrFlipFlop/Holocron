"""Private browser retrieval followed by durable page and evidence read-back."""
import re
import unittest
import test_review
from holocron.worker import process_next


class RetrievalFlowTest(unittest.TestCase):
    setUp = test_review.ReviewFlowTest.setUp
    tearDown = test_review.ReviewFlowTest.tearDown
    start_server = test_review.ReviewFlowTest.start_server
    stop_server = test_review.ReviewFlowTest.stop_server
    request = test_review.ReviewFlowTest.request
    propose = test_review.ReviewFlowTest.propose

    def test_find_published_page_by_topic_and_source_title_and_read_retained_evidence(self):
        self.propose()
        self.assertEqual(self.request('/search?q=Security', password=None)[0], 401)
        self.assertNotIn('/pages/1', self.request('/search?q=Security')[1])
        self.request('/proposals/1/review', data={'decision': 'accept'})
        self.request('/items/1/refresh', data={})
        process_next(self.database, lambda _: {
            'title': 'Renamed bulletin', 'publisher': 'Example', 'text': 'Version 1.5 is unaffected.'},
            lambda _: {'brief_summary': 'Range clarified.', 'detailed_summary': 'Version 1.5 is unaffected.',
                       'takeaways': [], 'claims': [{'text': 'Version 1.5 is unaffected.', 'passage_id': 1}],
                       'topic': 'Security', 'page_change': 'Version 1.5 is unaffected.'})
        self.request('/proposals/2/review', data={
            'decision': 'correct', 'body': 'Owner correction: investigate before applying.',
            'acknowledge': 'yes'})
        self.stop_server()
        self.start_server()
        for query in ('security', 'advisory', 'Renamed%20bulletin'):
            status, results, _ = self.request('/search?q=' + query)
            self.assertEqual(status, 200)
            self.assertEqual(results.count('href="/pages/1"'), 1)
            self.assertIn('Security', results)
        page = self.request('/pages/1')[1]
        self.assertIn('Owner correction: investigate', page)
        source_path = re.search(r'href="(/sources/1#passage-\d+)"', page).group(1)
        source = self.request(source_path)[1]
        self.assertIn('Advisory', source)
        self.assertIn('Versions 1.0–1.4 are affected.', source)
        self.assertIn('href="/items/1"', source)
        prior = self.request('/pages/1/versions/1')[1]
        self.assertIn('Versions 1.0–1.4', prior)
        self.assertNotIn('Owner correction: investigate', prior)
        self.assertIn('No published pages found', self.request('/search?q=unrelated')[1])

    def test_header_and_legacy_search_find_reviewed_body_and_notes_in_workspace(self):
        self.propose()
        self.request('/capture', data={'url': 'https://example.com/advisory', 'note': 'Private needle'})
        self.request('/proposals/1/review', data={'decision': 'correct',
                     'body': 'Owner body needle', 'acknowledge': 'yes'})
        self.assertIn('action="/library" role="search"', self.request('/')[1])
        for route in ('/library', '/search'):
            for query in ('Owner+body+needle', 'Private+needle'):
                document = self.request(route + '?q=' + query)[1]
                self.assertIn('Your library', document)
                self.assertIn('href="/pages/1"', document)
                self.assertIn('href="/library" aria-current="page"', document)
        for route, active in (('/sources', '/sources'), ('/sources/1', '/sources'), ('/backlog', '/backlog')):
            document = self.request(route)[1]
            self.assertIn(f'href="{active}" aria-current="page"', document)
            self.assertNotIn('href="/">Inbox', document)
            self.assertNotIn('href="/">← Inbox', document)

    def test_owner_contribution_without_citations_is_visibly_insufficient_after_restart(self):
        self.propose(claim='Versions 1.0–1.5 are affected.')
        self.request('/proposals/1/review', data={
            'decision': 'correct', 'body': 'Owner note: investigate the affected range.',
            'claim_0': '', 'acknowledge': 'yes'})
        self.stop_server()
        self.start_server()
        page = self.request('/pages/1')[1]
        self.assertIn('Insufficient evidence', page)
        self.assertIn('No retained citations', page)
        self.assertIn('Owner note: investigate', page)
        self.assertNotIn('Source version #', page)

    def test_cited_page_explains_the_limit_of_mechanical_evidence(self):
        self.propose()
        self.request('/proposals/1/review', data={'decision': 'accept'})
        page = self.request('/pages/1')[1]
        self.assertIn('Semantic support has not been verified', page)
        self.assertIn('Retained citations', page)

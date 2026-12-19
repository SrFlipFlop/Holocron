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
        self.assertEqual(self.request('/proposals/1/review', data={'decision': 'accept'})[0], 400)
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

    def test_defer_reject_and_revised_source_preserve_decisions_and_evidence(self):
        self.propose()
        self.request('/proposals/1/review', data={'decision': 'accept'})
        published = self.request('/pages/1')[1]
        self.request('/items/1/refresh', data={})
        process_next(self.database, lambda _: {'title': 'Revised advisory', 'publisher': 'Example',
                     'text': 'Versions 1.0–1.5 are affected.'}, lambda _: {
                         'brief_summary': 'Revised range', 'detailed_summary': 'Range expanded.', 'takeaways': [],
                         'claims': [{'text': 'Versions 1.0–1.5 are affected.', 'passage_id': 1}],
                         'topic': 'Security', 'page_change': 'Versions 1.0–1.5 are affected.'})
        self.assertIn('Revised source', self.request('/proposals/2')[1])
        self.assertEqual(self.request('/proposals/2/review', data={'decision': 'defer'})[0], 200)
        self.assertEqual(self.request('/pages/1')[1], published)
        self.assertEqual(self.request('/proposals/2/review', data={'decision': 'reject'})[0], 200)
        self.stop_server()
        self.start_server()
        import re
        self.assertEqual(
            re.sub(r'name="csrf_token" value="[^"]+"', 'name="csrf_token" value="TOKEN"', self.request('/pages/1')[1]),
            re.sub(r'name="csrf_token" value="[^"]+"', 'name="csrf_token" value="TOKEN"', published),
        )
        audit = self.request('/proposals/2')[1]
        self.assertIn('Reviewed example: defer', audit)
        self.assertIn('Reviewed example: reject', audit)
        self.assertIn('Versions 1.0–1.4', self.request('/sources/1')[1])
        self.assertIn('Versions 1.0–1.5', self.request('/sources/2')[1])
        self.request('/items/1/refresh', data={})
        process_next(self.database, lambda _: {'title': 'Revised advisory', 'publisher': 'Example',
                     'text': 'Versions 1.0–1.5 are affected.'}, lambda _: {
                         'brief_summary': 'Revised range', 'detailed_summary': 'Range expanded.', 'takeaways': [],
                         'claims': [], 'topic': 'Security'})
        self.assertEqual(self.request('/proposals/3')[0], 404)

    def test_missing_and_mismatched_passages_need_correction_and_preserve_human_edits(self):
        self.propose(claim='Versions 1.0–1.5 are affected.')
        self.assertIn('mismatched passage', self.request('/proposals/1')[1])
        self.assertEqual(self.request('/proposals/1/review', data={'decision': 'accept'})[0], 400)
        self.assertEqual(self.request('/proposals/1/review', data={
            'decision': 'correct', 'topic': 'Security', 'body': 'Owner: affected through 1.4.',
            'claim_0': 'Versions 1.0–1.4 are affected.', 'acknowledge': 'yes'})[0], 200)
        corrected = self.request('/pages/1')[1]
        self.assertNotIn('Versions 1.0–1.5', corrected)
        self.assertIn('Versions 1.0–1.4', corrected)
        self.propose('https://other.example/new', 'Version 1.5 is affected.')
        proposal = self.request('/proposals/2')[1]
        self.assertIn('conflicting claims', proposal)
        self.assertIn('Threatened human edits', proposal)
        self.assertEqual(self.request('/proposals/2/review', data={'decision': 'accept'})[0], 400)
        self.request('/proposals/2/review', data={'decision': 'accept', 'acknowledge': 'yes'})
        self.assertIn('Owner: affected through 1.4.', self.request('/pages/1')[1])
        self.request('/capture', data={'url': 'https://example.com/missing'})
        process_next(self.database, lambda _: {'title': 'Missing', 'publisher': 'Example', 'text': 'Retained evidence.'},
                     lambda _: {'brief_summary': 'Missing', 'detailed_summary': 'Missing evidence.', 'takeaways': [],
                                'claims': [{'text': 'Unverifiable', 'passage_id': 99}], 'topic': 'Security'})
        self.assertIn('Missing passage', self.request('/proposals/3')[1])
        self.assertEqual(self.request('/proposals/3/review', data={'decision': 'accept', 'acknowledge': 'yes'})[0], 400)
        self.assertEqual(self.request('/proposals/3/review', data={
            'decision': 'correct', 'body': 'Owner note: no supported change.', 'claim_0': '', 'acknowledge': 'yes'})[0], 200)
        self.stop_server()
        self.start_server()
        self.assertNotIn('Unverifiable', self.request('/pages/1')[1])
        self.assertIn('Unverifiable', self.request('/proposals/3')[1])

    def test_uncited_model_text_cannot_publish_or_survive_omitted_claim(self):
        self.request('/capture', data={'url': 'https://example.com/uncited'})
        process_next(self.database, lambda _: {'title': 'Report', 'publisher': 'Example', 'text': 'Retained text.'},
                     lambda _: {'brief_summary': 'Summary', 'detailed_summary': 'Detailed', 'takeaways': [],
                                'claims': [], 'topic': 'Security', 'page_change': 'Uncited model assertion.'})
        self.assertEqual(self.request('/proposals/1/review', data={'decision': 'accept', 'acknowledge': 'yes'})[0], 400)
        self.assertEqual(self.request('/pages/1')[0], 404)
        self.assertEqual(self.request('/proposals/1/review', data={'decision': 'correct',
                         'body': 'My own observation.', 'acknowledge': 'yes'})[0], 200)
        self.propose('https://example.com/missing', claim='Unverifiable model assertion.')
        self.assertEqual(self.request('/proposals/2/review', data={'decision': 'correct',
                         'claim_0': '', 'acknowledge': 'yes'})[0], 400)
        self.assertEqual(self.request('/proposals/2/review', data={'decision': 'correct',
                         'claim_0': '', 'body': 'An explicit personal note.', 'acknowledge': 'yes'})[0], 200)
        self.stop_server()
        self.start_server()
        published = self.request('/pages/1')[1]
        self.assertNotIn('Uncited model assertion.', published)
        self.assertNotIn('Unverifiable model assertion.', published)
        self.assertIn('Owner contribution', published)
        self.assertIn('An explicit personal note.', published)

    def test_returning_source_content_is_a_new_reviewable_revision(self):
        def analyze(payload):
            text = payload['passages'][0]['text']
            return {'brief_summary': text, 'detailed_summary': 'Details: ' + text, 'takeaways': [],
                    'claims': [{'text': text, 'passage_id': 1}], 'topic': 'Security', 'page_change': text}
        self.propose(text='Original advisory A.')
        self.request('/proposals/1/review', data={'decision': 'accept'})
        for text in ['Revised advisory B.', 'Original advisory A.']:
            self.request('/items/1/refresh', data={})
            self.assertEqual(process_next(self.database, lambda _, text=text: {
                'title': 'Advisory', 'publisher': 'Example', 'text': text}, analyze), 'proposed')
        self.stop_server()
        self.start_server()
        latest = self.request('/items/1')[1]
        self.assertIn('Retained source version #3', latest)
        self.assertIn('Details: Original advisory A.', latest)
        self.assertEqual(self.request('/proposals/3/review', data={'decision': 'accept', 'acknowledge': 'yes'})[0], 200)
        self.assertIn('Revised advisory B.', self.request('/sources/2')[1])
        self.assertIn('Original advisory A.', self.request('/sources/1')[1])
        self.request('/items/1/refresh', data={})
        process_next(self.database, lambda _: {'title': 'Advisory', 'publisher': 'Example',
                     'text': 'Original advisory A.'}, analyze)
        self.assertEqual(self.request('/proposals/4')[0], 404)

    def test_old_proposal_opens_its_own_summaries_and_takeaways_after_revision(self):
        def analyze(payload):
            text = payload['passages'][0]['text']
            return {'brief_summary': 'Brief ' + text, 'detailed_summary': 'Detailed ' + text,
                    'takeaways': [{'kind': 'interpretation', 'text': 'Takeaway ' + text}],
                    'claims': [{'text': text, 'passage_id': 1}], 'topic': 'Security'}
        self.request('/capture', data={'url': 'https://example.com/history'})
        for text in ['Earlier source', 'Latest source']:
            if text == 'Latest source':
                self.request('/items/1/refresh', data={})
            process_next(self.database, lambda _, text=text: {'title': text, 'publisher': 'Example', 'text': text}, analyze)
        self.stop_server()
        self.start_server()
        self.assertIn('href="/analyses/1"', self.request('/proposals/1')[1])
        old = self.request('/analyses/1')[1]
        for text in ['Brief Earlier source', 'Detailed Earlier source', 'Takeaway Earlier source', '/sources/1']:
            self.assertIn(text, old)
        self.assertNotIn('Latest source', old)
        self.assertIn('Brief Latest source', self.request('/items/1')[1])
        self.assertEqual(self.request('/analyses/999')[0], 404)

    def test_unchanged_html_refresh_skips_inference_and_preserves_review_and_provider(self):
        from holocron.worker import ProviderPause
        self.propose(text='Versions 1.0–1.4 are affected.')
        self.assertEqual(self.request('/proposals/1/review', data={'decision': 'accept'})[0], 200)
        published = self.request('/pages/1')[1]
        self.assertEqual(self.request('/items/1/refresh', data={})[0], 200)
        def fail_if_called(_):
            raise ProviderPause('Usage limit reached')
        self.assertEqual(process_next(self.database, lambda _: {
            'title': 'Advisory', 'publisher': 'Example', 'text': 'Versions 1.0–1.4 are affected.'
        }, fail_if_called), 'proposed')
        self.assertEqual(process_next(self.database, lambda _: self.fail('Should be idle'), fail_if_called), 'idle')
        self.stop_server()
        self.start_server()
        backlog = self.request('/backlog')[1]
        self.assertNotIn('Provider pause', backlog)
        self.assertIn('State: proposed', backlog)
        self.assertIn('Lease: none', backlog)
        self.assertIn('Pause reason: Completed · Lease: none', backlog)
        item = self.request('/items/1')[1]
        self.assertIn('Versions 1.0–1.4 are affected.', item)
        self.assertNotIn('Worker issue:', item)
        self.assertIn('Status: accept', self.request('/proposals/1')[1])
        self.assertEqual(self.request('/proposals/2')[0], 404)
        import re
        self.assertEqual(
            re.sub(r'name="csrf_token" value="[^"]+"', 'name="csrf_token" value="TOKEN"', self.request('/pages/1')[1]),
            re.sub(r'name="csrf_token" value="[^"]+"', 'name="csrf_token" value="TOKEN"', published),
        )
        # Legitimate revised source still triggers inference and creates a new proposal.
        self.assertEqual(self.request('/items/1/refresh', data={})[0], 200)
        self.assertEqual(process_next(self.database, lambda _: {
            'title': 'Advisory', 'publisher': 'Example', 'text': 'Versions 1.0–1.5 are affected.'
        }, lambda _: {'brief_summary': 'Revised', 'detailed_summary': 'Revised details.', 'takeaways': [],
                      'claims': [{'text': 'Versions 1.0–1.5 are affected.', 'passage_id': 1}],
                      'topic': 'Security', 'page_change': 'Versions 1.0–1.5 are affected.'}), 'proposed')
        self.assertIn('Revised source', self.request('/proposals/2')[1])

    def test_unchanged_kev_and_arxiv_refresh_skip_inference_without_pausing_provider(self):
        import json
        from datetime import datetime, timezone
        from holocron import arxiv, kev
        from holocron.worker import ProviderPause
        now = datetime.now(timezone.utc)
        catalog = json.dumps({'catalogVersion': '2026.12.10', 'dateReleased': '2026-12-10T00:00:00Z', 'count': 1,
            'vulnerabilities': [{'cveID': 'CVE-2026-1234', 'vendorProject': 'Example', 'product': 'Widget',
                'vulnerabilityName': 'Widget exploit', 'dateAdded': '2026-12-09',
                'shortDescription': 'Known exploitation of Widget.', 'requiredAction': 'Apply patch.',
                'dueDate': '2026-12-30', 'notes': 'https://example.com/advisory'}]}).encode()
        self.assertEqual(self.request('/sources/kev/register', data={'approved': 'yes'})[0], 200)
        self.assertEqual(kev.poll_next(self.database, lambda *_: (200, {}, catalog)), 'polled')
        self.assertEqual(self.request('/items/1/promote', data={})[0], 200)
        self.assertEqual(process_next(self.database, fetcher=lambda _: self.fail('Use retained KEV'), analyzer=lambda _: {
            'brief_summary': 'KEV brief', 'detailed_summary': 'KEV details', 'takeaways': [],
            'claims': [{'text': 'Known exploitation of Widget.', 'passage_id': 1}],
            'topic': 'Widget security', 'page_change': 'Known exploitation of Widget.'}), 'proposed')
        self.assertEqual(self.request('/proposals/1/review', data={'decision': 'accept'})[0], 200)
        self.assertEqual(self.request('/items/1/refresh', data={})[0], 200)
        def fail_if_called(_):
            raise ProviderPause('Should not call analyzer on unchanged retained evidence')
        self.assertEqual(process_next(self.database, fetcher=lambda _: self.fail('Use retained KEV'), analyzer=fail_if_called), 'proposed')
        self.assertEqual(process_next(self.database, fetcher=lambda _: self.fail('Should be idle'), analyzer=fail_if_called), 'idle')
        feed = (b'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/elements/1.1/">'
                b'<entry><id>oai:arXiv.org:2612.01234v1</id><title>Planning paper v1</title>'
                b'<link href="https://arxiv.org/abs/2612.01234" rel="alternate"/>'
                b'<summary>arXiv:2612.01234v1 Announce Type: new Abstract: A model improves planning.</summary>'
                b'<dc:creator>Ada</dc:creator><published>2026-12-10T00:00:00Z</published></entry></feed>')
        self.assertEqual(self.request('/sources/arxiv', data={'subject': 'cs.AI', 'approved': 'yes'})[0], 200)
        self.assertEqual(arxiv.poll_next(self.database, lambda *_: (200, {}, feed)), 'polled')
        self.assertEqual(self.request('/items/2/promote', data={})[0], 200)
        self.assertEqual(process_next(self.database, fetcher=lambda _: self.fail('Use retained arXiv'), analyzer=lambda _: {
            'brief_summary': 'Paper brief', 'detailed_summary': 'Paper details', 'takeaways': [],
            'claims': [{'text': 'A model improves planning.', 'passage_id': 1}],
            'topic': 'Planning', 'page_change': 'A model improves planning.'}), 'proposed')
        self.assertEqual(self.request('/proposals/2/review', data={'decision': 'accept'})[0], 200)
        self.assertEqual(self.request('/items/2/refresh', data={})[0], 200)
        self.assertEqual(process_next(self.database, fetcher=lambda _: self.fail('Use retained arXiv'), analyzer=fail_if_called), 'proposed')
        self.assertEqual(process_next(self.database, fetcher=lambda _: self.fail('Should be idle'), analyzer=fail_if_called), 'idle')
        self.stop_server()
        self.start_server()
        self.assertNotIn('Provider pause', self.request('/backlog')[1])
        self.assertIn('Status: accept', self.request('/proposals/1')[1])
        self.assertIn('Status: accept', self.request('/proposals/2')[1])
        self.assertEqual(self.request('/proposals/3')[0], 404)

    def test_owner_can_clear_optional_body_when_corrected_cited_claims_remain(self):
        self.propose(claim='Versions 1.0–1.5 are affected.')
        # Findings acknowledgment is still required.
        self.assertEqual(self.request('/proposals/1/review', data={
            'decision': 'correct', 'topic': 'Security', 'body': '',
            'claim_0': 'Versions 1.0–1.4 are affected.'})[0], 400)
        # Empty publication (no claims and no owner prose) is still blocked.
        self.assertEqual(self.request('/proposals/1/review', data={
            'decision': 'correct', 'topic': 'Security', 'body': '',
            'claim_0': '', 'acknowledge': 'yes'})[0], 400)
        # Clearing optional uncited body succeeds when corrected retained claims remain.
        self.assertEqual(self.request('/proposals/1/review', data={
            'decision': 'correct', 'topic': 'Security', 'body': '',
            'claim_0': 'Versions 1.0–1.4 are affected.', 'acknowledge': 'yes'})[0], 200)
        self.stop_server()
        self.start_server()
        page = self.request('/pages/1')[1]
        self.assertIn('Versions 1.0–1.4 are affected.', page)
        self.assertIn('/sources/1#passage-1', page)
        self.assertNotIn('Versions 1.0–1.5', page)
        self.assertNotIn('Owner contribution (uncited)', page)
        audit = self.request('/proposals/1')[1]
        self.assertIn('Reviewed example: correct', audit)
        self.assertIn('Versions 1.0–1.4 are affected.', audit)
        # Missing citation with empty body remains blocked.
        self.request('/capture', data={'url': 'https://example.com/missing-empty-body'})
        process_next(self.database, lambda _: {'title': 'Missing', 'publisher': 'Example', 'text': 'Retained evidence.'},
                     lambda _: {'brief_summary': 'Missing', 'detailed_summary': 'Missing evidence.', 'takeaways': [],
                                'claims': [{'text': 'Unsupported claim', 'passage_id': 99}], 'topic': 'Security'})
        self.assertEqual(self.request('/proposals/2/review', data={
            'decision': 'correct', 'topic': 'Security', 'body': '',
            'claim_0': 'Edited unsupported claim', 'acknowledge': 'yes'})[0], 400)

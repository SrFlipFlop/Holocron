"""KEV owner actions, scheduled worker, and durable read-back."""
import json
from datetime import datetime, timedelta, timezone
from test_capture import CaptureFlowTest


class KevFlowTest(CaptureFlowTest):
    def catalog(self, action='Apply patch.', version='2026.12.10'):
        return json.dumps({'catalogVersion': version, 'dateReleased': '2026-12-10T00:00:00Z', 'count': 1,
            'vulnerabilities': [{'cveID': 'CVE-2026-1234', 'vendorProject': 'Example', 'product': 'Widget',
                'vulnerabilityName': 'Widget exploit', 'dateAdded': '2026-12-09',
                'shortDescription': 'Known exploitation of Widget.', 'requiredAction': action,
                'dueDate': '2026-12-30', 'notes': 'https://example.com/advisory'}]}).encode()

    def test_revision_diff_retains_evidence_and_selected_change_reaches_review(self):
        from holocron.kev import poll_next
        from holocron.worker import process_next
        self.assertEqual(self.request('/sources/kev/register', data={'approved': 'yes'})[0], 200)
        now = datetime.now(timezone.utc)
        self.assertEqual(poll_next(self.database, lambda *_: (200, {'ETag': 'first'}, self.catalog()), now=now), 'polled')
        self.assertIn('CVE-2026-1234', self.request('/')[1])
        self.assertIn('0 waiting jobs', self.request('/')[1])
        self.assertEqual(poll_next(self.database, lambda *_: (200, {}, self.catalog(version='next')), now=now+timedelta(days=1)), 'polled')
        self.assertEqual(self.request('/items/2')[0], 404)
        self.assertEqual(poll_next(self.database, lambda *_: (200, {}, self.catalog('Isolate Widget.', 'changed')), now=now+timedelta(days=2)), 'polled')
        self.stop_server()
        self.start_server()
        old = self.request('/kev/revisions/1')[1]
        new = self.request('/items/1')[1]
        self.assertIn('Apply patch.', old)
        self.assertIn('2026.12.10', old)
        self.assertIn('Isolate Widget.', new)
        self.assertIn('Changed KEV record', new)
        self.assertIn('/kev/revisions/1', new)
        self.assertIn('known-exploited-vulnerabilities-catalog', new)
        self.assertEqual(self.request('/items/1/promote', data={})[0], 200)
        def analyze(payload):
            self.assertIn('Isolate Widget.', str(payload))
            self.assertIn('CVE-2026-1234', str(payload))
            return {'brief_summary': 'CISA reports exploitation.', 'detailed_summary': 'Isolate Widget.',
                'takeaways': [], 'claims': [{'text': 'CISA requires isolation.', 'passage_id': 1}],
                'topic': 'Widget security', 'page_change': 'CISA requires isolation.'}
        self.assertEqual(process_next(self.database, fetcher=lambda _: self.fail('Use retained record'), analyzer=analyze), 'proposed')
        self.assertEqual(self.request('/proposals/1/review', data={'decision': 'accept', 'acknowledge': 'yes'})[0], 200)
        self.stop_server()
        self.start_server()
        self.assertIn('CISA requires isolation.', self.request('/pages/1')[1])
        self.assertIn('Isolate Widget.', self.request('/items/1')[1])

    def test_errors_are_bounded_and_do_not_erase_last_valid_revision(self):
        from holocron.kev import poll_next
        self.request('/sources/kev/register', data={'approved': 'yes'})
        now = datetime.now(timezone.utc)
        poll_next(self.database, lambda *_: (200, {'ETag': 'valid'}, self.catalog()), now=now)
        self.assertEqual(poll_next(self.database, lambda *_: self.fail('Respect daily interval'), now=now+timedelta(hours=1)), 'idle')
        self.assertEqual(poll_next(self.database, lambda *_: (429, {'Retry-After': '172800'}, b''), now=now+timedelta(days=1)), 'retry scheduled')
        self.stop_server()
        self.start_server()
        self.assertIn('429', self.request('/sources')[1])
        self.assertEqual(poll_next(self.database, lambda *_: self.fail('Respect server backoff'), now=now+timedelta(days=2)), 'idle')
        malformed = self.catalog().replace(b'"count": 1', b'"count": 2')
        self.assertEqual(poll_next(self.database, lambda *_: (200, {}, malformed), now=now+timedelta(days=3)), 'retry scheduled')
        self.assertIn('Apply patch.', self.request('/kev/revisions/1')[1])
        self.assertEqual(self.request('/kev/revisions/2')[0], 404)
        def recover(url, headers):
            self.assertEqual(headers['If-None-Match'], 'valid')
            return 304, {}, b''
        self.assertEqual(poll_next(self.database, recover, now=now+timedelta(days=4)), 'not modified')
        self.assertIn('Error: none', self.request('/sources')[1])
        self.assertIn('0 waiting jobs', self.request('/')[1])

    def test_owner_can_promote_a_later_revision_after_reviewing_the_first(self):
        from holocron.kev import poll_next
        from holocron.worker import process_next
        self.request('/sources/kev/register', data={'approved': 'yes'})
        now = datetime.now(timezone.utc)
        poll_next(self.database, lambda *_: (200, {}, self.catalog()), now=now)
        def analyze(_):
            return {'brief_summary': 'CISA update', 'detailed_summary': 'CISA update', 'takeaways': [],
                    'claims': [{'text': 'CISA update', 'passage_id': 1}], 'topic': 'Widget', 'page_change': 'CISA update'}
        self.request('/items/1/promote', data={})
        self.assertEqual(process_next(self.database, analyzer=analyze), 'proposed')
        poll_next(self.database, lambda *_: (200, {}, self.catalog('Isolate Widget.', 'changed')), now=now+timedelta(days=1))
        self.request('/items/1/promote', data={})
        self.assertIn('1 waiting job', self.request('/')[1])
        self.assertEqual(process_next(self.database, fetcher=lambda _: self.fail('Keep KEV record'), analyzer=analyze), 'proposed')
        item = self.request('/items/1')[1]
        self.assertIn('Review proposal #1', item)
        self.assertIn('Review proposal #2', item)
        self.request('/items/1/refresh', data={})
        self.assertEqual(process_next(self.database, fetcher=lambda _: self.fail('Refresh must preserve structured record'), analyzer=analyze), 'proposed')
        self.assertNotIn('Review proposal #3', self.request('/items/1')[1])

    def test_return_to_an_earlier_record_is_a_visible_revision(self):
        from holocron.kev import poll_next
        self.request('/sources/kev/register', data={'approved': 'yes'})
        now = datetime.now(timezone.utc)
        for day, action in enumerate(('Apply patch.', 'Isolate Widget.', 'Apply patch.')):
            self.assertEqual(poll_next(self.database, lambda *_, action=action, day=day: (200, {}, self.catalog(action, str(day))), now=now+timedelta(days=day)), 'polled')
        self.assertIn('Catalog 2', self.request('/kev/revisions/3')[1])
        current = self.request('/items/1')[1]
        self.assertIn('Apply patch.', current)
        self.assertIn('/kev/revisions/3', current)

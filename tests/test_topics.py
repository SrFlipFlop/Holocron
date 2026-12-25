"""Owner grouping through the private app and source worker."""
import re
import unittest

import test_capture
from holocron.worker import process_next


class TopicTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def analyze(self, title, topic='Security', refresh=False):
        if refresh:
            self.request('/items/1/refresh', data={})
        else:
            self.request('/capture', data={'url': 'https://example.com/' + title})
        text = title + ' describes a verified change.'
        process_next(self.database, lambda _: dict(title=title, publisher='Lab', text=text),
                     lambda _: dict(brief_summary=text, detailed_summary=text, takeaways=[],
                                    claims=[dict(text=text, passage_id=1)], topic=topic))

    def preview(self, **fields):
        status, body, _ = self.request('/topics/change', data=fields)
        self.assertEqual(status, 200)
        self.assertIn('Preview', body)
        fields['confirm'] = re.search(r'name="confirm" value="([^"]+)"', body)[1]
        return fields

    def test_move_survives_refresh_without_rewriting_evidence(self):
        self.analyze('Alpha')
        self.request('/proposals/1/review', data={'decision': 'accept'})
        original = test_capture.published_content(self.request, 1)
        self.analyze('Beta')
        def group():
            return self.request('/topics?name=Security')[1]
        for item in (1, 2):
            self.assertIn(f'href="/items/{item}"', group())
        fields = self.preview(action='move', source='Security', target='Testing', item='1')
        self.assertIn('href="/items/1"', group())
        self.assertEqual(self.request('/topics/change', data=fields, password=None)[0], 401)
        self.assertEqual(self.request('/topics/change', data=fields, csrf=False)[0], 403)
        self.assertEqual(self.request('/topics/change', data=fields)[0], 200)
        self.stop_server()
        self.start_server()
        self.analyze('Revised', refresh=True)
        self.assertNotIn('href="/items/1"', group())
        self.assertIn('href="/items/2"', group())
        self.assertIn('Revised', self.request('/?topic=Testing')[1])
        self.assertIn('/sources/1#passage-1', self.request('/topics?name=Testing')[1])
        self.assertEqual(original, test_capture.published_content(self.request, 1))

    def test_rename_merge_and_stale_preview(self):
        self.analyze('Alpha')
        self.request('/proposals/1/review', data={'decision': 'accept'})
        self.analyze('Beta', 'Testing')
        change = '/topics/change'
        for action, target in [('rename', 'testing'), ('merge', 'Missing'), ('move', 'testing')]:
            data = dict(action=action, source='Security', target=target)
            if action == 'move':
                data['item'] = '1'
            self.assertEqual(self.request(change, data=data)[0], 400)
        rename = self.preview(action='rename', source='Security', target='Safety')
        self.assertEqual(self.request(change, data=rename)[0], 200)
        self.assertIn('href="/pages/1"', self.request('/topics?name=Safety')[1])
        results = self.request('/library?q=Safety')[1]
        self.assertIn('href="/items/1"', results)
        self.assertIn('href="/pages/1">Security</a>', results)
        merge = dict(action='merge', source='Safety', target='Testing')
        stale = self.preview(**merge)
        self.analyze('Gamma', 'Security')
        self.assertEqual(self.request(change, data=stale)[0], 400)
        self.assertEqual(self.request(change, data=self.preview(**merge))[0], 200)
        self.stop_server()
        self.start_server()
        self.analyze('Revised', 'Other', refresh=True)
        body = self.request('/topics?name=Testing')[1]
        for item in (1, 2, 3):
            self.assertIn(f'href="/items/{item}"', body)
        self.assertIn('href="/pages/1"', body)
        self.assertNotIn('href="/items/1"', self.request('/topics?name=Other')[1])
        self.assertIn('3 source items', self.request('/topics')[1])

    def test_preview_identifies_other_memberships_that_will_be_removed(self):
        self.analyze('Alpha')
        self.analyze('Revised', 'Secondary', refresh=True)
        for action in ('move', 'rename'):
            fields = dict(action=action, source='Security', target='Testing')
            if action == 'move':
                fields['item'] = '1'
            body = self.request('/topics/change', data=fields)[1]
            self.assertIn('Also removes item #1 from Secondary', body)

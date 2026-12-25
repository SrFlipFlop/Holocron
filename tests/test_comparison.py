"""Cross-source comparisons through the worker and private topic reader."""
import unittest

import test_capture
from holocron.worker import process_next


class ComparisonTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request
    route = '/topics?name=Latency'

    def compile(self, *findings):
        for index, finding in enumerate(findings, 1):
            self.request('/capture', data={'url': f'https://example.com/{index}'})
            text = f'Study {index} reports {finding}'
            source = dict(title=f'Study {index}', publisher='Lab', text=text,
                          coverage='abstract-only' if index == 2 else 'full')
            process_next(self.database, lambda _: source,
                         lambda _: dict(brief_summary=text, detailed_summary=text, takeaways=[],
                                        claims=[dict(text=text, passage_id=1)], topic='Latency'))
        fields = dict(topic='Latency')
        self.assertEqual(self.request('/topics/compile', data=fields, csrf=False)[0], 403)
        self.assertEqual(self.request('/topics/compile', data=fields)[0], 200)

        def draft(payload):
            return dict(claims=[dict(text=p['text'].split(' reports ')[1], passage_id=p['id'])
                                for p in payload['passages']])

        self.assertEqual(process_next(self.database, analyzer=draft), 'proposed')
        self.stop_server()
        self.start_server()
        self.assertEqual(self.request(self.route, password=None)[0], 401)
        return self.request(self.route)[1].split('Generated draft · unpublished')[1].split('</section>')[0]

    def test_agreement_keeps_both_passages_and_coverage(self):
        body = self.compile('Caching reduces latency.', 'Caching reduces latency.')
        self.assertEqual(body.count('Caching reduces latency.'), 1)
        self.assertIn('Agreement', body)
        self.assertIn('abstract-only', body)
        for n in (1, 2):
            self.assertIn(f'/sources/{n}#passage-{n}', body)
            self.assertIn(f'id="passage-{n}">Study {n} reports', self.request(f'/sources/{n}')[1])

    def test_only_explicit_opposition_under_matching_conditions_is_conflict(self):
        positive = 'Supports: Caching saves <5 ms | Conditions: warm cache'
        negative = 'Contradicts: Caching saves <5 ms | Conditions: warm cache'
        body = self.compile(positive, negative, negative.replace('warm', 'cold'),
                            positive.replace('warm', 'hot'), positive.replace('warm', 'hot'))
        self.assertIn('Different conditions', body)
        self.assertEqual(body.count('Possible disagreement'), 1)
        self.assertEqual(body.count('Caching saves &lt;5 ms'), 1)
        self.assertEqual(body.count('Agreement under these conditions'), 1)
        warm, cold = body.split('cold cache')
        self.assertRegex(warm, r'Supports.*?/sources/1#passage-1.*?Contradicts.*?/sources/2#passage-2')
        self.assertIn('/sources/3#passage-3', cold)

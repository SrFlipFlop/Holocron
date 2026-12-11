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

    def test_background_acquisition_remains_readable_while_analysis_is_paused(self):
        import time
        from pathlib import Path
        from functools import partial
        from holocron import runtime
        from holocron.worker import fetch_public_source
        from unittest.mock import patch
        source_html = '<title>Paused article</title><p>' + 'Readable before inference. ' * 10 + '</p>'
        credentials = Path(self.directory.name) / 'credentials.json'
        credentials.write_text('{}')
        self.server.credentials = credentials
        self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes'})
        self.request('/capture', data={'url': 'https://example.com/paused'})
        def read_public(url, *_args, **_kwargs):
            return 'User-agent: *\nAllow: /\n' if url.endswith('/robots.txt') else source_html
        def analyze(database, **_kwargs):
            return process_next(database, partial(fetch_public_source, allowed_hosts={'example.com'}),
                lambda payload: {'brief_summary': 'Background explanation.', 'detailed_summary': 'Retained details.',
                    'takeaways': [], 'claims': [], 'topic': 'Background'})
        supervisor = runtime.Supervisor(self.database, credentials, interval=.02, analyzer=analyze)
        def await_text(text):
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                document = self.request('/items/1')[1]
                if text in document:
                    return document
                time.sleep(.02)
            self.fail('Background work did not expose ' + text)
        with patch('holocron.worker._read_public', side_effect=read_public):
            supervisor.start()
            try:
                document = await_text('Retained readable content')
                self.assertIn('Readable before inference.', document)
                self.assertIn('Coverage: full', document)
                self.assertNotIn('Background explanation.', document)
                self.assertIn('Analysis is paused', document)
                self.request('/settings', data={'analysis_enabled': 'yes', 'plan_consent': 'yes'})
                await_text('Background explanation.')
            finally:
                supervisor.stop()
        self.stop_server()
        self.start_server()
        self.assertIn('Background explanation.', self.request('/items/1')[1])

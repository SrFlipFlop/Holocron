"""Explanation preferences through private HTTP, real worker and provider fixtures."""
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_capture
from holocron import worker


class ExplanationDepthFlowTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def enable(self, **fields):
        credentials = Path(self.directory.name) / 'fixture-auth.json'
        credentials.write_text(json.dumps({
            'client_id': 'fixture', 'scopes': ['chatgpt.tokens.use.direct'],
            'access_token': 'fixture-token', 'expires_at': 4102444800,
        }))
        credentials.chmod(0o600)
        self.server.credentials = credentials
        return self.request('/settings', data=dict(
            analysis_enabled='yes', plan_consent='yes', **fields))

    def capture(self):
        self.assertEqual(self.request('/capture/text', data={
            'source_text': 'A complete database is stored in one file. Journals can be temporary.',
            'coverage': 'excerpt', 'note': 'PRIVATE_NOTE_SENTINEL',
        })[0], 200)

    def process(self, inspect_request):
        result = {
            'brief_summary': 'A database uses one file.',
            'detailed_summary': 'This excerpt describes database files and temporary journals.',
            'takeaways': [{'kind': 'claim', 'text': 'A database uses one file.'}],
            'claims': [{'text': 'A database uses one file.', 'passage_id': 1}],
            'topic': 'Database files', 'page_change': 'A database uses one file.',
        }
        events = ''.join('data: ' + json.dumps(event) + '\n\n' for event in [
            {'type': 'response.output_text.delta', 'delta': json.dumps(result)},
            {'type': 'response.completed'},
        ]).encode()

        def provider(request, timeout):
            self.assertEqual(request.full_url, 'https://api.openai.com/v1/responses')
            data = json.loads(request.data)
            self.assertNotIn('PRIVATE_NOTE_SENTINEL', str(data))
            inspect_request(data)
            return io.BytesIO(events)

        with patch('holocron.worker.urllib.request.urlopen', side_effect=provider):
            return worker.process_next(self.database, app_managed=True,
                                       runtime_credentials=self.server.credentials)

    def test_default_fuller_reaches_provider_and_survives_reader_restart(self):
        self.assertIn('<option value="fuller" selected>Fuller', self.request('/settings')[1])
        self.assertEqual(self.enable()[0], 200)
        self.capture()

        def inspect(data):
            prompt = data['input'][0]['content']
            for guidance in ('Fuller', '300–500', '2–4 sentences', '60–100', 'never pad'):
                self.assertIn(guidance, prompt)
            self.assertEqual(data['input'][1]['role'], 'user')
            self.assertTrue(data['text']['format']['strict'])

        self.assertEqual(self.process(inspect), 'proposed')
        self.stop_server()
        self.start_server()
        reader = self.request('/analyses/1')[1]
        self.assertIn('Requested explanation depth: Fuller', reader)
        self.assertIn('This excerpt describes database files', reader)
        self.assertIn('/sources/1#passage-1', reader)

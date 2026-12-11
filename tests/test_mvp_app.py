"""Owner controls remain private, explicit, and durable through the HTTP app."""
import base64
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from holocron.app import create_server


class MVPAppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / 'app.sqlite3'
        self.credentials = Path(self.temp.name) / 'owner-auth.json'
        self.credentials.write_text('{}')
        self.start()

    def start(self):
        self.server = create_server('127.0.0.1', 0, self.database, 'owner-test')
        self.server.credentials = self.credentials
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def stop(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def tearDown(self):
        self.stop()
        self.temp.cleanup()

    def request(self, path, fields=None, authenticated=True, origin=None):
        headers = {}
        if authenticated:
            headers['Authorization'] = 'Basic ' + base64.b64encode(b'owner:owner-test').decode()
        payload = None
        if fields is not None:
            payload = urlencode(fields).encode()
            headers.update({'Content-Type': 'application/x-www-form-urlencoded', 'Origin': origin or self.base})
        try:
            with urlopen(Request(self.base + path, data=payload, headers=headers)) as response:
                return response.status, response.read().decode()
        except HTTPError as error:
            return error.code, error.read().decode()

    def test_analysis_is_explicit_private_and_persists_across_restart(self):
        self.assertEqual(self.request('/settings', authenticated=False)[0], 401)
        self.assertEqual(self.request('/settings')[0], 200)
        fields = {'model': 'gpt-6.2-sol', 'allowed_hosts': 'www.sqlite.org', 'analysis_enabled': 'yes'}
        self.assertEqual(self.request('/settings', fields)[0], 400)
        fields.update(plan_consent='yes', hosts_consent='yes')
        self.assertEqual(self.request('/settings', fields)[0], 200)
        self.stop()
        self.start()
        status, body = self.request('/settings')
        self.assertEqual(status, 200)
        self.assertIn('www.sqlite.org', body)
        self.assertRegex(body, r'name="analysis_enabled"[^>]*checked')
        status, body = self.request('/settings', {'model': 'gpt-6.2-sol', 'allowed_hosts': 'www.sqlite.org'})
        self.assertEqual(status, 200)
        self.assertNotRegex(body, r'name="analysis_enabled"[^>]*checked')

    def test_capture_is_processed_in_background_reviewed_and_read_after_restart(self):
        from holocron.runtime import Supervisor
        from holocron.worker import process_next
        proposed = threading.Event()
        seen = []

        def run_analysis(database, **configuration):
            def analyze(payload):
                seen.append(payload)
                return {'brief_summary': 'A durable source retains its evidence.',
                        'detailed_summary': 'Source records survive a restart and preserve retained evidence.',
                        'takeaways': [{'kind': 'claim', 'text': 'Retain evidence with source records.'}],
                        'claims': [{'text': 'Source records retain evidence.', 'passage_id': 1}],
                        'topic': 'Durable knowledge'}
            outcome = process_next(database, fetcher=lambda url: {
                'title': 'Retaining evidence', 'publisher': 'Example',
                'text': 'Source records retain evidence.'}, analyzer=analyze)
            if outcome == 'proposed':
                proposed.set()
            return outcome

        # Automatic acquisition runs independently of the injected inference runner.
        # Substitute its external source response too, keeping the real worker path.
        from unittest.mock import patch
        source_response = patch('holocron.worker._read_public', side_effect=lambda url, *_a, **_kw:
            'User-agent: *\nAllow: /\n' if url.endswith('/robots.txt') else
            '<title>Retaining evidence</title><p>' + 'Source records retain evidence. ' * 4 + '</p>')
        source_response.start()
        supervisor = Supervisor(self.database, self.credentials, interval=0.2, analyzer=run_analysis, pollers=[])
        supervisor.start()
        try:
            self.request('/capture', {'url': 'https://example.com/evidence', 'note': 'My private idea'})
            self.request('/settings', {'analysis_enabled': 'yes', 'model': 'gpt-6.2-sol',
                                      'allowed_hosts': 'example.com', 'plan_consent': 'yes', 'hosts_consent': 'yes'})
            self.assertTrue(proposed.wait(30), 'The running app did not produce a reviewable proposal')
            self.assertNotIn('My private idea', str(seen))
            status, body = self.request('/items/1')
            self.assertEqual(status, 200)
            self.assertIn('Retaining evidence', body)
            self.assertIn('My private idea', body)
            self.assertIn('Source records retain evidence.', body)
            status, _ = self.request('/proposals/1/review', {'decision': 'accept', 'acknowledge': 'yes'})
            self.assertEqual(status, 200)
            self.assertIn('Durable knowledge', self.request('/topics?name=Durable+knowledge')[1])
        finally:
            supervisor.stop()
            source_response.stop()
        self.stop()
        self.start()
        status, body = self.request('/pages/1')
        self.assertEqual(status, 200)
        self.assertIn('Source records retain evidence.', body)
        self.assertIn('/sources/1#passage-1', body)

    def test_cross_site_cannot_enable_processing(self):
        fields = {'model': 'gpt-6.2-sol', 'allowed_hosts': 'www.sqlite.org',
                  'analysis_enabled': 'yes', 'plan_consent': 'yes', 'hosts_consent': 'yes'}
        self.assertEqual(self.request('/settings', fields, origin='https://attacker.example')[0], 403)
        status, body = self.request('/settings')
        self.assertEqual(status, 200)
        self.assertNotRegex(body, r'name="analysis_enabled"[^>]*checked')


if __name__ == '__main__':
    unittest.main()

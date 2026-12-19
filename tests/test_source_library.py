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
                       'claims': [{'text': 'Evidence is retained.', 'passage_id': 2}], 'topic': 'Topic-only membership'})
        self.stop_server()
        self.start_server()
        document = self.request('/items/1')[1]
        for value in ('Retained readable content', 'Coverage: full',
                      'A retained passage without a generated claim.', 'amber lantern',
                      '/sources/1#passage-2', 'application', 'Private &lt;question&gt;'):
            self.assertIn(value, document)
        for query in ('Planning+experiment', 'amber+lantern', 'Evidence+is+retained.',
                      'Topic-only+membership', 'Private+%3Cquestion%3E'):
            document = self.request('/library?q=' + query)[1]
            self.assertIn('href="/items/1"', document)
            self.assertIn('Source library', document)
            self.assertNotIn('href="/pages/1"', document)
        self.assertIn('href="/items/1"', self.request('/topics?name=Topic-only+membership')[1])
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
        supervisor = runtime.Supervisor(self.database, credentials, interval=.2, analyzer=analyze)
        def await_text(text):
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                document = self.request('/items/1')[1]
                if text in document:
                    return document
                time.sleep(.1)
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

    def test_background_paper_coverage_and_exact_evidence_survive_restart(self):
        import time
        from pathlib import Path
        from functools import partial
        from unittest.mock import patch
        from holocron import runtime
        from holocron.worker import fetch_public_source
        credentials = Path(self.directory.name) / 'credentials.json'
        credentials.write_text('{}')
        self.server.credentials = credentials
        urls = ['https://arxiv.org/html/2612.02442v1', 'https://arxiv.org/abs/2612.02443v1',
                'https://example.com/complete']
        papers = {
            urls[0]: '<title>Large paper</title><p>' + 'Evidence. ' * 5000 + '</p>',
            urls[1]: '<title>Abstract page</title><blockquote class="abstract">Abstract: ' +
                     'Retained abstract evidence. ' * 8 + '</blockquote><p>Unrelated submission footer.</p>',
            urls[2]: '<title>Full article</title>' + ''.join('<p>Paragraph %d.</p>' % n for n in range(90)),
        }
        payloads = []
        def read_public(url, *_args, **_kwargs):
            return 'User-agent: *\nAllow: /\n' if url.endswith('/robots.txt') else papers[url]
        def analyze_payload(payload):
            payloads.append(payload)
            return {'brief_summary': 'Completed source explanation.', 'detailed_summary': 'Only retained source evidence.',
                    'takeaways': [{'kind': 'claim', 'text': 'A statement from retained material.'}],
                    'claims': [{'text': 'Inspect the retained evidence.', 'passage_id': 1}], 'topic': 'Sources'}
        def analyze(database, **_kwargs):
            return process_next(database, partial(fetch_public_source, allowed_hosts={'arxiv.org', 'example.com'}), analyze_payload)
        self.request('/settings', data={'allowed_hosts': 'arxiv.org,example.com', 'hosts_consent': 'yes',
                                       'analysis_enabled': 'yes', 'plan_consent': 'yes'})
        for url in urls:
            self.request('/capture', data={'url': url, 'note': 'PRIVATE-CONTEXT-NEVER-SEND'})
        supervisor = runtime.Supervisor(self.database, credentials, interval=.2, analyzer=analyze)
        with patch('holocron.worker._read_public', side_effect=read_public):
            supervisor.start()
            try:
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    if all('Completed source explanation.' in self.request('/items/' + str(n))[1] for n in (1, 2, 3)):
                        break
                    time.sleep(.1)
                else:
                    self.fail('Background paper analyses did not finish')
            finally:
                supervisor.stop()
        by_url = {payload['url']: payload for payload in payloads}
        self.assertEqual([by_url[url]['coverage'] for url in urls], ['truncated', 'abstract-only', 'full'])
        self.assertNotIn('PRIVATE-CONTEXT-NEVER-SEND', repr(payloads))
        self.assertNotIn('Unrelated submission footer.', repr(by_url[urls[1]]))
        self.stop_server()
        self.start_server()
        for n, coverage in ((1, 'truncated'), (2, 'abstract-only'), (3, 'full')):
            document = self.request('/items/' + str(n))[1]
            self.assertIn('Coverage: ' + coverage, document)
            self.assertIn('Completed source explanation.', document)
            self.assertIn('Exact passage', document)
            self.assertIn('Status: Analyzed', document)
        self.assertIn('Paragraph 89.', self.request('/items/3')[1])
        self.assertIn('Coverage: abstract-only', self.request('/sources/2')[1])

    def test_unchanged_revision_check_keeps_completed_explanation_while_inference_paused(self):
        self.request('/capture', data={'url': 'https://example.com/unchanged'})
        source = {'title': 'Unchanged source', 'publisher': 'Example', 'text': 'Original retained evidence.', 'coverage': 'full'}
        process_next(self.database, lambda _: source, lambda _: {
            'brief_summary': 'Existing explanation.', 'detailed_summary': 'Existing detailed explanation.',
            'takeaways': [], 'claims': [], 'topic': 'Durability'})
        self.request('/items/1/refresh', data={})
        process_next(self.database, lambda _: source, acquire_only=True)
        document = self.request('/items/1')[1]
        self.assertIn('Existing explanation.', document)
        self.assertIn('Status: Analyzed', document)
        self.assertIn('Work: Analyzed', document)

    def _check_changed_coverage_refresh(self, *, analyze_first):
        from test_processing_usage import ANALYSIS_FIXTURE, SOURCE_FIXTURE
        source = dict(SOURCE_FIXTURE, coverage='full')
        source['text'] += '\n' + 'Retained evidence. ' * 2200
        source['text'] = source['text'][:40_000]
        payloads = []

        def explain(payload):
            payloads.append(payload)
            return dict(ANALYSIS_FIXTURE, brief_summary='Explanation of ' + payload['coverage'])

        self.request('/capture', data={'url': 'https://example.com/scope'})
        self.assertEqual(process_next(self.database, lambda _: source, explain,
                                      acquire_only=not analyze_first),
                         'proposed' if analyze_first else 'acquired')
        if analyze_first:
            self.assertEqual(self.request('/proposals/1/review', data={'decision': 'accept', 'acknowledge': 'yes'})[0], 200)
            reviewed_page = self.request('/pages/1')[1]
        self.request('/items/1/refresh', data={})
        changed = dict(source, coverage='truncated')
        self.assertEqual(process_next(self.database, lambda _: changed, acquire_only=True), 'acquired')
        self.stop_server()
        self.start_server()
        self.assertIn('Coverage: truncated', self.request('/items/1')[1])
        self.assertIn('Coverage: full', self.request('/sources/1')[1])
        self.assertIn('Coverage: truncated', self.request('/sources/2')[1])
        self.assertEqual(process_next(self.database, lambda _: self.fail('Retained source must not refetch'), explain), 'proposed')
        self.assertEqual(payloads[-1]['source_version'], 2)
        self.assertEqual(payloads[-1]['coverage'], 'truncated')
        self.assertIn('Explanation of truncated', self.request('/items/1')[1])
        if analyze_first:
            self.assertIn('Explanation of full', self.request('/analyses/1')[1])
            self.assertIn('Status: accept', self.request('/proposals/1')[1])
            import re
            self.assertEqual(
                re.sub(r'name="csrf_token" value="[^"]+"', 'name="csrf_token" value="TOKEN"', reviewed_page),
                re.sub(r'name="csrf_token" value="[^"]+"', 'name="csrf_token" value="TOKEN"', self.request('/pages/1')[1]),
            )
        # Equal retained text AND scope continue to reuse the current observation.
        self.request('/items/1/refresh', data={})
        self.assertEqual(process_next(self.database, lambda _: changed, explain), 'proposed')
        self.stop_server()
        self.start_server()
        self.assertEqual(process_next(self.database, lambda _: self.fail('Completed job must stay idle'), explain), 'idle')
        self.assertEqual(len(payloads), 2 if analyze_first else 1)
        self.assertEqual(self.request('/sources/3')[0], 404)

    def test_changed_coverage_refresh_preserves_old_analysis_and_review(self):
        self._check_changed_coverage_refresh(analyze_first=True)

    def test_changed_coverage_before_first_inference_matches_retained_scope(self):
        self._check_changed_coverage_refresh(analyze_first=False)

    def test_standalone_selection_retains_changed_scope_for_same_post_text(self):
        from test_processing_usage import ANALYSIS_FIXTURE
        text = 'Substantive standalone source evidence. ' * 10
        source = {'title': 'Post', 'publisher': 'Author on X', 'text': text.strip(),
                  'coverage': 'full', 'resolution': 'standalone_post', 'platform': 'X',
                  'author': 'Author', 'provenance': 'fetched-social-post'}
        payloads = []

        def explain(payload):
            payloads.append(payload)
            return dict(ANALYSIS_FIXTURE, claims=[])

        self.request('/capture', data={'url': 'https://x.com/author/status/scope'})
        self.assertEqual(process_next(self.database, lambda _: source, explain), 'proposed')
        self.request('/items/1/refresh', data={})
        ambiguous = dict(source, resolution='needs_selection', commentary=text.strip(),
                         commentary_coverage='truncated', coverage='truncated',
                         candidates=[{'url': 'https://example.com/a', 'title': 'A'},
                                     {'url': 'https://example.com/b', 'title': 'B'}])
        self.assertEqual(process_next(self.database, lambda _: ambiguous, acquire_only=True), 'needs_owner_action')
        self.stop_server()
        self.start_server()
        self.assertEqual(self.request('/items/1/select-source', data={'mode': 'standalone'})[0], 200)
        self.assertIn('Coverage: truncated', self.request('/items/1')[1])
        self.assertEqual(process_next(self.database, lambda _: self.fail('Selected text must not refetch'), explain), 'proposed')
        self.assertEqual([p['coverage'] for p in payloads], ['full', 'truncated'])
        self.assertEqual([p['source_version'] for p in payloads], [1, 2])
        self.assertIn('Coverage: full', self.request('/sources/1')[1])
        self.assertIn('Coverage: truncated', self.request('/sources/2')[1])

    def test_browser_states_distinguish_acquisition_from_inference(self):
        import threading
        self.request('/capture', data={'url': 'https://example.com/stages'})
        fetching, fetched, analyzing, analyzed = [threading.Event() for _ in range(4)]
        def fetch(_url):
            fetching.set()
            if not fetched.wait(30):
                raise RuntimeError('Source fixture release timed out')
            return {'title': 'Observed stages', 'publisher': 'Example', 'text': 'Retained stage evidence.', 'coverage': 'full'}
        def explain(_payload):
            analyzing.set()
            if not analyzed.wait(30):
                raise RuntimeError('Provider fixture release timed out')
            return {'brief_summary': 'Complete.', 'detailed_summary': 'Only retained evidence.',
                    'takeaways': [], 'claims': [], 'topic': 'Stages'}
        worker = threading.Thread(target=lambda: process_next(self.database, fetch, explain))
        worker.start()
        try:
            self.assertTrue(fetching.wait(10))
            for path in ('/items/1', '/inbox'):
                self.assertIn('Acquiring', self.request(path)[1])
            fetched.set()
            self.assertTrue(analyzing.wait(10))
            for path in ('/items/1', '/inbox'):
                self.assertIn('Analyzing', self.request(path)[1])
        finally:
            fetched.set()
            analyzed.set()
            worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertIn('Analyzed', self.request('/items/1')[1])

    def test_one_enabled_background_tick_claims_source_once(self):
        from pathlib import Path
        from unittest.mock import patch
        from holocron import runtime
        credentials = Path(self.directory.name) / 'credentials.json'
        credentials.write_text('{}')
        self.server.credentials = credentials
        self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes',
                                       'analysis_enabled': 'yes', 'plan_consent': 'yes'})
        self.request('/capture', data={'url': 'https://example.com/one-attempt'})
        def read_public(url, *_args, **_kwargs):
            return 'User-agent: *\nAllow: /\n' if url.endswith('/robots.txt') else '<title>One attempt</title><p>' + 'Evidence. ' * 10 + '</p>'
        result = {'brief_summary': 'Complete.', 'detailed_summary': 'Retained evidence.',
                  'takeaways': [], 'claims': [], 'topic': 'Attempts'}
        with patch('holocron.worker._read_public', side_effect=read_public), patch('holocron.worker.chatgpt_analysis', return_value=result):
            self.assertEqual(runtime.Supervisor(self.database, credentials).tick_analysis(), 'proposed')
        self.assertIn('1 attempted · 1 completed', self.request('/backlog')[1])

    def test_successful_paused_acquisition_clears_previous_runtime_error(self):
        from pathlib import Path
        from unittest.mock import patch
        from holocron import runtime
        self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes'})
        supervisor = runtime.Supervisor(self.database, Path(self.directory.name) / 'unused-credentials.json')
        def read_public(url, *_args, **_kwargs):
            if url.endswith('/robots.txt'):
                return 'User-agent: *\nAllow: /\n'
            return '<p>tiny</p>' if url.endswith('/bad') else '<title>Recovered</title><p>' + 'Readable source evidence. ' * 10 + '</p>'
        with patch('holocron.worker._read_public', side_effect=read_public):
            self.request('/capture', data={'url': 'https://example.com/bad'})
            self.assertEqual(supervisor.tick_analysis(), 'error')
            self.assertIn('Last analysis error:', self.request('/settings')[1])
            self.request('/capture', data={'url': 'https://example.com/good'})
            self.assertEqual(supervisor.tick_analysis(), 'disabled')
        self.assertIn('Readable source evidence.', self.request('/items/2')[1])
        settings = self.request('/settings')[1]
        self.assertNotIn('Last analysis error:', settings)
        self.assertIn('(acquired)', settings)

    def test_observed_provider_pause_retains_new_source_without_another_model_call(self):
        from pathlib import Path
        from unittest.mock import patch
        from holocron import runtime
        from holocron.worker import ProviderPause
        credentials = Path(self.directory.name) / 'credentials.json'
        credentials.write_text('{}')
        self.server.credentials = credentials
        self.request('/settings', data={'allowed_hosts': 'example.com', 'hosts_consent': 'yes',
                                       'analysis_enabled': 'yes', 'plan_consent': 'yes'})
        supervisor = runtime.Supervisor(self.database, credentials)
        def read_public(url, *_args, **_kwargs):
            return 'User-agent: *\nAllow: /\n' if url.endswith('/robots.txt') else '<title>Paused source</title><p>' + 'Readable during provider pause. ' * 10 + '</p>'
        with patch('holocron.worker._read_public', side_effect=read_public), patch(
                'holocron.worker.chatgpt_analysis', side_effect=ProviderPause('usage_limit_reached')) as provider:
            self.request('/capture', data={'url': 'https://example.com/first'})
            self.assertEqual(supervisor.tick_analysis(), 'error')
            self.request('/capture', data={'url': 'https://example.com/second'})
            self.assertEqual(supervisor.tick_analysis(), 'idle')
            self.assertEqual(provider.call_count, 1)
        document = self.request('/items/2')[1]
        self.assertIn('Readable during provider pause.', document)
        self.assertIn('Provider pause:', document)
        self.assertIn('owner retry required', document)

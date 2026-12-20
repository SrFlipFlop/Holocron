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

    def capture(self, suffix=""):
        self.assertEqual(self.request('/capture/text', data={
            'source_text': 'A complete database is stored in one file. Journals can be temporary.' + suffix,
            'coverage': 'excerpt', 'note': 'PRIVATE_NOTE_SENTINEL',
        })[0], 200)

    def process(self, inspect_request, *, takeaways=None):
        result = {
            'brief_summary': 'A database uses one file.',
            'detailed_summary': 'This excerpt describes database files and temporary journals.',
            'takeaways': [{'kind': 'claim', 'text': 'A database uses one file.'}],
            'claims': [{'text': 'A database uses one file.', 'passage_id': 1}],
            'topic': 'Database files', 'page_change': 'A database uses one file.',
        }
        if takeaways is not None:
            result['takeaways'] = takeaways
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

    def test_modest_preserves_ten_distinct_takeaways_after_restart(self):
        self.assertEqual(self.enable(explanation_depth='modest')[0], 200)
        self.capture()
        points = [{'kind': 'application', 'text': f'Check database file {i}.'}
                  for i in range(1, 11)]
        self.assertEqual(self.process(lambda _: None, takeaways=points), 'proposed')
        self.stop_server()
        self.start_server()
        reader = self.request('/analyses/1')[1]
        for point in points:
            self.assertIn(point['text'], reader)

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

    def test_selected_profiles_persist_reach_provider_and_keep_inflight_metadata(self):
        for ordinal, (depth, label, target) in enumerate([
                ('modest', 'Modest', '200–300'), ('deep', 'Deep', '700–1000')], 1):
            with self.subTest(depth=depth):
                self.assertEqual(self.enable(explanation_depth=depth, model='fixture-model')[0], 200)
                self.stop_server()
                self.start_server()
                self.assertIn(f'<option value="{depth}" selected>{label}', self.request('/settings')[1])
                self.server.credentials = Path(self.directory.name) / 'fixture-auth.json'
                self.capture(str(ordinal))

                def inspect(data):
                    self.assertEqual(data['model'], 'fixture-model')
                    self.assertIn('Requested explanation depth: ' + label, data['input'][0]['content'])
                    self.assertIn(target, data['input'][0]['content'])
                    # Settings can change during an admitted request. Its saved metadata
                    # must continue to describe the request that actually ran.
                    self.assertEqual(self.enable(explanation_depth='fuller', model='changed-model')[0], 200)

                self.assertEqual(self.process(inspect), 'proposed')
                self.stop_server()
                self.start_server()
                old = self.request(f'/analyses/{ordinal}')[1]
                self.assertIn('Requested explanation depth: ' + label, old)
                self.assertNotIn('Requested explanation depth: Fuller', old)
                self.assertIn('A database uses one file.', old)
                # A preference edit does not queue existing sources for another analysis.
                self.server.credentials = Path(self.directory.name) / 'fixture-auth.json'
                self.assertEqual(self.process(lambda _: self.fail('Unexpected reanalysis')), 'idle')

    def test_invalid_depth_is_rejected_without_changing_other_settings(self):
        self.assertEqual(self.enable(explanation_depth='deep', model='original-model')[0], 200)
        status, body, _ = self.enable(explanation_depth='unbounded', model='changed-model')
        self.assertEqual(status, 400)
        self.assertIn('Choose a valid explanation depth', body)
        self.stop_server()
        self.start_server()
        settings = self.request('/settings')[1]
        self.assertIn('<option value="deep" selected>Deep', settings)
        self.assertIn('value="original-model"', settings)
        self.assertNotIn('value="changed-model"', settings)

    def test_legacy_analysis_depth_stays_unknown_after_migration_and_preference_edit(self):
        self.request('/capture', data={'url': 'https://example.com/legacy'})
        worker.process_next(self.database, lambda _: {
            'title': 'Legacy source', 'publisher': 'Example',
            'text': 'Legacy source passage supports a retained claim.'}, lambda _: {
                'brief_summary': 'Legacy brief.', 'detailed_summary': 'Legacy detailed.',
                'takeaways': [], 'claims': [], 'topic': 'Legacy'})
        self.stop_server()
        # Reconstruct the earlier schema, then let app startup perform its real migration.
        from holocron.app import connect
        with connect(self.database) as connection:
            connection.execute('ALTER TABLE analyses DROP COLUMN explanation_depth')
            connection.execute('ALTER TABLE runtime_settings DROP COLUMN explanation_depth')
        self.start_server()
        self.assertIn('<option value="fuller" selected>Fuller', self.request('/settings')[1])
        self.assertEqual(self.enable(explanation_depth='deep')[0], 200)
        self.stop_server()
        self.start_server()
        reader = self.request('/analyses/1')[1]
        self.assertIn('Requested explanation depth: Unknown (legacy analysis)', reader)
        self.assertIn('Legacy detailed.', reader)
        self.assertNotIn('Requested explanation depth: Deep', reader)

    def test_settings_help_drawer_and_provider_agree_with_zero_takeaways(self):
        expected_help = (
            'Modest: 200–300 words and two-sentence takeaways. '
            'Fuller (default): 300–500 words and takeaways of 2–4 sentences. '
            'Deep: 700–1000 words and expanded takeaways. '
            'The source determines how many distinct takeaways are worth keeping. '
            'Depth controls how fully each is explained. '
            'Brief summaries aim for 60–100 words. '
            'Soft targets depend on retained source material; thin sources may be shorter. '
            'Changes apply to future analyses; existing explanations stay as generated.'
        )
        settings_html = self.request('/settings')[1]
        self.assertIn(expected_help, settings_html)

        cases = [
            ('modest', 'Modest', '200–300', 'takeaways of 2 sentences each'),
            ('fuller', 'Fuller', '300–500', 'takeaways of 2–4 sentences each'),
            ('deep', 'Deep', '700–1000', 'expanded takeaways of 4–6 sentences each'),
        ]
        for ordinal, (depth, label, words, sentence_target) in enumerate(cases, 1):
            with self.subTest(depth=depth):
                self.assertEqual(self.enable(explanation_depth=depth)[0], 200)
                settings_html = self.request('/settings')[1]
                self.assertIn(f'<option value="{depth}" selected>{label}</option>', settings_html)
                drawer_html = self.request('/')[1]
                self.assertIn(f'<option value="{depth}" selected>{label}</option>', drawer_html)
                self.capture(f' case-{ordinal}')

                def inspect(data, label=label, words=words, sentence_target=sentence_target):
                    prompt = data['input'][0]['content']
                    self.assertIn(f'Requested explanation depth: {label}.', prompt)
                    self.assertIn(words, prompt)
                    self.assertIn(sentence_target, prompt)
                    self.assertIn('60–100', prompt)
                    self.assertIn('Let the source determine the number of takeaways at every depth.', prompt)
                    self.assertIn('return no takeaways if none are warranted', prompt)
                    self.assertIn('never pad', prompt)

                self.assertEqual(self.process(inspect, takeaways=[]), 'proposed')
                reader_html = self.request(f'/analyses/{ordinal}')[1]
                self.assertIn(f'Requested explanation depth: {label}', reader_html)
                status, reader_json_body, _ = self.request(f'/items/{ordinal}/reader')
                self.assertEqual(status, 200)
                reader_json = json.loads(reader_json_body)
                self.assertEqual(reader_json['explanation_depth'], label)
                self.assertEqual(reader_json['takeaways'], [])

    def test_reader_html_json_and_drawer_handle_unknown_depths(self):
        self.assertEqual(self.enable(explanation_depth='deep')[0], 200)
        self.capture()
        self.assertEqual(self.process(lambda _: None), 'proposed')

        from holocron.app import connect
        for stored in (None, 'unrecognized_depth'):
            with self.subTest(stored=stored):
                with connect(self.database) as connection:
                    connection.execute('UPDATE analyses SET explanation_depth = ? WHERE id = 1', (stored,))
                    connection.commit()
                reader_html = self.request('/analyses/1')[1]
                self.assertIn('Requested explanation depth: Unknown (legacy analysis)', reader_html)
                status, reader_json_body, _ = self.request('/items/1/reader')
                self.assertEqual(status, 200)
                reader_json = json.loads(reader_json_body)
                self.assertEqual(reader_json['explanation_depth'], 'Unknown (legacy analysis)')

        with connect(self.database) as connection:
            connection.execute("UPDATE runtime_settings SET explanation_depth = 'unrecognized_depth' WHERE id = 1")
            connection.commit()
        drawer_html = self.request('/')[1]
        self.assertIn('<option value="fuller" selected>Fuller</option>', drawer_html)

    def test_explanation_depth_public_interface(self):
        from holocron import explanation_depth

        self.assertEqual(explanation_depth.DEFAULT, 'fuller')
        self.assertEqual(explanation_depth.BRIEF_SUMMARY_WORDS, '60–100')
        self.assertEqual(explanation_depth.LEGACY_UNKNOWN_LABEL, 'Unknown (legacy analysis)')
        self.assertEqual(
            [(opt.key, opt.label) for opt in explanation_depth.options()],
            [('modest', 'Modest'), ('fuller', 'Fuller'), ('deep', 'Deep')],
        )
        self.assertIsInstance(explanation_depth.options(), tuple)
        self.assertIsInstance(explanation_depth.options()[0], explanation_depth.DepthOption)
        for key in ('modest', 'fuller', 'deep'):
            self.assertTrue(explanation_depth.is_valid(key))
            self.assertEqual(explanation_depth.normalize(key), key)
        for bad in (None, '', 'unbounded', 123, ['fuller']):
            self.assertFalse(explanation_depth.is_valid(bad))
            self.assertEqual(explanation_depth.normalize(bad), 'fuller')
            self.assertEqual(explanation_depth.reader_label(bad), 'Unknown (legacy analysis)')
        self.assertEqual(explanation_depth.reader_label('modest'), 'Modest')
        self.assertEqual(explanation_depth.reader_label('fuller'), 'Fuller')
        self.assertEqual(explanation_depth.reader_label('deep'), 'Deep')
        self.assertEqual(
            explanation_depth.settings_help(),
            'Modest: 200–300 words and two-sentence takeaways. '
            'Fuller (default): 300–500 words and takeaways of 2–4 sentences. '
            'Deep: 700–1000 words and expanded takeaways. '
            'The source determines how many distinct takeaways are worth keeping. '
            'Depth controls how fully each is explained. '
            'Brief summaries aim for 60–100 words. '
            'Soft targets depend on retained source material; thin sources may be shorter. '
            'Changes apply to future analyses; existing explanations stay as generated.',
        )

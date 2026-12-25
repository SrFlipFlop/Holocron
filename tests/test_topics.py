"""Owner grouping through the private app and source worker."""
from datetime import datetime, timedelta, timezone
import json
import re
import sqlite3
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

import test_capture
import test_processing_usage
import test_scheduling
from holocron.activity_usage import ProviderResult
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

    def test_correction_to_renamed_topic_appends_to_its_page(self):
        self.analyze('Alpha')
        self.request('/proposals/1/review', data={'decision': 'accept'})
        rename = self.preview(action='rename', source='Security', target='Safety')
        self.assertEqual(self.request('/topics/change', data=rename)[0], 200)
        self.analyze('Beta')
        self.request('/proposals/2/review', data=dict(decision='correct', topic='Safety', acknowledge='yes'))
        self.assertEqual(self.request('/pages/2')[0], 404)
        page = test_capture.published_content(self.request, 1)
        self.assertIn('Alpha describes', page)
        self.assertIn('Beta describes', page)

    def test_preview_identifies_other_memberships_that_will_be_removed(self):
        self.analyze('Alpha')
        self.analyze('Revised', 'Secondary', refresh=True)
        for action in ('move', 'rename'):
            fields = dict(action=action, source='Security', target='Testing')
            if action == 'move':
                fields['item'] = '1'
            body = self.request('/topics/change', data=fields)[1]
            self.assertIn('Also removes item #1 from Secondary', body)

    def queue_pair(self):
        self.analyze('Alpha')
        self.analyze('Beta')
        self.assertEqual(self.request('/topics/compile', data=dict(topic='Security'))[0], 200)

    def test_compile(self):
        self.analyze('Alpha')
        self.request('/proposals/1/review', data=dict(decision='accept'))
        original = test_capture.published_content(self.request, 1)
        route = '/topics/compile'
        fields = dict(topic='Security')
        self.assertEqual(self.request(route, data=fields)[0], 400)
        self.analyze('Beta')
        self.assertEqual(self.request(route, data=fields, password=None)[0], 401)
        self.assertEqual(self.request(route, data=fields, csrf=False)[0], 403)
        for _ in range(2):
            self.assertEqual(self.request(route, data=fields)[0], 200)
        self.assertEqual(process_next(self.database, acquire_only=True), 'idle')
        def compile_pair(payload):
            return dict(claims=[dict(text='Compared ' + p['text'], passage_id=p['id'])
                                for p in payload['passages']])
        self.assertEqual(process_next(self.database, analyzer=compile_pair), 'proposed')
        self.stop_server()
        self.start_server()
        body = self.request(route, data=fields)[1]
        self.assertIn('Generated draft', body)
        for n, title in enumerate(('Alpha', 'Beta'), 1):
            self.assertRegex(body, f'Compared {title}[^<]*<a href="/sources/{n}#passage-{n}"')
            self.assertIn(f'id="passage-{n}">{title} describes', self.request(f'/sources/{n}')[1])
        self.assertEqual(process_next(self.database, analyzer=compile_pair), 'idle')
        self.assertEqual(original, test_capture.published_content(self.request, 1))

    configure = test_scheduling.SchedulingTest.configure

    def managed(self, minute, analyzer):
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime(2026, 12, 12, 12, tzinfo=timezone.utc) + timedelta(minutes=minute)
            return process_next(self.database, fetcher=lambda _: test_processing_usage.SOURCE_FIXTURE,
                                analyzer=analyzer, app_managed=True)

    def test_compilation_limits_and_failed_usage(self):
        self.queue_pair()
        def invalid(payload):
            return ProviderResult(dict(claims=[dict(text='Uncited')]), provider_observation=dict(
                usage_origin='provider_reported', usage_unit='tokens', total_quantity=123))
        self.assertEqual(self.managed(0, invalid), 'idle')
        self.configure()
        self.assertEqual(self.managed(0, invalid), 'idle')
        self.configure(hours_start='00:00', hours_end='00:00', workload_cap='1')
        with self.assertRaisesRegex(ValueError, 'citation'):
            self.managed(0, invalid)
        self.assertEqual(self.managed(16, invalid), 'idle')
        self.configure(hours_start='00:00', hours_end='00:00', workload_cap='')
        self.assertEqual(self.managed(14, invalid), 'idle')
        for minute in (16, 32):
            with self.assertRaisesRegex(ValueError, 'citation'):
                self.managed(minute, invalid)
        self.assertEqual(self.managed(48, invalid), 'idle')
        self.assertNotIn('Generated draft', self.request('/topics?name=Security')[1])
        usage = self.request('/processing?task_type=topic_compilation')[1]
        self.assertIn('369', usage)
        self.assertIn('Topic compilation · Security', usage)
        self.assertIn('Automatic retry limit', usage)
        self.assertEqual(self.request('/jobs/3/retry', data={})[0], 200)
        self.assertEqual(self.managed(49, self.draft), 'proposed')

    @staticmethod
    def draft(payload):
        return dict(claims=[dict(text='Fresh ' + p['text'], passage_id=p['id'])
                            for p in payload['passages']])

    def test_lease_recovery(self):
        self.queue_pair()
        self.configure(hours_start='00:00', hours_end='00:00')
        def delayed(payload):
            self.assertEqual(self.managed(1, self.draft), 'idle')
            self.assertEqual(self.managed(6, self.draft), 'proposed')
            return dict(claims=[dict(text='Expired', passage_id=p['id']) for p in payload['passages']])
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)
            self.assertEqual(process_next(self.database, analyzer=delayed, app_managed=True), 'superseded')
        body = self.request('/topics?name=Security')[1]
        body = body.split('Generated draft · unpublished', 1)[1].split('</section>', 1)[0]
        self.assertEqual(body.count('Fresh Alpha'), 1)
        self.assertNotIn('Expired', body)

    def test_membership_changed_before_admission(self):
        self.queue_pair()
        fields = self.preview(action='move', source='Security', target='Testing', item='1')
        self.request('/topics/change', data=fields)
        self.assertEqual(process_next(self.database, analyzer=lambda _: self.fail('stale inference')), 'idle')

    def test_change_during_inference_keeps_lease_and_queues_new_base(self):
        self.queue_pair()
        def compiling(payload):
            self.assertEqual(self.request('/proposals/1/review', data=dict(decision='accept'))[0], 200)
            self.assertEqual(self.request('/topics/compile', data=dict(topic='Security'))[0], 200)
            self.assertEqual(process_next(self.database, analyzer=self.draft), 'idle')
            return self.draft(payload)
        self.assertEqual(process_next(self.database, analyzer=compiling), 'superseded')
        self.assertEqual(process_next(self.database, analyzer=self.draft), 'proposed')
        self.assertEqual(process_next(self.database, analyzer=self.draft), 'idle')

    def test_provider_request_after_upgrade(self):
        self.analyze('Alpha')
        self.request('/proposals/1/review', data=dict(decision='correct', topic='Security',
                                                      body='Private correction', acknowledge='yes'))
        self.request('/capture', data=dict(url='https://example.com/Beta', note='Private note'))
        self.stop_server()
        with sqlite3.connect(self.database) as legacy:
            legacy.executescript("""
                CREATE TABLE old_jobs(id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL UNIQUE REFERENCES source_items(id),
                    status TEXT NOT NULL, created_at TEXT NOT NULL, attempts INTEGER NOT NULL);
                INSERT INTO old_jobs SELECT id,item_id,status,created_at,attempts FROM jobs;
                UPDATE old_jobs SET id=77 WHERE id=2;
                DROP TABLE jobs;
                ALTER TABLE old_jobs RENAME TO jobs;
            """)
        legacy.close()
        self.start_server()
        self.assertIn('/jobs/77/priority', self.request('/processing')[1])
        self.assertIn('source_analysis', self.request('/processing/attempts/1')[1])
        self.analyze('Beta')
        self.request('/topics/compile', data=dict(topic='Security'))
        self.configure(hours_start='00:00', hours_end='00:00')
        def respond(request, **kwargs):
            body = json.loads(request.data)
            self.assertNotIn('Private', str(body))
            contract = body['text']['format']
            self.assertTrue(contract['strict'])
            self.assertEqual(contract['schema']['required'], ['claims'])
            claim = contract['schema']['properties']['claims']['items']
            self.assertEqual(claim['required'], ['text', 'passage_id'])
            payload = json.loads(body['input'][1]['content'])
            return test_processing_usage._FakeHTTPResponse(test_processing_usage._sse_envelope(
                dict(type='response.output_text.delta', delta=json.dumps(self.draft(payload))),
                dict(type='response.completed', response=dict(id='resp_draft', status='completed',
                     usage=dict(input_tokens=300, output_tokens=21, total_tokens=321)))))
        with patch('holocron.chatgpt_auth.access_token', return_value='fixture'), patch(
                'holocron.analysis_provider.urllib.request.urlopen', side_effect=respond):
            self.assertEqual(process_next(self.database, app_managed=True, runtime_credentials='fixture'), 'proposed')
        self.assertIn('321', self.request('/processing?task_type=topic_compilation')[1])
        self.assertIn('Private correction', test_capture.published_content(self.request, 1))

    def test_large_topic_has_a_bounded_comparison(self):
        for i in range(31):
            self.analyze(f'Article{i}')
        body = self.request('/topics/compile', data=dict(topic='Security'))[1]
        self.assertIn('first 30 analyzed items', body)
        self.assertEqual(process_next(self.database, analyzer=self.draft), 'proposed')
        body = self.request('/topics?name=Security')[1]
        body = body.split('Generated draft · unpublished', 1)[1].split('</section>', 1)[0]
        self.assertEqual(body.count('Fresh Article'), 30)
        self.assertNotIn('Fresh Article30 ', body)

    def test_compilation_provider_wait_and_cap_apply_to_source_analysis(self):
        from urllib.error import HTTPError

        self.queue_pair()
        self.configure(hours_start='00:00', hours_end='00:00')

        def unavailable(_):
            raise HTTPError('https://example.com', 503, 'unavailable', {'Retry-After': '3600'}, None)

        with self.assertRaises(HTTPError):
            self.managed(0, unavailable)
        self.request('/capture', data=dict(url='https://example.com/Gamma'))
        self.request('/jobs/4/process-now', data={})

        def source(_):
            return test_processing_usage.ANALYSIS_FIXTURE

        self.assertEqual(self.managed(59, source), 'idle')
        self.configure(hours_start='00:00', hours_end='00:00', workload_cap='1')
        self.assertEqual(self.managed(60, source), 'idle')
        self.configure(hours_start='00:00', hours_end='00:00', workload_cap='2')
        self.assertEqual(self.managed(60, source), 'proposed')
        self.assertEqual(self.managed(61, self.draft), 'idle')

    def test_topic_rate_limits_stop_after_three_admissions_and_keep_provider_reset(self):
        self.queue_pair()
        self.configure(hours_start='00:00', hours_end='00:00')

        def limited(payload):
            raise HTTPError('https://example.com', 429, 'limit', {'Retry-After': '3600'}, None)

        for minute in (0, 61, 122):
            with self.assertRaises(HTTPError):
                self.managed(minute, limited)
        self.assertIn('Automatic retry limit', self.request('/processing')[1])
        self.assertEqual(self.request('/jobs/3/retry', data={})[0], 200)
        self.assertEqual(self.managed(123, self.draft), 'idle')
        self.assertEqual(self.managed(183, self.draft), 'proposed')

    def test_failed_outdated_draft_does_not_offer_retry(self):
        self.queue_pair()
        self.configure(hours_start='00:00', hours_end='00:00')

        def obsolete(payload):
            self.request('/proposals/1/review', data=dict(decision='accept'))
            self.request('/topics/compile', data=dict(topic='Security'))
            raise HTTPError('https://example.com', 429, 'limit', {'Retry-After': '3600'}, None)

        self.assertEqual(self.managed(0, obsolete), 'superseded')
        self.assertNotIn('/jobs/3/retry', self.request('/processing')[1])
        self.assertEqual(self.managed(1, self.draft), 'idle')
        self.assertEqual(self.managed(61, self.draft), 'proposed')

    def test_search_pages_with_same_alias_paginate_in_page_order(self):
        from holocron import db, retrieval
        for number, topic in enumerate(('Security', 'Testing'), 1):
            self.analyze('Report' + str(number), topic)
            self.request(f'/proposals/{number}/review', data={'decision': 'accept'})
        fields = self.preview(action='merge', source='Security', target='Testing')
        self.assertEqual(self.request('/topics/change', data=fields)[0], 200)
        with db.connect(self.database) as connection:
            for offset in range(2):
                result = retrieval.search(connection, 'testing', scope='pages', limit=1, offset=offset)
                self.assertEqual(result['pages'][0]['page_id'], offset + 1)

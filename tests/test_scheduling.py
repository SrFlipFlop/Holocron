"""Private HTTP and durable worker scheduling acceptance."""
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
import unittest
import test_capture
from test_processing_usage import SOURCE_FIXTURE, ANALYSIS_FIXTURE
from holocron import worker

class SchedulingTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request
    def configure(self, **policy):
        credentials = Path(self.directory.name) / 'auth.json'
        credentials.write_text('{}')
        self.server.credentials = credentials
        fields = dict(analysis_enabled='yes', plan_consent='yes', model='fixture',
                      timezone='Europe/Madrid', hours_start='22:00', hours_end='06:00')
        fields.update(policy)
        self.assertEqual(self.request('/settings', data=fields)[0], 200)

    def run_at(self, instant):
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat(instant)
            return worker.process_next(self.database, fetcher=lambda _: SOURCE_FIXTURE,
                                       analyzer=lambda _: ANALYSIS_FIXTURE, app_managed=True)

    def request_at(self, instant, path, **kwargs):
        fixed = datetime.fromisoformat(instant)
        with patch('holocron.activity.datetime') as activity_clock, patch('holocron.scheduling.datetime') as schedule_clock:
            activity_clock.now.return_value = fixed
            activity_clock.fromisoformat.side_effect = datetime.fromisoformat
            schedule_clock.now.return_value = fixed
            schedule_clock.fromisoformat.side_effect = datetime.fromisoformat
            return self.request(path, **kwargs)

    def test_schedule_selection_and_restart(self):
        self.configure()
        self.request('/capture', data=dict(url='https://example.com/first', note='Retained'))
        self.request('/capture', data=dict(url='https://example.com/second'))
        self.assertEqual(self.run_at('2026-12-12T12:00:00+00:00'), 'idle')
        body = self.request_at('2026-12-12T12:00:00+00:00', '/processing')[1]
        self.assertIn('Scheduled wait', body)
        self.assertIn('0 total', body)
        self.assertIn('Europe/Madrid', body)
        self.assertEqual(self.request('/jobs/2/process-now', data={}, password=None)[0], 401)
        self.assertEqual(self.request('/jobs/2/process-now', data={})[0], 200)
        self.stop_server()
        self.start_server()
        self.assertEqual(self.run_at('2026-12-12T12:00:00+00:00'), 'proposed')
        completed = self.request('/items/2')[1]
        self.assertIn(ANALYSIS_FIXTURE['brief_summary'], completed)
        self.assertIn('Completed; no further analysis queued', completed)
        self.assertNotIn(ANALYSIS_FIXTURE['brief_summary'], self.request('/items/1')[1])
        self.assertEqual(self.run_at('2026-12-12T21:00:00+00:00'), 'proposed')
        self.request('/capture', data=dict(url='https://example.com/end-boundary'))
        self.assertEqual(self.run_at('2026-12-13T05:00:00+00:00'), 'idle')
        self.assertEqual(self.run_at('2026-12-13T21:00:00+00:00'), 'proposed')

    def test_cap_survives_restart_timezone_changes_and_process_now(self):
        self.configure(hours_start='00:00', hours_end='00:00', workload_cap='1')
        for name in ('one', 'two'):
            self.request('/capture', data=dict(url='https://example.com/' + name))
        self.assertEqual(self.run_at('2026-12-12T12:00:00+00:00'), 'proposed')
        self.request('/jobs/2/process-now', data={})
        self.configure(timezone='Pacific/Auckland', workload_cap='1')
        self.stop_server()
        self.start_server()
        self.assertEqual(self.run_at('2026-12-13T11:59:00+00:00'), 'idle')
        self.assertIn('Workload cap reached', self.request_at('2026-12-13T11:59:00+00:00', '/processing')[1])
        self.assertEqual(self.run_at('2026-12-13T12:00:00+00:00'), 'proposed')

    def test_pause_blocks_selection_while_active_work_can_finish(self):
        import threading
        self.configure(hours_start='00:00', hours_end='00:00')
        for name in ('one', 'two'):
            self.request('/capture', data=dict(url='https://example.com/' + name))
        entered, release = threading.Event(), threading.Event()
        outcomes = []
        def analyze(_):
            entered.set()
            release.wait(5)
            return ANALYSIS_FIXTURE
        thread = threading.Thread(target=lambda: outcomes.append(worker.process_next(
            self.database, fetcher=lambda _: SOURCE_FIXTURE, analyzer=analyze, app_managed=True)))
        thread.start()
        try:
            self.assertTrue(entered.wait(5))
            self.assertEqual(self.request('/settings', data={})[0], 200)
            self.assertEqual(self.request('/jobs/2/process-now', data={})[0], 200)
            self.assertEqual(worker.process_next(self.database, analyzer=lambda _: ANALYSIS_FIXTURE,
                                                app_managed=True), 'idle')
            self.assertIn('Running; an active call may finish', self.request('/processing')[1])
        finally:
            release.set()
            thread.join(5)
        self.assertEqual(outcomes, ['proposed'])
        self.assertEqual(worker.process_next(self.database, analyzer=lambda _: ANALYSIS_FIXTURE,
                                            app_managed=True), 'idle')
        self.configure(hours_start='00:00', hours_end='00:00')
        self.assertEqual(self.run_at('2026-12-12T12:00:00+00:00'), 'proposed')

    def test_daylight_saving_gap_and_fold_next_instants(self):
        self.configure(hours_start='02:30', hours_end='03:30')
        self.request('/capture', data=dict(url='https://example.com/dst'))
        with patch('holocron.scheduling.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-03-29T00:59:00+00:00')
            clock.fromisoformat.side_effect = datetime.fromisoformat
            self.assertIn('2026-03-29 03:00 +0200 Europe/Madrid', self.request('/items/1')[1])
        self.assertEqual(self.run_at('2026-03-29T01:00:00+00:00'), 'proposed')
        self.request('/capture', data=dict(url='https://example.com/fold'))
        self.assertEqual(self.run_at('2026-10-25T01:00:00+00:00'), 'idle')
        self.assertEqual(self.run_at('2026-10-25T01:30:00+00:00'), 'proposed')

    def test_invalid_policy_is_explained_without_replacing_saved_values(self):
        self.configure()
        for values, expected in ((dict(timezone='Atlantis/Nowhere'), 'IANA timezone'),
                                 (dict(hours_start='25:00'), 'HH:MM'),
                                 (dict(workload_cap='0'), '1–10000')):
            status, body, _ = self.request('/settings', data=values)
            self.assertEqual(status, 400)
            self.assertIn(expected, body)
        self.assertIn('Europe/Madrid', self.request('/settings')[1])

    def test_background_retains_readable_content_outside_hours_without_inference_attempt(self):
        from holocron import runtime
        self.configure(hours_start='22:00', hours_end='06:00', allowed_hosts='example.com', hosts_consent='yes')
        self.request('/capture', data=dict(url='https://example.com/acquire', note='Keep note'))
        supervisor = runtime.Supervisor(self.database, self.server.credentials)
        with patch('holocron.scheduling.datetime') as schedule_clock, patch('holocron.worker.datetime') as clock, patch('holocron.worker.fetch_public_source', return_value=SOURCE_FIXTURE), patch('holocron.worker.chatgpt_analysis', return_value=ANALYSIS_FIXTURE):
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:00:00+00:00')
            schedule_clock.now.return_value = clock.now.return_value
            schedule_clock.fromisoformat.side_effect = datetime.fromisoformat
            supervisor.tick_analysis()
        body = self.request('/items/1')[1]
        self.assertIn('Telemetry pipelines', body)
        self.assertIn('Keep note', body)
        self.assertNotIn(ANALYSIS_FIXTURE['brief_summary'], body)
        self.assertIn('source_acquisition', self.request('/processing')[1])

    def test_process_now_preserves_observed_provider_reset_and_unknown_auth_wait(self):
        from urllib.error import HTTPError
        from email.message import Message
        self.configure(hours_start='00:00', hours_end='00:00')
        self.request('/capture', data=dict(url='https://example.com/provider'))
        headers = Message()
        headers['Retry-After'] = '3600'
        def limited(_):
            raise HTTPError('https://api.openai.com/v1/responses', 429, 'limit', headers, None)
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:00:00+00:00')
            with self.assertRaises(HTTPError):
                worker.process_next(self.database, fetcher=lambda _: SOURCE_FIXTURE, analyzer=limited, app_managed=True)
        self.request('/jobs/1/process-now', data={})
        self.request('/jobs/1/retry', data={})
        self.assertEqual(self.run_at('2026-12-12T12:59:00+00:00'), 'idle')
        self.assertIn('observed reset', self.request_at('2026-12-12T12:59:00+00:00', '/items/1')[1])
        self.assertEqual(self.run_at('2026-12-12T13:00:00+00:00'), 'proposed')
        self.request('/capture', data=dict(url='https://example.com/auth'))
        def auth(_):
            raise HTTPError('https://api.openai.com/v1/responses', 401, 'auth', Message(), None)
        with self.assertRaises(HTTPError):
            worker.process_next(self.database, fetcher=lambda _: SOURCE_FIXTURE, analyzer=auth, app_managed=True)
        self.request('/jobs/2/process-now', data={})
        self.assertEqual(self.run_at('2026-12-15T12:00:00+00:00'), 'idle')
        self.assertIn('authentication', self.request('/items/2')[1].lower())

    def test_unavailable_capacity_retries_stop_after_three_failed_admissions(self):
        from urllib.error import HTTPError
        from email.message import Message
        self.configure(hours_start='00:00', hours_end='00:00')
        self.request('/capture', data=dict(url='https://example.com/unavailable'))
        def unavailable(_):
            raise HTTPError('https://api.openai.com/v1/responses', 503, 'unavailable', Message(), None)
        for instant in ('12:00', '12:15', '12:30'):
            with patch('holocron.worker.datetime') as clock:
                clock.now.return_value = datetime.fromisoformat('2026-12-12T' + instant + ':00+00:00')
                with self.assertRaises(HTTPError):
                    worker.process_next(self.database, fetcher=lambda _: SOURCE_FIXTURE,
                                        analyzer=unavailable, app_managed=True)
        self.assertIn('Automatic retry limit', self.request('/items/1')[1])
        self.assertEqual(self.run_at('2026-12-15T12:00:00+00:00'), 'idle')
        self.request('/jobs/1/retry', data={})
        self.assertEqual(self.run_at('2026-12-15T12:00:00+00:00'), 'proposed')

    def test_next_eligibility_combines_provider_reset_with_allowed_hours(self):
        from urllib.error import HTTPError
        from email.message import Message
        self.configure(hours_start='22:00', hours_end='06:00')
        self.request('/capture', data=dict(url='https://example.com/combined'))
        self.request('/jobs/1/process-now', data={})
        headers = Message()
        headers['Retry-After'] = '3600'
        def limited(_):
            raise HTTPError('https://api.openai.com/v1/responses', 429, 'limit', headers, None)
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:00:00+00:00')
            with self.assertRaises(HTTPError):
                worker.process_next(self.database, fetcher=lambda _: SOURCE_FIXTURE, analyzer=limited, app_managed=True)
        with patch('holocron.scheduling.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:30:00+00:00')
            clock.fromisoformat.side_effect = datetime.fromisoformat
            self.assertIn('Next eligible: 2026-12-12 22:00 +0100 Europe/Madrid', self.request('/items/1')[1])
        self.assertEqual(self.run_at('2026-12-12T13:00:00+00:00'), 'idle')
        self.assertEqual(self.run_at('2026-12-12T21:00:00+00:00'), 'proposed')

    def test_unavailable_capacity_honors_observed_retry_after_for_entire_backlog(self):
        from urllib.error import HTTPError
        from email.message import Message
        self.configure(hours_start='00:00', hours_end='00:00')
        for name in ('unavailable', 'other'):
            self.request('/capture', data=dict(url='https://example.com/' + name))
        headers = Message()
        headers['Retry-After'] = '7200'
        def unavailable(_):
            raise HTTPError('https://api.openai.com/v1/responses', 503, 'unavailable', headers, None)
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:00:00+00:00')
            with self.assertRaises(HTTPError):
                worker.process_next(self.database, fetcher=lambda _: SOURCE_FIXTURE, analyzer=unavailable, app_managed=True)
        self.request('/jobs/2/process-now', data={})
        self.assertEqual(self.run_at('2026-12-12T12:15:00+00:00'), 'idle')
        self.assertEqual(self.run_at('2026-12-12T14:00:00+00:00'), 'proposed')

    def test_worker_uses_settings_current_at_claim_after_supervisor_snapshot(self):
        from holocron import runtime
        self.configure(hours_start='00:00', hours_end='00:00', allowed_hosts='example.com', hosts_consent='yes')
        self.request('/capture', data=dict(url='https://example.com/current-settings'))
        models = []
        changed = False
        def clock_now(_):
            nonlocal changed
            if not changed:
                changed = True
                self.configure(hours_start='00:00', hours_end='00:00', model='updated-model',
                               allowed_hosts='example.com', hosts_consent='yes')
            return datetime.fromisoformat('2026-12-12T12:00:00+00:00')
        def analyze(payload, *, credentials, model):
            models.append(model)
            return ANALYSIS_FIXTURE
        supervisor = runtime.Supervisor(self.database, self.server.credentials)
        with patch('holocron.worker.datetime') as clock, patch('holocron.worker.fetch_public_source', return_value=SOURCE_FIXTURE), patch('holocron.worker.chatgpt_analysis', side_effect=analyze):
            clock.now.side_effect = clock_now
            self.assertEqual(supervisor.tick_analysis(), 'proposed')
        self.assertEqual(models, ['updated-model'])
        self.assertIn('updated-model', self.request('/processing/attempts/1')[1])

    def test_revoked_host_before_worker_claim_prevents_network_and_inference(self):
        from holocron import runtime
        self.configure(hours_start='00:00', hours_end='00:00', allowed_hosts='example.com', hosts_consent='yes',
                       auto_approve_personal_links='no')
        self.request('/capture', data=dict(url='https://example.com/revoked', note='Still retained'))
        changed = False
        def clock_now(_):
            nonlocal changed
            if not changed:
                changed = True
                self.configure(hours_start='00:00', hours_end='00:00', allowed_hosts='',
                               auto_approve_personal_links='no')
            return datetime.fromisoformat('2026-12-12T12:00:00+00:00')
        reads, inference = [], []
        def read(url, max_bytes, *, html_only=True):
            reads.append(url)
            return 'User-agent: *\nAllow: /\n' if url.endswith('robots.txt') else '<p>Allowed public text.</p>'
        def analyze(payload, **kwargs):
            inference.append(payload)
            return ANALYSIS_FIXTURE
        supervisor = runtime.Supervisor(self.database, self.server.credentials)
        with patch('holocron.worker.datetime') as clock, patch('holocron.worker._read_public', side_effect=read), patch('holocron.worker.chatgpt_analysis', side_effect=analyze):
            clock.now.side_effect = clock_now
            self.assertEqual(supervisor.tick_analysis(), 'error')
        self.assertEqual(reads, [])
        self.assertEqual(inference, [])
        body = self.request('/items/1')[1]
        self.assertIn('approve this publisher host in Settings', body)
        self.assertIn('Still retained', body)
        self.assertIn('No model inference performed', self.request('/processing/attempts/1')[1])

    def test_proven_local_failure_releases_cap_for_other_analysis(self):
        self.configure(hours_start='00:00', hours_end='00:00', workload_cap='1')
        for name in ('blocked', 'useful'):
            self.request('/capture', data=dict(url='https://example.com/' + name))
        def source(url):
            if url.endswith('/blocked'):
                raise ValueError('Approve this publisher host in Settings before acquisition.')
            return SOURCE_FIXTURE
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:00:00+00:00')
            with self.assertRaises(ValueError):
                worker.process_next(self.database, fetcher=source, analyzer=lambda _: ANALYSIS_FIXTURE, app_managed=True)
        self.assertIn('Approve this publisher host in Settings before acquisition.', self.request('/processing')[1].split('<h2>Work backlog</h2>')[1])
        self.assertEqual(self.run_at('2026-12-12T12:01:00+00:00'), 'proposed')
        self.assertIn('No model inference performed', self.request('/processing/attempts/1')[1])
        self.configure(hours_start='00:00', hours_end='00:00', workload_cap='2')
        self.request('/items/2/refresh', data={})
        self.assertEqual(self.run_at('2026-12-12T12:02:00+00:00'), 'proposed')
        self.request('/capture', data=dict(url='https://example.com/third'))
        self.assertEqual(self.run_at('2026-12-12T12:03:00+00:00'), 'proposed')

    def test_successful_analysis_resets_retry_budget_for_a_later_revision(self):
        from urllib.error import HTTPError
        from email.message import Message
        self.configure(hours_start='00:00', hours_end='00:00')
        self.request('/capture', data=dict(url='https://example.com/revision-retries'))
        def unavailable(_):
            raise HTTPError('https://api.openai.com/v1/responses', 503, 'unavailable', Message(), None)
        for instant in ('12:00', '12:15'):
            with patch('holocron.worker.datetime') as clock:
                clock.now.return_value = datetime.fromisoformat('2026-12-12T' + instant + ':00+00:00')
                with self.assertRaises(HTTPError):
                    worker.process_next(self.database, fetcher=lambda _: SOURCE_FIXTURE, analyzer=unavailable, app_managed=True)
        self.assertEqual(self.run_at('2026-12-12T12:30:00+00:00'), 'proposed')
        self.request('/items/1/refresh', data={})
        revised = dict(SOURCE_FIXTURE, text=SOURCE_FIXTURE['text'] + '\nA later retained revision.')
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:45:00+00:00')
            with self.assertRaises(HTTPError):
                worker.process_next(self.database, fetcher=lambda _: revised, analyzer=unavailable, app_managed=True)
        self.assertIn('Automatic retry 1/3', self.request('/items/1')[1])

    def test_owner_block_stays_manual_under_another_jobs_known_provider_reset(self):
        from urllib.error import HTTPError
        from email.message import Message
        self.configure(hours_start='00:00', hours_end='00:00')
        for name in ('blocked', 'limited'):
            self.request('/capture', data=dict(url='https://example.com/' + name))
        with self.assertRaises(ValueError):
            worker.process_next(self.database, fetcher=lambda _: (_ for _ in ()).throw(ValueError('Unsupported source format; supply source text.')),
                                analyzer=lambda _: ANALYSIS_FIXTURE, app_managed=True)
        headers = Message()
        headers['Retry-After'] = '3600'
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:00:00+00:00')
            with self.assertRaises(HTTPError):
                worker.process_next(self.database, fetcher=lambda _: SOURCE_FIXTURE,
                                    analyzer=lambda _: (_ for _ in ()).throw(HTTPError('https://api.openai.com/v1/responses', 429, 'limit', headers, None)), app_managed=True)
        with patch('holocron.scheduling.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:01:00+00:00')
            clock.fromisoformat.side_effect = datetime.fromisoformat
            body = self.request('/items/1')[1]
        self.assertIn('Unsupported source format; supply source text.', body)
        self.assertIn('Next eligible: owner action required', body)
        self.assertNotIn('Next eligible: 2026-', body)

    def test_waiting_job_lease_expiry_still_respects_its_processing_hours(self):
        import threading
        self.configure()
        for name in ('running', 'waiting'):
            self.request('/capture', data=dict(url='https://example.com/' + name))
        self.request('/jobs/1/process-now', data={})
        entered, release = threading.Event(), threading.Event()
        outcomes = []
        def analyze(_):
            entered.set()
            release.wait(10)
            return ANALYSIS_FIXTURE
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:00:00+00:00')
            thread = threading.Thread(target=lambda: outcomes.append(worker.process_next(self.database,
                fetcher=lambda _: SOURCE_FIXTURE, analyzer=analyze, app_managed=True)))
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                with patch('holocron.scheduling.datetime') as schedule_clock:
                    schedule_clock.now.return_value = datetime.fromisoformat('2026-12-12T12:01:00+00:00')
                    schedule_clock.fromisoformat.side_effect = datetime.fromisoformat
                    self.assertIn('Next eligible: 2026-12-12 22:00 +0100 Europe/Madrid', self.request('/items/2')[1])
            finally:
                release.set()
                thread.join(5)
        self.assertEqual(outcomes, ['proposed'])

    def test_expired_preparation_releases_cap_but_unknown_inference_keeps_it(self):
        self.configure(hours_start='00:00', hours_end='00:00', workload_cap='1')
        for name in ('preparation', 'inference', 'waiting'):
            self.request('/capture', data=dict(url='https://example.com/' + name))
        def crash(_):
            raise KeyboardInterrupt('simulated worker interruption')
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:00:00+00:00')
            with self.assertRaises(KeyboardInterrupt):
                worker.process_next(self.database, fetcher=crash, analyzer=lambda _: ANALYSIS_FIXTURE, app_managed=True)
        self.request('/jobs/2/priority', data=dict(priority='20'))
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:06:00+00:00')
            with self.assertRaises(KeyboardInterrupt):
                worker.process_next(self.database, fetcher=lambda _: SOURCE_FIXTURE, analyzer=crash, app_managed=True)
        self.request('/jobs/3/priority', data=dict(priority='30'))
        self.assertEqual(self.run_at('2026-12-12T12:12:00+00:00'), 'idle')
        self.assertEqual(self.run_at('2026-12-13T12:06:00+00:00'), 'proposed')

    def test_local_credentials_and_oauth_refresh_refusal_require_auth_owner_action(self):
        import json
        from urllib.error import HTTPError
        from email.message import Message
        self.configure(hours_start='00:00', hours_end='00:00', workload_cap='1')
        self.request('/capture', data=dict(url='https://example.com/auth-boundary'))
        credentials = self.server.credentials
        credentials.chmod(0o600)
        variants = ({}, {'client_id': 'fixture', 'scopes': ['chatgpt.tokens.use.direct'],
                         'expires_at': 0, 'refresh_token': 'fixture-refresh'})
        for record in variants:
            credentials.write_text(json.dumps(record))
            with patch('holocron.worker.fetch_public_source', return_value=SOURCE_FIXTURE), patch('holocron.chatgpt_auth.urlopen', side_effect=HTTPError('https://auth.openai.com/api/accounts/oauth/token', 400, 'refused', Message(), None)):
                with self.assertRaises(worker.ProviderPause):
                    worker.process_next(self.database, app_managed=True, runtime_credentials=credentials)
            body = self.request('/items/1')[1]
            self.assertIn('authentication', body.lower())
            self.assertIn('Next eligible: owner action required', body)
            self.assertEqual(self.request('/jobs/1/process-now', data={})[0], 200)
            self.assertEqual(self.run_at('2026-12-15T12:00:00+00:00'), 'idle')
            self.request('/jobs/1/retry', data={})
        self.assertIn('No model inference performed', self.request('/processing/attempts/2')[1])

    def test_oauth_refresh_throttle_resumes_at_observed_reset_without_owner_recovery(self):
        import json
        from urllib.error import HTTPError
        from email.message import Message
        from test_processing_usage import _FakeHTTPResponse, _sse_envelope
        self.configure(hours_start='00:00', hours_end='00:00', workload_cap='1',
                       allowed_hosts='example.com', hosts_consent='yes')
        self.request('/capture', data=dict(url='https://example.com/oauth-throttle'))
        credentials = self.server.credentials
        record = {'client_id': 'fixture', 'scopes': ['chatgpt.tokens.use.direct'],
                  'expires_at': 0, 'refresh_token': 'fixture-refresh'}
        credentials.write_text(json.dumps(record))
        credentials.chmod(0o600)
        headers = Message()
        headers['Retry-After'] = '3600'
        with patch('holocron.worker.datetime') as clock, patch('holocron.worker.fetch_public_source', return_value=SOURCE_FIXTURE), patch('holocron.chatgpt_auth.urlopen', side_effect=HTTPError('https://auth.openai.com/api/accounts/oauth/token', 429, 'limit', headers, None)), patch('holocron.worker.urllib.request.urlopen', side_effect=AssertionError('No model request before authorization')):
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:00:00+00:00')
            with self.assertRaises(HTTPError):
                worker.process_next(self.database, app_managed=True, runtime_credentials=credentials)
        attempt = self.request('/processing/attempts/1')[1]
        self.assertIn('authenticate', attempt)
        self.assertIn('No model inference performed', attempt)
        self.assertIn('observed reset', self.request_at('2026-12-12T12:59:00+00:00', '/items/1')[1])
        self.request('/jobs/1/process-now', data={})
        self.stop_server()
        self.start_server()
        self.assertEqual(self.run_at('2026-12-12T12:59:00+00:00'), 'idle')
        # A fresh fixture token models successful authorization after the reset.
        # The cap remains one: the failed refresh must not consume its reservation.
        credentials.write_text(json.dumps(dict(record, expires_at=4102444800, access_token='fixture-access')))
        events = _sse_envelope(
            {'type': 'response.output_text.delta', 'delta': json.dumps(ANALYSIS_FIXTURE)},
            {'type': 'response.completed', 'response': {'status': 'completed'}})
        with patch('holocron.worker.datetime') as clock, patch('holocron.worker.fetch_public_source', return_value=SOURCE_FIXTURE), patch('holocron.worker.urllib.request.urlopen', return_value=_FakeHTTPResponse(events)):
            clock.now.return_value = datetime.fromisoformat('2026-12-12T13:00:00+00:00')
            self.assertEqual(worker.process_next(self.database, app_managed=True, runtime_credentials=credentials), 'proposed')
        self.assertIn(ANALYSIS_FIXTURE['brief_summary'], self.request('/items/1')[1])

    def test_auth_failure_with_observed_reset_still_requires_owner_recovery(self):
        from urllib.error import HTTPError
        from email.message import Message
        self.configure(hours_start='00:00', hours_end='00:00')
        self.request('/capture', data=dict(url='https://example.com/auth-reset'))
        headers = Message()
        headers['Retry-After'] = '3600'
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:00:00+00:00')
            with self.assertRaises(HTTPError):
                worker.process_next(self.database, fetcher=lambda _: SOURCE_FIXTURE,
                    analyzer=lambda _: (_ for _ in ()).throw(HTTPError('https://api.openai.com/v1/responses', 401, 'auth', headers, None)), app_managed=True)
        self.request('/capture', data=dict(url='https://example.com/other-auth-wait'))
        self.request('/jobs/2/process-now', data={})
        self.assertEqual(self.run_at('2026-12-12T12:59:00+00:00'), 'idle')
        self.assertEqual(self.run_at('2026-12-12T13:01:00+00:00'), 'idle')
        self.assertIn('authentication/access failure', self.request('/items/1')[1].lower())
        self.request('/jobs/1/retry', data={})
        self.assertEqual(self.run_at('2026-12-12T13:02:00+00:00'), 'proposed')

    def test_owner_auth_retry_before_reset_preserves_observed_not_before(self):
        from urllib.error import HTTPError
        from email.message import Message
        self.configure(hours_start='00:00', hours_end='00:00')
        self.request('/capture', data=dict(url='https://example.com/early-auth-retry'))
        headers = Message()
        headers['Retry-After'] = '3600'
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:00:00+00:00')
            with self.assertRaises(HTTPError):
                worker.process_next(self.database, fetcher=lambda _: SOURCE_FIXTURE,
                    analyzer=lambda _: (_ for _ in ()).throw(HTTPError('https://api.openai.com/v1/responses', 401, 'auth', headers, None)), app_managed=True)
        self.request('/jobs/1/retry', data={})
        self.stop_server()
        self.start_server()
        self.assertEqual(self.run_at('2026-12-12T12:59:00+00:00'), 'idle')
        self.assertEqual(self.run_at('2026-12-12T13:00:00+00:00'), 'proposed')

    def test_resolved_origin_stays_terminal_under_scheduling_process_now_and_auth_pause(self):
        from urllib.error import HTTPError
        from email.message import Message
        self.configure()
        self.request('/capture', data=dict(url='https://www.linkedin.com/posts/origin-post', note='SECRET-ORIGIN-NOTE'))
        self.assertEqual(self.request('/jobs/1/process-now', data={})[0], 200)
        status, _, target_loc = self.request('/items/1/recover/link', data=dict(
            url='https://example.com/recovered-article', note='SECRET-RECOVERY-NOTE'))
        self.assertEqual(status, 200)
        self.assertTrue(target_loc.endswith('/items/2'))
        origin_doc = self.request_at('2026-12-12T12:00:00+00:00', '/items/1')[1]
        self.assertIn('Linked to direct source; no further work on this capture', origin_doc)
        self.assertIn('SECRET-ORIGIN-NOTE', origin_doc)
        self.assertIn('href="/items/2"', origin_doc)
        self.assertNotIn('action="/jobs/1/process-now"', origin_doc)
        self.assertNotIn('action="/jobs/1/retry"', origin_doc)
        self.assertNotIn('Scheduled wait', origin_doc)
        self.assertNotIn('owner action required', origin_doc.lower())
        monitor = self.request_at('2026-12-12T12:00:00+00:00', '/processing')[1]
        self.assertIn('Next eligible: resolved', monitor)
        self.assertIn('Linked to direct source; no further work on this capture', monitor)
        self.assertNotIn('action="/jobs/1/process-now"', monitor)
        self.assertNotIn('action="/jobs/1/retry"', monitor)
        self.assertEqual(self.request('/jobs/1/process-now', data={})[0], 400)
        fetched = []
        def fetch(url):
            fetched.append(url)
            return SOURCE_FIXTURE
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:00:00+00:00')
            self.assertEqual(worker.process_next(self.database, fetcher=fetch,
                                                 analyzer=lambda _: ANALYSIS_FIXTURE, app_managed=True), 'idle')
        self.assertEqual(fetched, [])
        self.assertEqual(self.request('/jobs/2/process-now', data={})[0], 200)
        headers = Message()
        headers['Retry-After'] = '3600'
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:00:00+00:00')
            with self.assertRaises(HTTPError):
                worker.process_next(self.database, fetcher=fetch,
                    analyzer=lambda _: (_ for _ in ()).throw(HTTPError('https://api.openai.com/v1/responses', 401, 'auth', headers, None)), app_managed=True)
        self.assertEqual(fetched, ['https://example.com/recovered-article'])
        origin_under_auth = self.request_at('2026-12-12T12:30:00+00:00', '/items/1')[1]
        self.assertIn('Linked to direct source; no further work on this capture', origin_under_auth)
        self.assertNotIn('owner action required', origin_under_auth.lower())
        # Retrying a resolved origin must not requeue it or clear the backlog auth pause.
        self.request('/jobs/1/retry', data={})
        self.assertEqual(self.run_at('2026-12-12T13:05:00+00:00'), 'idle')
        self.assertEqual(self.run_at('2026-12-12T21:00:00+00:00'), 'idle')
        self.request('/jobs/2/retry', data={})
        self.stop_server()
        self.start_server()
        self.assertEqual(self.run_at('2026-12-12T21:00:00+00:00'), 'proposed')
        self.assertEqual(self.run_at('2026-12-12T21:05:00+00:00'), 'idle')
        target_doc = self.request_at('2026-12-12T21:05:00+00:00', '/items/2')[1]
        self.assertIn(ANALYSIS_FIXTURE['brief_summary'], target_doc)
        self.assertIn('SECRET-ORIGIN-NOTE', target_doc)
        self.assertIn('SECRET-RECOVERY-NOTE', target_doc)
        self.assertIn('https://www.linkedin.com/posts/origin-post', target_doc)
        # Retrying a completed job must also leave an active auth pause intact.
        self.request('/capture', data=dict(url='https://example.com/after-complete'))
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T21:10:00+00:00')
            with self.assertRaises(HTTPError):
                worker.process_next(self.database, fetcher=fetch,
                    analyzer=lambda _: (_ for _ in ()).throw(HTTPError('https://api.openai.com/v1/responses', 401, 'auth', Message(), None)), app_managed=True)
        self.request('/jobs/2/retry', data={})
        self.assertEqual(self.run_at('2026-12-12T21:15:00+00:00'), 'idle')

    def test_recovered_and_pasted_text_targets_respect_schedule_cap_accounting_and_retry_reset(self):
        from urllib.error import HTTPError
        from email.message import Message
        self.configure(workload_cap='1')
        self.request('/capture', data=dict(url='https://www.linkedin.com/posts/cap-origin', note='SECRET-LINKED-NOTE'))
        status, _, target_loc = self.request('/items/1/recover/link', data=dict(
            url='https://example.com/recovered-cap-target', note='SECRET-RECOVERY-NOTE'))
        self.assertEqual(status, 200)
        self.assertTrue(target_loc.endswith('/items/2'))
        status, _, pasted_loc = self.request('/capture/text', data=dict(
            title='Pasted standalone post', coverage='full',
            source_text='Standalone evidence passage one.\nStandalone evidence passage two.',
            note='SECRET-PASTED-NOTE'))
        self.assertEqual(status, 200)
        self.assertTrue(pasted_loc.endswith('/items/3'))
        self.assertEqual(self.run_at('2026-12-12T12:00:00+00:00'), 'idle')
        monitor = self.request_at('2026-12-12T12:00:00+00:00', '/processing')[1]
        self.assertIn('0 total', monitor)
        self.assertIn('0 analysis admissions in the last rolling 24 hours', monitor)
        self.assertIn('Scheduled wait', monitor)
        self.assertNotIn('SECRET-', monitor)
        # Outside-hours acquire_only acquires the direct-link target once without spending cap or touching resolved/pasted items.
        fetched = []
        def fetch(url):
            fetched.append(url)
            return SOURCE_FIXTURE
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:00:00+00:00')
            self.assertEqual(worker.process_next(self.database, fetcher=fetch, acquire_only=True, app_managed=True), 'acquired')
            self.assertEqual(worker.process_next(self.database, fetcher=fetch, acquire_only=True, app_managed=True), 'idle')
        self.assertEqual(fetched, ['https://example.com/recovered-cap-target'])
        self.assertIn('0 analysis admissions in the last rolling 24 hours',
                      self.request_at('2026-12-12T12:00:00+00:00', '/processing')[1])
        # Process-now on recovered target bypasses hours once and fills the rolling-24h cap.
        self.assertEqual(self.request('/jobs/2/process-now', data={})[0], 200)
        payloads = []
        def analyze(payload):
            payloads.append(payload)
            self.assertNotIn('SECRET-', repr(payload))
            return ANALYSIS_FIXTURE
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-12T12:00:00+00:00')
            self.assertEqual(worker.process_next(self.database, fetcher=fetch, analyzer=analyze, app_managed=True), 'proposed')
        self.assertEqual(self.request('/jobs/3/process-now', data={})[0], 200)
        self.assertEqual(self.run_at('2026-12-12T21:00:00+00:00'), 'idle')
        capped = self.request_at('2026-12-12T21:00:00+00:00', '/processing')[1]
        self.assertIn('1 analysis admissions in the last rolling 24 hours', capped)
        self.assertIn('Workload cap reached', capped)
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-13T12:00:00+00:00')
            self.assertEqual(worker.process_next(self.database, fetcher=fetch, analyzer=analyze, app_managed=True), 'proposed')
        self.assertEqual(len(payloads), 2)
        self.assertEqual(payloads[0]['url'], 'https://example.com/recovered-cap-target')
        self.assertEqual(payloads[1]['provenance'], 'owner-supplied')
        done_monitor = self.request_at('2026-12-13T12:05:00+00:00', '/processing')[1]
        self.assertIn('3 total', done_monitor)  # 1 source_acquisition + 2 source_analysis
        self.assertNotIn('SECRET-', done_monitor)
        self.assertEqual(self.run_at('2026-12-13T12:05:00+00:00'), 'idle')
        # Supplying pasted text to recover a job that exhausted 3 automatic failures resets its retry budget.
        self.configure(hours_start='00:00', hours_end='00:00', workload_cap='')
        self.request('/capture', data=dict(url='https://example.com/flaky-then-pasted'))
        def unavailable(_):
            raise HTTPError('https://api.openai.com/v1/responses', 503, 'unavailable', Message(), None)
        for instant in ('12:00', '12:15', '12:30'):
            with patch('holocron.worker.datetime') as clock:
                clock.now.return_value = datetime.fromisoformat('2026-12-14T' + instant + ':00+00:00')
                with self.assertRaises(HTTPError):
                    worker.process_next(self.database, fetcher=lambda _: SOURCE_FIXTURE,
                                        analyzer=unavailable, app_managed=True)
        self.assertIn('Automatic retry limit', self.request_at('2026-12-14T12:35:00+00:00', '/items/4')[1])
        status, _, _ = self.request('/items/4/recover/text', data=dict(
            title='Recovered pasted text', coverage='full',
            source_text='Owner-supplied recovered text passage for fresh analysis attempt.'))
        self.assertEqual(status, 200)
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-12-14T13:00:00+00:00')
            with self.assertRaises(HTTPError):
                worker.process_next(self.database, fetcher=lambda _: SOURCE_FIXTURE,
                                    analyzer=unavailable, app_managed=True)
        self.assertIn('Automatic retry 1/3', self.request_at('2026-12-14T13:01:00+00:00', '/items/4')[1])

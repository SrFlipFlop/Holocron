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

    def test_schedule_selection_and_restart(self):
        self.configure()
        self.request('/capture', data=dict(url='https://example.com/first', note='Retained'))
        self.request('/capture', data=dict(url='https://example.com/second'))
        self.assertEqual(self.run_at('2026-12-12T12:00:00+00:00'), 'idle')
        body = self.request('/processing')[1]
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
        self.assertIn('Workload cap reached', self.request('/processing')[1])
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
        self.assertIn('observed reset', self.request('/items/1')[1])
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
        self.configure(hours_start='00:00', hours_end='00:00', allowed_hosts='example.com', hosts_consent='yes')
        self.request('/capture', data=dict(url='https://example.com/revoked', note='Still retained'))
        changed = False
        def clock_now(_):
            nonlocal changed
            if not changed:
                changed = True
                self.configure(hours_start='00:00', hours_end='00:00', allowed_hosts='')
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
        self.assertIn('Approve this publisher host in Settings', body)
        self.assertIn('Still retained', body)
        self.assertIn('No model inference performed', self.request('/processing/attempts/1')[1])

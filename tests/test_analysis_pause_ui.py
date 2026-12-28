"""Analysis availability is explained through the same HTTP pages used to capture."""
import unittest
from pathlib import Path

import test_capture
from holocron import app, runtime


class AnalysisPauseUITest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def enable_analysis(self):
        credentials = Path(self.directory.name) / 'fixture-auth.json'
        credentials.write_text('{}')
        with app.connect(self.database) as connection:
            runtime.save(connection, {'analysis_enabled': 'yes', 'plan_consent': 'yes',
                         'hosts_consent': 'yes', 'model': 'fixture',
                         'allowed_hosts': 'example.com'}, credentials)

    def test_map_and_inbox_explain_paused_analysis_next_to_capture_and_queue(self):
        self.request('/capture', data={'url': 'https://example.com/article'})
        home = self.request('/')[1]
        home_main = home.split('<main', 1)[1].split('</main>', 1)[0]
        self.assertNotIn('<p class="warning"><strong>Background analysis is paused.</strong>', home_main)
        self.assertNotIn('Background analysis is paused.', home_main)
        self.assertIn('Engine paused', home)
        engine = self.request("/engine")[1]
        self.assertIn('Paused', engine)
        self.assertIn('Links and notes are saved. Queued background work will resume when analysis is enabled.', engine)
        self.assertIn('An active analysis may finish.', engine)
        self.assertIn('href="/engine"', home)
        self.assertIn('1 waiting job', home)

        library = self.request('/library')[1]
        library_main = library.split('<main', 1)[1].split('</main>', 1)[0]
        self.assertNotIn('Background analysis is paused', library_main)
        self.assertIn('href="/engine"', library)
        self.assertIn('Engine paused', library)

        inbox = self.request('/inbox')[1]
        self.assertIn('Background analysis is paused', inbox)
        self.assertIn('Links and notes are saved. Queued background work will resume when analysis is enabled.', inbox)
        self.assertIn('href="/settings">Enable analysis in Settings</a>', inbox)
        self.assertLess(inbox.index('Background analysis is paused'), inbox.index('<h2>Source items</h2>'))
        self.assertIn('1 waiting job', inbox)

        self.enable_analysis()
        home_live = self.request('/')[1]
        self.assertNotIn('Engine paused', home_live)
        self.assertNotIn('Links and notes are saved. Queued background work will resume when analysis is enabled.', home_live)
        self.assertIn('Working', home_live)
        self.assertIn('Waiting for analysis', home_live)

        inbox_live = self.request('/inbox')[1]
        self.assertNotIn('Background analysis is paused', inbox_live)
        self.assertIn('Waiting for analysis', inbox_live)

    def test_reader_explains_pause_for_waiting_and_running_jobs_and_preserves_errors(self):
        self.request('/capture', data={'url': 'https://example.com/article'})
        for state in ('waiting', 'running'):
            with self.subTest(state=state):
                # Seed a persisted worker state, including a previous failure to explain separately.
                with app.connect(self.database) as connection:
                    connection.execute('UPDATE jobs SET status=?,last_error=?',
                                       (state, 'Previous fetch failed <retry>'))
                document = self.request('/items/1')[1]
                self.assertIn('Background analysis is paused' if state == 'running' else 'Analysis is paused', document)
                self.assertIn('This source item and your notes are saved.', document)
                self.assertIn('href="/settings">Enable analysis in Settings</a>', document)
                if state == 'running':
                    self.assertIn('Work: Running', document)
                    self.assertIn('An active analysis may finish.', document)
                self.assertIn('Worker issue: Previous fetch failed &lt;retry&gt;', document)
        self.enable_analysis()
        running = self.request('/items/1')[1]
        self.assertNotIn('analysis is paused', running.lower())
        self.assertIn('Work: Running', running)
        with app.connect(self.database) as connection:
            connection.execute("UPDATE jobs SET status='waiting'")
        waiting = self.request('/items/1')[1]
        self.assertNotIn('analysis is paused', waiting.lower())
        self.assertIn('Waiting for analysis', waiting)

    def test_running_queue_keeps_actual_state_and_explains_background_pause(self):
        self.request('/capture', data={'url': 'https://example.com/article'})
        with app.connect(self.database) as connection:
            connection.execute("UPDATE jobs SET status='running'")
        for path in ('/', '/inbox'):
            document = self.request(path)[1]
            self.assertIn('Analysis in progress', document)
            self.assertIn('An active analysis may finish.', document)
        self.enable_analysis()
        for path in ('/', '/inbox'):
            self.assertIn('Analysis in progress', self.request(path)[1])

    def test_unanalyzed_social_links_explain_public_resolution_and_recovery_actions(self):
        notice = 'This social link is saved. Holocron resolves publicly accessible X and LinkedIn posts'
        for host in ('lnkd.in', 'linkedin.com', 'www.linkedin.com', 'x.com', 'example.com', 'linkedin.com.example.com'):
            with self.subTest(host=host):
                document = self.request('/capture', data={'url': f'https://{host}/post'})[1]
                if host in ('lnkd.in', 'linkedin.com', 'www.linkedin.com', 'x.com'):
                    self.assertIn(notice, document)
                    self.assertIn('href="/settings">Settings</a>', document)
                    self.assertIn('direct-source-link or pasted-text recovery actions below', document)
                    self.assertIn('Analysis is paused', document)
                else:
                    self.assertNotIn(notice, document)

    def test_completed_reader_does_not_show_pause_or_social_capture_guidance(self):
        from holocron.worker import process_next
        self.request('/capture', data={'url': 'https://lnkd.in/post'})
        process_next(self.database, lambda _: {'title': 'Retained fixture', 'publisher': 'Example',
                     'text': 'Retained evidence.'}, lambda _: {'brief_summary': 'Retained summary.',
                     'detailed_summary': 'Detailed retained summary.', 'takeaways': [],
                     'claims': [{'text': 'Retained evidence.', 'passage_id': 1}], 'topic': 'Evidence'})
        document = self.request('/items/1')[1]
        main_content = document.split('<main', 1)[1].split('</main>', 1)[0]
        self.assertIn('Retained summary.', main_content)
        self.assertNotIn('analysis is paused', main_content.lower())
        self.assertNotIn('This social link is saved.', main_content)

"""Incremental topic compilation through the private app and durable worker."""
import re
import unittest

import test_draft_review
import test_topics
from holocron.worker import process_next


class DraftRefreshTest(unittest.TestCase):
    base_case = test_draft_review.DraftReviewTest
    setUp = base_case.setUp
    tearDown = base_case.tearDown
    start_server = base_case.start_server
    stop_server = base_case.stop_server
    request = base_case.request
    analyze = base_case.analyze
    queue_pair = base_case.queue_pair
    compile = base_case.compile
    form = base_case.form
    topic = base_case.topic
    preview = test_topics.TopicTest.preview
    draft = staticmethod(test_topics.TopicTest.draft)

    def test_only_requested_topics_refresh(self):
        self.compile()
        self.analyze('Gamma')
        self.assertEqual(process_next(self.database, analyzer=self.draft), 'proposed')
        self.assertIn('Fresh Gamma', self.request(self.topic)[1])
        self.analyze('Other', 'Testing')
        self.analyze('More', 'Testing')
        self.analyze('Alpha', refresh=True)
        self.assertEqual(process_next(self.database, analyzer=self.draft), 'idle')

    def move_beta(self):
        fields = self.preview(action='move', source='Security', target='Testing', item='2')
        self.assertEqual(self.request('/topics/change', data=fields, csrf=False)[0], 403)
        self.assertEqual(self.request('/topics/change', data=fields)[0], 200)

    def test_batch_survives_retry_and_restart(self):
        self.compile()
        fields = dict(self.form(), decision='correct', claim_0='Owner qualification')
        self.assertEqual(self.request('/topics/review', data=fields)[0], 200)
        self.analyze('Gamma')
        self.analyze('Revised', refresh=True)
        self.move_beta()

        def invalid(payload):
            self.assertEqual([p['version'] for p in payload['passages']], [4, 3])
            self.assertNotIn('Owner qualification', str(payload))
            return dict(claims=[dict(text='Uncited')])

        with self.assertRaisesRegex(ValueError, 'citation'):
            process_next(self.database, analyzer=invalid)
        self.stop_server()
        self.start_server()
        self.assertEqual(self.request(self.topic, password=None)[0], 401)
        jobs = self.request('/processing')[1].split('</article>')
        retries = [path for job in jobs if 'Topic compilation · Security' in job
                   for path in re.findall(r'action="(/jobs/\d+/retry)"', job)]
        self.assertEqual(len(retries), 1)
        self.assertEqual(self.request(retries[0], data={})[0], 200)
        self.assertEqual(process_next(self.database, analyzer=self.draft), 'proposed')
        self.assertEqual(process_next(self.database, analyzer=self.draft), 'idle')
        proc_jobs = self.request('/processing')[1].split('</article>')
        self.assertFalse(any('/retry' in job for job in proc_jobs if 'Topic compilation · Security' in job))
        body = self.request(self.topic)[1]
        for fragment in ('Fresh Revised', 'Fresh Gamma', 'Owner qualification'):
            self.assertIn(fragment, body)
        self.assertIn('/sources/1#passage-1', self.request('/pages/1')[1])

    def test_change_links_while_pending_and_after_stale_result(self):
        self.compile()
        self.analyze('Gamma')
        self.analyze('Revised', refresh=True)

        def delayed(payload):
            running_jobs = self.request('/processing')[1].split('</article>')
            self.assertTrue(any('State: running' in job and '/retry' not in job
                                for job in running_jobs if 'Topic compilation · Security' in job))
            self.move_beta()
            return self.draft(payload)

        self.assertEqual(process_next(self.database, analyzer=delayed), 'superseded')
        for state in ('waiting', 'Generated draft'):
            body = self.request(self.topic)[1]
            self.assertIn(state, body)
            self.assertIn('Evidence changes', body)
            for label, version in [('Added', 3), ('Removed', 2), ('Revised', 4)]:
                self.assertIn(f'{label} <a href="/sources/{version}"', body)
            self.assertIn('previously <a href="/sources/1"', body)
            if state == 'waiting':
                self.assertEqual(process_next(self.database, analyzer=self.draft), 'proposed')
        self.assertNotIn('Fresh Beta', body)

    def test_paused_queue_drops_ineligible_topic(self):
        self.queue_pair()
        self.assertIn('/jobs/3/process-now', self.request('/processing')[1])
        self.move_beta()
        self.assertNotIn('/jobs/3/process-now', self.request('/processing')[1])
        self.assertEqual(process_next(self.database, analyzer=self.draft), 'idle')

    def test_request_follows_rename_then_merge(self):
        self.compile()
        self.analyze('Gamma', 'Testing')
        for action, source, target in [('rename', 'Security', 'Safety'), ('merge', 'Safety', 'Testing')]:
            fields = self.preview(action=action, source=source, target=target)
            self.assertEqual(self.request('/topics/change', data=fields)[0], 200)
        self.assertEqual(process_next(self.database, analyzer=self.draft), 'proposed')
        self.assertIn('Fresh Gamma', self.request('/topics?name=Testing')[1])
        self.assertEqual(process_next(self.database, analyzer=self.draft), 'idle')

    def test_legacy_review_changes_base_then_membership(self):
        self.compile()
        self.request('/proposals/1/review', data=dict(decision='accept'))
        self.assertEqual(process_next(self.database, analyzer=self.draft), 'proposed')
        self.analyze('Gamma')
        self.request('/proposals/2/review', data=dict(decision='correct', topic='Testing', acknowledge='yes'))
        self.assertEqual(process_next(self.database, analyzer=self.draft), 'proposed')
        body = self.request(self.topic)[1]
        self.assertIn('Fresh Gamma', body)
        self.assertNotIn('Fresh Beta', body)

    def test_pure_rename_of_published_topic_skips_compilation(self):
        self.compile()
        fields = dict(self.form(), decision='accept')
        self.assertEqual(self.request('/topics/review', data=fields)[0], 200)
        rename = self.preview(action='rename', source='Security', target='Safety')
        self.assertEqual(self.request('/topics/change', data=rename)[0], 200)
        self.assertEqual(process_next(self.database, analyzer=lambda _: self.fail('redundant inference')), 'idle')
        self.assertIn('Published draft covers the current evidence.', self.request('/topics?name=Safety')[1])

    def test_pure_rename_preserves_unpublished_draft_without_recompiling(self):
        self.compile()
        rename = self.preview(action='rename', source='Security', target='Safety')
        self.assertEqual(self.request('/topics/change', data=rename)[0], 200)
        self.assertEqual(process_next(self.database, analyzer=lambda _: self.fail('duplicate inference')), 'idle')
        renamed = self.request('/topics?name=Safety')[1]
        self.assertIn('Generated draft · unpublished', renamed)
        self.assertIn('Review draft', renamed)
        draft_id = re.search(r'name="draft" value="(\d+)"', renamed)[1]
        revision = re.search(r'name="revision" value="(\d+)"', renamed)[1]
        self.assertEqual(
            self.request('/topics/review', data=dict(draft=draft_id, revision=revision, decision='accept'))[0], 200)
        self.assertIn('Published draft covers the current evidence.', self.request('/topics?name=Safety')[1])

    def test_drop_below_two_members_wraps_changes_in_topic_card(self):
        self.compile()
        self.move_beta()
        body = self.request(self.topic)[1]
        self.assertIn('<section class="topic-card"><h3>Evidence changes since the previous draft</h3>', body)

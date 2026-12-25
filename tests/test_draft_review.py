"""Private, additive publication through the topic and knowledge readers."""
import re
import unittest

import test_topics
from holocron.worker import process_next


class DraftReviewTest(unittest.TestCase):
    setUp = test_topics.TopicTest.setUp
    tearDown = test_topics.TopicTest.tearDown
    start_server = test_topics.TopicTest.start_server
    stop_server = test_topics.TopicTest.stop_server
    request = test_topics.TopicTest.request
    analyze = test_topics.TopicTest.analyze
    queue_pair = test_topics.TopicTest.queue_pair
    topic = '/topics?name=Security'
    route = '/topics/review'

    def compile(self):
        self.queue_pair()
        self.assertEqual(process_next(self.database, analyzer=test_topics.TopicTest.draft), 'proposed')

    def form(self):
        body = self.request(self.topic)[1]
        match = re.search(r'name="draft" value="(\d+)"', body)
        self.assertIsNotNone(match)
        return dict(draft=match[1], revision=re.search(r'name="revision" value="(\d+)"', body)[1])

    def test_explicit_acceptance(self):
        self.compile()
        fields = dict(self.form(), decision='accept')
        self.assertEqual(self.request(self.route, data=fields, password=None)[0], 401)
        self.assertEqual(self.request(self.route, data=fields, csrf=False)[0], 403)
        self.assertEqual(self.request('/pages/1')[0], 404)
        self.assertEqual(self.request(self.route, data=fields)[0], 200)
        page = self.request('/pages/1')[1]
        for fragment in ('Fresh Alpha', 'Fresh Beta', '/sources/1#passage-1',
                         '/sources/2#passage-2', 'Draft #1 · accept'):
            self.assertIn(fragment, page)
        self.assertEqual(self.request(self.route, data=fields)[0], 400)

    def test_defer_then_reject_across_restart(self):
        self.compile()
        old = self.form()
        self.assertEqual(self.request(self.route, data=dict(old, decision='defer'))[0], 200)
        self.stop_server()
        self.start_server()
        self.assertEqual(self.request(self.route, data=dict(old, decision='accept'))[0], 400)
        fields = self.form()
        status, body, _ = self.request(self.route, data=dict(fields, decision='reject'))
        self.assertEqual(status, 200)
        self.assertIn('Draft #1 · defer', body)
        self.assertIn('Draft #1 · reject', body)
        self.assertNotIn('action="/topics/review"', body)
        self.assertEqual(self.request(self.route, data=dict(fields, decision='accept'))[0], 400)
        self.assertEqual(self.request('/pages/1')[0], 404)

    def test_correct_then_accept_next_draft(self):
        self.compile()
        corrected = 'Owner <qualification>'
        fields = dict(self.form(), decision='correct', claim_0=corrected)
        self.assertEqual(self.request(self.route, data=fields)[0], 200)
        self.stop_server()
        self.start_server()
        self.request('/capture', data=dict(url='https://example.com/Gamma', note='private memo'))
        seen = []

        def analyze(payload):
            seen.append(str(payload))
            return dict(brief_summary='Gamma', detailed_summary='Gamma', takeaways=[],
                        claims=[dict(text='Gamma', passage_id=1)], topic='Security')

        process_next(self.database, lambda _: dict(title='Gamma', publisher='Lab', text='Gamma'), analyze)
        self.request('/topics/compile', data=dict(topic='Security'))

        def generate(payload):
            seen.append(str(payload))
            return test_topics.TopicTest.draft(payload)

        self.assertEqual(process_next(self.database, analyzer=generate), 'proposed')
        self.assertEqual(len(seen), 2)
        for payload in seen:
            self.assertNotIn('private memo', payload)
            self.assertNotIn(corrected, payload)
        topic = self.request(self.topic)[1]
        for fragment in ('Currently published', 'Owner &lt;qualification&gt;', 'Fresh Gamma', 'Draft #1 · correct'):
            self.assertIn(fragment, topic)
        self.assertEqual(self.request(self.route, data=dict(self.form(), decision='accept'))[0], 200)
        page = self.request('/pages/1')[1]
        for fragment in ('Owner &lt;qualification&gt;', 'Fresh Gamma', '/sources/1#passage-1',
                         '/sources/3#passage-3', '/pages/1/versions/1', 'Human edits'):
            self.assertIn(fragment, page)
        previous = self.request('/pages/1/versions/1')[1]
        self.assertIn('Owner &lt;qualification&gt;', previous)
        self.assertNotIn('Fresh Gamma', previous)
        self.assertNotIn('Fresh Alpha', previous)

    def test_publication_alone_does_not_prompt_another_compilation(self):
        self.compile()
        self.request(self.route, data=dict(self.form(), decision='accept'))
        self.stop_server()
        self.start_server()
        status, body, _ = self.request('/topics/compile', data=dict(topic='Security'))
        self.assertEqual(status, 200)
        self.assertEqual(process_next(self.database, analyzer=test_topics.TopicTest.draft), 'idle')
        self.assertNotIn('action="/topics/compile"', body)
        self.assertNotIn('action="/topics/review"', body)

    def test_changed_page_invalidates_form_and_legacy_edit_survives_upgrade(self):
        import sqlite3
        self.compile()
        stale = self.form()
        status, _, _ = self.request('/proposals/1/review', data=dict(
            decision='correct', claim_0='Legacy correction', acknowledge='yes'))
        self.assertEqual(status, 200)
        self.assertEqual(self.request(self.route, data=dict(stale, decision='accept'))[0], 400)
        self.stop_server()
        # Restore the proposal-only table shape to exercise the in-place upgrade.
        with sqlite3.connect(self.database) as db:
            db.executescript("""
                CREATE TEMP TABLE saved AS SELECT id,page_id,body,citations,human_edited,proposal_id,created_at
                    FROM page_versions;
                DROP TABLE page_versions;
                CREATE TABLE page_versions (
                    id INTEGER PRIMARY KEY, page_id INTEGER NOT NULL REFERENCES knowledge_pages(id),
                    body TEXT NOT NULL, citations TEXT NOT NULL, human_edited INTEGER NOT NULL,
                    proposal_id INTEGER NOT NULL UNIQUE REFERENCES proposals(id), created_at TEXT NOT NULL
                );
                INSERT INTO page_versions SELECT * FROM saved;
            """)
        db.close()
        self.start_server()
        self.request('/topics/compile', data=dict(topic='Security'))
        self.assertEqual(process_next(self.database, analyzer=test_topics.TopicTest.draft), 'proposed')
        self.assertEqual(self.request(self.route, data=dict(self.form(), decision='accept'))[0], 200)
        self.assertIn('Legacy correction', self.request('/pages/1')[1])
        old = self.request('/pages/1/versions/1')[1]
        for fragment in ('Legacy correction', '/proposals/1', '/sources/1#passage-1'):
            self.assertIn(fragment, old)

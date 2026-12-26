"""Owner-controlled learning progress through the private app (#73)."""
import re
import sqlite3
import unittest
from unittest.mock import patch

import test_topics
from holocron import db, learning


class LearningProgressTest(unittest.TestCase):
    setUp = test_topics.TopicTest.setUp
    tearDown = test_topics.TopicTest.tearDown
    start_server = test_topics.TopicTest.start_server
    stop_server = test_topics.TopicTest.stop_server
    request = test_topics.TopicTest.request
    analyze = test_topics.TopicTest.analyze
    preview = test_topics.TopicTest.preview

    def mark(self, kind, ref, state, value='mark'):
        return self.request('/learn/progress', data=dict(kind=kind, ref=str(ref), state=state, value=value))

    def states(self, path):
        status, body, _ = self.request(path)
        self.assertEqual(status, 200, path)
        panel = body.split('aria-label="Learning progress">')[1].split('</section>')[0]
        return {state for state in learning.STATES
                if re.search(rf'class="learn-state marked" data-state="{state}"', panel)}

    def counts(self):
        with sqlite3.connect(self.database) as connection:
            return tuple(connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                         for table in ('learning_progress', 'learning_activity'))

    def test_private_access_and_cross_site_protection(self):
        self.analyze('Alpha')
        for path in ('/learn', '/learn/sources/1', '/learn/topics?name=Security'):
            self.assertEqual(self.request(path, password=None)[0], 401)
            self.assertEqual(self.request(path)[0], 200)
        form = dict(kind='source', ref='1', state='explored', value='mark')
        self.assertEqual(self.request('/learn/progress', data=form, password=None)[0], 401)
        self.assertEqual(self.request('/learn/progress', data=form, csrf=False)[0], 403)
        self.assertEqual(self.counts(), (0, 0))
        self.assertEqual(self.request('/learn/progress', data=form)[0], 200)  # 303 followed
        self.assertEqual(self.counts(), (1, 1))
        for path in ('/learn/sources/2', '/learn/sources/0', '/learn/topics?name=Missing', '/learn/topics'):
            self.assertEqual(self.request(path)[0], 404, path)

    def test_choose_from_search_mark_independently_reverse_and_survive_restart(self):
        self.analyze('Alpha')
        self.request('/proposals/1/review', data={'decision': 'accept'})
        results = self.request('/library?q=Alpha')[1]
        self.assertIn('href="/learn/sources/1"', results)
        self.assertIn('href="/learn/topics?name=Security"', results)
        source, topic = '/learn/sources/1', '/learn/topics?name=Security'
        self.assertEqual(self.states(source), set())
        with patch('holocron.learning._now', return_value='2026-12-20T09:00:00+00:00'):
            status, body, url = self.mark('source', 1, 'understood')
        self.assertTrue(url.endswith(source))
        self.assertIn('Marked 2026-12-20', body)
        self.assertEqual(self.states(source), {'understood'})
        self.assertEqual(self.states(topic), set())
        self.mark('source', 1, 'applied')
        self.mark('source', 1, 'applied')  # repeated submit is idempotent
        self.mark('source', 1, 'understood', 'clear')
        self.assertEqual(self.states(source), {'applied'})
        self.stop_server()
        self.start_server()
        self.assertEqual(self.states(source), {'applied'})
        self.mark('source', 1, 'explored')
        self.assertEqual(self.states(source), {'explored', 'applied'})
        with db.connect(self.database) as connection:
            events = learning.history(connection, learning.source_subject(connection, 1))
        self.assertEqual([(e['event'], e['state']) for e in reversed(events)], [
            ('progress_marked', 'understood'), ('progress_marked', 'applied'),
            ('progress_cleared', 'understood'), ('progress_marked', 'explored')])
        body = self.request(source)[1]
        self.assertIn('Cleared understood', body)
        self.assertIn('class="mob-tabbar mobile-only"', body)
        self.assertIn('class="learn-states"', body)
        self.assertIn('href="/items/1"', body)
        overview = self.request('/learn')[1]
        self.assertIn('href="/learn/sources/1"', overview)
        self.assertNotIn('href="/learn/topics?name=Security"', overview)

    def test_reading_alone_changes_no_state(self):
        self.analyze('Alpha')
        self.request('/proposals/1/review', data={'decision': 'accept'})
        for path in ('/items/1', '/items/1/reader', '/sources/1', '/pages/1', '/pages/1/versions/1',
                     '/topics?name=Security', '/library?q=Alpha', '/library?scope=passages',
                     '/learn', '/learn/sources/1', '/learn/topics?name=Security'):
            self.assertEqual(self.request(path)[0], 200, path)
        self.assertEqual(self.counts(), (0, 0))
        self.assertIn('href="/learn/sources/1"', self.request('/items/1')[1])
        self.assertIn('href="/learn/topics?name=Security"', self.request('/topics?name=Security')[1])

    def test_revised_evidence_and_separate_subjects(self):
        self.analyze('Alpha')
        self.request('/proposals/1/review', data={'decision': 'accept'})
        self.analyze('Beta')
        self.mark('source', 1, 'explored')
        self.mark('source', 2, 'understood')
        self.mark('topic', 'Security', 'applied')
        self.analyze('Revised', refresh=True)
        self.request('/proposals/3/review', data={'decision': 'accept', 'acknowledge': 'yes'})
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM source_versions WHERE item_id=1').fetchone()[0], 2)
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM page_versions').fetchone()[0], 2)
        self.stop_server()
        self.start_server()
        self.assertEqual(self.states('/learn/sources/1'), {'explored'})
        self.assertIn('Latest retained version #3', self.request('/learn/sources/1')[1])
        self.assertEqual(self.states('/learn/sources/2'), {'understood'})
        self.assertEqual(self.states('/learn/topics?name=Security'), {'applied'})
        # A renamed topic keeps its progress and history; the old name resolves to it.
        rename = self.preview(action='rename', source='Security', target='Safety')
        self.assertEqual(self.request('/topics/change', data=rename)[0], 200)
        for path in ('/learn/topics?name=Safety', '/learn/topics?name=Security'):
            self.assertEqual(self.states(path), {'applied'})
            self.assertIn('<h1>Safety</h1>', self.request(path)[1])
        self.mark('topic', 'Safety', 'applied', 'clear')
        self.assertEqual(self.states('/learn/topics?name=Safety'), set())
        self.assertEqual(self.states('/learn/sources/1'), {'explored'})

    def test_merged_topics_keep_each_owner_mark(self):
        self.analyze('Alpha', 'Security')
        self.analyze('Beta', 'Testing')
        self.mark('topic', 'Security', 'explored')
        self.mark('topic', 'Testing', 'understood')
        merge = self.preview(action='merge', source='Security', target='Testing')
        self.assertEqual(self.request('/topics/change', data=merge)[0], 200)
        self.assertEqual(self.states('/learn/topics?name=Testing'), {'explored', 'understood'})
        self.mark('topic', 'Testing', 'explored', 'clear')
        self.assertEqual(self.states('/learn/topics?name=Security'), {'understood'})
        with db.connect(self.database) as connection:
            subject = learning.topic_subject(connection, 'Security')
            self.assertEqual(subject, learning.Subject('topic', None, 'Testing'))
            self.assertEqual(len(learning.history(connection, subject)), 3)
            self.assertEqual(learning.subjects(connection), [subject])

    def test_invalid_submissions_are_rejected_without_changes(self):
        self.analyze('Alpha', '<b>Bold</b>')
        for form in (dict(kind='source', ref='1', state='mastered', value='mark'),
                     dict(kind='source', ref='1', state='explored', value='toggle'),
                     dict(kind='source', ref='9', state='explored', value='mark'),
                     dict(kind='source', ref='01', state='explored', value='mark'),
                     dict(kind='topic', ref='Missing', state='explored', value='mark'),
                     dict(kind='page', ref='1', state='explored', value='mark'),
                     dict(kind='source', ref='1', state='explored', value='mark', extra='x'),
                     dict(kind='source', ref='1', state='explored')):
            self.assertEqual(self.request('/learn/progress', data=form)[0], 400, form)
        duplicate = [('kind', 'source'), ('ref', '1'), ('ref', '1'), ('state', 'explored'), ('value', 'mark')]
        self.assertEqual(self.request('/learn/progress', data=duplicate)[0], 400)
        self.assertEqual(self.counts(), (0, 0))
        self.mark('topic', '<b>Bold</b>', 'explored')
        body = self.request('/learn/topics?name=%3Cb%3EBold%3C%2Fb%3E')[1]
        self.assertIn('&lt;b&gt;Bold&lt;/b&gt;', body)
        self.assertNotIn('<b>Bold</b>', body)

    def test_activity_history_is_append_only(self):
        self.analyze('Alpha')
        self.mark('source', 1, 'explored')
        with sqlite3.connect(self.database) as connection:
            for statement in ("UPDATE learning_activity SET state='applied'", 'DELETE FROM learning_activity'):
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(statement)
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("INSERT INTO learning_progress (subject_kind,item_id,topic,state,marked_at) "
                                   "VALUES ('source',1,NULL,'explored','x')")

    def test_upgrade_from_pre_learning_database_preserves_data(self):
        self.analyze('Alpha')
        self.stop_server()
        with sqlite3.connect(self.database) as legacy:
            legacy.executescript('DROP TABLE learning_progress; DROP TABLE learning_activity;')
            before = legacy.execute('SELECT id, canonical_url FROM source_items').fetchall()
        self.start_server()
        self.stop_server()
        self.start_server()  # initialization is idempotent
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute('SELECT id, canonical_url FROM source_items').fetchall(), before)
            triggers = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertLessEqual({'learning_activity_no_update', 'learning_activity_no_delete'}, triggers)
        self.mark('source', 1, 'applied')
        self.assertEqual(self.states('/learn/sources/1'), {'applied'})

    def test_desktop_and_mobile_layout_hooks(self):
        self.analyze('Alpha')
        body = self.request('/learn/sources/1')[1]
        self.assertIn('class="mob-header mobile-only"', body)
        self.assertIn('class="mob-tabbar mobile-only"', body)
        self.assertIn('class="side-nav"', body)
        self.assertEqual(body.count('<article class="learn-state'), 3)
        mobile = body[body.rindex('@media (max-width: 860px)'):]
        self.assertIn('.learn-states { grid-template-columns: minmax(0, 1fr)', mobile)
        self.assertIn('.learn-states { display: grid; grid-template-columns: repeat(3', body)
    def test_every_recorded_learning_event_has_an_explicit_label(self):
        import pathlib
        from holocron import recall
        recorded = set(recall.EVENTS.values())
        for module in ('exercises', 'revisits'):
            text = (pathlib.Path(learning.__file__).parent / f'{module}.py').read_text()
            recorded |= {re.search(r"'((?:exercise|revisit)_[a-z_]+)'", line)[1]
                         for line in text.splitlines() if 'learning.record_activity(' in line}
        self.assertLessEqual({'exercise_requested', 'exercise_reflected', 'exercise_completed',
                              'revisit_requested', 'revisit_postponed', 'revisit_dismissed',
                              'recall_unflagged'}, recorded)
        self.assertEqual(recorded - set(learning.EVENT_LABELS), set())


if __name__ == '__main__':
    unittest.main()

"""Optional revisits after practice, without overdue obligations (#75)."""
from datetime import datetime, timedelta, timezone
import re
import sqlite3
import unittest
from unittest.mock import patch

import test_recall
from holocron import db, learning, revisits

T0 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
SOURCE_PAGE = '/learn/sources/1'
TOPIC_PAGE = '/learn/topics?name=Security'


def at(days=0, hours=0):
    return (T0 + timedelta(days=days, hours=hours)).isoformat()


class OptionalRevisitTest(unittest.TestCase):
    setUp = test_recall.RecallPracticeTest.setUp
    tearDown = test_recall.RecallPracticeTest.tearDown
    start_server = test_recall.RecallPracticeTest.start_server
    stop_server = test_recall.RecallPracticeTest.stop_server
    request = test_recall.RecallPracticeTest.request
    analyze = test_recall.RecallPracticeTest.analyze
    preview = test_recall.RecallPracticeTest.preview
    mark = test_recall.RecallPracticeTest.mark
    states = test_recall.RecallPracticeTest.states
    answer = test_recall.RecallPracticeTest.answer
    prompt_fields = test_recall.RecallPracticeTest.prompt_fields
    published = test_recall.RecallPracticeTest.published

    def clock(self, when):
        return patch('holocron.learning._now', return_value=when)

    def practise(self, kind, ref, when=at()):
        page_version, claim, _ = self.prompt_fields(f'/learn/recall?kind={kind}&ref={ref}')
        with self.clock(when):
            self.assertEqual(self.answer(kind, ref, page_version, claim)[0], 200)

    def revisit(self, kind, ref, action, after=None, when=at(), back=None):
        form = dict(kind=kind, ref=str(ref), action=action)
        if after is not None:
            form['after'] = after
        if back is not None:
            form['back'] = back
        with self.clock(when):
            return self.request('/learn/revisits', data=form)

    def rows(self):
        with sqlite3.connect(self.database) as connection:
            return connection.execute('SELECT subject_kind, item_id, topic, due_at FROM learning_revisits '
                                      'ORDER BY id').fetchall()

    def table_counts(self):
        with sqlite3.connect(self.database) as connection:
            return tuple(connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                         for table in ('learning_revisits', 'learning_activity', 'learning_progress'))

    def panel(self, path, when=at()):
        with self.clock(when):
            status, body, _ = self.request(path)
        self.assertEqual(status, 200, path)
        return body.split('aria-label="Optional revisit">')[1].split('</section>')[0]

    def ready_section(self, path='/learn', when=at()):
        with self.clock(when):
            status, body, _ = self.request(path)
        self.assertEqual(status, 200, path)
        if 'aria-label="Ready to revisit"' not in body:
            return None
        return body.split('aria-label="Ready to revisit">')[1].split('</section>')[0]

    def events(self, subject_getter):
        with db.connect(self.database) as connection:
            return [e['event'] for e in learning.history(connection, subject_getter(connection))]

    def test_revisit_private_access_and_cross_site_protection(self):
        self.published('Alpha')
        self.practise('source', 1)
        form = dict(kind='source', ref='1', action='request', after='3d')
        self.assertEqual(self.request('/learn/revisits', data=form, password=None)[0], 401)
        self.assertEqual(self.request('/learn/revisits', data=form, csrf=False)[0], 403)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.request(SOURCE_PAGE, password=None)[0], 401)
        self.assertEqual(self.request('/learn/revisits')[0], 404)

    def test_request_requires_practice_then_postpone_and_dismiss_persist_across_restart(self):
        self.published('Alpha')
        self.mark('source', 1, 'explored')
        panel = self.panel(SOURCE_PAGE)
        self.assertIn('after you answer a recall prompt', panel)
        self.assertNotIn('name="action"', panel)
        before = self.table_counts()
        self.assertEqual(self.revisit('source', 1, 'request', '3d')[0], 400)
        self.assertEqual(self.table_counts(), before)
        # Skipping a prompt is not practice.
        page_version, claim, _ = self.prompt_fields('/learn/recall?kind=source&ref=1')
        self.answer('source', 1, page_version, claim, action='skip', answer=None)
        self.assertEqual(self.revisit('source', 1, 'request', '3d')[0], 400)
        self.practise('source', 1)
        panel = self.panel(SOURCE_PAGE)
        self.assertIn('value="request"', panel)
        self.assertEqual(re.findall(r'name="after" value="(\w+)"', panel), ['3d', '1w', '1m'])
        status, body, url = self.revisit('source', 1, 'request', '3d', when=at(hours=1))
        self.assertEqual(status, 200)
        self.assertTrue(url.endswith(SOURCE_PAGE))
        self.assertEqual(self.rows(), [('source', 1, None, at(3, 1))])
        self.assertIn('Revisit requested for 2026-12-24 09:00 UTC', self.panel(SOURCE_PAGE, at(1)))
        # Requesting again replaces the time; there is never a second reminder.
        self.revisit('source', 1, 'request', '1m', when=at(1))
        self.assertEqual(self.rows(), [('source', 1, None, at(31))])
        # Postponing a scheduled revisit moves it later from its own time, never earlier.
        self.revisit('source', 1, 'postpone', '3d', when=at(2))
        self.assertEqual(self.rows(), [('source', 1, None, at(34))])
        self.stop_server()
        self.start_server()
        self.assertIn('Revisit requested for 2027-01-24 08:00 UTC', self.panel(SOURCE_PAGE, at(2)))
        # Postponing a ready revisit counts from now.
        self.assertIn('Ready to revisit whenever you like', self.panel(SOURCE_PAGE, at(40)))
        self.revisit('source', 1, 'postpone', '1w', when=at(40))
        self.assertEqual(self.rows(), [('source', 1, None, at(47))])
        self.assertIsNone(self.ready_section(when=at(41)))
        status, _, url = self.revisit('source', 1, 'dismiss', when=at(41), back='learn')
        self.assertEqual(status, 200)
        self.assertTrue(url.endswith('/learn'))
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.revisit('source', 1, 'dismiss', when=at(41))[0], 200)  # idempotent
        self.stop_server()
        self.start_server()
        self.assertEqual(self.rows(), [])
        self.assertIsNone(self.ready_section(when=at(400)))
        self.assertIn('value="request"', self.panel(SOURCE_PAGE, at(400)))
        self.assertEqual(self.states(SOURCE_PAGE), {'explored'})
        self.assertEqual(self.events(lambda c: learning.source_subject(c, 1)),
                         ['revisit_dismissed', 'revisit_postponed', 'revisit_postponed', 'revisit_requested',
                          'revisit_requested', 'recall_answered', 'recall_skipped', 'progress_marked'])
        self.assertIn('Revisit dismissed', self.request(SOURCE_PAGE)[1])

    def test_long_absence_shows_a_bounded_selection_without_pileup(self):
        self.published('Alpha', 'Beta', 'Gamma')
        self.mark('source', 2, 'understood')
        for kind, ref in (('source', 1), ('source', 2), ('source', 3), ('topic', 'Security')):
            self.practise(kind, ref)
        # Different presets give a deterministic order by requested time.
        self.revisit('topic', 'Security', 'request', '3d')
        self.revisit('source', 3, 'request', '1w')
        self.revisit('source', 2, 'request', '1w')
        self.revisit('source', 1, 'request', '1m')
        self.assertIsNone(self.ready_section(when=at(2)))
        section = self.ready_section(when=at(5))
        self.assertEqual(section.count('<article class="revisit-card"'), 1)
        self.assertNotIn('revisit-more', section)
        before, progress = self.table_counts(), self.states('/learn/sources/2')
        # Six months away, then a restart: the same capped selection, no pile, no debt.
        self.stop_server()
        self.start_server()
        sections = [self.ready_section(path, when) for path in ('/learn', '/')
                    for when in (at(183), at(365), at(3650))]
        learn_section = sections[0]
        self.assertEqual(learn_section.count('<article class="revisit-card"'), revisits.READY_LIMIT)
        titles = re.findall(r'<h3><a href="([^"]+)">', learn_section)
        self.assertEqual(titles, ['/learn/topics?name=Security', '/learn/sources/2', '/learn/sources/3'])
        self.assertIn('More revisits are waiting whenever you want them', learn_section)
        for section in sections[1:3]:
            self.assertEqual(section, learn_section)  # time away never changes what is shown
        for section in sections[3:]:
            self.assertEqual(section, learn_section.replace('value="learn"', 'value="home"'))
        for section in sections:
            self.assertNotRegex(section.lower(), r'overdue|missed|late|behind|\d+ more')
        self.assertEqual(self.table_counts(), before)  # reading never writes
        self.assertEqual(len(self.rows()), 4)
        self.assertEqual(self.states('/learn/sources/2'), progress)
        # Dismissing one brings the remaining one in; the note goes away.
        status, _, url = self.revisit('topic', 'Security', 'dismiss', when=at(183), back='home')
        self.assertTrue(url.endswith('/'))
        section = self.ready_section(when=at(183))
        self.assertEqual(re.findall(r'<h3><a href="([^"]+)">', section),
                         ['/learn/sources/2', '/learn/sources/3', '/learn/sources/1'])
        self.assertNotIn('revisit-more', section)
        # Practising after its time completes a revisit; it leaves quietly and can be requested again.
        self.practise('source', 2, when=at(184))
        section = self.ready_section(when=at(184))
        self.assertEqual(re.findall(r'<h3><a href="([^"]+)">', section), ['/learn/sources/3', '/learn/sources/1'])
        self.assertIn('value="request"', self.panel('/learn/sources/2', at(184)))
        self.assertEqual(self.revisit('source', 2, 'postpone', '1w', when=at(184))[0], 400)
        self.assertEqual(self.states('/learn/sources/2'), progress)
        with db.connect(self.database) as connection:
            self.assertEqual(learning.progress(connection, learning.source_subject(connection, 2))['applied'], None)

    def test_revisit_follows_topic_rename(self):
        self.published('Alpha')
        self.practise('topic', 'Security')
        self.revisit('topic', 'Security', 'request', '3d')
        rename = self.preview(action='rename', source='Security', target='Safety')
        self.assertEqual(self.request('/topics/change', data=rename)[0], 200)
        self.assertIn('Revisit requested for', self.panel('/learn/topics?name=Safety', at(1)))
        self.assertIn('href="/learn/topics?name=Safety"', self.ready_section(when=at(4)))
        self.revisit('topic', 'Safety', 'request', '1w')
        self.assertEqual(len(self.rows()), 1)
        self.revisit('topic', 'Safety', 'dismiss')
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.events(lambda c: learning.topic_subject(c, 'Safety'))[:3],
                         ['revisit_dismissed', 'revisit_requested', 'revisit_requested'])

    def test_invalid_revisit_submissions_are_rejected_without_changes(self):
        self.published('Alpha')
        self.practise('source', 1)
        before = self.table_counts()
        for form in (dict(kind='source', ref='1', action='request'),
                     dict(kind='source', ref='1', action='request', after='2d'),
                     dict(kind='source', ref='1', action='postpone', after='1w'),
                     dict(kind='source', ref='1', action='snooze', after='1w'),
                     dict(kind='source', ref='1', action='dismiss', after='1w'),
                     dict(kind='source', ref='1', action='request', after='1w', back='https://evil.example'),
                     dict(kind='source', ref='1', action='request', after='1w', extra='x'),
                     dict(kind='source', ref='9', action='request', after='1w'),
                     dict(kind='topic', ref='Missing', action='request', after='1w'),
                     dict(kind='source', ref='1', after='1w')):
            with self.clock(at()):
                status, body, _ = self.request('/learn/revisits', data=form)
            self.assertEqual(status, 400, form)
            self.assertIn('role="alert"', body)
        self.assertEqual(self.table_counts(), before)

    def test_upgrade_from_pre_revisit_database_preserves_data(self):
        self.published('Alpha')
        self.practise('source', 1)
        self.mark('source', 1, 'applied')
        self.stop_server()
        tables = ('source_items', 'recall_attempts', 'learning_progress', 'learning_activity')
        with sqlite3.connect(self.database) as legacy:
            legacy.executescript('DROP TABLE learning_revisits;')
            before = [legacy.execute(f'SELECT * FROM {t}').fetchall() for t in tables]
        self.start_server()
        self.stop_server()
        self.start_server()  # initialization is idempotent
        with sqlite3.connect(self.database) as connection:
            self.assertEqual([connection.execute(f'SELECT * FROM {t}').fetchall() for t in tables], before)
        self.assertEqual(self.revisit('source', 1, 'request', '3d')[0], 200)
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.states(SOURCE_PAGE), {'applied'})

    def test_revisit_desktop_and_mobile_layout_hooks(self):
        self.published('Alpha')
        self.practise('source', 1)
        self.revisit('source', 1, 'request', '3d')
        for path in (SOURCE_PAGE, '/learn', '/'):
            with self.clock(at(10)):
                body = self.request(path)[1]
            self.assertIn('class="mob-header mobile-only"', body, path)
            self.assertIn('class="mob-tabbar mobile-only"', body, path)
            self.assertIn('class="side-nav"', body, path)
            self.assertIn('class="revisit-actions"', body, path)
        self.assertIn('class="revisit-grid"', body)
        mobile = body[body.rindex('@media (max-width: 860px)'):]
        self.assertIn('.revisit-grid { grid-template-columns: minmax(0, 1fr)', mobile)
        self.assertIn('.revisit-actions .btn { flex: 1 1 100%; }', mobile)
        self.assertIn('.revisit-grid { display: grid; grid-template-columns: repeat(3', body)
        subject_page = self.request(SOURCE_PAGE)[1]
        self.assertLess(subject_page.index('Recall practice'), subject_page.index('Optional revisit'))
        self.assertLess(subject_page.index('Optional revisit'), subject_page.index('Activity history'))


if __name__ == '__main__':
    unittest.main()

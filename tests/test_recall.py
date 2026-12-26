"""Recall practice against reviewed claims and retained evidence (#74)."""
import json
import re
import sqlite3
import unittest
from unittest.mock import patch

import test_learning
from holocron import consultation, db, learning, mcp, recall, retrieval

SOURCE = '/learn/recall?kind=source&ref=1'
TOPIC = '/learn/recall?kind=topic&ref=Security'
CLAIM = 'describes a verified change'


class RecallPracticeTest(unittest.TestCase):
    setUp = test_learning.LearningProgressTest.setUp
    tearDown = test_learning.LearningProgressTest.tearDown
    start_server = test_learning.LearningProgressTest.start_server
    stop_server = test_learning.LearningProgressTest.stop_server
    request = test_learning.LearningProgressTest.request
    analyze = test_learning.LearningProgressTest.analyze
    preview = test_learning.LearningProgressTest.preview
    mark = test_learning.LearningProgressTest.mark
    states = test_learning.LearningProgressTest.states

    def answer(self, kind, ref, page_version, claim, action='answer', answer='My recollection'):
        form = dict(kind=kind, ref=str(ref), page_version=str(page_version), claim=str(claim), action=action)
        if answer is not None:
            form['answer'] = answer
        return self.request('/learn/recall', data=form)

    def prompt_fields(self, path):
        status, body, _ = self.request(path)
        self.assertEqual(status, 200, path)
        return (int(re.search(r'name="page_version" value="(\d+)"', body)[1]),
                int(re.search(r'name="claim" value="(\d+)"', body)[1]), body)

    def recall_counts(self):
        with sqlite3.connect(self.database) as connection:
            return tuple(connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                         for table in ('recall_prompts', 'recall_attempts', 'learning_progress'))

    def published(self, *titles):
        for number, title in enumerate(titles, 1):
            self.analyze(title)
            self.request(f'/proposals/{number}/review', data={'decision': 'accept', 'acknowledge': 'yes'})

    def test_recall_private_access_and_cross_site_protection(self):
        self.published('Alpha')
        self.answer('source', 1, 1, 0)
        for path in (SOURCE, '/learn/recall/1'):
            self.assertEqual(self.request(path, password=None)[0], 401, path)
            self.assertEqual(self.request(path)[0], 200, path)
        form = dict(kind='source', ref='1', page_version='1', claim='0', action='answer', answer='x')
        self.assertEqual(self.request('/learn/recall', data=form, password=None)[0], 401)
        self.assertEqual(self.request('/learn/recall', data=form, csrf=False)[0], 403)
        self.assertEqual(self.recall_counts(), (1, 1, 0))
        for path in ('/learn/recall/2', '/learn/recall/0', '/learn/recall/' + '9' * 19,
                     '/learn/recall?kind=source&ref=9',
                     '/learn/recall?kind=topic&ref=Missing', '/learn/recall', '/learn/recall?kind=source'):
            self.assertEqual(self.request(path)[0], 404, path)

    def test_answer_before_guidance_then_compare_with_cited_evidence(self):
        self.published('Alpha')
        subject_page = self.request('/learn/sources/1')[1]
        panel = subject_page.split('aria-label="Recall practice">')[1].split('</section>')[0]
        self.assertIn('1 supported prompt from reviewed claims', panel)
        self.assertIn('href="/learn/recall?kind=source&amp;ref=1"', panel)
        self.assertLess(subject_page.index('class="learn-states"'), subject_page.index('Recall practice'))
        self.assertLess(subject_page.index('Recall practice'), subject_page.index('Activity history'))
        page_version, claim, body = self.prompt_fields(SOURCE)
        self.assertEqual((page_version, claim), (1, 0))
        self.assertIn('“Security” draw from “Alpha”', body)
        self.assertNotIn(CLAIM, body)  # no guidance before an answer
        self.assertNotIn('/sources/1#passage-1', body)
        self.mark('source', 1, 'explored')
        for blank in ('', '   \n ', None):
            self.assertEqual(self.answer('source', 1, 1, 0, answer=blank)[0], 400)
        self.assertEqual(self.recall_counts(), (0, 0, 1))
        with patch('holocron.learning._now', return_value='2026-12-21T08:30:00+00:00'):
            status, guidance, url = self.answer('source', 1, 1, 0, answer='It is a <verified> change\nsecond line')
        self.assertEqual(status, 200)
        self.assertTrue(url.endswith('/learn/recall/1'))
        self.assertIn('It is a &lt;verified&gt; change\nsecond line', guidance)
        self.assertIn('Alpha ' + CLAIM, guidance)
        self.assertIn('<blockquote>Alpha ' + CLAIM + '.</blockquote>', guidance)
        self.assertIn('href="/sources/1#passage-1"', guidance)
        self.assertIn('href="/pages/1/versions/1"', guidance)
        self.assertNotIn('Evidence revised', guidance)
        self.assertEqual(self.request('/sources/1')[0], 200)
        self.assertEqual(self.request('/pages/1/versions/1')[0], 200)
        # Completing a prompt never promotes progress.
        self.assertEqual(self.states('/learn/sources/1'), {'explored'})
        self.assertEqual(self.states('/learn/topics?name=Security'), set())
        self.assertEqual(self.recall_counts(), (1, 1, 1))
        self.stop_server()
        self.start_server()
        self.assertIn('It is a &lt;verified&gt; change', self.request('/learn/recall/1')[1])
        subject_page = self.request('/learn/sources/1')[1]
        self.assertIn('href="/learn/recall/1">Compare answer from 2026-12-21 08:30', subject_page)
        self.assertIn('Answered a recall prompt', subject_page)
        self.assertNotIn('It is a', subject_page)
        with db.connect(self.database) as connection:
            subject = learning.source_subject(connection, 1)
            self.assertEqual(recall.last_practiced(connection, subject), '2026-12-21T08:30:00+00:00')
            self.assertIsNone(recall.last_practiced(connection, learning.topic_subject(connection, 'Security')))
            self.assertEqual([e['event'] for e in learning.history(connection, subject)],
                             ['recall_answered', 'progress_marked'])
            self.assertEqual(learning.progress(connection, subject)['understood'], None)

    def test_skip_and_flag_poor_prompts_on_a_topic(self):
        self.published('Alpha', 'Beta')
        first = self.prompt_fields(TOPIC)
        self.assertEqual(first[:2], (2, 0))
        self.assertIn('2 supported prompts available', first[2])
        status, body, url = self.answer('topic', 'Security', 2, 0, action='skip', answer='half typed')
        self.assertTrue(url.endswith(TOPIC))
        self.assertEqual(self.prompt_fields(TOPIC)[:2], (2, 1))  # the skipped prompt goes to the back
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute('SELECT outcome, answer FROM recall_attempts').fetchall(),
                             [('skipped', None)])  # a skipped draft is not kept
        self.answer('topic', 'Security', 2, 1, action='flag', answer='')
        self.assertEqual(self.prompt_fields(TOPIC)[:2], (2, 0))
        self.assertEqual(self.answer('topic', 'Security', 2, 1)[0], 400)  # flagged prompts are not accepted
        self.assertEqual(self.answer('topic', 'Security', 2, 0)[0], 200)
        # Flag after comparing, from the guidance page; it is then never offered again.
        guidance = self.request('/learn/recall/2')[1]
        self.assertIn('value="flag">Flag as poor prompt', guidance)
        self.answer('topic', 'Security', 2, 0, action='flag', answer=None)
        self.assertIn('You flagged this prompt as poor', self.request('/learn/recall/2')[1])
        self.assertEqual(self.answer('topic', 'Security', 2, 0, action='flag', answer=None)[0], 200)  # idempotent
        body = self.request(TOPIC)[1]
        self.assertIn('No supported recall prompts', body)
        self.assertNotIn('name="page_version"', body)
        self.stop_server()
        self.start_server()
        self.assertIn('No supported recall prompts', self.request(TOPIC)[1])
        self.assertIn('No supported prompts', self.request('/learn/topics?name=Security')[1])
        # Flags belong to the prompt, so the source subjects do not offer them either.
        self.assertIn('No supported recall prompts', self.request(SOURCE)[1])
        self.assertEqual(self.states('/learn/topics?name=Security'), set())
        # Attempts follow a topic rename.
        rename = self.preview(action='rename', source='Security', target='Safety')
        self.assertEqual(self.request('/topics/change', data=rename)[0], 200)
        self.assertIn('href="/learn/recall/2"', self.request('/learn/topics?name=Safety')[1])
        with db.connect(self.database) as connection:
            events = [e['event'] for e in learning.history(connection, learning.topic_subject(connection, 'Safety'))]
        self.assertEqual(events, ['recall_flagged', 'recall_answered', 'recall_flagged', 'recall_skipped'])

    def test_owner_can_unflag_a_poor_prompt_without_touching_progress(self):
        self.published('Alpha')
        self.mark('source', 1, 'explored')
        # Unflagging a prompt that was never flagged changes nothing and stores nothing.
        self.assertEqual(self.answer('source', 1, 1, 0, action='unflag', answer=None)[0], 200)
        self.assertEqual(self.recall_counts(), (0, 0, 1))
        self.answer('source', 1, 1, 0, action='flag', answer=None)
        self.assertIn('No supported recall prompts', self.request(SOURCE)[1])
        panel = self.request('/learn/sources/1')[1].split('aria-label="Recall practice">')[1].split('</section>')[0]
        self.assertIn('Prompts you flagged as poor', panel)
        self.assertIn('“Security” draw from “Alpha”', panel)
        self.assertIn('value="unflag">Unflag</button>', panel)
        self.assertNotIn(CLAIM, panel)  # listing a flagged prompt never reveals its guidance
        form = dict(kind='source', ref='1', page_version='1', claim='0', action='unflag')
        self.assertEqual(self.request('/learn/recall', data=form, password=None)[0], 401)
        self.assertEqual(self.request('/learn/recall', data=form, csrf=False)[0], 403)
        for change in (dict(claim='9'), dict(page_version='2'), dict(ref='9'), dict(action='unflagged')):
            self.assertEqual(self.request('/learn/recall', data={**form, **change})[0], 400, change)
        self.assertIn('No supported recall prompts', self.request(SOURCE)[1])
        with patch('holocron.learning._now', return_value='2026-12-22T09:00:00+00:00'):
            status, body, url = self.request('/learn/recall', data=form)
        self.assertEqual(status, 200)
        self.assertTrue(url.endswith('/learn/sources/1'))
        self.assertNotIn('Prompts you flagged as poor', body)
        self.assertIn('Unflagged a recall prompt', body)
        self.assertEqual(self.request('/learn/recall', data=form)[0], 200)  # idempotent
        self.stop_server()
        self.start_server()
        self.assertEqual(self.prompt_fields(SOURCE)[:2], (1, 0))
        with db.connect(self.database) as connection:
            subject = learning.source_subject(connection, 1)
            self.assertEqual([e['event'] for e in learning.history(connection, subject)],
                             ['recall_unflagged', 'recall_flagged', 'progress_marked'])
            self.assertEqual(learning.history(connection, subject)[0]['at'], '2026-12-22T09:00:00+00:00')
        self.assertEqual(self.states('/learn/sources/1'), {'explored'})
        # The guidance page offers Unflag after flagging there, even once the evidence is revised.
        self.answer('source', 1, 1, 0)
        self.answer('source', 1, 1, 0, action='flag', answer=None)
        guidance = self.request('/learn/recall/1')[1]
        self.assertIn('You flagged this prompt as poor', guidance)
        self.assertIn('value="unflag">Unflag</button>', guidance)
        self.analyze('Revised', refresh=True)
        self.request('/proposals/2/review', data={'decision': 'accept', 'acknowledge': 'yes'})
        self.assertEqual(self.answer('source', 1, 1, 0, action='unflag', answer=None)[0], 200)
        self.assertIn('value="flag">Flag as poor prompt', self.request('/learn/recall/1')[1])
        self.assertEqual(self.recall_counts()[2], 1)

    def test_rejected_answer_is_shown_again_but_never_stored(self):
        self.published('Alpha')
        typed = '<b>draft</b> ' + 'x' * recall.MAX_ANSWER
        status, body, _ = self.answer('source', 1, 1, 0, answer=typed)
        self.assertEqual(status, 400)
        self.assertIn('role="alert"', body)
        self.assertIn('Write an answer of 1', body)
        self.assertIn(f'>&lt;b&gt;draft&lt;/b&gt; {"x" * recall.MAX_ANSWER}</textarea>', body)
        self.assertNotIn('<b>draft</b>', body)
        self.assertIn('name="page_version" value="1"', body)
        self.assertNotIn(CLAIM, body)  # still no guidance before a valid answer
        status, body, _ = self.answer('source', 1, 1, 0, answer='bad\x00 text')
        self.assertEqual(status, 400)
        self.assertIn('>bad text</textarea>', body)
        status, body, _ = self.answer('source', 1, 1, 0, answer='  ')
        self.assertEqual(status, 400)
        self.assertIn('name="answer"', body)
        self.assertEqual(self.recall_counts(), (0, 0, 0))
        # An unsupported prompt falls back to the plain error page.
        status, body, _ = self.answer('source', 1, 1, 9, answer='kept?')
        self.assertEqual(status, 400)
        self.assertNotIn('kept?', body)
        self.assertIn('Back to learning', body)
        self.assertEqual(self.recall_counts(), (0, 0, 0))

    def test_unsupported_prompts_are_rejected(self):
        self.analyze('Alpha')  # analysed but no reviewed page: claims are not yet reviewed
        self.assertIn('No supported recall prompts', self.request(SOURCE)[1])
        self.assertIn('No supported prompts', self.request('/learn/sources/1')[1])
        self.assertEqual(self.answer('source', 1, 1, 0)[0], 400)
        self.request('/proposals/1/review', data={'decision': 'accept'})
        self.analyze('Beta')
        for kind, ref, page_version, claim in (('source', 1, 1, 1), ('source', 1, 2, 0), ('source', 2, 1, 0),
                                               ('topic', 'Security', 1, 9)):
            self.assertEqual(self.answer(kind, ref, page_version, claim)[0], 400, (kind, ref, claim))
            self.assertEqual(self.answer(kind, ref, page_version, claim, action='flag')[0], 400)
        self.assertIn('No supported recall prompts', self.request('/learn/recall?kind=source&ref=2')[1])
        # A cited passage that is no longer retained with text never supports a prompt.
        with sqlite3.connect(self.database) as connection:
            connection.execute("UPDATE passages SET text='  ' WHERE id=1")
        self.assertIn('No supported recall prompts', self.request(SOURCE)[1])
        self.assertEqual(self.answer('source', 1, 1, 0)[0], 400)
        self.assertEqual(self.recall_counts(), (0, 0, 0))

    def test_evidence_revision_keeps_version_links_and_says_so(self):
        self.published('Alpha')
        self.answer('source', 1, 1, 0, answer='Before revision')
        stale = self.prompt_fields(SOURCE)[:2]
        self.analyze('Revised', refresh=True)
        self.request('/proposals/2/review', data={'decision': 'accept', 'acknowledge': 'yes'})
        self.stop_server()
        self.start_server()
        guidance = self.request('/learn/recall/1')[1]
        self.assertIn('Evidence revised', guidance)
        self.assertIn('now revision #2', guidance)
        self.assertIn('still cites this claim', guidance)
        self.assertIn('newer source version #2', guidance)
        self.assertIn('href="/pages/1/versions/1"', guidance)
        self.assertIn('href="/sources/1#passage-1"', guidance)
        # A form built from the replaced revision is refused instead of silently re-pointed.
        status, body, _ = self.answer('source', 1, *stale)
        self.assertEqual(status, 400)
        self.assertIn('evidence may have been revised', body)
        # The new claim comes first; the unchanged claim keeps its prompt identity.
        page_version, claim, body = self.prompt_fields(SOURCE)
        self.assertEqual((page_version, claim), (2, 1))
        self.assertIn('“Revised”', body)
        self.answer('source', 1, 2, 0, answer='Same claim, new revision')
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute('SELECT prompt_id, page_version_id FROM recall_attempts').fetchall(),
                             [(1, 1), (1, 2)])
        current = self.request('/learn/recall/2')[1]
        self.assertIn('href="/pages/1/versions/2"', current)
        self.assertIn('newer source version #2', current)
        self.assertNotIn('now revision', current)
        # Flagging an old attempt after revision still reaches its prompt.
        self.answer('source', 1, 1, 0, action='flag', answer=None)
        self.assertIn('You flagged this prompt as poor', self.request('/learn/recall/1')[1])
        self.assertEqual(self.prompt_fields(SOURCE)[:2], (2, 1))

    def test_answers_stay_private(self):
        self.published('Alpha')
        with sqlite3.connect(self.database) as connection:
            jobs = connection.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]
        token = 'zebracadabra'
        self.answer('source', 1, 1, 0, answer=f'My {token} answer')
        self.assertIn(token, self.request('/learn/recall/1')[1])
        for path in ('/learn', '/learn/sources/1', '/', '/items/1', '/pages/1', '/activity'):
            status, body, _ = self.request(path)
            self.assertNotIn(token, body, path)
        with db.connect(self.database) as connection:
            hits = retrieval.search(connection, token)  # the browser Library and MCP share this
            self.assertEqual(hits, dict(sources=[], pages=[], passages=[]))
            result = mcp._dispatch(connection, 'tools/call',
                                   dict(name='search_library', arguments=dict(query=token)))
            self.assertNotIn(token, json.dumps(result).replace(f'"{token}"', ''))
            self.assertEqual(consultation._retrieve_evidence(connection, f'What is {token}?'), [])
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM jobs').fetchone()[0], jobs)
            self.assertNotIn(token, json.dumps(learning.history(connection, learning.source_subject(connection, 1))))

    def test_invalid_recall_submissions_are_rejected_without_changes(self):
        self.published('Alpha')
        base = dict(kind='source', ref='1', page_version='1', claim='0', action='answer', answer='x')
        for change in (dict(action='reveal'), dict(kind='page'), dict(ref='01'), dict(ref='9'),
                       dict(page_version='0'), dict(page_version='x'), dict(page_version='9' * 19),
                       dict(page_version='9' * 19, action='flag'), dict(claim='-1'), dict(claim='01'),
                       dict(extra='1'), dict(answer='x' * (recall.MAX_ANSWER + 1)), dict(answer='bad\x00')):
            self.assertEqual(self.request('/learn/recall', data={**base, **change})[0], 400, change)
        missing = dict(base)
        del missing['claim']
        self.assertEqual(self.request('/learn/recall', data=missing)[0], 400)
        duplicate = list(base.items()) + [('answer', 'again')]
        self.assertEqual(self.request('/learn/recall', data=duplicate)[0], 400)
        self.assertEqual(self.recall_counts(), (0, 0, 0))

    def test_browser_line_breaks_count_once_toward_the_answer_limit(self):
        # Browsers submit textarea line breaks as CRLF while maxlength counts them once.
        self.published('Alpha')
        typed = 'a' * (recall.MAX_ANSWER - 3) + '\n\nb'
        status, body, url = self.answer('source', 1, 1, 0, answer=typed.replace('\n', '\r\n'))
        self.assertEqual(status, 200, body)
        self.assertTrue(url.endswith('/learn/recall/1'))
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute('SELECT answer FROM recall_attempts').fetchone()[0], typed)

    def test_recall_attempts_are_append_only(self):
        self.published('Alpha')
        self.answer('source', 1, 1, 0)
        with sqlite3.connect(self.database) as connection:
            for statement in ("UPDATE recall_attempts SET answer='changed'", 'DELETE FROM recall_attempts'):
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(statement)
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("INSERT INTO recall_attempts (prompt_id,page_version_id,claim_key,subject_kind,"
                                   "item_id,topic,outcome,answer,created_at) "
                                   "VALUES (1,1,0,'source',1,NULL,'skipped','x','t')")

    def test_upgrade_from_pre_recall_database_preserves_data(self):
        self.published('Alpha')
        self.mark('source', 1, 'applied')
        self.stop_server()
        with sqlite3.connect(self.database) as legacy:
            legacy.executescript('DROP TABLE recall_attempts; DROP TABLE recall_prompts;')
            before = [legacy.execute(f'SELECT * FROM {t}').fetchall()
                      for t in ('source_items', 'page_versions', 'learning_progress', 'learning_activity')]
        self.start_server()
        self.stop_server()
        self.start_server()  # initialization is idempotent
        with sqlite3.connect(self.database) as connection:
            after = [connection.execute(f'SELECT * FROM {t}').fetchall()
                     for t in ('source_items', 'page_versions', 'learning_progress', 'learning_activity')]
            self.assertEqual(after, before)
            triggers = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertLessEqual({'recall_attempts_no_update', 'recall_attempts_no_delete'}, triggers)
        self.assertEqual(self.answer('source', 1, 1, 0)[0], 200)
        self.assertEqual(self.states('/learn/sources/1'), {'applied'})

    def test_recall_desktop_and_mobile_layout_hooks(self):
        self.published('Alpha')
        prompt = self.request(SOURCE)[1]
        guidance = self.answer('source', 1, 1, 0)[1]
        for body in (prompt, guidance):
            self.assertIn('class="mob-header mobile-only"', body)
            self.assertIn('class="mob-tabbar mobile-only"', body)
            self.assertIn('class="side-nav"', body)
        self.assertIn('class="recall-actions"', prompt)
        self.assertIn('formnovalidate>Skip</button>', prompt)
        self.assertIn('class="recall-compare"', guidance)
        mobile = guidance[guidance.rindex('@media (max-width: 860px)'):]
        self.assertIn('.recall-compare { grid-template-columns: minmax(0, 1fr)', mobile)
        self.assertIn('.recall-actions .btn { flex: 1 1 100%; }', mobile)
        self.assertIn('.recall-compare { display: grid; grid-template-columns: repeat(2', guidance)

if __name__ == '__main__':
    unittest.main()

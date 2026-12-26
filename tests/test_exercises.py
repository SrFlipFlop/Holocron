"""Suggested practical exercises grounded in evidence and the owner's goals (#76)."""
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import unittest
from unittest.mock import patch

import test_capture
import test_scheduling
import test_topics
from holocron import consultation, db, exercises, learning, retrieval
from holocron.activity_usage import ProviderResult
from holocron.worker import process_next

PRIVATE = 'PRIVATE_REFLECTION_ZEPHYR'


def suggestion(passage_id, quote='describes a verified change', **overrides):
    result = dict(
        status='suggested',
        summary='Try the change on a small internal service.',
        prerequisites=['A test environment you control.'],
        steps=['Pick one service <script>alert(1)</script> and apply the change.', 'Record what differs.'],
        limitations=['Single source; results may not transfer.'],
        self_check=['Can you explain why the change helped?'],
        citations=[dict(evidence_id=f'passage:{passage_id}', quote=quote)],
    )
    result.update(overrides)
    return result


class ExerciseTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request
    analyze = test_topics.TopicTest.analyze
    preview = test_topics.TopicTest.preview
    configure = test_scheduling.SchedulingTest.configure

    def goal(self, title='Harden the build', description='Apply security fixes at work.', kind='goal'):
        self.assertEqual(self.request('/priorities', data=dict(kind=kind, title=title, description=description))[0], 200)
        with sqlite3.connect(self.database) as connection:
            return connection.execute('SELECT MAX(id) FROM priorities').fetchone()[0]

    def ask(self, goal_id, kind='source', ref='1'):
        status, body, url = self.request('/learn/exercises', data=dict(kind=kind, ref=str(ref), goal=str(goal_id)))
        self.assertEqual(status, 200, body)
        self.assertRegex(url, r'/learn/exercises/\d+$')
        return url.removeprefix(self.base), body

    def passage(self, item_id=1):
        with sqlite3.connect(self.database) as connection:
            return connection.execute(
                'SELECT p.id, v.id FROM passages p JOIN source_versions v ON v.id=p.version_id '
                'WHERE v.item_id=? ORDER BY v.id DESC, p.ordinal LIMIT 1', (item_id,)).fetchone()

    def scalar(self, sql, *params):
        with sqlite3.connect(self.database) as connection:
            return connection.execute(sql, params).fetchone()[0]

    def progress_rows(self):
        return self.scalar('SELECT COUNT(*) FROM learning_progress')

    def managed(self, minute, analyzer):
        with patch('holocron.worker.datetime') as clock:
            clock.now.return_value = datetime(2026, 12, 12, 12, tzinfo=timezone.utc) + timedelta(minutes=minute)
            return process_next(self.database, fetcher=lambda _: None, analyzer=analyzer, app_managed=True)

    def test_private_access_and_cross_site_protection(self):
        self.analyze('Alpha')
        goal = self.goal()
        form = dict(kind='source', ref='1', goal=str(goal))
        self.assertEqual(self.request('/learn/exercises', data=form, password=None)[0], 401)
        self.assertEqual(self.request('/learn/exercises', data=form, csrf=False)[0], 403)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM exercises'), 0)
        path, _ = self.ask(goal)
        self.assertEqual(self.request(path, password=None)[0], 401)
        for action, data in (('reflection', dict(reflection='x')), ('complete', {})):
            self.assertEqual(self.request(f'{path}/{action}', data=data, password=None)[0], 401)
            self.assertEqual(self.request(f'{path}/{action}', data=data, csrf=False)[0], 403)
        self.assertEqual(self.request('/learn/exercises/99')[0], 404)
        self.assertEqual(self.request('/learn/exercises/0')[0], 404)

    def test_suggested_exercise_separates_steps_from_cited_claims_and_survives_restart(self):
        self.request('/capture', data={'url': 'https://example.com/Alpha', 'note': 'PRIVATE_CAPTURE_NOTE'})
        process_next(self.database, lambda _: dict(title='Alpha', publisher='Lab', text='Alpha describes a verified change.'),
                     lambda _: dict(brief_summary='s', detailed_summary='d', takeaways=[],
                                    claims=[dict(text='Alpha describes a verified change.', passage_id=1)], topic='Security'))
        goal = self.goal()
        page = self.request('/learn/sources/1')[1]
        self.assertIn('aria-label="Practical exercises"', page)
        self.assertIn(f'<option value="{goal}">Harden the build</option>', page)
        self.assertIn('goal\u2019s title and description', page)
        self.assertLess(page.index('class="learn-states"'), page.index('learn-exercises'))
        self.assertLess(page.index('learn-exercises'), page.index('<h2>Activity history</h2>'))
        path, waiting = self.ask(goal)
        self.assertIn('Waiting in the worker queue', waiting)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM jobs WHERE task_type='exercise'"), 1)
        # A repeated request while one is pending reuses it instead of queuing another job.
        self.assertEqual(self.ask(goal)[0], path)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM jobs WHERE task_type='exercise'"), 1)
        passage_id, version_id = self.passage()
        seen = []

        def provider(payload):
            seen.append(payload)
            return suggestion(passage_id)

        self.assertEqual(process_next(self.database, analyzer=provider), 'proposed')
        sent = json.dumps(seen[0])
        self.assertEqual(seen[0]['task_type'], 'exercise')
        self.assertEqual(seen[0]['goal'], dict(title='Harden the build', description='Apply security fixes at work.'))
        self.assertEqual([e['id'] for e in seen[0]['evidence']], [f'passage:{passage_id}'])
        self.assertNotIn('PRIVATE_CAPTURE_NOTE', sent)
        self.stop_server()
        self.start_server()
        body = self.request(path)[1]
        steps = body.split('class="exercise-card exercise-steps"')[1].split('</section>')[0]
        cited = body.split('class="exercise-card exercise-evidence"')[1].split('</section>')[0]
        self.assertIn('Generated suggestion · not a claim from your sources', steps)
        self.assertIn('Record what differs.', steps)
        self.assertIn('&lt;script&gt;', steps)
        self.assertNotIn('<script>alert', body)
        self.assertNotIn('describes a verified change', steps)
        self.assertIn(f'href="/sources/{version_id}#passage-{passage_id}"', cited)
        self.assertIn(f'Retained source version #{version_id}', cited)
        self.assertIn('describes a verified change</blockquote>', cited)
        self.assertNotIn('Record what differs.', cited)
        for heading in ('Prerequisites', 'Limitations', 'Self-check', 'Private reflection'):
            self.assertIn(f'<h2>{heading}</h2>', body)
        self.assertIn('A test environment you control.', body)
        self.assertIn('All cited evidence is partial (excerpt)', body)  # retained coverage is an excerpt
        self.assertIn('Can you explain why the change helped?', body)
        self.assertEqual(self.progress_rows(), 0)
        subject_page = self.request('/learn/sources/1')[1]
        self.assertIn(f'href="{path}"', subject_page)
        self.assertIn('Exercise requested', subject_page)
        usage = self.request('/processing?task_type=exercise')[1]
        self.assertIn('Practical exercise · #1', usage)
        self.assertIn(f'href="{path}"', usage)

    def test_insufficient_evidence_explains_and_queues_no_model_work(self):
        self.analyze('Alpha')
        self.request('/capture', data={'url': 'https://example.com/unread'})
        unread_job = self.scalar('SELECT id FROM jobs WHERE item_id=2')
        self.request(f'/jobs/{unread_job}/priority', data=dict(priority='-100'))
        goal = self.goal()
        path, body = self.ask(goal, ref='2')
        self.assertIn('No exercise suggested', body)
        self.assertIn('no retained evidence yet', body)
        self.assertNotIn('Private reflection', body)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM jobs WHERE task_type='exercise'"), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM processing_attempts WHERE task_type='exercise'"), 0)
        self.assertEqual(self.request(f'{path}/reflection', data=dict(reflection='x'))[0], 400)
        self.assertEqual(self.request(f'{path}/complete', data={})[0], 400)
        # The model may also decline when evidence does not support the goal.
        path, _ = self.ask(goal)
        declined = dict(status='insufficient', summary='The source does not address build hardening.',
                        prerequisites=[], steps=[], limitations=['Only one <b>short</b> excerpt.'], self_check=[],
                        citations=[])
        self.assertEqual(process_next(self.database, analyzer=lambda _: declined), 'proposed')
        self.stop_server()
        self.start_server()
        body = self.request(path)[1]
        self.assertIn('No exercise suggested', body)
        self.assertIn('does not address build hardening', body)
        insufficient = body.split('exercise-insufficient')[1].split('</section>')[0]
        self.assertIn('<h3>Limitations</h3>', insufficient)
        self.assertIn('<li>Only one &lt;b&gt;short&lt;/b&gt; excerpt.</li>', insufficient)
        self.assertNotIn('Suggested steps', body)
        self.assertNotIn('Private reflection', body)
        self.assertEqual(self.request(f'{path}/reflection', data=dict(reflection='x'))[0], 400)
        self.assertEqual(self.progress_rows(), 0)

    def test_model_output_must_cite_supplied_evidence_verbatim(self):
        self.analyze('Alpha')
        goal = self.goal()
        path, _ = self.ask(goal)
        passage_id, _ = self.passage()
        with db.connect(self.database) as connection:
            request = exercises.payload(connection, 1)
        insufficient = dict(status='insufficient', summary=' Not enough. ', prerequisites=[], steps=[],
                            limitations=[' Only an excerpt. '], self_check=[], citations=[])
        self.assertEqual(exercises.validate(insufficient, request),
                         dict(insufficient, summary='Not enough.', limitations=['Only an excerpt.']))
        bad = [
            dict(insufficient, steps=['Do it.']),
            dict(insufficient, prerequisites=['Know it.']),
            dict(insufficient, self_check=['Check it?']),
            dict(insufficient, limitations=['x' * 601]),
            suggestion(passage_id + 50),
            suggestion(passage_id, quote='an invented sentence'),
            suggestion(passage_id, citations=[]),
            suggestion(passage_id, steps=[]),
            suggestion(passage_id, self_check=[]),
            suggestion(passage_id, status='insufficient'),
            suggestion(passage_id, status='maybe'),
            suggestion(passage_id, steps=['x' * 601]),
            dict(suggestion(passage_id), extra='field'),
            'not an object',
        ]
        for result in bad:
            with self.assertRaises(ValueError, msg=result):
                exercises.validate(result, request)
        self.assertEqual(exercises.validate(suggestion(passage_id, quote='  DESCRIBES a   verified change '), request)
                         ['citations'][0]['quote'], 'DESCRIBES a   verified change')
        with self.assertRaisesRegex(ValueError, 'not supplied'):
            process_next(self.database, analyzer=lambda _: suggestion(passage_id + 50))
        self.assertEqual(self.scalar('SELECT status FROM exercises'), 'waiting')
        self.assertEqual(self.scalar("SELECT status FROM jobs WHERE task_type='exercise'"), 'retry_at')
        self.assertIn('Waiting to retry', self.request(path)[1])
        self.assertEqual(self.scalar("SELECT task_type FROM processing_attempts ORDER BY id DESC LIMIT 1"), 'exercise')

    def test_shared_scheduling_retries_accounting_and_owner_retry(self):
        self.analyze('Alpha')
        goal = self.goal()
        path, _ = self.ask(goal)
        passage_id, _ = self.passage()
        job_id = self.scalar("SELECT id FROM jobs WHERE task_type='exercise'")

        def invalid(_):
            return ProviderResult(suggestion(passage_id, citations=[]), provider_observation=dict(
                usage_origin='provider_reported', usage_unit='tokens', total_quantity=100))

        self.assertEqual(self.managed(0, invalid), 'idle')  # analysis disabled
        self.configure(hours_start='01:00', hours_end='02:00')
        self.assertEqual(self.managed(0, invalid), 'idle')  # outside allowed hours
        self.assertEqual(self.request(f'/jobs/{job_id}/process-now', data={})[0], 200)
        with self.assertRaisesRegex(ValueError, 'citation'):
            self.managed(0, invalid)
        self.configure(hours_start='00:00', hours_end='00:00', workload_cap='1')
        self.assertEqual(self.managed(16, invalid), 'idle')  # workload cap
        self.configure(hours_start='00:00', hours_end='00:00', workload_cap='')
        self.assertEqual(self.managed(14, invalid), 'idle')  # retry backoff
        for minute in (16, 32):
            with self.assertRaisesRegex(ValueError, 'citation'):
                self.managed(minute, invalid)
        self.assertEqual(self.managed(48, invalid), 'idle')
        self.assertIn('Needs your action', self.request(path)[1])
        usage = self.request('/processing?task_type=exercise')[1]
        self.assertIn('300', usage)
        self.assertIn('Automatic retry limit', usage)
        self.assertEqual(self.request(f'/jobs/{job_id}/retry', data={})[0], 200)
        self.assertEqual(self.managed(49, lambda _: suggestion(passage_id)), 'proposed')
        self.assertIn('Record what differs.', self.request(path)[1])

    def test_reflection_stays_private_and_applied_needs_explicit_marking(self):
        self.analyze('Alpha')
        goal = self.goal()
        path, _ = self.ask(goal)
        passage_id, _ = self.passage()
        process_next(self.database, analyzer=lambda _: suggestion(passage_id))
        self.assertEqual(self.request(f'{path}/reflection', data=dict(reflection=f'{PRIVATE} <i>went well</i>'))[0], 200)
        self.assertEqual(self.request(f'{path}/complete', data={})[0], 200)
        self.assertEqual(self.request(f'{path}/complete', data={})[0], 200)  # idempotent
        body = self.request(path)[1]
        self.assertIn(f'{PRIVATE} &lt;i&gt;went well&lt;/i&gt;</textarea>', body)
        self.assertIn('Marked done', body)
        self.assertIn('Mark subject applied', body)
        self.assertEqual(self.progress_rows(), 0)  # reflecting and completing change no progress
        self.stop_server()
        self.start_server()
        self.assertIn(PRIVATE, self.request(path)[1])
        self.assertIn('No matching source items', self.request(f'/library?q={PRIVATE}')[1])
        with db.connect(self.database) as connection:
            found = retrieval.search(connection, PRIVATE)
            self.assertEqual((found['sources'], found['pages'], found['passages']), ([], [], []))
            connection.execute('BEGIN IMMEDIATE')
            consult = consultation.ask(connection, PRIVATE)
        self.assertIn('no matching', self.request(consult)[1])
        # A later exercise never carries the reflection to the provider.
        second = self.goal(title='Teach the team')
        later, _ = self.ask(second)
        seen = []
        process_next(self.database, analyzer=lambda payload: seen.append(payload) or suggestion(passage_id))
        self.assertNotIn(PRIVATE, json.dumps(seen))
        with db.connect(self.database) as connection:
            events = [e['event'] for e in learning.history(connection, learning.source_subject(connection, 1))]
        self.assertEqual(events[::-1], ['exercise_requested', 'exercise_reflected', 'exercise_completed',
                                        'exercise_requested'])
        # Applying is the owner's explicit choice through the progress form.
        form = dict(kind='source', ref='1', state='applied', value='mark')
        self.assertEqual(self.request('/learn/progress', data=form)[0], 200)
        self.assertIn('You marked this subject applied on', self.request(path)[1])
        # Blank input clears the reflection; oversized input is rejected but shown again, never stored.
        typed = '<i>typed</i> ' + 'x' * 4000
        status, body, _ = self.request(f'{path}/reflection', data=dict(reflection=typed))
        self.assertEqual(status, 400)
        self.assertIn('role="alert"', body)
        self.assertIn('Keep the reflection under 4000', body)
        self.assertIn('Suggested steps', body)
        self.assertIn(f'>&lt;i&gt;typed&lt;/i&gt; {"x" * 4000}</textarea>', body)
        self.assertNotIn('<i>typed</i>', body)
        self.assertNotIn(PRIVATE, body)  # the typed text replaces the saved one on the form
        status, body, _ = self.request(f'{path}/reflection', data=dict(reflection='bad\x00 text'))
        self.assertEqual(status, 400)
        self.assertIn('>bad text</textarea>', body)
        self.assertEqual(self.scalar('SELECT body FROM exercise_reflections'), f'{PRIVATE} <i>went well</i>')
        self.assertIn(PRIVATE, self.request(path)[1])
        self.request(f'{path}/reflection', data=dict(reflection='  '))
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM exercise_reflections'), 0)

    def test_invalid_requests_are_rejected_without_changes(self):
        self.analyze('Alpha')
        interest = self.goal(title='Reading', kind='interest')
        archived = self.goal(title='Old goal')
        self.request(f'/priorities/{archived}/archive', data={})
        goal = self.goal(title='<b>Bold</b>')
        for form in (dict(kind='source', ref='1', goal=str(interest)),
                     dict(kind='source', ref='1', goal=str(archived)),
                     dict(kind='source', ref='1', goal='999'),
                     dict(kind='source', ref='1', goal='01'),
                     dict(kind='source', ref='9', goal=str(goal)),
                     dict(kind='topic', ref='Missing', goal=str(goal)),
                     dict(kind='source', ref='1'),
                     dict(kind='source', ref='1', goal=str(goal), extra='x')):
            self.assertEqual(self.request('/learn/exercises', data=form)[0], 400, form)
        self.assertEqual(self.request('/learn/exercises', data=[('kind', 'source'), ('ref', '1'), ('goal', str(goal)),
                                                                ('goal', str(goal))])[0], 400)
        self.assertEqual(self.request('/learn/exercises/5/reflection', data=dict(reflection='x'))[0], 400)
        self.assertEqual(self.request('/learn/exercises/5/other', data={})[0], 404)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM exercises'), 0)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM learning_activity'), 0)
        page = self.request('/learn/sources/1')[1]
        self.assertIn('&lt;b&gt;Bold&lt;/b&gt;', page)
        self.assertNotIn('<b>Bold</b>', page)
        self.assertNotIn('>Reading</option>', page)
        self.assertNotIn('>Old goal</option>', page)
        path, _ = self.ask(goal)
        self.assertEqual(self.request(f'{path}/reflection', data=dict(reflection='early'))[0], 400)

    def test_no_active_goal_points_to_priorities(self):
        self.analyze('Alpha')
        page = self.request('/learn/sources/1')[1]
        self.assertIn('Add an active goal in <a href="/priorities">Priorities</a>', page)
        self.assertNotIn('action="/learn/exercises"', page)

    def test_topic_exercise_cites_reviewed_page_version_and_follows_rename(self):
        self.analyze('Alpha')
        self.request('/proposals/1/review', data={'decision': 'accept'})
        goal = self.goal()
        path, _ = self.ask(goal, kind='topic', ref='Security')
        with db.connect(self.database) as connection:
            request = exercises.payload(connection, 1)
            page_version = connection.execute('SELECT MAX(id) FROM page_versions').fetchone()[0]
        ids = [e['id'] for e in request['evidence']]
        self.assertEqual(ids[0], f'page:{page_version}')
        self.assertIn(f'passage:{self.passage()[0]}', ids)
        page_text = request['evidence'][0]['text']
        quote = ' '.join(page_text.split()[:4])
        result = suggestion(0, citations=[dict(evidence_id=f'page:{page_version}', quote=quote)])
        self.assertEqual(process_next(self.database, analyzer=lambda _: result), 'proposed')
        body = self.request(path)[1]
        self.assertIn(f'Reviewed knowledge page version #{page_version}', body)
        self.assertIn(f'/versions/{page_version}"', body)
        self.assertNotIn('All cited evidence is partial', body)
        rename = self.preview(action='rename', source='Security', target='Safety')
        self.assertEqual(self.request('/topics/change', data=rename)[0], 200)
        self.assertIn(f'href="{path}"', self.request('/learn/topics?name=Safety')[1])
        self.assertIn('href="/learn/topics?name=Safety"', self.request(path)[1])

    def test_stale_worker_commit_is_fenced_by_lease(self):
        self.analyze('Alpha')
        path, _ = self.ask(self.goal())
        passage_id, _ = self.passage()

        def stale(payload):
            with patch('holocron.worker.datetime') as inner:
                inner.now.return_value = datetime(2026, 12, 12, 12, 6, tzinfo=timezone.utc)
                fresh = suggestion(passage_id, summary='Fresh winning suggestion.')
                self.assertEqual(process_next(self.database, analyzer=lambda _: fresh), 'proposed')
            return suggestion(passage_id, summary='Stale expired suggestion.')

        with patch('holocron.worker.datetime') as outer:
            outer.now.return_value = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)
            self.assertEqual(process_next(self.database, analyzer=stale), 'superseded')
        body = self.request(path)[1]
        self.assertIn('Fresh winning suggestion.', body)
        self.assertNotIn('Stale expired suggestion.', body)

    def test_upgrade_from_pre_exercise_database_preserves_jobs(self):
        self.analyze('Alpha')
        with db.connect(self.database) as connection:
            connection.execute('BEGIN IMMEDIATE')
            consultation.ask(connection, 'verified change')
        self.stop_server()
        with sqlite3.connect(self.database) as legacy:
            legacy.execute('PRAGMA foreign_keys = OFF')
            legacy.executescript("""
                CREATE TABLE old_jobs (
                    id INTEGER PRIMARY KEY,
                    item_id INTEGER UNIQUE REFERENCES source_items(id),
                    status TEXT NOT NULL DEFAULT 'waiting',
                    created_at TEXT NOT NULL,
                    lease_until TEXT, last_error TEXT,
                    priority INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
                    retry_at TEXT, claim_token TEXT, refresh_requested INTEGER NOT NULL DEFAULT 0,
                    acquisition_scope TEXT NOT NULL DEFAULT 'restricted',
                    blocked_host TEXT, blocked_host_reason TEXT, blocked_host_approvable INTEGER NOT NULL DEFAULT 0,
                    task_type TEXT NOT NULL DEFAULT 'source_analysis',
                    topic TEXT, inputs TEXT,
                    consultation_id INTEGER UNIQUE REFERENCES consultations(id),
                    UNIQUE(topic, inputs),
                    CHECK ((task_type='source_analysis' AND item_id IS NOT NULL AND topic IS NULL AND consultation_id IS NULL)
                        OR (task_type='topic_compilation' AND item_id IS NULL AND topic IS NOT NULL AND inputs IS NOT NULL AND consultation_id IS NULL)
                        OR (task_type='consultation' AND item_id IS NULL AND topic IS NULL AND inputs IS NULL AND consultation_id IS NOT NULL))
                );
                INSERT INTO old_jobs SELECT id, item_id, status, created_at, lease_until, last_error, priority, attempts,
                    retry_at, claim_token, refresh_requested, acquisition_scope, blocked_host, blocked_host_reason,
                    blocked_host_approvable, task_type, topic, inputs, consultation_id FROM jobs;
                DROP TABLE jobs;
                ALTER TABLE old_jobs RENAME TO jobs;
                DROP TABLE exercise_reflections;
                DROP TABLE exercises;
            """)
            before = legacy.execute('SELECT id, task_type, item_id, consultation_id, status FROM jobs ORDER BY id').fetchall()
            attempts = legacy.execute('SELECT id, job_id FROM processing_attempts ORDER BY id').fetchall()
        self.start_server()
        self.stop_server()
        self.start_server()  # idempotent
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute(
                'SELECT id, task_type, item_id, consultation_id, status FROM jobs ORDER BY id').fetchall(), before)
            self.assertEqual(connection.execute('SELECT id, job_id FROM processing_attempts ORDER BY id').fetchall(), attempts)
            self.assertEqual(connection.execute('PRAGMA foreign_key_check').fetchall(), [])
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("INSERT INTO jobs (task_type, item_id, exercise_id, created_at) "
                                   "VALUES ('exercise', 1, 1, 'x')")
        path, _ = self.ask(self.goal())
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM jobs WHERE task_type='exercise'"), 1)

    def test_desktop_and_mobile_layout_hooks(self):
        self.analyze('Alpha')
        path, _ = self.ask(self.goal())
        process_next(self.database, analyzer=lambda _: suggestion(self.passage()[0]))
        body = self.request(path)[1]
        self.assertIn('class="side-nav"', body)
        self.assertIn('class="mob-header mobile-only"', body)
        self.assertIn('class="mob-tabbar mobile-only"', body)
        self.assertIn('<div class="exercise-grid">', body)
        self.assertIn('.exercise-grid { display: grid; grid-template-columns: repeat(2', body)
        mobile = body[body.index('.exercise-list {'):]
        mobile = mobile[mobile.index('@media (max-width: 860px)'):]
        self.assertIn('.exercise-grid { grid-template-columns: minmax(0, 1fr); }', mobile.split('}\n\n')[0])


if __name__ == '__main__':
    unittest.main()

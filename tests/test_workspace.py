"""Workspace behavior through public rendering with real retained records."""
import tempfile
import unittest
from pathlib import Path

from holocron import app, review, workspace
from holocron.worker import process_next


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / 'workspace.sqlite3'
        app.initialize(self.database)

    def render(self, path):
        with app.connect(self.database) as connection:
            title, body = workspace.render(connection, path)
        return workspace.page(title, body, path.split('?')[0])

    def test_capture_is_visible_in_map_and_inbox_with_durable_waiting_state(self):
        empty = self.render('/')
        self.assertIn('Your knowledge map', empty)
        self.assertIn('Capture a link', empty)
        self.assertIn('name="url"', empty)
        self.assertIn('name="note"', empty)
        app.capture(self.database, 'https://example.com/retained', 'Investigate the mechanism <carefully>')
        app.capture(self.database, 'https://example.com/retained', 'A second context')
        app.initialize(self.database)
        root = self.render('/')
        self.assertEqual(root.count('https://example.com/retained'), 1)
        self.assertIn('1 waiting job', root)
        self.assertIn('/items/1', root)
        inbox = self.render('/inbox')
        self.assertIn('Investigate the mechanism &lt;carefully&gt;', inbox)
        self.assertIn('A second context', inbox)
        self.assertIn('Waiting for analysis', inbox)
        for path in ['/', '/inbox', '/review', '/library', '/sources', '/backlog', '/settings']:
            self.assertIn(f'href="{path}"', inbox)
        self.assertIn('action="/search"', inbox)

    def propose(self, url, title, topic='Security', passage_id=1):
        app.capture(self.database, url, 'Personal context: ' + title)
        text = title + ' retained evidence.'
        process_next(self.database, lambda _: {'title': title, 'publisher': 'Example', 'text': text},
                     lambda _: {'brief_summary': text, 'detailed_summary': text, 'takeaways': [],
                                'claims': [{'text': text, 'passage_id': passage_id}], 'topic': topic})

    def test_corrected_topic_joins_all_sources_pages_claims_and_notes_after_restart(self):
        self.propose('https://example.com/one', 'First report')
        with app.connect(self.database) as connection:
            review.decide(connection, 1, {'decision': 'correct', 'topic': 'Defence & response',
                                         'body': '', 'acknowledge': 'yes'})
        self.propose('https://example.com/two', 'Second report', 'Defence & response')
        self.propose('https://example.com/three', 'Third report', 'Defence & response', passage_id=99)
        app.initialize(self.database)
        root = self.render('/')
        self.assertIn('Defence &amp; response', root)
        topic = self.render('/topics?name=Defence+%26+response')
        for text in ['First report', 'Second report', 'Third report', 'Personal context: First report',
                     '/pages/1', '/items/1', '/items/2', '/items/3', '/proposals/1', '/proposals/2',
                     '/sources/1#passage-1', '/sources/2#passage-2', 'Missing citation']:
            self.assertIn(text, topic)
        old_topic = self.render('/topics?name=Security')
        self.assertNotIn('/proposals/1', old_topic)
        self.assertNotIn('/items/1', old_topic)
        library = self.render('/library')
        self.assertIn('href="/pages/1"', library)
        self.assertIn('Defence &amp; response', library)

    def test_library_search_finds_reviewed_page_by_source_title_and_owner_note(self):
        self.propose('https://example.com/retention', 'Distinctive retention report', 'Initial assignment')
        with app.connect(self.database) as connection:
            review.decide(connection, 1, {'decision': 'correct', 'topic': 'Durable records',
                                         'body': '', 'acknowledge': 'yes'})
        for query in ['Distinctive', 'Personal context', 'Durable']:
            self.assertIn('href="/pages/1"', self.render('/library?q=' + query.replace(' ', '+')))
        self.assertNotIn('href="/pages/1"', self.render('/library?q=unrelated'))
        self.assertIn('No matching knowledge pages', self.render('/library?q=unrelated'))
        self.assertIn('name="q"', self.render('/library'))

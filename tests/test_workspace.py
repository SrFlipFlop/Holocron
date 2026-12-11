"""Workspace behavior through public rendering with real retained records."""
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

from holocron import app, review, workspace
from holocron.worker import process_next


class ClaimReader(HTMLParser):
    def __init__(self):
        super().__init__()
        self.claims = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag == 'blockquote':
            self.current = ''

    def handle_data(self, data):
        if self.current is not None:
            self.current += data

    def handle_endtag(self, tag):
        if tag == 'blockquote':
            self.claims.append(self.current)
            self.current = None


class CaptureReader(HTMLParser):
    def __init__(self):
        super().__init__()
        self.expanded = None

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == 'details' and fields.get('class') == 'capture-panel':
            self.expanded = 'open' in fields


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
        self.assertIn('action="/library"', inbox)

    def test_map_capture_starts_collapsed_and_inbox_capture_starts_expanded(self):
        for path, expanded in [('/', False), ('/inbox', True)]:
            with self.subTest(path=path):
                document = self.render(path)
                reader = CaptureReader()
                reader.feed(document)
                self.assertEqual(reader.expanded, expanded)
                self.assertIn('name="url"', document)
                self.assertIn('name="note"', document)
                self.assertIn('type="submit"', document)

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

    def test_topic_statements_keep_source_and_review_state_next_to_each_claim(self):
        for number, (decision, label) in enumerate([
                ('accept', 'Accepted by owner'), ('correct', 'Corrected by owner'),
                ('reject', 'Rejected model draft'), ('defer', 'Deferred model draft'),
                (None, 'Unreviewed model draft')], 1):
            self.propose(f'https://example.com/report-{number}', f'Report {number}')
            if decision:
                with app.connect(self.database) as connection:
                    review.decide(connection, number, {'decision': decision, 'acknowledge': 'yes'})
        reader = ClaimReader()
        reader.feed(self.render('/topics?name=Security'))
        self.assertEqual(len(reader.claims), 5)
        for number, label in enumerate(['Accepted by owner', 'Corrected by owner',
                                        'Rejected model draft', 'Deferred model draft',
                                        'Unreviewed model draft'], 1):
            statement = next(claim for claim in reader.claims if f'Report {number} retained evidence.' in claim)
            self.assertIn(label, statement)
            self.assertIn(f'Proposal #{number}', statement)
            self.assertIn(f'Source item: Report {number}', statement)
            self.assertIn(f'Source version #{number}', statement)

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

    def test_uncited_owner_page_remains_findable_by_all_contributing_sources_and_notes(self):
        for number, title in enumerate(('Original bulletin', 'Later bulletin'), 1):
            self.propose(f'https://example.com/owner-{number}', title)
            with app.connect(self.database) as connection:
                review.decide(connection, number, {'decision': 'correct', 'topic': 'Owner observations',
                              'claim_0': '', 'body': f'Owner observation {number}', 'acknowledge': 'yes'})
        app.initialize(self.database)
        for query in ('Original+bulletin', 'Later+bulletin', 'Personal+context%3A+Original',
                      'Personal+context%3A+Later'):
            with self.subTest(query=query):
                document = self.render('/library?q=' + query)
                self.assertIn('href="/pages/1"', document)
                self.assertIn('0 citations', document)
        self.assertNotIn('href="/pages/1"', self.render('/library?q=unknown'))

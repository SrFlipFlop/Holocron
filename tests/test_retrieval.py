"""Private browser retrieval followed by durable page and evidence read-back."""
import json
import re
import unittest
import test_review
from holocron.worker import process_next


class RetrievalFlowTest(unittest.TestCase):
    setUp = test_review.ReviewFlowTest.setUp
    tearDown = test_review.ReviewFlowTest.tearDown
    start_server = test_review.ReviewFlowTest.start_server
    stop_server = test_review.ReviewFlowTest.stop_server
    request = test_review.ReviewFlowTest.request
    propose = test_review.ReviewFlowTest.propose

    def test_find_published_page_by_topic_and_source_title_and_read_retained_evidence(self):
        self.propose()
        self.assertEqual(self.request('/search?q=Security', password=None)[0], 401)
        self.assertNotIn('/pages/1', self.request('/search?q=Security')[1])
        self.request('/proposals/1/review', data={'decision': 'accept'})
        self.request('/items/1/refresh', data={})
        process_next(self.database, lambda _: {
            'title': 'Renamed bulletin', 'publisher': 'Example', 'text': 'Version 1.5 is unaffected.'},
            lambda _: {'brief_summary': 'Range clarified.', 'detailed_summary': 'Version 1.5 is unaffected.',
                       'takeaways': [], 'claims': [{'text': 'Version 1.5 is unaffected.', 'passage_id': 1}],
                       'topic': 'Security', 'page_change': 'Version 1.5 is unaffected.'})
        self.request('/proposals/2/review', data={
            'decision': 'correct', 'body': 'Owner correction: investigate before applying.',
            'acknowledge': 'yes'})
        self.stop_server()
        self.start_server()
        for query in ('security', 'advisory', 'Renamed%20bulletin'):
            status, results, _ = self.request('/search?q=' + query)
            self.assertEqual(status, 200)
            self.assertEqual(results.count('href="/pages/1"'), 1)
            self.assertIn('Security', results)
        page = self.request('/pages/1')[1]
        self.assertIn('Owner correction: investigate', page)
        source_path = re.search(r'href="(/sources/1#passage-\d+)"', page).group(1)
        source = self.request(source_path)[1]
        self.assertIn('Advisory', source)
        self.assertIn('Versions 1.0–1.4 are affected.', source)
        self.assertIn('href="/items/1"', source)
        prior = self.request('/pages/1/versions/1')[1]
        self.assertIn('Versions 1.0–1.4', prior)
        self.assertNotIn('Owner correction: investigate', prior)
        self.assertIn('No published pages found', self.request('/search?q=unrelated')[1])

    def test_header_and_legacy_search_find_reviewed_body_but_exclude_notes_in_workspace(self):
        self.propose()
        self.request('/capture', data={'url': 'https://example.com/advisory', 'note': 'Private needle'})
        self.request('/proposals/1/review', data={'decision': 'correct',
                     'body': 'Owner body needle', 'acknowledge': 'yes'})
        home = self.request('/')[1]
        self.assertIn('id="wp-cap-form"', home)
        self.assertIn('id="drop-url"', home)
        self.assertEqual(json.loads(self.request('/search.json?q=Private+needle')[1])['items'], [])
        for route in ('/library', '/search'):
            private = self.request(route + '?q=Private+needle')[1]
            self.assertNotIn('href="/pages/1"', private)
            self.assertNotIn('href="/items/1"', private)
            card = self.request(route + '?q=Advisory')[1]
            self.assertIn('href="/items/1"', card)
            self.assertNotIn('Private needle', card)
            document = self.request(route + '?q=Owner+body+needle')[1]
            self.assertIn('Your library', document)
            self.assertIn('href="/pages/1"', document)
            self.assertIn('href="/library" aria-current="page"', document)
        for route, active in (('/sources', '/sources'), ('/sources/1', '/sources'), ('/backlog', '/backlog')):
            document = self.request(route)[1]
            self.assertIn(f'href="{active}" aria-current="page"', document)
            self.assertNotIn('href="/">Inbox', document)
            self.assertNotIn('href="/">← Inbox', document)

    def test_owner_contribution_without_citations_is_visibly_insufficient_after_restart(self):
        self.propose(claim='Versions 1.0–1.5 are affected.')
        self.request('/proposals/1/review', data={
            'decision': 'correct', 'body': 'Owner note: investigate the affected range.',
            'claim_0': '', 'acknowledge': 'yes'})
        self.stop_server()
        self.start_server()
        page = self.request('/pages/1')[1]
        self.assertIn('Insufficient evidence', page)
        self.assertIn('No retained citations', page)
        self.assertIn('Owner note: investigate', page)
        self.assertNotIn('Source version #', page)

    def test_cited_page_explains_the_limit_of_mechanical_evidence(self):
        self.propose()
        self.request('/proposals/1/review', data={'decision': 'accept'})
        page = self.request('/pages/1')[1]
        self.assertIn('Semantic support has not been verified', page)
        self.assertIn('Retained citations', page)

    def test_shared_search_and_evidence_are_bounded_and_version_specific(self):
        self.propose()
        from holocron import db, retrieval
        with db.connect(self.database) as connection:
            self.assertEqual(retrieval.search(connection, 'affected')['pages'], [])
        self.request('/proposals/1/review', data={'decision': 'accept'})
        with db.connect(self.database) as connection:
            connection.execute('PRAGMA query_only=ON')
            hits = retrieval.search(connection, ' AFFECTED ', limit=1)
            self.assertEqual(hits['sources'][0]['href'], '/items/1')
            page, = hits['pages']
            passage, = hits['passages']
            self.assertEqual(page['href'], '/pages/1/versions/1')
            self.assertEqual(passage['href'], '/sources/1#passage-1')
            for hit in (page, passage):
                evidence = retrieval.lookup_evidence(connection, hit['id'])
                self.assertEqual(evidence['href'], hit['href'])
                self.assertIn('Versions 1.0–1.4', evidence['text'])
            self.assertEqual(retrieval.search(connection, 'affected', offset=1)['passages'], [])
            for invalid in ('page:0', 'passage:999', 'passage:1 OR 1', 'source:1', None):
                self.assertIsNone(retrieval.lookup_evidence(connection, invalid))
            for options in ({'scope': 'notes'}, {'limit': 999}, {'offset': -1}):
                with self.assertRaises(ValueError):
                    retrieval.search(connection, 'affected', **options)

    def test_scoped_library_keeps_partial_historical_evidence_after_restart(self):
        self.propose()
        self.request('/proposals/1/review', data={'decision': 'accept'})
        self.request('/items/1/refresh', data={})
        process_next(self.database, lambda _: {
            'title': 'Revision', 'publisher': 'Example', 'text': 'New range.', 'coverage': 'excerpt'},
            lambda _: {'brief_summary': 'Changed', 'detailed_summary': 'Changed', 'takeaways': [],
                       'claims': [], 'topic': 'Security', 'page_change': 'Unpublished-only'})
        self.stop_server()
        self.start_server()
        route = '/library?scope=passages&q=affected'
        self.assertEqual(self.request(route, password=None)[0], 401)
        self.assertEqual(self.request(route, data={}, csrf=False)[0], 404)
        results = self.request(route)[1]
        self.assertEqual(results.count('href="/sources/1#passage-1"'), 1)
        self.assertNotIn('href="/pages/1"', results)
        self.assertNotIn('href="/items/1"', results)
        self.assertIn('id="passage-1"', self.request('/sources/1')[1])
        browse = self.request('/library?scope=passages&q=+++')[1]
        self.assertIn('href="/sources/2#passage-2"', browse)
        self.assertIn('Coverage: excerpt', browse)
        pages = self.request('/search?scope=pages&q=affected')[1]
        self.assertIn('href="/pages/1/versions/1"', pages)
        self.assertNotIn('href="/sources/1#passage-1"', pages)
        self.assertNotIn('href="/pages/1"', self.request('/library?q=Unpublished-only')[1])

    def test_reused_connection_handles_null_fields_after_passage_search(self):
        self.propose()
        self.request('/proposals/1/review', data={'decision': 'accept'})
        # Unfetched capture has no versions/analyses/takeaways/claims/proposals/social context,
        # so group_concat(...) subqueries evaluate to NULL during search.
        self.request('/capture', data={'url': 'https://example.com/unfetched-nulls'})
        from holocron import db, retrieval
        with db.connect(self.database) as connection:
            first = retrieval.search(connection, 'affected', scope='all')
            self.assertEqual(first['sources'][0]['item_id'], 1)
            self.assertEqual(first['pages'][0]['page_id'], 1)
            self.assertEqual(first['passages'][0]['href'], '/sources/1#passage-1')
            # Re-running on the same connection over NULL columns must not crash in casefold().
            second = retrieval.search(connection, 'unrelated', scope='all')
            self.assertEqual(second, {'sources': [], 'pages': [], 'passages': []})
            browsed = retrieval.search(connection, '', scope='passages')
            self.assertEqual(browsed['passages'][0]['href'], '/sources/1#passage-1')

    def test_library_scopes_duplicates_partial_coverage_drafts_and_invalid_scope(self):
        self.propose()
        # Duplicate capture with a private note keeps a single source card and excludes the note.
        self.request('/capture', data={'url': 'https://example.com/advisory', 'note': 'Secret-Dup-Note'})
        self.request('/proposals/1/review', data={'decision': 'accept'})
        # Second item with abstract-only partial coverage and an unreviewed proposal.
        self.request('/capture', data={'url': 'https://example.com/partial-abstract', 'note': 'Secret-Abstract-Note'})
        process_next(
            self.database,
            lambda _: {
                'title': 'Abstract paper',
                'publisher': 'Example',
                'text': 'Abstract-only telemetry finding.',
                'coverage': 'abstract-only',
            },
            lambda _: {
                'brief_summary': 'Abstract brief.',
                'detailed_summary': 'Abstract detail.',
                'takeaways': [],
                'claims': [{'text': 'Telemetry finding.', 'passage_id': 2}],
                'topic': 'Security',
                'page_change': 'Unreviewed-proposal-only',
            },
        )
        # Compile an unpublished topic draft and confirm it stays excluded from Library search.
        self.request('/topics/compile', data={'topic': 'Security'})
        self.assertEqual(
            process_next(
                self.database,
                analyzer=lambda payload: {
                    'claims': [{'text': 'Unpublished-draft-sentinel ' + p['text'], 'passage_id': p['id']}
                               for p in payload['passages']]
                },
            ),
            'proposed',
        )
        # CSRF check on mutation route.
        self.assertEqual(self.request('/capture', data={'url': 'https://example.com/csrf-check'}, csrf=False)[0], 403)
        self.stop_server()
        self.start_server()

        # Auth check across scopes.
        for path in ('/library?scope=sources&q=Advisory', '/library?scope=pages&q=Security',
                     '/library?scope=passages&q=telemetry', '/library?scope=bogus&q=Advisory'):
            self.assertEqual(self.request(path, password=None)[0], 401)

        # Sources scope: only matching source cards, duplicate collapsed to one, private notes excluded.
        sources_doc = self.request('/library?scope=sources&q=Advisory')[1]
        self.assertEqual(sources_doc.count('data-item-id="1"'), 1)
        self.assertNotIn('Secret-Dup-Note', sources_doc)
        self.assertNotIn('href="/pages/1"', sources_doc)
        self.assertNotIn('href="/sources/1#passage-1"', sources_doc)

        # Pages scope: both canonical and immutable version links, no source or passage links.
        pages_doc = self.request('/library?scope=pages&q=Security')[1]
        self.assertEqual(pages_doc.count('href="/pages/1"'), 1)
        self.assertIn('href="/pages/1/versions/1"', pages_doc)
        self.assertNotIn('href="/items/1"', pages_doc)
        self.assertNotIn('href="/sources/1#passage-1"', pages_doc)

        # Passages scope: partial coverage visible, no page or item links.
        passages_doc = self.request('/library?scope=passages&q=telemetry')[1]
        self.assertIn('href="/sources/2#passage-2"', passages_doc)
        self.assertIn('Coverage: abstract-only', passages_doc)
        self.assertNotIn('href="/pages/1"', passages_doc)
        self.assertNotIn('href="/items/2"', passages_doc)

        # Invalid scope safely defaults to all.
        invalid_scope_doc = self.request('/library?scope=bogus&q=affected')[1]
        self.assertIn('href="/items/1"', invalid_scope_doc)
        self.assertIn('href="/pages/1"', invalid_scope_doc)
        self.assertIn('href="/pages/1/versions/1"', invalid_scope_doc)
        self.assertIn('href="/sources/1#passage-1"', invalid_scope_doc)

        # Private notes, unreviewed proposals, and unpublished wiki drafts are excluded.
        for sentinel in ('Secret-Dup-Note', 'Secret-Abstract-Note', 'Unreviewed-proposal-only', 'Unpublished-draft-sentinel'):
            doc = self.request('/library?q=' + sentinel)[1]
            self.assertNotIn('href="/items/1"', doc)
            self.assertNotIn('href="/items/2"', doc)
            self.assertNotIn('href="/pages/1"', doc)
            self.assertNotIn('href="/sources/1#passage-1"', doc)
            self.assertNotIn('href="/sources/2#passage-2"', doc)

        # Empty match states across all scopes.
        self.assertIn('No matching source items.', self.request('/library?scope=sources&q=no-such-term')[1])
        self.assertIn('No matching knowledge pages.', self.request('/library?scope=pages&q=no-such-term')[1])
        self.assertIn('No matching retained passages.', self.request('/library?scope=passages&q=no-such-term')[1])

        # Filter links preserve q.
        filtered = self.request('/library?scope=passages&q=affected')[1]
        for target_scope in ('all', 'sources', 'pages', 'passages'):
            self.assertIn(f'scope={target_scope}&amp;q=affected', filtered)

        # Shared retrieval.search + lookup_evidence parity.
        from holocron import db, retrieval
        with db.connect(self.database) as connection:
            connection.execute('PRAGMA query_only=ON')
            hits = retrieval.search(connection, 'telemetry', scope='passages')
            self.assertEqual(len(hits['passages']), 1)
            hit = hits['passages'][0]
            self.assertEqual(hit['coverage'], 'abstract-only')
            resolved = retrieval.lookup_evidence(connection, hit['id'])
            self.assertEqual(resolved['href'], hit['href'])
            self.assertIn('Abstract-only telemetry finding.', resolved['text'])

    def test_library_rejects_overlong_query_and_preserves_scope_in_pagination(self):
        long_query = 'a' * 600
        status, doc, _ = self.request('/library?scope=passages&q=' + long_query)
        self.assertEqual(status, 200)
        self.assertIn('Search queries are limited to 512 characters.', doc)
        self.assertNotIn('href="/sources/', doc)

        # Seed >50 retained passages and verify scope=passages persists on pagination links.
        from holocron import db
        with db.connect(self.database) as connection:
            connection.execute(
                "INSERT INTO source_items (canonical_url, original_url, status, created_at) "
                "VALUES ('https://example.com/many', 'https://example.com/many', 'captured', '2026-12-25T00:00:00Z')"
            )
            connection.execute(
                "INSERT INTO source_versions (item_id, title, publisher, observed_at, fingerprint, extraction_version, coverage, provenance) "
                "VALUES (1, 'Many Passages', 'Example', '2026-12-25T00:00:00Z', 'fp-many', 'fixture-v1', 'full', 'fetched')"
            )
            connection.executemany(
                "INSERT INTO passages (version_id, ordinal, text) VALUES (1, ?, ?)",
                [(i, f'Paged passage token #{i}') for i in range(55)],
            )
        page1 = self.request('/library?scope=passages&q=Paged+passage')[1]
        self.assertIn('Next page', page1)
        self.assertIn('scope=passages', page1)
        self.assertIn('q=Paged+passage', page1)
        self.assertIn('href="/sources/1#passage-55"', page1)
        self.assertNotIn('href="/sources/1#passage-1"', page1)
        page2 = self.request('/library?scope=passages&q=Paged+passage&page=2')[1]
        self.assertIn('Previous page', page2)
        self.assertIn('href="/sources/1#passage-1"', page2)
        self.assertNotIn('href="/sources/1#passage-55"', page2)

        # Previous page link drops overlong query string.
        overlong_page2 = self.request('/library?scope=passages&page=2&q=' + long_query)[1]
        self.assertIn('Search queries are limited to 512 characters.', overlong_page2)
        self.assertIn('Previous page', overlong_page2)
        self.assertNotIn(long_query, overlong_page2.split('<nav aria-label="List pages">', 1)[1].split('</nav>', 1)[0])

    def test_unicode_casefold_excerpt_superseded_page_wildcards_and_boundaries(self):
        from holocron import db, retrieval
        self.propose(claim='Versions 1.0–1.4 are affected.')
        self.request('/proposals/1/review', data={'decision': 'accept'})
        # Revise the source and publish version 2 of page 1.
        self.request('/items/1/refresh', data={})
        process_next(
            self.database,
            lambda _: {
                'title': 'Revised bulletin',
                'publisher': 'Example',
                'text': ('ß' * 200) + ' needle in haystack',
                'coverage': 'excerpt',
            },
            lambda _: {
                'brief_summary': 'Revised.',
                'detailed_summary': 'Revised.',
                'takeaways': [],
                'claims': [{'text': 'Revision 2 note.', 'passage_id': 1}],
                'topic': 'Security',
                'page_change': 'Revised version 2 body.',
            },
        )
        self.assertEqual(
            self.request(
                '/proposals/2/review',
                data={'decision': 'correct', 'body': 'Revised version 2 body.', 'acknowledge': 'yes'},
            )[0],
            200,
        )
        # Add a literal SQL wildcard passage.
        with db.connect(self.database) as connection:
            connection.execute(
                "INSERT INTO passages (version_id, ordinal, text) VALUES (2, 2, 'Literal 100%_match\\token')"
            )
            # Unicode casefold expansion: 'ß' (1 char) expands to 'ss' (2 chars).
            hit = retrieval.search(connection, 'needle', scope='passages')['passages'][0]
            self.assertIn('needle in haystack', hit['text'])
            self.assertTrue(hit['truncated_start'])
            self.assertFalse(hit['truncated_end'])
            self.assertTrue(hit['truncated'])

            # Superseded page version 1 remains addressable via lookup_evidence with version_id & topic.
            latest_page = retrieval.search(connection, 'Revised', scope='pages')['pages'][0]
            self.assertEqual(latest_page['page_id'], 1)
            self.assertEqual(latest_page['version_id'], 2)
            self.assertEqual(latest_page['topic'], 'Security')
            self.assertEqual(latest_page['href'], '/pages/1/versions/2')
            superseded = retrieval.lookup_evidence(connection, 'page:1')
            self.assertEqual(superseded['href'], '/pages/1/versions/1')
            self.assertEqual(superseded['version_id'], 1)
            self.assertEqual(superseded['topic'], 'Security')
            self.assertIn('Versions 1.0–1.4', superseded['text'])

            # Literal SQL wildcards match literally, never as SQL LIKE patterns.
            for token in ('%', '_', '\\', '100%_match\\token'):
                found = retrieval.search(connection, token, scope='passages')['passages']
                self.assertEqual([item['href'] for item in found], ['/sources/2#passage-3'])
            for miss in ('100Xmatch', 'affected%'):
                self.assertEqual(retrieval.search(connection, miss, scope='passages')['passages'], [])

            # Boundary inputs: len == 512 accepted, len == 513 rejected, bool limit/offset rejected.
            self.assertEqual(retrieval.search(connection, 'a' * 512, scope='passages')['passages'], [])
            for kwargs in (
                {'query': 'a' * 513},
                {'query': 'needle', 'limit': True},
                {'query': 'needle', 'limit': False},
                {'query': 'needle', 'offset': False},
                {'query': 'needle', 'offset': True},
            ):
                with self.assertRaises(ValueError):
                    retrieval.search(connection, **kwargs)

        # Rendered passage card shows leading ellipsis without bogus trailing ellipsis.
        doc = self.request('/library?scope=passages&q=needle')[1]
        self.assertIn('…' + ('ß' * 79) + ' needle in haystack</p>', doc)

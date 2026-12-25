"""One-hop exploration through private pages and read-only SQLite."""
import sqlite3
import unittest

import test_topics
from holocron import relationships


class RelationshipsTest(unittest.TestCase):
    setUp = test_topics.TopicTest.setUp
    tearDown = test_topics.TopicTest.tearDown
    start_server = test_topics.TopicTest.start_server
    stop_server = test_topics.TopicTest.stop_server
    request = test_topics.TopicTest.request
    analyze = test_topics.TopicTest.analyze

    def test_private_round_trip_after_restart(self):
        self.analyze('Alpha', 'Risk & safety')
        self.stop_server()
        self.start_server()
        topic = '/topics?name=Risk+%26+safety'
        for path in (topic, '/items/1'):
            self.assertEqual(self.request(path, password=None)[0], 401)
            self.assertEqual(self.request(path, data={}, csrf=False)[0], 404)
        self.assertEqual(self.request('/topics/change', data={}, csrf=False)[0], 403)
        self.assertIn('href="/items/1"', self.request(topic)[1])
        reader = self.request('/items/1')[1]
        self.assertIn('Topic membership', reader)
        self.assertIn('Analysis proposal', reader)
        self.assertIn(f'href="{topic}"', reader)

    def test_suggestions_stop_at_one_hop(self):
        self.analyze('Alpha')
        self.analyze('Beta')
        self.analyze('Gamma')
        with sqlite3.connect(f'{self.database.as_uri()}?mode=ro', uri=True) as db:
            self.assertEqual(relationships.suggestions(db, 1, limit=1), [
                dict(type='suggestion', item_id=1, target_id=2, title='Beta', topic='Security')])
            self.assertEqual(len(relationships.memberships(db, topic='Security', limit=2)), 2)
            for limit in (-1, 31):
                with self.assertRaises(ValueError):
                    relationships.suggestions(db, 1, limit=limit)
        for item, peer in [(1, 2), (2, 1)]:
            panel = self.request(f'/items/{item}')[1].split('aria-label="Relationships">')[1].split('</section>')[0]
            self.assertIn('Suggested reading', panel)
            self.assertEqual(panel.count(f'href="/items/{peer}"'), 1)
            self.assertNotIn(f'href="/items/{item}"', panel)
            self.assertNotIn('Source-supported', panel)

    def test_only_reviewed_citations_with_matching_retained_passages_show_support(self):
        self.analyze('Alpha')
        self.request('/proposals/1/review', data={'decision': 'accept'})
        self.analyze('Revised', refresh=True)
        self.stop_server()
        self.start_server()
        for path in ('/topics?name=Security', '/items/1'):
            panel = self.request(path)[1].split('aria-label="Relationships">')[1].split('</section>')[0]
            self.assertIn('Source-supported claim', panel)
            self.assertIn('Alpha describes a verified change.', panel)
            self.assertNotIn('Revised describes', panel)
            self.assertIn('href="/sources/1#passage-1"', panel)
            self.assertIn('Reviewed page', panel)
        with sqlite3.connect(self.database) as db:
            db.execute('DELETE FROM passages WHERE id=1')
        panel = self.request('/items/1')[1].split('aria-label="Relationships">')[1].split('</section>')[0]
        self.assertIn('Evidence unavailable', panel)
        self.assertNotIn('Source-supported', panel)
        self.assertNotIn('#passage-1', panel)

    def test_read_only_lookup_rejects_invalid_item_ids(self):
        with sqlite3.connect(f'{self.database.as_uri()}?mode=ro', uri=True) as db:
            for query in (relationships.memberships, relationships.reviewed_links, relationships.suggestions):
                for invalid in (True, 0, '1', 2**63):
                    with self.assertRaises(ValueError):
                        query(db, item_id=invalid)

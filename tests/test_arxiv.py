"""arXiv owner actions, bounded polling and durable evidence read-back."""
from datetime import datetime, timedelta, timezone
from html import unescape
from unittest.mock import patch

from holocron.arxiv import poll_next
from test_capture import CaptureFlowTest

REGISTERED_AT = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


class ArxivFlowTest(CaptureFlowTest):
    def register(self, **changes):
        fields = {'subject': 'cs.AI', 'approved': 'yes'}
        fields.update(changes)
        with patch('holocron.arxiv.datetime') as clock:
            clock.now.return_value = REGISTERED_AT
            return self.request('/sources/arxiv', data=fields)

    def test_owner_selects_one_official_subject_and_registration_survives_restart(self):
        self.assertIn('arXiv subject', self.request('/sources')[1])
        self.assertEqual(self.register(approved='')[0], 400)
        self.assertEqual(self.register(subject='../cs')[0], 400)
        self.assertEqual(self.register()[0], 200)
        self.assertEqual(self.register()[0], 200)
        self.assertEqual(self.register(subject='cs.CR')[0], 400)
        self.stop_server()
        self.start_server()
        body = self.request('/sources')[1]
        self.assertIn('https://rss.arxiv.org/atom/cs.AI', body)
        self.assertIn('86400 seconds', body)
        self.assertIn('https://info.arxiv.org/help/api/tou.html', body)

    @staticmethod
    def feed(version=1, abstract='A model improves planning.'):
        return f'''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/elements/1.1/">
        <entry><id>oai:arXiv.org:2612.01234v{version}</id><title>Planning paper v{version}</title>
        <link href="https://arxiv.org/abs/2612.01234" rel="alternate"/>
        <summary>arXiv:2612.01234v{version} Announce Type: replace Abstract: {abstract}</summary>
        <dc:creator>Ada, Grace</dc:creator><category term="cs.AI"/>
        <published>2026-12-10T00:00:00-05:00</published><updated>2026-12-10T05:00:00Z</updated>
        </entry></feed>'''.encode()

    def test_bounded_poll_keeps_immutable_versions_and_no_analysis_jobs(self):
        self.assertEqual(self.register()[0], 200)
        now = REGISTERED_AT
        self.assertEqual(poll_next(self.database, lambda *_: (200, {'ETag': '"v1"'}, self.feed()), now=now), 'polled')
        self.assertEqual(poll_next(self.database, lambda *_: self.fail('Clock stepped back after a poll'),
                                   now=now - timedelta(hours=1)), 'idle')
        def unchanged(url, headers):
            self.assertEqual(url, 'https://rss.arxiv.org/atom/cs.AI')
            self.assertEqual(headers['If-None-Match'], '"v1"')
            return 304, {}, b''
        self.assertEqual(poll_next(self.database, unchanged, now=now+timedelta(days=1)), 'not modified')
        self.assertEqual(poll_next(self.database, lambda *_: self.fail('Daily interval'), now=now+timedelta(days=1,seconds=2)), 'idle')
        poll_next(self.database, lambda *_: (200, {}, self.feed(1, 'Changed replay')), now=now+timedelta(days=2))
        poll_next(self.database, lambda *_: (200, {}, self.feed(2, 'The revision improves planning further.')), now=now+timedelta(days=3))
        self.stop_server()
        self.start_server()
        first = self.request('/items/1')[1]
        self.assertIn('2612.01234v1', first)
        self.assertIn('A model improves planning.', first)
        self.assertNotIn('Changed replay', first)
        self.assertIn('Ada, Grace', first)
        self.assertIn('arXiv cs.AI', first)
        self.assertIn('https://arxiv.org/abs/2612.01234v1', first)
        second = self.request('/items/2')[1]
        self.assertIn('2612.01234v2', second)
        self.assertIn('The revision improves planning further.', second)
        self.assertEqual(self.request('/items/3')[0], 404)
        self.assertIn('0 waiting jobs', self.request('/')[1])

    def test_selected_paper_uses_retained_abstract_for_cited_proposal_and_owner_review(self):
        from holocron.worker import process_next
        self.assertEqual(self.register()[0], 200)
        self.assertEqual(poll_next(self.database, lambda *_: (200, {}, self.feed()),
                                   now=REGISTERED_AT), 'polled')
        self.assertEqual(process_next(self.database, analyzer=lambda _: self.fail('Metadata must not queue analysis')), 'idle')
        self.request('/items/1/promote', data={})
        self.stop_server()
        self.start_server()
        def analyze(source):
            self.assertIn('A model improves planning.', str(source))
            return {'brief_summary': 'Planning result', 'detailed_summary': 'The abstract reports improved planning.',
                    'takeaways': [], 'claims': [{'text': 'A model improves planning.', 'passage_id': 1}],
                    'topic': 'Planning', 'page_change': 'A model improves planning.'}
        self.assertEqual(process_next(self.database,
            fetcher=lambda _: self.fail('Use retained abstract, not an unrestricted paper fetch'),
            analyzer=analyze), 'proposed')
        proposal = self.request('/proposals/1')[1]
        self.assertIn('A model improves planning.', proposal)
        self.assertIn('/sources/1#passage-1', proposal)
        self.assertIn('https://arxiv.org/abs/2612.01234v1', self.request('/sources/1')[1])
        self.assertEqual(self.request('/proposals/1/review', data={'decision': 'accept'})[0], 200)
        self.stop_server()
        self.start_server()
        page = self.request('/pages/1')[1]
        self.assertIn('A model improves planning.', page)
        self.assertIn('/sources/1#passage-1', page)

    def test_rate_limit_and_ambiguous_revision_preserve_last_good_cursor(self):
        self.assertEqual(self.register()[0], 200)
        now = REGISTERED_AT
        self.assertEqual(poll_next(self.database, lambda *_: self.fail('Before registration'),
                                   now=now - timedelta(seconds=1)), 'idle')
        self.assertEqual(poll_next(self.database, lambda *_: (200, {'ETag': '"good"'}, self.feed()),
                                   now=now), 'polled')
        good_cursor = 'Cursor: ["2612.01234v1"]'
        self.assertIn(good_cursor, unescape(self.request('/sources')[1]))
        self.assertEqual(poll_next(self.database, lambda *_: (429, {'Retry-After': '172800'}, b''), now=now+timedelta(days=1)), 'retry scheduled')
        self.assertIn(good_cursor, unescape(self.request('/sources')[1]))
        self.assertEqual(poll_next(self.database, lambda *_: self.fail('Honor server retry time'), now=now+timedelta(days=2)), 'idle')
        ambiguous = self.feed(2).replace(b'oai:arXiv.org:2612.01234v2', b'oai:arXiv.org:2612.01234')
        self.assertEqual(poll_next(self.database, lambda *_: (200, {'ETag': '"bad"'}, ambiguous), now=now+timedelta(days=3)), 'retry scheduled')
        self.stop_server()
        self.start_server()
        sources = unescape(self.request('/sources')[1])
        self.assertIn('explicit paper version', sources)
        self.assertIn(good_cursor, sources)
        self.assertEqual(self.request('/items/2')[0], 404)
        def recover(url, headers):
            self.assertEqual(headers['If-None-Match'], '"good"')
            return 200, {}, self.feed(2)
        self.assertEqual(poll_next(self.database, recover, now=now+timedelta(days=4)), 'polled')
        self.assertIn('2612.01234v2', self.request('/items/2')[1])

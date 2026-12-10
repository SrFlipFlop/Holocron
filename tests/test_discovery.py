"""Owner actions and durable read-back; feeds and time are external fixtures."""
from test_capture import CaptureFlowTest


class DiscoveryFlowTest(CaptureFlowTest):
    def register(self, **changes):
        fields = {'name': 'Example publisher', 'url': 'https://publisher.example/feed',
                  'terms_url': 'https://publisher.example/terms', 'interval': '3600',
                  'keywords': 'security,AI', 'approved': 'yes'}
        fields.update(changes)
        return self.request('/sources/register', data=fields)

    def test_owner_approves_a_publisher_feed_and_registration_survives_restart(self):
        self.assertEqual(self.register(approved='')[0], 400)
        status, body, _ = self.register()
        self.assertEqual(status, 200)
        self.assertIn('Example publisher', body)
        self.assertIn('https://publisher.example/terms', body)
        self.assertIn('3600 seconds', body)
        self.stop_server()
        self.start_server()
        body = self.request('/sources')[1]
        self.assertIn('https://publisher.example/feed', body)
        self.assertIn('security,AI', body)
        self.assertIn('Never', body)

    def test_feed_metadata_survives_restart_and_owner_promotes_to_review(self):
        from holocron import discovery
        from holocron.worker import process_next
        self.register()
        rss = b'''<rss version="2.0"><channel><title>Publisher</title><item>
          <guid>story-1</guid><link>https://publisher.example/security</link>
          <title>Security update</title><description>Patch available</description>
          <author>Ada</author><pubDate>Wed, 09 Dec 2026 10:00:00 GMT</pubDate>
          </item><item><guid>story-2</guid><link>https://publisher.example/gardens</link>
          <title>Gardening tips</title></item></channel></rss>'''
        self.assertEqual(discovery.poll_next(self.database, fetcher=lambda *_: (200, {'ETag': '"v1"'}, rss)), 'polled')
        inbox = self.request('/')[1]
        self.assertIn('Security update', inbox)
        self.assertIn('0 waiting jobs', inbox)
        self.assertEqual(process_next(self.database, analyzer=lambda _: self.fail('Discovery must not queue inference')), 'idle')
        self.stop_server()
        self.start_server()
        item = self.request('/items/1')[1]
        self.assertIn('Security update', item)
        self.assertIn('Patch available', item)
        self.assertIn('Ada', item)
        self.assertIn('story-1', item)
        self.assertIn('Matched keyword: security', item)
        self.assertIn('New URL', item)
        self.assertIn('Publisher feed: Example publisher', item)
        self.assertIn('No keyword match', self.request('/items/2')[1])
        self.assertEqual(self.request('/items/1/promote', data={})[0], 200)
        self.assertEqual(self.request('/items/1/promote', data={})[0], 200)
        self.assertIn('1 waiting job', self.request('/')[1])
        self.assertEqual(process_next(self.database,
            fetcher=lambda _: {'title': 'Security update', 'publisher': 'Example', 'text': 'Patch available.'},
            analyzer=lambda _: {'brief_summary': 'Patch', 'detailed_summary': 'Patch available.',
                'takeaways': [], 'claims': [{'text': 'Patch available.', 'passage_id': 1}],
                'topic': 'Security', 'page_change': 'Patch available.'}), 'proposed')
        self.assertEqual(self.request('/proposals/1/review', data={'decision': 'accept'})[0], 200)
        self.stop_server()
        self.start_server()
        self.assertIn('Patch available.', self.request('/pages/1')[1])
        self.assertIn('Publisher feed: Example publisher', self.request('/items/1')[1])

    def test_atom_replays_edits_and_missed_polls_keep_native_identity_and_validators(self):
        from datetime import datetime, timedelta, timezone
        from holocron.discovery import poll_next
        self.register()
        now = datetime.now(timezone.utc)
        def atom(entries):
            return ('<feed xmlns="http://www.w3.org/2005/Atom">' + ''.join(
                f'<entry><id>{native}</id><title>{title}</title><link href="{url}"/><updated>2026-12-10T00:00:00Z</updated></entry>'
                for native,title,url in entries) + '</feed>').encode()
        first = atom([('one','AI first','https://publisher.example/one')])
        poll_next(self.database, lambda *_: (200, {'ETag': '"first"', 'Last-Modified': 'Wed, 09 Dec 2026 10:00:00 GMT'}, first), now=now)
        self.stop_server()
        self.start_server()
        self.assertIn('one', self.request('/sources')[1])
        def unchanged(url, headers):
            self.assertEqual(headers['If-None-Match'], '"first"')
            self.assertEqual(headers['If-Modified-Since'], 'Wed, 09 Dec 2026 10:00:00 GMT')
            return 304, {}, b''
        self.assertEqual(poll_next(self.database, unchanged, now=now+timedelta(hours=1)), 'not modified')
        self.assertEqual(poll_next(self.database, lambda *_: self.fail('Interval must be enforced'), now=now+timedelta(hours=1,minutes=1)), 'idle')
        later = atom([('one','AI revised','https://publisher.example/new-permalink'),
                      ('two','Security during missed poll','https://publisher.example/two'),
                      ('syndicated','Same URL event','https://publisher.example/two')])
        self.assertEqual(poll_next(self.database, lambda *_: (200, {'ETag': '"later"'}, later), now=now+timedelta(days=2)), 'polled')
        self.assertEqual(poll_next(self.database, lambda *_: (200, {}, later), now=now+timedelta(days=3)), 'polled')
        inbox = self.request('/')[1]
        self.assertIn('AI revised', inbox)
        self.assertIn('Security during missed poll', inbox)
        self.assertEqual(self.request('/items/3')[0], 404)
        self.assertIn('Known URL; additional provenance', self.request('/items/2')[1])
        self.assertEqual(self.request('/items/2')[1].count('Publisher feed:'), 2)
        self.assertIn('0 waiting jobs', inbox)

    def test_feed_failures_retain_cursor_and_retry_after_then_clear_obsolete_validators(self):
        from datetime import datetime, timedelta, timezone
        from holocron.discovery import poll_next
        self.register()
        now = datetime.now(timezone.utc)
        rss = b'<rss><channel><item><guid>safe</guid><link>https://publisher.example/safe</link><title>Security safe</title></item></channel></rss>'
        poll_next(self.database, lambda *_: (200, {'ETag': '"old"'}, rss), now=now)
        self.assertEqual(poll_next(self.database, lambda *_: (429, {'Retry-After': '7200'}, b''), now=now+timedelta(hours=1)), 'retry scheduled')
        self.stop_server()
        self.start_server()
        sources = self.request('/sources')[1]
        self.assertIn('safe', sources)
        self.assertIn('429', sources)
        self.assertEqual(poll_next(self.database, lambda *_: self.fail('Respect Retry-After'), now=now+timedelta(hours=2)), 'idle')
        too_many = b'<rss><channel>' + b'<item><guid>x</guid><link>https://publisher.example/x</link></item>' * 501 + b'</channel></rss>'
        self.assertEqual(poll_next(self.database, lambda *_: (200, {'ETag': '"bad"'}, too_many), now=now+timedelta(hours=3)), 'retry scheduled')
        self.assertEqual(self.request('/items/2')[0], 404)
        self.assertIn('500 entries', self.request('/sources')[1])
        def recover(url, headers):
            self.assertEqual(headers['If-None-Match'], '"old"')
            return 200, {}, rss
        self.assertEqual(poll_next(self.database, recover, now=now+timedelta(hours=4)), 'polled')
        def later(url, headers):
            self.assertNotIn('If-None-Match', headers)
            return 200, {}, rss
        self.assertEqual(poll_next(self.database, later, now=now+timedelta(hours=5)), 'polled')
        self.assertIn('Error: none', self.request('/sources')[1])
        self.assertEqual(self.request('/items/2')[0], 404)

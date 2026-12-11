"""HN discovery exercised through owner HTTP actions and durable read-back."""
from test_capture import CaptureFlowTest


class HackerNewsFlowTest(CaptureFlowTest):
    def register_hn(self, **changes):
        fields = {'kind': 'hn', 'stream': 'newstories', 'limit': '2',
                  'interval': '900', 'keywords': 'security', 'approved': 'yes'}
        fields.update(changes)
        return self.request('/sources/register', data=fields)

    def test_bounded_metadata_survives_restart_and_selected_publisher_reaches_review(self):
        from holocron import hn
        from holocron.worker import process_next
        self.assertEqual(self.register_hn()[0], 200)
        stories = {101: {'id': 101, 'type': 'story', 'title': 'Security patch',
                        'url': 'https://publisher.example/patch', 'by': 'ada', 'time': 1796850000,
                        'text': 'HN speculation, not publisher evidence'},
                   102: {'id': 102, 'type': 'story', 'title': 'Gardening tips'}}
        def api(url):
            if url.endswith('/newstories.json'):
                return [101, 102, 103]
            return stories[int(url.rsplit('/', 1)[1].split('.')[0])]
        self.assertEqual(hn.poll_next(self.database, fetcher=api), 'polled')
        self.assertIn('0 waiting jobs', self.request('/')[1])
        self.assertEqual(process_next(self.database, analyzer=lambda _: self.fail('Metadata must not queue analysis')), 'idle')
        self.stop_server()
        self.start_server()
        item = self.request('/items/1')[1]
        self.assertIn('https://news.ycombinator.com/item?id=101', item)
        self.assertIn('https://publisher.example/patch', item)
        self.assertIn('Matched keyword: security', item)
        self.assertIn('HN speculation, not publisher evidence', item)
        self.assertIn('No keyword match', self.request('/items/2')[1])
        self.assertEqual(self.request('/items/3')[0], 404)
        self.request('/items/1/promote', data={})
        def fetch_publisher(url):
            self.assertEqual(url, 'https://publisher.example/patch')
            return {'title': 'Patch', 'publisher': 'Publisher', 'text': 'Patch fixes issue.'}
        def analyse(payload):
            self.assertNotIn('HN speculation', str(payload))
            return {'brief_summary': 'Patch', 'detailed_summary': 'Patch fixes issue.',
                    'takeaways': [], 'claims': [{'text': 'Patch fixes issue.', 'passage_id': 1}],
                    'topic': 'Security', 'page_change': 'Patch fixes issue.'}
        self.assertEqual(process_next(self.database, fetcher=fetch_publisher, analyzer=analyse), 'proposed')
        self.assertEqual(self.request('/proposals/1/review', data={'decision': 'accept'})[0], 200)
        self.stop_server()
        self.start_server()
        page = self.request('/pages/1')[1]
        self.assertIn('Patch fixes issue.', page)
        self.assertIn('/sources/1#passage-1', page)
        self.assertIn('https://publisher.example/patch', self.request('/sources/1')[1])

    def test_api_failure_retains_last_success_and_backoff_then_deduplicates(self):
        from datetime import datetime, timedelta, timezone
        from urllib.error import HTTPError
        from holocron import hn
        self.register_hn()
        now = datetime.now(timezone.utc)
        story = {'id': 101, 'type': 'story', 'title': 'Security first', 'url': 'https://publisher.example/patch'}
        def api(url):
            return [101] if url.endswith('/newstories.json') else story
        self.assertEqual(hn.poll_next(self.database, api, now=now), 'polled')
        first = self.request('/sources')[1]
        self.assertIn('[101]', first)
        def failed(url):
            if url.endswith('/newstories.json'):
                return [102, 101]
            raise HTTPError(url, 429, 'Too many requests', {'Retry-After': '7200'}, None)
        self.assertEqual(hn.poll_next(self.database, failed, now=now+timedelta(minutes=15)), 'retry scheduled')
        self.stop_server()
        self.start_server()
        source = self.request('/sources')[1]
        self.assertIn('Cursor: [101]', source)
        self.assertIn('Too many requests', source)
        self.assertEqual(self.request('/items/2')[0], 404)
        self.assertIn('Security first', self.request('/items/1')[1])
        self.assertEqual(hn.poll_next(self.database, lambda _: self.fail('Honor Retry-After'), now=now+timedelta(hours=1)), 'idle')
        story['title'] = 'Security revised'
        self.assertEqual(hn.poll_next(self.database, api, now=now+timedelta(hours=3)), 'polled')
        self.assertIn('Security revised', self.request('/items/1')[1])
        self.assertEqual(self.request('/items/2')[0], 404)
        self.assertIn('0 waiting jobs', self.request('/')[1])

    def test_registration_bounds_and_independent_story_context_for_a_shared_publisher(self):
        from holocron import hn
        self.assertEqual(self.register_hn(limit='51')[0], 400)
        self.assertEqual(self.register_hn(stream='../users')[0], 400)
        self.assertEqual(self.register_hn(approved='')[0], 400)
        self.register_hn(limit='4')
        stories = {101: {'id': 101, 'type': 'story', 'title': 'Security report', 'url': 'https://publisher.example/patch'},
                   102: {'id': 102, 'type': 'story', 'title': 'Security discussion', 'url': 'https://publisher.example/patch'},
                   103: {'id': 103, 'deleted': True},
                   104: {'id': 104, 'type': 'comment', 'text': 'not a story'}}
        def api(url):
            return list(stories) if url.endswith('/newstories.json') else stories[int(url.rsplit('/', 1)[1].split('.')[0])]
        self.assertEqual(hn.poll_next(self.database, api), 'polled')
        item = self.request('/items/1')[1]
        self.assertIn('Known URL; additional provenance', item)
        self.assertIn('item?id=101', item)
        self.assertIn('item?id=102', item)
        self.assertEqual(self.request('/items/2')[0], 404)
        self.assertIn('0 waiting jobs', self.request('/')[1])

    def test_invalid_or_non_public_linked_url_is_skipped_without_aborting_batch(self):
        from holocron import hn
        self.assertEqual(self.register_hn(limit='5')[0], 200)
        stories = {
            201: {'id': 201, 'type': 'story', 'title': 'Security valid one', 'url': 'https://publisher.example/valid-1'},
            202: {'id': 202, 'type': 'story', 'title': 'Local link', 'url': 'http://127.0.0.1:8080/internal'},
            203: {'id': 203, 'type': 'story', 'title': 'Bad scheme', 'url': 'javascript:alert(1)'},
            204: {'id': 204, 'type': 'story', 'title': 'Ask HN: Security checklist', 'text': 'HN discussion only'},
            205: {'id': 205, 'type': 'story', 'title': 'Security valid two', 'url': 'https://publisher.example/valid-2'},
            206: {'id': 206, 'type': 'story', 'title': 'Beyond bound', 'url': 'https://publisher.example/beyond'},
        }
        fetched = []
        def api(url):
            fetched.append(url)
            if url.endswith('/newstories.json'):
                return [201, 202, 203, 204, 205, 206]
            return stories[int(url.rsplit('/', 1)[1].split('.')[0])]
        self.assertEqual(hn.poll_next(self.database, fetcher=api), 'polled')
        self.assertEqual(len(fetched), 6)
        self.assertNotIn('206', str(fetched))
        self.stop_server()
        self.start_server()
        sources = self.request('/sources')[1]
        self.assertIn('Cursor: [201, 202, 203, 204, 205]', sources)
        self.assertIn('https://publisher.example/valid-1', self.request('/items/1')[1])
        self.assertIn('item?id=201', self.request('/items/1')[1])
        self.assertIn('https://news.ycombinator.com/item?id=204', self.request('/items/2')[1])
        self.assertIn('HN discussion only', self.request('/items/2')[1])
        self.assertIn('https://publisher.example/valid-2', self.request('/items/3')[1])
        self.assertIn('item?id=205', self.request('/items/3')[1])
        self.assertEqual(self.request('/items/4')[0], 404)
        inbox = self.request('/')[1]
        self.assertIn('0 waiting jobs', inbox)
        self.assertNotIn('127.0.0.1', inbox)
        self.assertNotIn('javascript:', inbox)

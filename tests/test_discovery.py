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

import base64
import re
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from holocron.app import create_server


def published_content(request, page_id):
    """Compare the published page independently of live workspace counters."""
    status, document = request(f"/pages/{page_id}")[:2]
    content = re.search(r"<main\b[^>]*>(.+?)</main>", document, re.DOTALL)
    if status != 200 or not content:
        raise AssertionError(f"Missing published page {page_id} (HTTP {status})")
    return content.group(1)


class CaptureFlowTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.database = Path(self.directory.name) / "inbox.sqlite3"
        self.start_server()

    def tearDown(self):
        self.stop_server()
        self.directory.cleanup()

    def start_server(self):
        self.server = create_server("127.0.0.1", 0, self.database, "test-secret")
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def stop_server(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def request(self, path, *, data=None, password="test-secret", csrf=True):
        headers = {}
        if password is not None:
            credential = base64.b64encode(f"owner:{password}".encode()).decode()
            headers["Authorization"] = f"Basic {credential}"
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            headers["Origin"] = self.base
            if isinstance(data, dict):
                payload = dict(data)
                if csrf and "csrf_token" not in payload:
                    payload["csrf_token"] = self.server.csrf_token
            else:
                payload = list(data)
                if csrf and not any(key == "csrf_token" for key, _ in payload):
                    payload.append(("csrf_token", self.server.csrf_token))
            data = urlencode(payload).encode()
        request = Request(self.base + path, data=data, headers=headers)
        try:
            with urlopen(request) as response:
                return response.status, response.read().decode(), response.geturl()
        except HTTPError as error:
            return error.code, error.read().decode(), error.geturl()

    def test_rejected_post_returns_to_text_review_without_saving_or_mixing_notes(self):
        post = "Read this https://example.com/a today.\n\n  More <here>."
        status, body, _ = self.request("/capture", data={"url": post, "note": "Private idea"})
        self.assertEqual(status, 400)
        for message in ('role="alert"', "No source items were saved", "one URL per line", "Paste source text"):
            self.assertIn(message, body)
        self.assertRegex(body, r'id="text-source"[^>]*>Read this https://example.com/a today\.\n\n  More &lt;here&gt;\.</textarea>')
        self.assertRegex(body, r'id="text-note"[^>]*>Private idea</textarea>')
        self.assertIn("0 waiting jobs", self.request("/inbox")[1])

    def test_batch_results_precede_forms_and_retry_only_rejected_lines(self):
        rejected = "https://example.com/" + "x" * 2048
        valid = "https://example.com/story"
        _, body, _ = self.request("/capture", data={
            "url": "\n".join([valid, valid, rejected, "bad"]), "note": "Try again",
        })
        self.assertIn("1 saved · 1 duplicate · 2 invalid", body)
        self.assertLess(body.index("Batch capture summary"), body.index('id="url"'))
        self.assertRegex(body, f'id="retry-url"[^>]*>{rejected}\nbad</textarea>')
        self.assertRegex(body, r'id="retry-note"[^>]*>Try again</textarea>')

    def test_capture_preview_identifies_duplicates_without_saving(self):
        _, _, location = self.request("/capture", data={"intent": "review", "url": "https://example.com/first"})
        self.assertTrue(location.endswith("/items/1"))
        batch = "https://EXAMPLE.com/first#dup\nhttps://example.com/new\nhttps://example.com/new\nbad"
        status, body, _ = self.request("/capture", data={"intent": "review", "url": batch, "note": "Idea"})
        self.assertEqual(status, 200)
        for label in ["Batch preview", "1 new · 2 duplicate · 1 invalid", "Save batch", "Cancel"]:
            self.assertIn(label, body)
        self.assertIn("1 waiting job", self.request("/inbox")[1])
        self.assertNotIn("Idea", self.request("/items/1")[1])

    def test_capture_preview_prose_preserves_text_and_requires_coverage(self):
        text = "These lines are the entire pasted source.\n\nThis is the ending."
        status, body, _ = self.request("/capture", data={"intent": "review", "url": text, "note": "Idea"})
        self.assertEqual(status, 200)
        self.assertIn("Review source text", body)
        self.assertIn(f'>{text}</textarea>', body)
        self.assertIn('<option value="" selected>', body)
        self.assertIn("0 waiting jobs", self.request("/inbox")[1])

    def test_capture_preview_presents_distinct_public_links_and_saves_selection_only(self):
        text = "https://example.com/a is here.\nSee (https://example.com/b), https://EXAMPLE.com/a#same and http://localhost/private."
        status, body, _ = self.request("/capture", data={"intent": "review", "url": text, "note": "Idea"})
        self.assertEqual(status, 200)
        self.assertEqual(re.findall(r'name="link" value="([^"]+)"', body), ["https://example.com/a", "https://example.com/b"])
        self.assertIn(f'>{text}</textarea>', body)
        self.assertIn("0 waiting jobs", self.request("/inbox")[1])
        _, item, _ = self.request("/capture", data={"intent": "links", "link": "https://example.com/b", "note": "Idea"})
        self.assertIn("https://example.com/b", item)
        self.assertNotIn("https://example.com/a", item)
        self.assertIn("Idea", item)
        self.assertIn("1 waiting job", self.request("/inbox")[1])

    def test_capture_preview_keeps_batch_option_when_invalid_line_has_spaces(self):
        batch = "https://example.com/first\nnot a url\nhttps://example.com/second"
        _, body, _ = self.request("/capture", data={"intent": "review", "url": batch})
        self.assertIn("2 new · 0 duplicate · 1 invalid", body)
        self.assertIn("Save batch", body)
        self.assertIn(f'>{batch}</textarea>', body)
        self.assertIn("0 waiting jobs", self.request("/inbox")[1])

    def test_capture_preview_unicode_prose_and_validation_keep_entire_input(self):
        text = "これは合成資料です。" * 4000
        for pasted, expected in ((text, 200), (text + "文", 400)):
            status, body, _ = self.request("/capture", data={"intent": "review", "url": pasted})
            self.assertEqual(status, expected)
            self.assertIn(f'>{pasted}</textarea>', body)
            if expected == 400:
                self.assertIn("40,000", body)
        self.assertIn("0 waiting jobs", self.request("/inbox")[1])

    def test_oversized_form_is_answered_instead_of_reset(self):
        # Far larger than the socket buffers: the server must read and discard
        # the body before answering, or the upload hits a reset/broken pipe
        # and the client never sees the rejection.
        payload = urlencode({"url": "https://example.com/big", "note": "x" * 1_000_000,
                             "csrf_token": self.server.csrf_token}).encode()
        credential = base64.b64encode(b"owner:test-secret").decode()
        head = (
            "POST /capture HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{self.server.server_port}\r\n"
            f"Authorization: Basic {credential}\r\n"
            f"Origin: {self.base}\r\n"
            "Content-Type: application/x-www-form-urlencoded\r\n"
            f"Content-Length: {len(payload)}\r\n\r\n"
        ).encode()
        with socket.create_connection(("127.0.0.1", self.server.server_port), timeout=10) as client:
            client.sendall(head + payload)
            response = b""
            while chunk := client.recv(65536):
                response += chunk
        self.assertTrue(response.startswith(b"HTTP/1.0 400 "), response[:80])
        self.assertIn(b"Form is too large.", response)
        self.assertEqual(self.request("/")[0], 200)

    def raw_post(self, path, body, *, authorized=True, origin=True,
                 content_type="application/x-www-form-urlencoded", method="POST"):
        lines = [f"{method} {path} HTTP/1.1", f"Host: 127.0.0.1:{self.server.server_port}"]
        if authorized:
            credential = base64.b64encode(b"owner:test-secret").decode()
            lines.append(f"Authorization: Basic {credential}")
        if origin:
            lines.append(f"Origin: {self.base}")
        lines += [f"Content-Type: {content_type}", f"Content-Length: {len(body)}"]
        head = ("\r\n".join(lines) + "\r\n\r\n").encode()
        with socket.create_connection(("127.0.0.1", self.server.server_port), timeout=10) as client:
            client.sendall(head + body)
            response = b""
            while chunk := client.recv(65536):
                response += chunk
        return response

    def test_early_rejections_are_answered_instead_of_reset(self):
        # Rejections sent before the form is read must drain the unread body
        # (within a bound) so the client sees the response, not a reset.
        large = b"note=" + b"x" * 200_000  # within the pre-auth drain cap
        response = self.raw_post("/capture", large, authorized=False)
        self.assertTrue(response.startswith(b"HTTP/1.0 401 "), response[:80])
        self.assertIn(b"Sign in as owner", response)
        response = self.raw_post("/capture", large, origin=False)
        self.assertTrue(response.startswith(b"HTTP/1.0 403 "), response[:80])
        self.assertIn(b"Cross-site capture rejected.", response)
        response = self.raw_post("/capture", large, content_type="text/plain")
        self.assertTrue(response.startswith(b"HTTP/1.0 415 "), response[:80])
        self.assertIn(b"Submit the capture form.", response)
        response = self.raw_post("/nowhere", large)
        self.assertTrue(response.startswith(b"HTTP/1.0 404 "), response[:80])
        response = self.raw_post("/capture", large, authorized=False, method="PUT")
        self.assertTrue(response.startswith(b"HTTP/1.0 501 "), response[:80])
        bad_csrf = urlencode({"url": "https://example.com/a", "text": "x" * 200_000,
                              "csrf_token": "wrong"}).encode()
        response = self.raw_post("/capture/text", bad_csrf)
        self.assertTrue(response.startswith(b"HTTP/1.0 403 "), response[:80])
        self.assertIn(b"missing CSRF token rejected.", response)
        self.assertEqual(self.request("/")[0], 200)

    def test_unauthenticated_body_above_drain_cap_is_not_read(self):
        # Anonymous clients cannot make the server read more than the
        # pre-auth cap: larger declared bodies are refused by closing the
        # connection, which may reach the client as a reset.
        try:
            response = self.raw_post("/capture", b"note=" + b"x" * 2_000_000, authorized=False)
        except OSError:
            response = b""
        self.assertTrue(response == b"" or response.startswith(b"HTTP/1.0 401 "), response[:80])
        self.assertEqual(self.request("/")[0], 200)

    def test_capture_is_private_and_survives_restart(self):
        self.assertEqual(self.request("/", password=None)[0], 401)
        self.assertEqual(self.request("/", password="wrong")[0], 401)
        other_user = base64.b64encode(b"visitor:test-secret").decode()
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(self.base + "/", headers={"Authorization": f"Basic {other_user}"}))
        self.assertEqual(error.exception.code, 401)
        self.assertEqual(self.request("/")[0], 200)
        status, page, location = self.request(
            "/capture", data={"url": "https://example.com/article", "note": "Read for work"}
        )
        self.assertEqual(status, 200)
        self.assertIn("https://example.com/article", page)
        self.assertIn("Read for work", page)
        self.assertIn("Captured", page)
        self.assertIn("Waiting for analysis", page)
        self.assertIn("Manual capture", page)
        self.assertIn("1 waiting job", self.request("/")[1])
        item_path = location.removeprefix(self.base)
        self.assertRegex(item_path, r"^/items/\d+$")

        self.stop_server()
        self.start_server()
        status, page, _ = self.request(item_path)
        self.assertEqual(status, 200)
        self.assertIn("Read for work", page)
        self.assertIn("https://example.com/article", page)
        self.assertIn("Captured", page)
        self.assertIn("Waiting for analysis", page)
        self.assertIn("Manual capture", page)
        self.assertIn("1 waiting job", self.request("/")[1])

    def test_repeated_url_reuses_item_and_preserves_capture_context(self):
        first = self.request("/capture", data={"url": "https://example.com/story#section", "note": "First"})
        second = self.request("/capture", data={"url": "https://EXAMPLE.com/story", "note": "Second"})
        self.assertEqual(first[2], second[2])
        self.assertIn("First", second[1])
        self.assertIn("Second", second[1])
        status, inbox, _ = self.request("/")
        self.assertEqual(status, 200)
        self.assertEqual(inbox.count("https://example.com/story"), 1)
        self.assertIn("1 waiting job", inbox)

        other = self.request("/capture", data={"url": "https://publisher.test/story"})
        self.assertNotEqual(first[2], other[2])
        self.assertIn("2 waiting jobs", self.request("/")[1])

    def test_invalid_urls_and_cross_site_posts_are_rejected(self):
        self.assertEqual(self.request("/capture", data={"url": "file:///etc/passwd"})[0], 400)
        self.assertEqual(self.request("/capture", data={"url": "http://localhost/private"})[0], 400)
        self.assertEqual(self.request("/capture", data={"url": "https://example.com /bad"})[0], 400)
        self.assertEqual(self.request("/capture", data={"url": "https://example.com", "note": "x" * 5000})[0], 400)
        credential = base64.b64encode(b"owner:test-secret").decode()
        request = Request(
            self.base + "/capture",
            data=urlencode({"url": "https://example.com"}).encode(),
            headers={"Authorization": f"Basic {credential}", "Origin": "https://attacker.test", "Content-Type": "application/x-www-form-urlencoded"},
        )
        with self.assertRaises(HTTPError) as error:
            urlopen(request)
        self.assertEqual(error.exception.code, 403)
        null_origin = Request(
            self.base + "/capture",
            data=urlencode({"url": "https://example.com"}).encode(),
            headers={"Authorization": f"Basic {credential}", "Origin": "null", "Content-Type": "application/x-www-form-urlencoded"},
        )
        with self.assertRaises(HTTPError) as null_error:
            urlopen(null_origin)
        self.assertEqual(null_error.exception.code, 403)

    def test_referrer_policy_preserves_same_origin_post_origin_header(self):
        credential = base64.b64encode(b"owner:test-secret").decode()
        with urlopen(Request(self.base + "/", headers={"Authorization": f"Basic {credential}"})) as response:
            self.assertEqual(response.headers.get("Referrer-Policy"), "same-origin")


if __name__ == "__main__":
    unittest.main()

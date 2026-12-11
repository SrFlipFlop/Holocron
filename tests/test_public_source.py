"""Bounded public HTML fetching through the HTTP and DNS boundaries."""

import io
import socket
import unittest
from email.message import Message
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.response import addinfourl

from holocron.worker import fetch_public_source


class PublicSourceSizeTest(unittest.TestCase):
    def fetch(self, url, article, *, robots=b"User-agent: *\nAllow: /\n"):
        def open_response(request, timeout):
            body = robots if urlsplit(request.full_url).path == "/robots.txt" else article
            response = io.BytesIO(body)
            response.headers = Message()
            response.headers["Content-Type"] = "text/html; charset=utf-8"
            return response

        with patch("socket.getaddrinfo", return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
        ]), patch("urllib.request.OpenerDirector.open", side_effect=open_response):
            return fetch_public_source(url, allowed_hosts={urlsplit(url).hostname})

    def test_arxiv_paper_html_accepts_four_mebibytes_and_caps_extracted_text(self):
        body = b"<title>Paper</title><p>" + b"Evidence. " * 5000 + b"</p>"
        article = body + b" " * (4 * 1024 * 1024 - len(body))
        source = self.fetch("https://arxiv.org/html/2612.02442v1", article)
        self.assertEqual(source["title"], "Paper")
        self.assertEqual(source["text"], "Evidence. " * 4000)
        self.assertEqual(source["coverage"], "truncated")

    def test_full_article_and_arxiv_abstract_have_explicit_coverage(self):
        article = self.fetch("https://publisher.example/article", b"<title>Article</title><p>" + b"Evidence. " * 12 + b"</p>")
        self.assertEqual(article["coverage"], "full")
        abstract = self.fetch("https://arxiv.org/abs/2612.02442v1",
            b'<title>Paper</title><meta name="citation_title" content="The paper">'
            b'<meta name="citation_abstract" content="' + b'Abstract evidence. ' * 10 + b'">'
            b'<p>Navigation and submission footer are not paper evidence.</p>')
        self.assertEqual(abstract["coverage"], "abstract-only")
        self.assertEqual(abstract["title"], "The paper")
        self.assertNotIn("Navigation", abstract["text"])

    def test_arxiv_paper_html_rejects_more_than_four_mebibytes(self):
        with self.assertRaisesRegex(ValueError, "configured size limit"):
            self.fetch("https://arxiv.org/html/2612.02442v1", b"x" * (4 * 1024 * 1024 + 1))

    def test_larger_limit_is_specific_to_exact_arxiv_paper_html_routes(self):
        for url in (
            "https://publisher.example/html/2612.02442v1",
            "https://export.arxiv.org/html/2612.02442v1",
            "https://arxiv.org.example/html/2612.02442v1",
            "https://arxiv.org/abs/2612.02442v1",
            "https://arxiv.org/html/",
            "https://arxiv.org/html/not-a-paper",
            "https://arxiv.org/html/2612.02442v1/extra",
        ):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "configured size limit"):
                self.fetch(url, b"x" * 512_001)

    def test_boolean_class_attribute_does_not_block_readable_article(self):
        source = self.fetch("https://publisher.example/article", b'<title>Readable</title><blockquote class>' + b'Retained evidence. ' * 10 + b'</blockquote>')
        self.assertIn('Retained evidence.', source['text'])
        self.assertEqual(source['coverage'], 'full')

    def test_generic_source_still_accepts_512000_bytes(self):
        source = self.fetch("https://publisher.example/article", b"<p>" + b"x" * 511_993 + b"</p>")
        self.assertEqual(source["text"], "x" * 40_000)

    def test_arxiv_robots_still_rejects_more_than_128000_bytes(self):
        with self.assertRaisesRegex(ValueError, "configured size limit"):
            self.fetch("https://arxiv.org/html/2612.02442v1", b"<p>" + b"x" * 100 + b"</p>",
                       robots=b"User-agent: *\nAllow: /\n" + b" " * 128_000)

    def test_arxiv_paper_redirect_is_rejected(self):
        def redirect_response(request):
            headers = Message()
            headers["Content-Type"] = "text/html"
            if request.full_url.endswith("/robots.txt"):
                response = addinfourl(io.BytesIO(b"User-agent: *\nAllow: /\n"), headers, request.full_url, 200)
                response.msg = "OK"
            else:
                headers["Location"] = "https://publisher.example/large"
                response = addinfourl(io.BytesIO(b""), headers, request.full_url, 302)
                response.msg = "Found"
            return response

        with patch("socket.getaddrinfo", return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
        ]), patch("urllib.request.HTTPHandler.http_open", side_effect=redirect_response):
            with self.assertRaisesRegex(ValueError, "redirects require a new capture"):
                fetch_public_source("http://arxiv.org/html/2612.02442v1", allowed_hosts={"arxiv.org"})


if __name__ == "__main__":
    unittest.main()

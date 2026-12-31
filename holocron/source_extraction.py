"""Bounded readable HTML extraction without network or persistence dependencies."""

import html.parser
from urllib.parse import urlsplit

from .urls import arxiv_id_from_doi, normalize_doi, parse_arxiv_id, parse_arxiv_url


class ExtractionError(ValueError):
    """Raised when fetched HTML yields too little readable content."""


class _Text(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self.publisher = ""
        self.published_at = None
        self.parts = []
        self.hidden = 0
        self.in_title = False
        self.abstract = []
        self.in_abstract = False
        self.citation_title = ""
        self.abstract_meta = ""
        self.citation_doi = ""
        self.citation_arxiv_id = ""

    def handle_starttag(self, tag, attrs):
        if tag == "blockquote" and "abstract" in (dict(attrs).get("class") or "").split():
            self.in_abstract = True
        if tag == "meta":
            fields = dict(attrs)
            name = (fields.get("property") or fields.get("name") or "").strip().lower()
            content = fields.get("content") or ""
            if name in ("article:published_time", "datepublished", "pubdate"):
                self.published_at = content or self.published_at
            if name == "citation_title":
                self.citation_title = content
            if name == "citation_abstract":
                self.abstract_meta = content
            if name == "citation_doi":
                self.citation_doi = content
            if name == "citation_arxiv_id":
                self.citation_arxiv_id = content
            if name == "og:site_name":
                self.publisher = content or self.publisher
        if tag in ("script", "style", "nav", "footer", "header"):
            self.hidden += 1
        if tag == "title":
            self.in_title = True
        if tag in ("p", "h1", "h2", "h3", "li", "blockquote") and not self.hidden:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "blockquote":
            self.in_abstract = False
        if tag in ("script", "style", "nav", "footer", "header") and self.hidden:
            self.hidden -= 1
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_abstract and not self.hidden:
            self.abstract.append(data)
        if self.in_title:
            self.title += data
        elif not self.hidden:
            self.parts.append(data)


def extract_document(final_url, raw):
    host = (urlsplit(final_url).hostname or "").lower().rstrip(".")
    parser = _Text()
    parser.feed(raw)
    text = "\n".join(" ".join(part.split()) for part in "".join(parser.parts).split("\n") if part.strip())
    ref = parse_arxiv_url(final_url)
    abstract_only = ref is not None and ref.variant == "abs"
    if abstract_only:
        text = " ".join((parser.abstract_meta or "".join(parser.abstract)).split())
    if len(text) < 80:
        raise ExtractionError("Source has too little extractable text. Capture a supported public HTML source or supply source text.")
    doi = normalize_doi(parser.citation_doi)
    parsed_arxiv = parse_arxiv_id(parser.citation_arxiv_id) or (arxiv_id_from_doi(doi) if doi else None)
    return {
        "title": ((parser.citation_title or parser.title) if abstract_only else parser.title).strip() or host,
        "publisher": parser.publisher.strip() or host,
        "published_at": parser.published_at,
        "text": text[:40_000],
        "coverage": "truncated" if len(text) > 40_000 else "abstract-only" if abstract_only else "full",
        "final_url": final_url,
        "doi": doi,
        "arxiv_id": parsed_arxiv[0] if parsed_arxiv else None,
        "arxiv_version": parsed_arxiv[1] if parsed_arxiv else None,
    }


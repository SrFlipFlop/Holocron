"""Bounded readable HTML extraction without network or persistence dependencies."""

import html.parser
import re
import unicodedata
from urllib.parse import urljoin, urlsplit

from .urls import (
    arxiv_id_from_doi,
    canonical_url,
    extract_doi_from_url,
    normalize_doi,
    parse_arxiv_id,
    parse_arxiv_url,
    same_work_url,
    work_dedup_key,
    work_identity_for_url,
)

_LEADING_BRACKET_TAG_RE = re.compile(
    r"^\s*\[(?:\d{4}\.\d{4,5}(?:v[1-9]\d*)?|[a-z-]+(?:\.[a-z]{2})?(?:/\d{7}(?:v[1-9]\d*)?)?)\]\s*",
    re.IGNORECASE,
)
_NON_ALNUM_RE = re.compile(r"[^\w]+", re.UNICODE)
_PRIMARY_LABEL_RE = re.compile(
    r"\b(?:original\s+paper|read\s+on\s+arxiv|view\s+paper|paper\s+pdf|full\s+paper|original\s+source|read\s+paper|arxiv|doi)\b",
    re.IGNORECASE,
)
_EXPLICIT_NON_PAPER_LABEL_RE = re.compile(
    r"\b(?:original\s+paper|original\s+source|full\s+paper|original\s+article)\b",
    re.IGNORECASE,
)


def normalize_title_fingerprint(title: str | None) -> str | None:
    """Return a conservative normalized title fingerprint, or None for short/generic titles."""
    if not isinstance(title, str):
        return None
    text = unicodedata.normalize("NFKC", title).strip()
    while True:
        stripped = _LEADING_BRACKET_TAG_RE.sub("", text, count=1)
        if stripped == text:
            break
        text = stripped
    text = text.replace("_", " ").casefold()
    text = _NON_ALNUM_RE.sub(" ", text)
    text = " ".join(text.split())
    if len(text) < 12 or len(text.split()) < 3:
        return None
    return text[:300].rstrip()


def _normalize_canonical_link(final_url: str, href: str | None) -> str | None:
    if not href or not isinstance(href, str):
        return None
    href = href.strip()
    if not href:
        return None
    try:
        joined = urljoin(final_url, href)
        canon = canonical_url(joined)
        final_parts = urlsplit(final_url)
        canon_parts = urlsplit(canon)
    except ValueError:
        return None
    # Reject trivial site-root homepages when the page itself is at a non-root path.
    if (
        (final_parts.path or "/") != "/"
        and (canon_parts.path or "/") == "/"
        and not canon_parts.query
    ):
        return None
    return canon


def _pick_primary_outbound_url(final_url: str, links: list[tuple[str, str]]) -> str | None:
    scores: dict[str, tuple[int, str]] = {}
    for raw_href, label in links:
        if not raw_href or raw_href.startswith("#"):
            continue
        try:
            joined = urljoin(final_url, raw_href)
            canon = canonical_url(joined)
            if same_work_url(canon, final_url):
                continue
        except ValueError:
            continue
        is_paper_host = (parse_arxiv_url(canon) is not None) or (extract_doi_from_url(canon) is not None)
        clean_label = " ".join((label or "").split())
        parts = urlsplit(canon)
        non_root = (parts.path or "/") != "/" or bool(parts.query)
        score = 0
        if is_paper_host:
            score += 2
            if _PRIMARY_LABEL_RE.search(clean_label):
                score += 2
        elif non_root and _EXPLICIT_NON_PAPER_LABEL_RE.search(clean_label):
            score += 2
        if score < 2:
            continue
        key = work_dedup_key(canon)
        existing = scores.get(key)
        if existing is None or score > existing[0]:
            scores[key] = (score, canon)
    if not scores:
        return None
    max_score = max(entry[0] for entry in scores.values())
    winners = [entry[1] for entry in scores.values() if entry[0] == max_score]
    if len(winners) != 1:
        return None
    return winners[0]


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
        self.citation_authors = []
        self.fallback_author = ""
        self.canonical_href = ""
        self.outbound_links = []
        self._current_link = None

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "blockquote" and "abstract" in (fields.get("class") or "").split():
            self.in_abstract = True
        if tag == "link":
            rel_tokens = {token.lower() for token in (fields.get("rel") or "").split()}
            if "canonical" in rel_tokens and not self.canonical_href:
                self.canonical_href = (fields.get("href") or "").strip()
        if tag == "meta":
            name = (fields.get("property") or fields.get("name") or "").strip().lower()
            content = (fields.get("content") or "").strip()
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
            if name == "citation_author" and content and len(self.citation_authors) < 3:
                self.citation_authors.append(content)
            if name in ("author", "article:author") and content and not self.fallback_author:
                self.fallback_author = content
            if name == "og:site_name":
                self.publisher = content or self.publisher
        if tag in ("script", "style", "nav", "footer", "header"):
            self.hidden += 1
        if tag == "title":
            self.in_title = True
        if tag == "a" and not self.hidden and fields.get("href"):
            self._current_link = [fields["href"].strip(), [], (fields.get("aria-label") or "").strip()]
        if tag in ("p", "h1", "h2", "h3", "li", "blockquote") and not self.hidden:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "blockquote":
            self.in_abstract = False
        if tag == "a" and self._current_link is not None:
            href, text_parts, aria = self._current_link
            label = " ".join("".join(text_parts).split()) or aria
            self.outbound_links.append((href, label))
            self._current_link = None
        if tag in ("script", "style", "nav", "footer", "header") and self.hidden:
            self.hidden -= 1
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_abstract and not self.hidden:
            self.abstract.append(data)
        if self._current_link is not None and not self.hidden:
            self._current_link[1].append(data)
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
    canonical_link = _normalize_canonical_link(final_url, parser.canonical_href)
    doi = normalize_doi(parser.citation_doi)
    parsed_arxiv = parse_arxiv_id(parser.citation_arxiv_id) or (arxiv_id_from_doi(doi) if doi else None)
    if canonical_link:
        canon_ident = work_identity_for_url(canonical_link)
        if not doi and canon_ident.doi:
            doi = canon_ident.doi
        if not parsed_arxiv and canon_ident.arxiv_id:
            parsed_arxiv = (canon_ident.arxiv_id, canon_ident.arxiv_version)
    title = ((parser.citation_title or parser.title) if abstract_only else parser.title).strip() or host
    raw_author = "; ".join(parser.citation_authors) if parser.citation_authors else parser.fallback_author
    author = " ".join(raw_author.split())[:200] or None
    primary_outbound_url = _pick_primary_outbound_url(final_url, parser.outbound_links)
    return {
        "title": title,
        "publisher": parser.publisher.strip() or host,
        "published_at": parser.published_at,
        "text": text[:40_000],
        "coverage": "truncated" if len(text) > 40_000 else "abstract-only" if abstract_only else "full",
        "final_url": final_url,
        "doi": doi,
        "arxiv_id": parsed_arxiv[0] if parsed_arxiv else None,
        "arxiv_version": parsed_arxiv[1] if parsed_arxiv else None,
        "canonical_link": canonical_link,
        "title_fingerprint": normalize_title_fingerprint(title),
        "primary_outbound_url": primary_outbound_url,
        "author": author,
    }


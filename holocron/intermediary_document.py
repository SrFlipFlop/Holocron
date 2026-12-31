"""Inspect intermediary/summary HTML pages for original sources without DB or network dependencies."""

import html.parser
import json
import re
from urllib.parse import urljoin, urlsplit

from .social_document import is_social_host
from .urls import (
    arxiv_id_from_doi,
    canonical_url,
    normalize_doi,
    parse_arxiv_id,
    parse_arxiv_url,
    same_work_url,
    work_dedup_key,
)

MAX_CANDIDATES = 10
MAX_OUTBOUND_LINKS = 50
_MAX_JSONLD_BYTES = 262_144
_MAX_EXCERPT_CHARS = 40_000

_KNOWN_INTERMEDIARY_HOSTS = frozenset({
    "academy.dair.ai",
    "huggingface.co",
    "www.huggingface.co",
    "alphaxiv.org",
    "www.alphaxiv.org",
    "paperswithcode.com",
    "www.paperswithcode.com",
    "ar5iv.labs.arxiv.org",
    "ar5iv.org",
    "arxiv-vanity.com",
    "www.arxiv-vanity.com",
})

_PAPER_HOSTS = frozenset({
    "arxiv.org",
    "www.arxiv.org",
    "doi.org",
    "dx.doi.org",
    "www.doi.org",
    "openreview.net",
    "aclanthology.org",
    "proceedings.mlr.press",
    "papers.nips.cc",
    "proceedings.neurips.cc",
    "dl.acm.org",
    "ieeexplore.ieee.org",
    "nature.com",
    "www.nature.com",
    "science.org",
    "www.science.org",
    "biorxiv.org",
    "www.biorxiv.org",
    "medrxiv.org",
    "www.medrxiv.org",
    "ssrn.com",
    "papers.ssrn.com",
    "jmlr.org",
    "www.jmlr.org",
    "semanticscholar.org",
    "www.semanticscholar.org",
})

_NON_CONTENT_HOSTS = frozenset({
    "accounts.google.com",
    "appleid.apple.com",
    "apps.apple.com",
    "play.google.com",
    "policies.google.com",
})

_LOGIN_PATH_PREFIXES = (
    "/login",
    "/signin",
    "/sign-in",
    "/signup",
    "/sign-up",
    "/register",
    "/auth",
    "/authwall",
    "/oauth",
    "/account",
    "/session/new",
    "/checkpoint",
)

_ASSET_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".ico",
    ".css",
    ".js",
    ".woff",
    ".woff2",
    ".mp4",
    ".webm",
)

_CHROME_TAGS = frozenset({
    "script",
    "style",
    "nav",
    "footer",
    "header",
    "noscript",
    "aside",
    "form",
    "dialog",
})

_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})

_P_CLOSING_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "div", "dl", "fieldset",
    "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr",
    "main", "nav", "ol", "p", "pre", "section", "table", "ul",
})

_P_SCOPE_BOUNDARIES = frozenset({
    "article", "aside", "blockquote", "body", "button", "caption", "dd",
    "details", "dialog", "div", "dl", "dt", "fieldset", "figcaption",
    "figure", "footer", "form", "header", "html", "li", "main", "nav",
    "ol", "section", "table", "tbody", "td", "tfoot", "th", "thead",
    "tr", "ul",
})

_LI_SCOPE_BOUNDARIES = frozenset({
    "ul", "ol", "menu", "article", "section", "table", "tbody", "td",
    "tfoot", "th", "thead", "tr", "blockquote", "body", "html",
})

_DL_SCOPE_BOUNDARIES = frozenset({
    "dl", "ul", "ol", "menu", "article", "section", "table", "tbody",
    "td", "tfoot", "th", "thead", "tr", "blockquote", "body", "html",
})

_A_SCOPE_BOUNDARIES = frozenset({
    "article", "body", "html", "table", "td", "th",
}) | _CHROME_TAGS

_JSONLD_WORK_TYPES = frozenset({
    "creativework",
    "article",
    "scholarlyarticle",
    "blogposting",
    "newsarticle",
    "techarticle",
    "review",
    "webpage",
})

_PAPER_CTA_PHRASES = frozenset({
    "original paper",
    "read on arxiv",
    "view on arxiv",
    "view paper",
    "read paper",
    "read the paper",
    "paper pdf",
    "download paper",
    "full paper",
    "original source",
    "read original",
    "original article",
    "source paper",
    "arxiv paper",
    "arxiv preprint",
    "view preprint",
    "read preprint",
    "official paper",
    "open paper",
})

_GENERIC_ANY_HOST_CTA_PHRASES = frozenset({
    "original source",
    "original article",
    "read original",
    "original paper",
})

_PWC_CTA_PHRASES = _PAPER_CTA_PHRASES | frozenset({
    "paper",
    "pdf",
    "arxiv",
    "read pdf",
    "view pdf",
    "download pdf",
})

_ARXIV_ID_CORE = r"(?P<id>(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v[1-9]\d*)?)"
_HF_PAPERS_RE = re.compile(rf"^/papers/{_ARXIV_ID_CORE}/?$")
_ALPHAXIV_RE = re.compile(rf"^/(?:abs|overview|pdf|html)/{_ARXIV_ID_CORE}/?$")
_AR5IV_RE = re.compile(rf"^/(?:html|abs)/{_ARXIV_ID_CORE}/?$")
_ARXIV_VANITY_RE = re.compile(rf"^/papers/{_ARXIV_ID_CORE}/?$")

_ARXIV_VARIANT_PRIORITY = {"html": 0, "abs": 1, "pdf": 2}


def _extract_host(url_or_host):
    if not url_or_host:
        return ""
    text = str(url_or_host).strip()
    if "://" in text:
        return (urlsplit(text).hostname or "").lower().rstrip(".")
    return text.lower().rstrip(".")


def is_known_intermediary_host(url_or_host) -> bool:
    return _extract_host(url_or_host) in _KNOWN_INTERMEDIARY_HOSTS


def _normalize_cta_label(label: str) -> str:
    cleaned = re.sub(r"[^\w\s]+", " ", (label or "").casefold())
    return " ".join(cleaned.split())


def _is_asset_link(url: str) -> bool:
    path = (urlsplit(url).path or "").lower()
    return any(path.endswith(ext) for ext in _ASSET_EXTENSIONS)


def _is_paper_host(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return host in _PAPER_HOSTS


def _is_social_profile_or_share_url(url: str) -> bool:
    if not is_social_host(url):
        return False
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().rstrip(".")
    path = (parts.path or "/").lower()
    if host in ("linkedin.com", "www.linkedin.com") and (
        path.startswith("/pulse/") or "/posts/" in path or "/feed/update/" in path
    ):
        return False
    if host in ("x.com", "www.x.com", "mobile.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"):
        if re.search(r"/status/\d+", path):
            return False
    return True


def _is_valid_primary_source_url(candidate_url: str, source_urls) -> bool:
    try:
        canon = canonical_url(candidate_url)
    except ValueError:
        return False
    for src in source_urls:
        try:
            if same_work_url(canon, src):
                return False
        except ValueError:
            continue
    parts = urlsplit(canon)
    host = (parts.hostname or "").lower().rstrip(".")
    path = (parts.path or "/").lower()
    if host in _NON_CONTENT_HOSTS:
        return False
    if _is_asset_link(canon):
        return False
    if path in ("", "/") and not parts.query:
        return False
    if any(path == prefix or path.startswith(prefix + "/") for prefix in _LOGIN_PATH_PREFIXES):
        return False
    if _is_social_profile_or_share_url(canon):
        return False
    return True


def _is_same_host_parent_path(candidate_url: str, final_url: str) -> bool:
    c_parts = urlsplit(candidate_url)
    f_parts = urlsplit(final_url)
    if (c_parts.hostname or "").lower().rstrip(".") != (f_parts.hostname or "").lower().rstrip("."):
        return False
    c_path = (c_parts.path or "/").rstrip("/") or "/"
    f_path = (f_parts.path or "/").rstrip("/") or "/"
    if c_path == "/":
        return True
    return f_path != c_path and f_path.startswith(c_path + "/")


def _prefer_candidate_url(existing_url: str, new_url: str) -> str:
    old_ref = parse_arxiv_url(existing_url)
    new_ref = parse_arxiv_url(new_url)
    if old_ref is not None and new_ref is not None:
        if _ARXIV_VARIANT_PRIORITY.get(new_ref.variant, 9) < _ARXIV_VARIANT_PRIORITY.get(old_ref.variant, 9):
            return new_url
    return existing_url


class _IntermediaryParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self.og_title = ""
        self.publisher = ""
        self.author = ""
        self.published_at = None
        self.canonical_links = []
        self.citation_arxiv_ids = []
        self.citation_dois = []
        self.jsonld_blocks = []
        self.parts = []
        self.links = []
        self._tag_stack = []
        self._chrome_depth = 0
        self._text_hidden_depth = 0
        self._in_title = False
        self._in_jsonld = False
        self._jsonld_buf = []
        self._jsonld_total = 0
        self._active_href = None
        self._active_label_attr = ""
        self._active_link_parts = []
        self._active_link_in_chrome = False

    def _flush_active_link(self):
        if self._active_href is not None:
            inner = " ".join("".join(self._active_link_parts).split())
            label = inner or self._active_label_attr
            self.links.append((self._active_href, label[:200], self._active_link_in_chrome, self._active_label_attr[:200]))
            self._active_href = None
            self._active_label_attr = ""
            self._active_link_parts = []
            self._active_link_in_chrome = False

    def _pop_tag(self):
        popped = self._tag_stack.pop()
        if popped in _CHROME_TAGS and self._chrome_depth:
            self._chrome_depth -= 1
        if popped in ("script", "style", "noscript") and self._text_hidden_depth:
            self._text_hidden_depth -= 1
        if popped == "title":
            self._in_title = False
        if popped == "script" and self._in_jsonld:
            raw_json = "".join(self._jsonld_buf)
            if raw_json.strip():
                self.jsonld_blocks.append(raw_json)
            self._in_jsonld = False
            self._jsonld_buf = []
        if popped == "a":
            self._flush_active_link()
        return popped

    def _unwind_to(self, index):
        while len(self._tag_stack) > index:
            self._pop_tag()

    def _auto_close(self, target_tags, boundaries):
        for idx in range(len(self._tag_stack) - 1, -1, -1):
            open_tag = self._tag_stack[idx]
            if open_tag in target_tags:
                self._unwind_to(idx)
                return
            if open_tag in boundaries:
                return

    def handle_starttag(self, tag, attrs):
        fields = {k.lower(): (v or "") for k, v in attrs if k}
        if tag in _P_CLOSING_TAGS:
            self._auto_close({"p"}, _P_SCOPE_BOUNDARIES)
        if tag == "li":
            self._auto_close({"li"}, _LI_SCOPE_BOUNDARIES)
        elif tag in ("dt", "dd"):
            self._auto_close({"dt", "dd"}, _DL_SCOPE_BOUNDARIES)
        elif tag == "a":
            self._auto_close({"a"}, _A_SCOPE_BOUNDARIES)
            self._flush_active_link()

        if tag not in _VOID_TAGS:
            self._tag_stack.append(tag)
            if tag in _CHROME_TAGS:
                self._chrome_depth += 1
            if tag in ("script", "style", "noscript"):
                self._text_hidden_depth += 1
            if tag == "title":
                self._in_title = True
            if tag == "script" and fields.get("type", "").strip().lower().startswith("application/ld+json"):
                self._in_jsonld = True
                self._jsonld_buf = []

        if tag == "meta":
            name = (fields.get("property") or fields.get("name") or "").strip().lower()
            content = fields.get("content", "").strip()
            if content:
                if name in ("og:title", "twitter:title") and not self.og_title:
                    self.og_title = content
                elif name == "og:site_name" and not self.publisher:
                    self.publisher = content
                elif name in ("author", "article:author", "twitter:creator") and not self.author:
                    self.author = content
                elif name in ("article:published_time", "datepublished", "pubdate") and not self.published_at:
                    self.published_at = content
                elif name == "citation_arxiv_id":
                    self.citation_arxiv_ids.append(content)
                elif name == "citation_doi":
                    self.citation_dois.append(content)
        elif tag == "link":
            rel_tokens = set(fields.get("rel", "").lower().split())
            href = fields.get("href", "").strip()
            if "canonical" in rel_tokens and href:
                self.canonical_links.append(href)
        elif tag == "a":
            href = fields.get("href", "").strip()
            if href:
                self._active_href = href
                self._active_label_attr = " ".join(
                    (fields.get("aria-label") or fields.get("title") or "").split()
                )
                self._active_link_parts = []
                self._active_link_in_chrome = self._chrome_depth > 0

        if tag in ("p", "h1", "h2", "h3", "li", "blockquote", "br") and not self._chrome_depth:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in _VOID_TAGS:
            return
        for idx in range(len(self._tag_stack) - 1, -1, -1):
            if self._tag_stack[idx] == tag:
                self._unwind_to(idx)
                return

    def handle_data(self, data):
        if self._in_jsonld:
            remaining = _MAX_JSONLD_BYTES - self._jsonld_total
            if remaining > 0:
                chunk = data[:remaining]
                self._jsonld_buf.append(chunk)
                self._jsonld_total += len(chunk)
            return
        if self._in_title:
            self.title += data
            return
        if not self._chrome_depth and not self._text_hidden_depth:
            self.parts.append(data)
        if self._active_href is not None and not self._text_hidden_depth:
            self._active_link_parts.append(data)

    def close(self):
        super().close()
        self._flush_active_link()


def _extract_jsonld_work_urls(blocks: list[str]) -> list[str]:
    found = []

    def _node_is_work(node: dict) -> bool:
        raw_type = node.get("@type")
        types = raw_type if isinstance(raw_type, list) else [raw_type]
        for entry in types:
            if isinstance(entry, str):
                short = entry.rsplit("/", 1)[-1].rsplit("#", 1)[-1].strip().lower()
                if short in _JSONLD_WORK_TYPES:
                    return True
        return False

    def _collect_url_values(val):
        if isinstance(val, str):
            text = val.strip()
            if text:
                found.append(text)
        elif isinstance(val, list):
            for item in val:
                _collect_url_values(item)
        elif isinstance(val, dict):
            for key in ("url", "@id", "sameAs"):
                if key in val:
                    _collect_url_values(val[key])

    def _walk(node):
        if isinstance(node, list):
            for item in node:
                _walk(item)
        elif isinstance(node, dict):
            if _node_is_work(node):
                for key in ("isBasedOn", "sameAs"):
                    if key in node:
                        _collect_url_values(node[key])
            if "@graph" in node:
                _walk(node["@graph"])
            if "mainEntity" in node and isinstance(node["mainEntity"], (dict, list)):
                _walk(node["mainEntity"])

    for block in blocks:
        try:
            parsed = json.loads(block)
        except (ValueError, TypeError):
            continue
        _walk(parsed)
    return found


def extract_public_outbound_links(final_url, raw_html, *, max_links=MAX_OUTBOUND_LINKS) -> list[dict]:
    """Extract deduplicated public non-asset outbound links from fetched HTML."""
    parser = _IntermediaryParser()
    parser.feed(raw_html)
    parser.close()
    try:
        base_canon = canonical_url(final_url)
    except ValueError:
        base_canon = final_url

    links = []
    seen_keys = {}
    for raw_href, label, _in_chrome, _alt_label in parser.links:
        if not raw_href or raw_href.startswith("#"):
            continue
        joined = urljoin(base_canon, raw_href)
        if urlsplit(joined).scheme.lower() not in ("http", "https"):
            continue
        try:
            canon = canonical_url(joined)
        except ValueError:
            continue
        if _is_asset_link(canon):
            continue
        try:
            if same_work_url(canon, base_canon):
                continue
            key = work_dedup_key(canon)
        except ValueError:
            continue
        if key in seen_keys:
            idx = seen_keys[key]
            links[idx]["url"] = _prefer_candidate_url(links[idx]["url"], canon)
            continue
        if len(links) >= max_links:
            continue
        seen_keys[key] = len(links)
        links.append({"url": canon, "label": (label or canon)[:200]})
    return links


def _adapter_candidates(final_canon: str, parser: _IntermediaryParser, source_urls, record, record_private):
    parts = urlsplit(final_canon)
    host = (parts.hostname or "").lower().rstrip(".")
    path = parts.path or "/"
    method = None

    def _add_arxiv_from_match(match, adapter_name):
        nonlocal method
        if match:
            parsed = parse_arxiv_id(match.group("id"))
            if parsed:
                base_id, version = parsed
                suffix = f"{base_id}{version}" if version else base_id
                record(f"https://arxiv.org/abs/{suffix}", f"arXiv:{suffix}")
                method = adapter_name

    def _matched_cta(label: str, alt_label: str, phrases) -> str | None:
        for candidate in (label, alt_label):
            norm = _normalize_cta_label(candidate)
            if norm and len(norm) <= 60 and norm in phrases:
                return norm
        return None

    if host in ("huggingface.co", "www.huggingface.co"):
        match = _HF_PAPERS_RE.fullmatch(path)
        if not match:
            return None
        method = "adapter:huggingface_papers"
        _add_arxiv_from_match(match, method)
        for raw_href, label, _in_chrome, alt_label in parser.links:
            if raw_href.startswith("#"):
                continue
            joined = urljoin(final_canon, raw_href)
            if urlsplit(joined).scheme.lower() in ("http", "https"):
                try:
                    canon = canonical_url(joined)
                except ValueError:
                    if _matched_cta(label, alt_label, _PWC_CTA_PHRASES):
                        record_private(joined)
                    continue
                if _is_paper_host(canon):
                    record(canon, label)
        return method

    if host in ("alphaxiv.org", "www.alphaxiv.org"):
        match = _ALPHAXIV_RE.fullmatch(path)
        if not match:
            return None
        method = "adapter:alphaxiv"
        _add_arxiv_from_match(match, method)
        for raw_href, label, _in_chrome, alt_label in parser.links:
            if raw_href.startswith("#"):
                continue
            joined = urljoin(final_canon, raw_href)
            if urlsplit(joined).scheme.lower() in ("http", "https"):
                try:
                    canon = canonical_url(joined)
                except ValueError:
                    if _matched_cta(label, alt_label, _PWC_CTA_PHRASES):
                        record_private(joined)
                    continue
                if _is_paper_host(canon):
                    record(canon, label)
        return method

    if host in ("ar5iv.labs.arxiv.org", "ar5iv.org"):
        match = _AR5IV_RE.fullmatch(path)
        if not match:
            return None
        method = "adapter:ar5iv"
        _add_arxiv_from_match(match, method)
        return method

    if host in ("arxiv-vanity.com", "www.arxiv-vanity.com"):
        match = _ARXIV_VANITY_RE.fullmatch(path)
        if not match:
            return None
        method = "adapter:arxiv_vanity"
        _add_arxiv_from_match(match, method)
        return method

    if host == "academy.dair.ai":
        if path in ("", "/"):
            return None
        method = "adapter:dair_ai_academy"
        for raw_href, label, in_chrome, alt_label in parser.links:
            if in_chrome or raw_href.startswith("#"):
                continue
            joined = urljoin(final_canon, raw_href)
            matched = _matched_cta(label, alt_label, _PAPER_CTA_PHRASES)
            if urlsplit(joined).scheme.lower() not in ("http", "https"):
                continue
            try:
                canon = canonical_url(joined)
            except ValueError:
                if matched or _matched_cta(label, alt_label, _PWC_CTA_PHRASES) or "arxiv" in joined.lower() or "doi" in joined.lower():
                    record_private(joined)
                continue
            if _is_paper_host(canon) or matched:
                record(canon, label)
        return method

    if host in ("paperswithcode.com", "www.paperswithcode.com"):
        if not path.startswith("/paper/"):
            return None
        method = "adapter:paperswithcode"
        for raw_href, label, in_chrome, alt_label in parser.links:
            if in_chrome or raw_href.startswith("#"):
                continue
            joined = urljoin(final_canon, raw_href)
            matched = _matched_cta(label, alt_label, _PWC_CTA_PHRASES)
            if urlsplit(joined).scheme.lower() not in ("http", "https"):
                continue
            try:
                canon = canonical_url(joined)
            except ValueError:
                if matched:
                    record_private(joined)
                continue
            if _is_paper_host(canon) or matched:
                record(canon, label)
        return method

    return None


def inspect_intermediary_document(original_url, final_url, raw_html) -> dict | None:
    """Deterministically detect an intermediary/summary page and extract its original source(s)."""
    if is_social_host(original_url) or is_social_host(final_url):
        return None
    if parse_arxiv_url(final_url) is not None:
        return None
    try:
        orig_canon = canonical_url(original_url)
        final_canon = canonical_url(final_url)
    except ValueError:
        return None
    source_urls = (orig_canon, final_canon)

    parser = _IntermediaryParser()
    parser.feed(raw_html)
    parser.close()

    candidates: list[dict] = []
    seen_keys: dict[str, int] = {}
    rejected_private: list[str] = []

    def _record(candidate_url: str, label: str = ""):
        joined = urljoin(final_canon, candidate_url)
        if urlsplit(joined).scheme.lower() not in ("http", "https"):
            if joined.strip():
                rejected_private.append(joined)
            return
        try:
            canon = canonical_url(joined)
        except ValueError:
            rejected_private.append(joined)
            return
        if not _is_valid_primary_source_url(canon, source_urls):
            return
        key = work_dedup_key(canon)
        if key in seen_keys:
            idx = seen_keys[key]
            candidates[idx]["url"] = _prefer_candidate_url(candidates[idx]["url"], canon)
            if not candidates[idx]["label"] and label:
                candidates[idx]["label"] = label[:200]
            return
        seen_keys[key] = len(candidates)
        candidates.append({"url": canon, "label": (label or canon)[:200]})

    def _record_private(raw_url: str):
        if raw_url:
            rejected_private.append(raw_url)

    discovery_method = None
    known_host = is_known_intermediary_host(final_canon)

    # Layer 1: Known summary/aggregator adapters.
    adapter_method = _adapter_candidates(final_canon, parser, source_urls, _record, _record_private)
    if adapter_method:
        discovery_method = adapter_method

    # Layer 2: Canonical and academic metadata (also complements known adapters).
    if not candidates:
        meta_method = None
        for raw_arxiv in parser.citation_arxiv_ids:
            parsed = parse_arxiv_id(raw_arxiv)
            if parsed:
                base_id, version = parsed
                suffix = f"{base_id}{version}" if version else base_id
                _record(f"https://arxiv.org/abs/{suffix}", f"arXiv:{suffix}")
                meta_method = meta_method or "metadata:citation_arxiv_id"

        for raw_doi in parser.citation_dois:
            doi = normalize_doi(raw_doi)
            if not doi:
                continue
            arxiv_from_doi = arxiv_id_from_doi(doi)
            if arxiv_from_doi is not None:
                base_id, version = arxiv_from_doi
                suffix = f"{base_id}{version}" if version else base_id
                _record(f"https://arxiv.org/abs/{suffix}", f"arXiv:{suffix}")
                meta_method = meta_method or "metadata:citation_doi"
            elif known_host:
                _record(f"https://doi.org/{doi}", f"doi:{doi}")
                meta_method = meta_method or "metadata:citation_doi"

        for raw_canon_link in parser.canonical_links:
            joined = urljoin(final_canon, raw_canon_link)
            try:
                checked = canonical_url(joined)
            except ValueError:
                _record_private(joined)
                continue
            if _is_same_host_parent_path(checked, final_canon):
                continue
            before = len(candidates)
            _record(checked, "Canonical source")
            if len(candidates) > before:
                meta_method = meta_method or "metadata:canonical_link"

        for raw_ld_url in _extract_jsonld_work_urls(parser.jsonld_blocks):
            before = len(candidates)
            _record(raw_ld_url, "Structured metadata source")
            if len(candidates) > before:
                meta_method = meta_method or "metadata:jsonld"

        if candidates and not discovery_method:
            discovery_method = meta_method
        elif candidates and meta_method and adapter_method is None:
            discovery_method = meta_method

    # Layer 3: Conservative generic secondary-page CTA heuristic.
    if not candidates:
        for raw_href, label, in_chrome, alt_label in parser.links:
            if in_chrome or raw_href.startswith("#"):
                continue
            matched_lbl = None
            for cand_label in (label, alt_label):
                norm_lbl = _normalize_cta_label(cand_label)
                if norm_lbl and len(norm_lbl) <= 60 and norm_lbl in _PAPER_CTA_PHRASES:
                    matched_lbl = norm_lbl
                    break
            if not matched_lbl:
                continue
            joined = urljoin(final_canon, raw_href)
            if urlsplit(joined).scheme.lower() not in ("http", "https"):
                _record_private(joined)
                continue
            try:
                checked = canonical_url(joined)
            except ValueError:
                _record_private(joined)
                continue
            if _is_paper_host(checked) or matched_lbl in _GENERIC_ANY_HOST_CTA_PHRASES:
                _record(checked, label)
        if candidates:
            discovery_method = "heuristic:primary_source_cta"

    if not candidates:
        if rejected_private:
            raise ValueError(
                "Intermediary page links to a private or non-public URL, which is rejected. "
                "Use Link a direct source URL or Paste source text below to recover this capture."
            )
        return None

    host = (urlsplit(final_canon).hostname or "").lower().rstrip(".")
    title = " ".join((parser.og_title or parser.title).split())[:300] or host
    publisher = " ".join(parser.publisher.split())[:200] or host
    author = " ".join(parser.author.split())[:200]
    body_text = "\n".join(
        " ".join(part.split()) for part in "".join(parser.parts).split("\n") if part.strip()
    )
    excerpt_coverage = "truncated" if len(body_text) > _MAX_EXCERPT_CHARS else "full"
    excerpt = body_text[:_MAX_EXCERPT_CHARS]

    if len(candidates) == 1:
        return {
            "resolution": "intermediary_resolved",
            "target_url": candidates[0]["url"],
            "discovery_method": discovery_method or "heuristic:primary_source_cta",
            "publisher": publisher,
            "author": author,
            "title": title,
            "published_at": parser.published_at,
            "excerpt": excerpt,
            "excerpt_coverage": excerpt_coverage,
        }

    return {
        "resolution": "needs_selection",
        "context_kind": "intermediary",
        "discovery_method": discovery_method or "heuristic:primary_source_cta",
        "publisher": publisher,
        "author": author,
        "title": title,
        "published_at": parser.published_at,
        "excerpt": excerpt,
        "excerpt_coverage": excerpt_coverage,
        "candidates": candidates[:MAX_CANDIDATES],
    }


def validate_primary_source_signal(signal, *, page_url: str, outbound_links) -> dict | None:
    """Validate an LLM-reported primary_source signal against extracted public outbound links."""
    if not isinstance(signal, dict):
        return None
    if signal.get("is_secondary_summary") is not True:
        return None
    confidence = signal.get("confidence")
    if confidence not in ("high", "medium", "low"):
        return None
    reason = signal.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        return None
    raw_url = signal.get("url")
    if not isinstance(raw_url, str) or not raw_url.strip():
        return None
    if not _is_valid_primary_source_url(raw_url, (page_url,)):
        return None
    try:
        target_key = work_dedup_key(raw_url)
    except ValueError:
        return None

    matched_canon = None
    for entry in outbound_links or ():
        candidate = entry.get("url") if isinstance(entry, dict) else entry
        if not isinstance(candidate, str):
            continue
        try:
            cand_canon = canonical_url(candidate)
            if work_dedup_key(cand_canon) == target_key:
                matched_canon = cand_canon
                break
        except ValueError:
            continue
    if not matched_canon or not _is_valid_primary_source_url(matched_canon, (page_url,)):
        return None
    return {
        "url": matched_canon,
        "confidence": confidence,
        "reason": " ".join(reason.split())[:500],
    }

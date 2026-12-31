"""Inspect public social HTML without database or worker dependencies."""

import html.parser
import re
from urllib.parse import urljoin, urlsplit

from .urls import canonical_url, work_dedup_key

SOCIAL_HOSTS = frozenset({
    "x.com",
    "www.x.com",
    "mobile.x.com",
    "twitter.com",
    "www.twitter.com",
    "mobile.twitter.com",
    "linkedin.com",
    "www.linkedin.com",
    "lnkd.in",
})

_X_HOSTS = frozenset({
    "x.com",
    "www.x.com",
    "mobile.x.com",
    "twitter.com",
    "www.twitter.com",
    "mobile.twitter.com",
})

_LINKEDIN_HOSTS = frozenset({
    "linkedin.com",
    "www.linkedin.com",
    "lnkd.in",
})

_INTERNAL_NAV_HOSTS = frozenset({
    "x.com",
    "www.x.com",
    "mobile.x.com",
    "twitter.com",
    "www.twitter.com",
    "mobile.twitter.com",
    "help.x.com",
    "help.twitter.com",
    "about.x.com",
    "legal.twitter.com",
    "privacy.x.com",
    "status.x.com",
    "linkedin.com",
    "www.linkedin.com",
    "about.linkedin.com",
    "business.linkedin.com",
    "legal.linkedin.com",
})

_INTERNAL_HOST_SUFFIXES = (".twimg.com", ".licdn.com")

_NON_CONTENT_HOSTS = frozenset({
    "accounts.google.com",
    "appleid.apple.com",
    "apps.apple.com",
    "play.google.com",
    "policies.google.com",
})

_LOGIN_PATH_PREFIXES = (
    "/login",
    "/uas/login",
    "/authwall",
    "/checkpoint",
    "/signup",
    "/i/flow/login",
    "/i/flow/signup",
    "/session/new",
)

_AUTHWALL_TITLE_PHRASES = (
    "linkedin: sign in",
    "linkedin login",
    "sign in | linkedin",
    "sign in or join",
    "join linkedin",
    "log in to x",
    "log in / x",
    "sign in to x",
    "sign up for x",
    "log in to twitter",
    "security verification",
    "just a moment",
)

_STRONG_GATE_PHRASES = (
    "javascript is not available",
    "please enable javascript",
    "you need to enable javascript",
    "enable javascript",
    "something went wrong. try reloading",
    "sign in to linkedin to see this post",
    "sign in to linkedin to continue",
    "sign in to view this post",
    "sign in to see this post",
    "join linkedin to see this post",
    "sign in to x to view this post",
    "log in to x to see",
    "log in to view this post",
    "you must log in to continue",
    "sign in to continue viewing",
    "this post is unavailable",
)

_AUTH_UI_MARKERS = (
    "sign in",
    "log in",
    "join now",
    "join linkedin",
    "forgot password",
    "email or phone",
    "phone, email, or username",
    "password",
    "continue with google",
    "continue with apple",
    "user agreement",
    "privacy policy",
    "cookie policy",
    "cookie use",
    "terms of service",
    "create account",
    "new to linkedin",
    "new to x",
    "welcome to your professional community",
    "don't miss what's happening",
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

MAX_CANDIDATES = 10

def _extract_host(url_or_host):
    if not url_or_host:
        return ""
    text = str(url_or_host).strip()
    if "://" in text:
        return (urlsplit(text).hostname or "").lower().rstrip(".")
    return text.lower().rstrip(".")


def is_social_host(url_or_host):
    return _extract_host(url_or_host) in SOCIAL_HOSTS


def platform_name(url_or_host):
    host = _extract_host(url_or_host)
    if host in _X_HOSTS:
        return "X"
    if host in _LINKEDIN_HOSTS:
        return "LinkedIn"
    return "Social"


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


class _SocialParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self.og_title = ""
        self.author = ""
        self.published_at = None
        self.parts = []
        self.links = []
        self.article_parts = []
        self.article_links = []
        self._tag_stack = []
        self._article_stack = []
        self._hidden = 0
        self._in_title = False
        self._active_href = None
        self._active_link_parts = []
        self._active_link_in_article = False

    @property
    def _in_article(self):
        return "article" in self._tag_stack or any(self._article_stack)

    def _flush_active_link(self):
        if self._active_href is not None:
            label = " ".join("".join(self._active_link_parts).split())
            self.links.append((self._active_href, label))
            if self._active_link_in_article:
                self.article_links.append((self._active_href, label))
            self._active_href = None
            self._active_link_parts = []
            self._active_link_in_article = False

    def _pop_tag(self):
        popped = self._tag_stack.pop()
        self._article_stack.pop()
        if popped in _CHROME_TAGS and self._hidden:
            self._hidden -= 1
        if popped == "title":
            self._in_title = False
        if popped == "a" and not self._hidden:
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
        fields = dict(attrs)
        if tag in _P_CLOSING_TAGS:
            self._auto_close({"p"}, _P_SCOPE_BOUNDARIES)
        if tag == "li":
            self._auto_close({"li"}, _LI_SCOPE_BOUNDARIES)
        elif tag in ("dt", "dd"):
            self._auto_close({"dt", "dd"}, _DL_SCOPE_BOUNDARIES)
        elif tag == "a":
            self._auto_close({"a"}, _A_SCOPE_BOUNDARIES)
            if not self._hidden:
                self._flush_active_link()
        if tag not in _VOID_TAGS:
            self._tag_stack.append(tag)
            self._article_stack.append(
                tag == "article" or (fields.get("role") or "").strip().lower() == "article"
            )
            if tag in _CHROME_TAGS:
                self._hidden += 1
            if tag == "title":
                self._in_title = True
        if tag == "meta":
            name = (fields.get("property") or fields.get("name") or "").strip().lower()
            content = (fields.get("content") or "").strip()
            if content:
                if name in ("author", "article:author", "twitter:creator") and not self.author:
                    self.author = content
                elif name in ("og:title", "twitter:title") and not self.og_title:
                    self.og_title = content
                elif name in ("article:published_time", "datepublished", "pubdate") and not self.published_at:
                    self.published_at = content
        if tag in ("p", "h1", "h2", "h3", "li", "blockquote", "br") and not self._hidden:
            self.parts.append("\n")
            if self._in_article:
                self.article_parts.append("\n")
        if tag == "a" and not self._hidden:
            href = (fields.get("href") or "").strip()
            if href:
                self._active_href = href
                self._active_link_parts = []
                self._active_link_in_article = self._in_article

    def handle_endtag(self, tag):
        # HTMLParser emits an end event for self-closing void elements, but
        # those elements never opened a structural scope in handle_starttag.
        if tag in _VOID_TAGS:
            return
        for idx in range(len(self._tag_stack) - 1, -1, -1):
            if self._tag_stack[idx] == tag:
                self._unwind_to(idx)
                return

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._hidden:
            self.parts.append(data)
            if self._in_article:
                self.article_parts.append(data)
            if self._active_href is not None:
                self._active_link_parts.append(data)

    def close(self):
        super().close()
        self._flush_active_link()


def _is_platform_internal_link(url):
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().rstrip(".")
    path = (parts.path or "/").lower()
    if host in _NON_CONTENT_HOSTS:
        return True
    if any(host.endswith(suffix) for suffix in _INTERNAL_HOST_SUFFIXES):
        return True
    if host in ("linkedin.com", "www.linkedin.com") and path.startswith("/pulse/"):
        return False
    return host in _INTERNAL_NAV_HOSTS


def _is_asset_link(url):
    path = (urlsplit(url).path or "").lower()
    return any(path.endswith(ext) for ext in _ASSET_EXTENSIONS)


def _non_auth_text_length(text):
    kept = []
    for segment in re.split(r"[\n.!?]+", text):
        cleaned = " ".join(segment.split())
        if not cleaned:
            continue
        cf = cleaned.casefold()
        if any(phrase in cf for phrase in _STRONG_GATE_PHRASES) or any(marker in cf for marker in _AUTH_UI_MARKERS):
            continue
        kept.append(cleaned)
    return len(" ".join(kept))


def _looks_like_blocked_shell(text, title, *, has_article, has_candidates):
    title_cf = title.casefold()
    text_cf = text.casefold()
    title_is_authwall = any(phrase in title_cf for phrase in _AUTHWALL_TITLE_PHRASES)
    has_strong_gate = any(phrase in text_cf for phrase in _STRONG_GATE_PHRASES)
    marker_hits = sum(1 for marker in _AUTH_UI_MARKERS if marker in text_cf)

    if not has_article:
        if title_is_authwall and (has_strong_gate or marker_hits >= 2 or not text.strip()):
            return True
        if has_strong_gate and (marker_hits >= 2 or len(text) < 400 or not has_candidates):
            return True
        if marker_hits >= 4 and _non_auth_text_length(text) < 80:
            return True
    elif title_is_authwall and has_strong_gate and marker_hits >= 3 and _non_auth_text_length(text) < 80:
        return True
    return False


def inspect_social_document(original_url, final_url, raw_html):
    """Classify an accessible public X/LinkedIn response into linked, ambiguous, standalone, or blocked."""
    platform = platform_name(original_url)
    if platform == "Social":
        platform = platform_name(final_url)
    final_canon = canonical_url(final_url)
    orig_canon = canonical_url(original_url)

    # Login or authwall redirect destination is immediately inaccessible.
    final_parts = urlsplit(final_canon)
    if is_social_host(final_canon) and (final_parts.path or "/").lower().startswith(_LOGIN_PATH_PREFIXES):
        raise ValueError(
            f"{platform} post is inaccessible without authentication. "
            "Use Link a direct source URL or Paste source text below to recover this capture."
        )

    # A social short link (e.g. lnkd.in) that cleanly redirected to an approved non-social article.
    if not is_social_host(final_canon) and final_canon != orig_canon:
        return {
            "resolution": "resolved_link",
            "target_url": final_canon,
            "platform": platform,
            "author": "",
            "title": "",
            "commentary": "",
        }

    parser = _SocialParser()
    parser.feed(raw_html)
    parser.close()
    title = " ".join((parser.og_title or parser.title).split())[:300]
    author = " ".join(parser.author.split())[:200]
    article_text = "\n".join(
        " ".join(part.split()) for part in "".join(parser.article_parts).split("\n") if part.strip()
    )
    page_text = "\n".join(
        " ".join(part.split()) for part in "".join(parser.parts).split("\n") if part.strip()
    )
    has_article = bool(article_text or parser.article_links)
    body_text = article_text if has_article else page_text
    raw_links = parser.article_links if has_article else parser.links

    candidates = []
    seen_urls = {work_dedup_key(orig_canon), work_dedup_key(final_canon)}
    rejected_private = []
    for raw_href, label in raw_links:
        if raw_href.startswith("#"):
            continue
        joined = urljoin(final_canon, raw_href)
        scheme = urlsplit(joined).scheme.lower()
        if scheme not in ("http", "https"):
            continue
        try:
            canon = canonical_url(joined)
        except ValueError:
            rejected_private.append(joined)
            continue
        dedup_key = work_dedup_key(canon)
        if dedup_key in seen_urls or _is_platform_internal_link(canon) or _is_asset_link(canon):
            continue
        seen_urls.add(dedup_key)
        candidates.append({"url": canon, "label": label[:200] or canon})
        if len(candidates) >= MAX_CANDIDATES:
            break

    if _looks_like_blocked_shell(body_text, title, has_article=has_article, has_candidates=bool(candidates)):
        raise ValueError(
            f"{platform} post is inaccessible without authentication or JavaScript. "
            "Use Link a direct source URL or Paste source text below to recover this capture."
        )

    commentary_coverage = "truncated" if len(body_text) > 40_000 else "full"
    commentary = body_text[:40_000]
    if len(candidates) == 1:
        return {
            "resolution": "resolved_link",
            "target_url": candidates[0]["url"],
            "platform": platform,
            "author": author,
            "title": title,
            "commentary": commentary,
            "commentary_coverage": commentary_coverage,
        }

    if len(candidates) > 1:
        return {
            "resolution": "needs_selection",
            "platform": platform,
            "author": author,
            "title": title,
            "commentary": commentary,
            "commentary_coverage": commentary_coverage,
            "candidates": candidates,
        }

    if rejected_private and len(body_text) < 80:
        raise ValueError(
            f"{platform} post links only to a private or non-public URL, which is rejected. "
            "Use Link a direct source URL or Paste source text below to recover this capture."
        )

    if len(body_text) >= 80:
        publisher = f"{author} on {platform}" if author else f"{platform} post"
        resolved_title = title or (f"Post by {author} on {platform}" if author else f"{platform} post")
        return {
            "resolution": "standalone_post",
            "platform": platform,
            "author": author,
            "title": resolved_title,
            "publisher": publisher,
            "published_at": parser.published_at,
            "text": commentary,
            "commentary": commentary,
            "commentary_coverage": commentary_coverage,
            "coverage": commentary_coverage,
            "extraction_version": "social-post-v1",
            "provenance": "fetched-social-post",
        }

    raise ValueError(
        f"{platform} post is inaccessible or has too little extractable text without authentication. "
        "Use Link a direct source URL or Paste source text below to recover this capture."
    )



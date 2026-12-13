"""Public X and LinkedIn post inspection, discovery-context storage, and convergence."""

import html.parser
import json
import sqlite3
from urllib.parse import urljoin, urlsplit

from . import source_links
from .app import canonical_url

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

_BLOCKED_PHRASES = (
    "javascript is not available",
    "please enable javascript",
    "enable javascript",
    "sign in to linkedin",
    "join linkedin",
    "log in to x",
    "sign in to x",
    "log in to twitter",
    "sign in to twitter",
    "something went wrong. try reloading",
    "you need to enable javascript",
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

MAX_CANDIDATES = 10

SCHEMA = """
CREATE TABLE IF NOT EXISTS social_post_contexts (
    item_id INTEGER PRIMARY KEY REFERENCES source_items(id),
    platform TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    commentary TEXT NOT NULL DEFAULT '',
    commentary_coverage TEXT NOT NULL DEFAULT 'excerpt',
    observed_at TEXT NOT NULL,
    resolution_state TEXT NOT NULL,
    candidates_json TEXT NOT NULL DEFAULT '[]'
);
"""


def initialize(connection):
    """Ensure social_post_contexts exists and conservatively migrate legacy rows."""
    connection.executescript(SCHEMA)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(social_post_contexts)")}
    if "commentary_coverage" not in columns:
        connection.execute(
            "ALTER TABLE social_post_contexts ADD COLUMN commentary_coverage TEXT NOT NULL DEFAULT 'excerpt'"
        )
        connection.execute(
            "UPDATE social_post_contexts SET commentary_coverage = 'truncated' WHERE length(commentary) >= 40000"
        )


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


class _SocialParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self.og_title = ""
        self.author = ""
        self.published_at = None
        self.description = ""
        self.parts = []
        self.links = []
        self._hidden = 0
        self._in_title = False
        self._active_href = None
        self._active_link_parts = []

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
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
                elif name in ("og:description", "twitter:description", "description") and not self.description:
                    self.description = content
        if tag in ("script", "style", "nav", "footer", "header", "noscript"):
            self._hidden += 1
        if tag == "title":
            self._in_title = True
        if tag in ("p", "h1", "h2", "h3", "li", "blockquote", "br") and not self._hidden:
            self.parts.append("\n")
        if tag == "a" and not self._hidden:
            href = (fields.get("href") or "").strip()
            if href:
                self._active_href = href
                self._active_link_parts = []

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "footer", "header", "noscript") and self._hidden:
            self._hidden -= 1
        if tag == "title":
            self._in_title = False
        if tag == "a" and self._active_href is not None:
            label = " ".join("".join(self._active_link_parts).split())
            self.links.append((self._active_href, label))
            self._active_href = None
            self._active_link_parts = []

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._hidden:
            self.parts.append(data)
            if self._active_href is not None:
                self._active_link_parts.append(data)


def _is_platform_internal_link(url):
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().rstrip(".")
    path = (parts.path or "/").lower()
    if any(host.endswith(suffix) for suffix in _INTERNAL_HOST_SUFFIXES):
        return True
    if host in ("linkedin.com", "www.linkedin.com") and path.startswith("/pulse/"):
        return False
    return host in _INTERNAL_NAV_HOSTS


def _is_asset_link(url):
    path = (urlsplit(url).path or "").lower()
    return any(path.endswith(ext) for ext in _ASSET_EXTENSIONS)


def _looks_like_blocked_shell(text, title, *, has_candidates):
    if has_candidates:
        return False
    combined = f"{title} {text}".casefold()
    if len(text) < 300 and any(phrase in combined for phrase in _BLOCKED_PHRASES):
        return True
    return False


def inspect_social_document(original_url, final_url, raw_html):
    """Classify an accessible public X/LinkedIn response into linked, ambiguous, standalone, or blocked."""
    platform = platform_name(original_url)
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
    title = " ".join((parser.og_title or parser.title).split())[:300]
    author = " ".join(parser.author.split())[:200]
    body_text = "\n".join(
        " ".join(part.split()) for part in "".join(parser.parts).split("\n") if part.strip()
    )

    candidates = []
    seen_urls = {orig_canon, final_canon}
    rejected_private = []
    for raw_href, label in parser.links:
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
        if canon in seen_urls or _is_platform_internal_link(canon) or _is_asset_link(canon):
            continue
        seen_urls.add(canon)
        candidates.append({"url": canon, "label": label[:200] or canon})
        if len(candidates) >= MAX_CANDIDATES:
            break

    if _looks_like_blocked_shell(body_text, title, has_candidates=bool(candidates)):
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


def save_context(
    connection,
    item_id,
    *,
    platform,
    author="",
    title="",
    commentary="",
    commentary_coverage=None,
    observed_at,
    resolution_state,
    candidates=(),
):
    """Durably upsert retained social post context and any pending candidate links."""
    cleaned_candidates = [
        {"url": str(c["url"])[:2048], "label": str(c.get("label") or c["url"])[:200]}
        for c in list(candidates)[:MAX_CANDIDATES]
    ]
    raw_commentary = str(commentary)
    if commentary_coverage in ("full", "truncated", "excerpt", "abstract-only"):
        resolved_coverage = "truncated" if len(raw_commentary) > 40_000 else commentary_coverage
    elif len(raw_commentary) > 40_000:
        resolved_coverage = "truncated"
    else:
        resolved_coverage = "excerpt"
    connection.execute(
        "INSERT INTO social_post_contexts "
        "(item_id, platform, author, title, commentary, commentary_coverage, observed_at, resolution_state, candidates_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(item_id) DO UPDATE SET "
        "platform = excluded.platform, author = excluded.author, title = excluded.title, "
        "commentary = excluded.commentary, commentary_coverage = excluded.commentary_coverage, "
        "observed_at = excluded.observed_at, resolution_state = excluded.resolution_state, "
        "candidates_json = excluded.candidates_json",
        (
            item_id,
            str(platform)[:40],
            str(author)[:200],
            str(title)[:300],
            raw_commentary[:40_000],
            resolved_coverage,
            str(observed_at),
            str(resolution_state)[:40],
            json.dumps(cleaned_candidates, ensure_ascii=False),
        ),
    )


def get_context(connection, item_id):
    try:
        row = connection.execute(
            "SELECT item_id, platform, author, title, commentary, commentary_coverage, observed_at, "
            "resolution_state, candidates_json "
            "FROM social_post_contexts WHERE item_id = ?",
            (item_id,),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    if not row:
        return None
    try:
        candidates = json.loads(row[8] or "[]")
    except ValueError:
        candidates = []
    return {
        "item_id": row[0],
        "platform": row[1],
        "author": row[2],
        "title": row[3],
        "commentary": row[4],
        "commentary_coverage": row[5] or "excerpt",
        "observed_at": row[6],
        "resolution_state": row[7],
        "candidates": candidates,
    }


def linked_contexts(connection, origin_ids):
    ids = [int(i) for i in origin_ids]
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    try:
        rows = connection.execute(
            "SELECT item_id, platform, author, title, commentary, commentary_coverage, observed_at, "
            "resolution_state, candidates_json "
            f"FROM social_post_contexts WHERE item_id IN ({placeholders})",
            ids,
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    result = {}
    for row in rows:
        try:
            candidates = json.loads(row[8] or "[]")
        except ValueError:
            candidates = []
        result[row[0]] = {
            "item_id": row[0],
            "platform": row[1],
            "author": row[2],
            "title": row[3],
            "commentary": row[4],
            "commentary_coverage": row[5] or "excerpt",
            "observed_at": row[6],
            "resolution_state": row[7],
            "candidates": candidates,
        }
    return result


def link_social_resolution(
    connection,
    origin_item_id,
    target_url,
    *,
    now,
    relation="social_post_resolution",
    provenance="social post resolution",
    note="",
):
    """Resolve an origin item onto a canonical underlying source item inside an active transaction."""
    if relation not in source_links.LINK_RELATIONS:
        raise ValueError("Unsupported source association relation.")
    target_identity = canonical_url(target_url)
    origin = connection.execute(
        "SELECT id, canonical_url FROM source_items WHERE id = ?",
        (origin_item_id,),
    ).fetchone()
    if not origin:
        raise ValueError("Source item not found.")
    if target_identity == origin[1]:
        raise ValueError("Resolved target URL matches this capture's own URL.")
    connection.execute(
        "INSERT OR IGNORE INTO source_items (canonical_url, original_url, created_at) VALUES (?, ?, ?)",
        (target_identity, target_url, now),
    )
    target_item_id = connection.execute(
        "SELECT id FROM source_items WHERE canonical_url = ?",
        (target_identity,),
    ).fetchone()[0]
    target_item_id = source_links.terminal_item(connection, target_item_id, forbidden=(origin_item_id,))
    connection.execute(
        "INSERT OR IGNORE INTO source_associations (origin_item_id, target_item_id, relation, note, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (origin_item_id, target_item_id, relation, note, now),
    )
    connection.execute(
        "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) VALUES (?, ?, ?, ?, ?)",
        (target_item_id, target_url, note, provenance, now),
    )
    connection.execute(
        "INSERT OR IGNORE INTO jobs (item_id, created_at) VALUES (?, ?)",
        (target_item_id, now),
    )
    connection.execute(
        "UPDATE source_items SET status = 'captured' WHERE id = ? AND status = 'discovered'",
        (target_item_id,),
    )
    connection.execute("UPDATE source_items SET status = 'resolved' WHERE id = ?", (origin_item_id,))
    connection.execute(
        "INSERT INTO jobs (item_id, status, created_at) VALUES (?, 'resolved', ?) "
        "ON CONFLICT(item_id) DO UPDATE SET status = 'resolved', lease_until = NULL, claim_token = NULL, "
        "retry_at = NULL, last_error = NULL, refresh_requested = 0",
        (origin_item_id, now),
    )
    return target_item_id

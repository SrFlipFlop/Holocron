"""Metadata-only discovery, independent of the inference worker."""
import html
import re

SCHEMA = """
CREATE TABLE IF NOT EXISTS discovery_sources (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL UNIQUE,
 terms_url TEXT NOT NULL, owner TEXT NOT NULL DEFAULT 'owner',
 kind TEXT NOT NULL DEFAULT 'feed', auth_method TEXT NOT NULL DEFAULT 'none',
 interval INTEGER NOT NULL, keywords TEXT NOT NULL, approved_at TEXT NOT NULL,
 next_poll TEXT NOT NULL, last_success TEXT, etag TEXT, last_modified TEXT,
 cursor TEXT, last_error TEXT, failures INTEGER NOT NULL DEFAULT 0,
 lease_until TEXT, claim_token TEXT
);
CREATE TABLE IF NOT EXISTS discoveries (
 id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES discovery_sources(id),
 native_id TEXT NOT NULL, item_id INTEGER NOT NULL REFERENCES source_items(id),
 title TEXT NOT NULL, excerpt TEXT NOT NULL, author TEXT NOT NULL,
 published_at TEXT, updated_at TEXT, observed_at TEXT NOT NULL,
 relevance TEXT NOT NULL, novelty TEXT NOT NULL,
 UNIQUE(source_id, native_id)
);
"""


def render(connection, path):
    if path != '/sources':
        return None
    body = ('<p><a href="/">Inbox</a></p><h2>Approved sources</h2>'
            '<p>Metadata only. Promote selected source items to request analysis.</p>'
            '<form method="post" action="/sources/register">'
            '<label>Publisher name<input name="name" required maxlength="200"></label>'
            '<label>RSS/Atom feed URL<input name="url" type="url" required></label>'
            '<label>Publisher terms URL<input name="terms_url" type="url" required></label>'
            '<label>Poll interval in seconds (900–604800)<input name="interval" type="number" value="3600" min="900" max="604800"></label>'
            '<label>Relevance keywords (comma separated; empty means owner review)<input name="keywords" maxlength="500"></label>'
            '<label><input type="checkbox" name="approved" value="yes" required>I approve this publisher feed after checking its terms and polling rules.</label>'
            '<button>Register approved feed</button></form>')
    for row in connection.execute('SELECT name,url,terms_url,interval,keywords,last_success,next_poll,cursor,last_error FROM discovery_sources ORDER BY id'):
        name, url, terms, interval, keywords, success, next_poll, cursor, error = row
        body += (f'<article><h3>{html.escape(name)}</h3><p>{html.escape(url)}</p>'
                 f'<p>Terms: {html.escape(terms)} · Owner: owner · Auth: none</p>'
                 f'<p>{interval} seconds · Keywords: {html.escape(keywords)}</p>'
                 f'<p>Last success: {html.escape(success or "Never")} · Next poll: {html.escape(next_poll)}</p>'
                 f'<p>Cursor: {html.escape(cursor or "none")} · Error: {html.escape(error or "none")}</p></article>')
    return body


def post(connection, path, fields):
    from datetime import datetime, timezone
    from .app import canonical_url
    if path != '/sources/register':
        return None
    if set(fields) != {'name', 'url', 'terms_url', 'interval', 'keywords', 'approved'} or any(len(v) != 1 for v in fields.values()):
        raise ValueError('Submit each source field once.')
    fields = {k: v[0].strip() for k, v in fields.items()}
    if fields['approved'] != 'yes':
        raise ValueError('Approve the publisher terms before enabling discovery.')
    interval = int(fields['interval'])
    if not 900 <= interval <= 604800 or not 1 <= len(fields['name']) <= 200 or len(fields['keywords']) > 500:
        raise ValueError('Use a name up to 200 characters, keywords up to 500, and an interval of 900–604800 seconds.')
    url, terms = canonical_url(fields['url']), canonical_url(fields['terms_url'])
    now = datetime.now(timezone.utc).isoformat()
    connection.execute('INSERT OR IGNORE INTO discovery_sources (name,url,terms_url,interval,keywords,approved_at,next_poll) VALUES (?,?,?,?,?,?,?)',
                       (fields['name'], url, terms, interval, fields['keywords'], now, now))
    return '/sources'

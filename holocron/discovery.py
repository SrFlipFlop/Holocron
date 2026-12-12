"""Metadata-only discovery, independent of the inference worker."""
import html
from . import hn, source_links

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
SCHEMA += hn.SCHEMA


def render(connection, path):
    if path != '/sources':
        return None
    body = ('<p><a href="/inbox">Inbox</a></p><h2>Approved sources</h2>'
            '<p>Metadata only. Promote selected source items to request analysis.</p>'
            '<form method="post" action="/sources/register">'
            '<label>Publisher name<input name="name" required maxlength="200"></label>'
            '<label>RSS/Atom feed URL<input name="url" type="url" required></label>'
            '<label>Publisher terms URL<input name="terms_url" type="url" required></label>'
            '<label>Poll interval in seconds (900–604800)<input name="interval" type="number" value="3600" min="900" max="604800"></label>'
            '<label>Relevance keywords (comma separated; empty means owner review)<input name="keywords" maxlength="500"></label>'
            '<label><input type="checkbox" name="approved" value="yes" required>I approve this publisher feed after checking its terms and polling rules.</label>'
            '<button>Register approved feed</button></form>')
    from . import arxiv
    body += arxiv.registration_form()
    for row in connection.execute('SELECT name,url,terms_url,interval,keywords,last_success,next_poll,cursor,last_error FROM discovery_sources ORDER BY id'):
        name, url, terms, interval, keywords, success, next_poll, cursor, error = row
        body += (f'<article><h3>{html.escape(name)}</h3><p>{html.escape(url)}</p>'
                 f'<p>Terms: {html.escape(terms)} · Owner: owner · Auth: none</p>'
                 f'<p>{interval} seconds · Keywords: {html.escape(keywords)}</p>'
                 f'<p>Last success: {html.escape(success or "Never")} · Next poll: {html.escape(next_poll)}</p>'
                 f'<p>Cursor: {html.escape(cursor or "none")} · Error: {html.escape(error or "none")}</p></article>')
    return body + hn.registration_form()


def post(connection, path, fields):
    from datetime import datetime, timezone
    from .app import canonical_url
    if path == '/sources/arxiv':
        from . import arxiv
        return arxiv.post(connection, fields)
    if path != '/sources/register':
        return None
    if fields.get('kind') == ['hn']:
        return hn.register(connection, fields)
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


def ingest(connection, source_id, entries, observed_at):
    """Retain connector metadata in the caller's transaction; never queue analysis.

    Entries have native_id, url, title, excerpt, author, published_at, updated_at.
    A native ID identifies a publisher record; URL identity joins independent provenance.
    """
    from .app import canonical_url
    source = connection.execute('SELECT name,keywords,kind FROM discovery_sources WHERE id=?', (source_id,)).fetchone()
    for entry in entries:
        url = canonical_url(entry['url'])
        text = (entry['title'] + ' ' + entry.get('excerpt', '')).casefold()
        keywords = [word.strip().casefold() for word in source[1].split(',') if word.strip()]
        match = next((word for word in keywords if word in text), None)
        relevance = f'Matched keyword: {match}' if match else 'No keyword match; owner review' if keywords else 'Owner review; no keywords configured'
        existing = connection.execute('SELECT id FROM discoveries WHERE source_id=? AND native_id=?', (source_id, entry['native_id'])).fetchone()
        if existing:
            # Keep original item identity/provenance on a publisher edit.
            connection.execute('UPDATE discoveries SET title=?,excerpt=?,author=?,published_at=?,updated_at=?,observed_at=?,relevance=? WHERE id=?',
                               (entry['title'], entry.get('excerpt', ''), entry.get('author', ''), entry.get('published_at'), entry.get('updated_at'), observed_at, relevance, existing[0]))
            continue
        previous = connection.execute('SELECT id FROM source_items WHERE canonical_url=?', (url,)).fetchone()
        connection.execute("INSERT OR IGNORE INTO source_items (canonical_url,original_url,status,created_at) VALUES (?,?,'discovered',?)", (url, entry['url'], observed_at))
        item_id = connection.execute('SELECT id FROM source_items WHERE canonical_url=?', (url,)).fetchone()[0]
        connection.execute('INSERT INTO discoveries (source_id,native_id,item_id,title,excerpt,author,published_at,updated_at,observed_at,relevance,novelty) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                           (source_id, entry['native_id'], item_id, entry['title'], entry.get('excerpt', ''), entry.get('author', ''), entry.get('published_at'), entry.get('updated_at'), observed_at, relevance, 'Known URL; additional provenance' if previous else 'New URL'))
        connection.execute('INSERT INTO captures (item_id,original_url,note,provenance,captured_at) VALUES (?,?,?,?,?)',
                           (item_id, entry['url'], '', f'{"Hacker News discovery" if source[2] == "hn" else "Publisher feed"}: {source[0]} · {entry["native_id"]}', observed_at))


def item_metadata(connection, item_id):
    body = ''
    for row in connection.execute('SELECT d.title,d.excerpt,d.author,d.native_id,d.published_at,d.updated_at,d.relevance,d.novelty,s.name FROM discoveries d JOIN discovery_sources s ON s.id=d.source_id WHERE item_id=? ORDER BY d.id', (item_id,)):
        title, excerpt, author, native, published, updated, relevance, novelty, publisher = (html.escape(value or 'Unknown') for value in row)
        body += (f'<h3>{title}</h3><p>Metadata only · {publisher} · {author}</p><p>{excerpt}</p>'
                 f'<p>Source ID: {native} · Published: {published} · Updated: {updated}</p>'
                 f'<p>Relevance: {relevance} · Novelty: {novelty}</p>')
    if body and not source_links.is_resolved(connection, item_id):
        body += f'<form method="post" action="/items/{item_id}/promote"><button>Promote for analysis</button></form>'
    return body + hn.item_metadata(connection, item_id)


def parse_feed(data, base_url):
    """Parse bounded RSS 2.0 or Atom metadata; decline oversized feeds atomically."""
    import xml.etree.ElementTree as ET
    from urllib.parse import urljoin
    if len(data) > 2_000_000 or b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise ValueError('Feed exceeds size limit or contains a document/entity declaration.')
    root = ET.fromstring(data)
    atom = '{http://www.w3.org/2005/Atom}'
    if root.tag == atom + 'feed':
        nodes, prefix = root.findall(atom + 'entry'), atom
    elif root.tag == 'rss':
        nodes, prefix = root.findall('./channel/item'), ''
    else:
        raise ValueError('Expected RSS 2.0 or Atom feed.')
    if len(nodes) > 500:
        raise ValueError('Feed exceeds 500 entries; cursor retained for owner intervention.')
    entries = []
    for node in nodes:
        def text(name):
            child = node.find(prefix + name)
            return ''.join(child.itertext()).strip() if child is not None else ''
        url = text('link')
        if prefix:
            link = next((link for link in node.findall(atom + 'link') if link.get('rel', 'alternate') == 'alternate' and link.get('href')), None)
            url = link.get('href') if link is not None else ''
        if not url:
            raise ValueError('Feed entry has no article link; cursor retained.')
        url = urljoin(base_url, url)
        native_id = text('id' if prefix else 'guid') or url
        entries.append({'native_id': native_id, 'url': url, 'title': text('title')[:2000],
                        'excerpt': text('summary' if prefix else 'description')[:4000],
                        'author': text('author')[:1000], 'published_at': text('published' if prefix else 'pubDate') or None,
                        'updated_at': text('updated') or None})
    return entries


def fetch_feed(url, headers):
    """Read an explicitly approved public feed without redirects or credentials."""
    import ipaddress
    import socket
    import urllib.error
    import urllib.request
    from urllib.parse import urlsplit
    from .app import canonical_url
    from .worker import _NoRedirect
    canonical_url(url)
    for family, _, _, _, address in socket.getaddrinfo(urlsplit(url).hostname, None):
        if family in (socket.AF_INET, socket.AF_INET6) and not ipaddress.ip_address(address[0]).is_global:
            raise ValueError('Feed hostname resolves to a private address.')
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers={'User-Agent': 'Holocron/0.1 (owner-approved feed reader)', **headers})
    try:
        with opener.open(request, timeout=20) as response:
            return response.status, response.headers, response.read(2_000_001)
    except urllib.error.HTTPError as error:
        if error.code == 304:
            return 304, error.headers, b''
        raise


def poll_next(database, fetcher=fetch_feed, *, now=None, kind="feed", parser=parse_feed, ingester=ingest):
    """Poll at most one due source; lease, metadata and validators survive restart."""
    import json
    import uuid
    from datetime import datetime, timedelta, timezone
    from email.utils import parsedate_to_datetime
    from .app import connect, initialize
    initialize(database)
    now = now or datetime.now(timezone.utc)
    stamp, token = now.isoformat(), uuid.uuid4().hex
    with connect(database) as connection:
        connection.execute('BEGIN IMMEDIATE')
        source = connection.execute("SELECT id,url,interval,etag,last_modified,failures FROM discovery_sources WHERE kind=? AND next_poll<=? AND (lease_until IS NULL OR lease_until<=?) ORDER BY next_poll,id LIMIT 1", (kind, stamp, stamp)).fetchone()
        if not source:
            return 'idle'
        source_id, url, interval, etag, modified, failures = source
        connection.execute('UPDATE discovery_sources SET lease_until=?,claim_token=? WHERE id=?', ((now + timedelta(minutes=5)).isoformat(), token, source_id))
    headers = {}
    if etag:
        headers['If-None-Match'] = etag
    if modified:
        headers['If-Modified-Since'] = modified
    try:
        status, response_headers, data = fetcher(url, headers)
        if status not in (200, 304):
            import urllib.error
            raise urllib.error.HTTPError(url, status, f'Feed HTTP {status}', response_headers, None)
        entries = parser(data, url) if status == 200 else []
        with connect(database) as connection:
            connection.execute('BEGIN IMMEDIATE')
            if not connection.execute('SELECT 1 FROM discovery_sources WHERE id=? AND claim_token=?', (source_id, token)).fetchone():
                return 'superseded'
            cursor = None
            if status == 200:
                # Structured adapters may return their publisher cursor; feeds
                # retain the observed native identities by default.
                cursor = ingester(connection, source_id, entries, stamp)
                if cursor is None:
                    cursor = json.dumps([entry['native_id'] for entry in entries])
            connection.execute('UPDATE discovery_sources SET last_success=?, next_poll=?, etag=?,last_modified=?,cursor=COALESCE(?,cursor),failures=0,last_error=NULL,lease_until=NULL,claim_token=NULL WHERE id=?',
                               (stamp, (now + timedelta(seconds=interval)).isoformat(), response_headers.get('ETag', etag if status == 304 else None), response_headers.get('Last-Modified', modified if status == 304 else None), cursor, source_id))
        return 'not modified' if status == 304 else 'polled'
    except Exception as error:
        retry_at = now + timedelta(seconds=max(interval, min(86400, 900 * 2 ** min(failures, 7))))
        retry = getattr(error, 'headers', None)
        retry = retry.get('Retry-After') if retry else None
        if retry:
            try:
                observed = now + timedelta(seconds=max(0, int(retry)))
            except (ValueError, OverflowError):
                try:
                    observed = parsedate_to_datetime(retry).astimezone(timezone.utc)
                except (ValueError, TypeError, OverflowError):
                    observed = now
            retry_at = max(retry_at, observed)
        with connect(database) as connection:
            connection.execute('UPDATE discovery_sources SET next_poll=?,last_error=?,failures=failures+1,lease_until=NULL,claim_token=NULL WHERE id=? AND claim_token=?',
                               (retry_at.isoformat(), str(error)[:500], source_id, token))
        return 'retry scheduled'


def main():
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser(description='Poll at most one due approved feed, without inference')
    parser.add_argument('--database', type=Path, default=Path('data/holocron.sqlite3'))
    args = parser.parse_args()
    print(poll_next(args.database), flush=True)


if __name__ == '__main__':
    main()

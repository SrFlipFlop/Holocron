"""Bounded feed transport and durable polling lifecycle."""
import json
import uuid
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin
from .db import connect, initialize
from .public_fetch import read_public_bytes
from .discovery_store import ingest

def parse_feed(data, base_url):
    """Parse bounded RSS 2.0 or Atom metadata; decline oversized feeds atomically."""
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
    return read_public_bytes(
        url,
        2_000_000,
        headers=headers,
        user_agent='Holocron/0.1 (owner-approved feed reader)',
        allow_not_modified=True,
    )

def poll_next(database, fetcher=fetch_feed, *, now=None, kind="feed", parser=parse_feed, ingester=ingest):
    """Poll at most one due source; lease, metadata and validators survive restart."""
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


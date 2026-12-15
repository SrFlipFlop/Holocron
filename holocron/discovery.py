"""Metadata-only discovery, independent of the inference worker."""
import html
from . import hn, arxiv, source_links
from datetime import datetime, timezone
from .urls import canonical_url
from .discovery_store import ingest
from .discovery_polling import parse_feed, fetch_feed, poll_next

from .schema import DISCOVERY_SCHEMA, HN_SCHEMA
SCHEMA = DISCOVERY_SCHEMA + HN_SCHEMA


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
    if path == '/sources/arxiv':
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








def main():
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser(description='Poll at most one due approved feed, without inference')
    parser.add_argument('--database', type=Path, default=Path('data/holocron.sqlite3'))
    args = parser.parse_args()
    print(poll_next(args.database), flush=True)


if __name__ == '__main__':
    main()

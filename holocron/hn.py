"""Bounded official Hacker News discovery; publisher evidence stays separate."""
import html
import json
from datetime import datetime, timedelta, timezone

API = 'https://hacker-news.firebaseio.com/v0/'
TERMS = 'https://github.com/HackerNews/API'
SCHEMA = '''
CREATE TABLE IF NOT EXISTS hn_sources (
 source_id INTEGER PRIMARY KEY REFERENCES discovery_sources(id), story_limit INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS hn_stories (
 source_id INTEGER NOT NULL REFERENCES discovery_sources(id), native_id TEXT NOT NULL,
 story_url TEXT NOT NULL, linked_url TEXT, context TEXT NOT NULL,
 PRIMARY KEY(source_id,native_id)
);
'''


def registration_form():
    return ('<h2>Hacker News discovery</h2><p>Official API; metadata only. HN context is not linked publisher evidence.</p>'
            '<form method="post" action="/sources/register"><input type="hidden" name="kind" value="hn">'
            '<label>Story list<select name="stream"><option>newstories</option><option>topstories</option><option>beststories</option></select></label>'
            '<label>Maximum stories per poll (1–50)<input type="number" name="limit" value="20" min="1" max="50"></label>'
            '<label>Poll interval in seconds (900–604800)<input type="number" name="interval" value="3600" min="900" max="604800"></label>'
            '<label>Relevance keywords<input name="keywords" maxlength="500"></label>'
            '<label><input type="checkbox" name="approved" value="yes" required>I approve discovery after checking the official HN API documentation.</label>'
            '<button>Register Hacker News</button></form>')


def register(connection, fields):
    if set(fields) != {'kind', 'stream', 'limit', 'interval', 'keywords', 'approved'} or any(len(v) != 1 for v in fields.values()):
        raise ValueError('Submit each Hacker News field once.')
    fields = {k: v[0].strip() for k, v in fields.items()}
    bound, interval = int(fields['limit']), int(fields['interval'])
    if fields['stream'] not in ('newstories', 'topstories', 'beststories') or fields['approved'] != 'yes' or not 1 <= bound <= 50 or not 900 <= interval <= 604800 or len(fields['keywords']) > 500:
        raise ValueError('Approve HN; choose a supported list, 1–50 stories and 900–604800 seconds.')
    stamp = datetime.now(timezone.utc).isoformat()
    url = API + fields['stream'] + '.json'
    connection.execute("INSERT OR IGNORE INTO discovery_sources (name,url,terms_url,kind,interval,keywords,approved_at,next_poll) VALUES (?,?,?,'hn',?,?,?,?)",
                       ('Hacker News ' + fields['stream'], url, TERMS, interval, fields['keywords'], stamp, stamp))
    source_id = connection.execute('SELECT id FROM discovery_sources WHERE url=?', (url,)).fetchone()[0]
    connection.execute('INSERT OR IGNORE INTO hn_sources VALUES (?,?)', (source_id, bound))
    return '/sources'


def item_metadata(connection, item_id):
    body = ''
    for story_url, linked_url, context in connection.execute('SELECT h.story_url,h.linked_url,h.context FROM hn_stories h JOIN discoveries d ON d.source_id=h.source_id AND d.native_id=h.native_id WHERE d.item_id=?', (item_id,)):
        body += (f'<p>Hacker News story: <a href="{html.escape(story_url, quote=True)}">{html.escape(story_url)}</a></p>'
                 f'<p>Linked publisher URL: {html.escape(linked_url or "None; this is an HN discussion")}</p>'
                 f'<p>HN discovery context (not linked publisher evidence): {html.escape(context)}</p>')
    return body


def fetch_json(url):
    from urllib.request import Request, build_opener
    from .worker import _NoRedirect
    if not url.startswith(API):
        raise ValueError('Only the official Hacker News API is supported.')
    with build_opener(_NoRedirect).open(Request(url, headers={'User-Agent': 'Holocron/0.1 (HN metadata discovery)'}), timeout=15) as response:
        data = response.read(500_001)
    if len(data) > 500_000:
        raise ValueError('HN response exceeds metadata limit.')
    return json.loads(data)


def poll_next(database, fetcher=fetch_json, *, now=None):
    """Poll one due list and at most its configured bound, atomically on success.

    Cursor is the last successful bounded list, not a monotonic HN item counter.
    No comments, publisher pages or inference are fetched here.
    """
    import uuid
    from email.utils import parsedate_to_datetime
    from .app import connect, initialize, canonical_url
    from .discovery import ingest
    initialize(database)
    now = now or datetime.now(timezone.utc)
    stamp, token = now.isoformat(), uuid.uuid4().hex
    with connect(database) as connection:
        connection.execute('BEGIN IMMEDIATE')
        source = connection.execute("SELECT s.id,s.url,s.interval,s.failures,h.story_limit FROM discovery_sources s JOIN hn_sources h ON h.source_id=s.id WHERE s.kind='hn' AND s.next_poll<=? AND (s.lease_until IS NULL OR s.lease_until<=?) ORDER BY s.next_poll,s.id LIMIT 1", (stamp, stamp)).fetchone()
        if not source:
            return 'idle'
        source_id, url, interval, failures, bound = source
        # 51 requests at 15 seconds each remain inside this lease.
        connection.execute('UPDATE discovery_sources SET lease_until=?,claim_token=? WHERE id=?', ((now + timedelta(minutes=15)).isoformat(), token, source_id))
    try:
        ids = fetcher(url)
        if not isinstance(ids, list) or len(ids) > 1000 or any(type(i) is not int or i <= 0 for i in ids):
            raise ValueError('Invalid HN story ID list; last state retained.')
        selected = list(dict.fromkeys(ids))[:bound]
        entries, contexts = [], []
        for native_id in selected:
            story = fetcher(API + f'item/{native_id}.json')
            if story is None:
                raise ValueError('HN item temporarily unavailable; last state retained.')
            if not isinstance(story, dict) or story.get('id') != native_id:
                raise ValueError('Invalid HN item identity; last state retained.')
            if story.get('deleted') or story.get('dead') or story.get('type') != 'story':
                continue
            story_url = f'https://news.ycombinator.com/item?id={native_id}'
            linked = story.get('url') or None
            if linked is not None and not isinstance(linked, str):
                continue
            try:
                target = canonical_url(linked or story_url)
            except ValueError:
                continue
            title = html.unescape(str(story.get('title', '')))[:2000]
            context = str(story.get('text', ''))[:4000]
            published = datetime.fromtimestamp(story['time'], timezone.utc).isoformat() if 'time' in story else None
            entries.append({'native_id': str(native_id), 'url': target, 'title': title,
                            'excerpt': context, 'author': str(story.get('by', ''))[:1000],
                            'published_at': published, 'updated_at': None})
            contexts.append((source_id, str(native_id), story_url, linked, context))
        with connect(database) as connection:
            connection.execute('BEGIN IMMEDIATE')
            if not connection.execute('SELECT 1 FROM discovery_sources WHERE id=? AND claim_token=?', (source_id, token)).fetchone():
                return 'superseded'
            ingest(connection, source_id, entries, stamp)
            connection.executemany('INSERT INTO hn_stories VALUES (?,?,?,?,?) ON CONFLICT(source_id,native_id) DO UPDATE SET context=excluded.context', contexts)
            connection.execute('UPDATE discovery_sources SET last_success=?,next_poll=?,cursor=?,last_error=NULL,failures=0,lease_until=NULL,claim_token=NULL WHERE id=?',
                               (stamp, (now + timedelta(seconds=interval)).isoformat(), json.dumps(selected), source_id))
        return 'polled'
    except Exception as error:
        retry_at = now + timedelta(seconds=max(interval, min(86400, 900 * 2 ** min(failures, 7))))
        headers = getattr(error, 'headers', None)
        retry = headers.get('Retry-After') if headers else None
        if retry:
            try:
                retry_at = max(retry_at, now + timedelta(seconds=max(0, int(retry))))
            except (ValueError, OverflowError):
                try:
                    retry_at = max(retry_at, parsedate_to_datetime(retry).astimezone(timezone.utc))
                except (ValueError, TypeError, OverflowError):
                    pass
        with connect(database) as connection:
            connection.execute('UPDATE discovery_sources SET next_poll=?,last_error=?,failures=failures+1,lease_until=NULL,claim_token=NULL WHERE id=? AND claim_token=?', (retry_at.isoformat(), str(error)[:500], source_id, token))
        return 'retry scheduled'


def main():
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser(description='Poll one bounded official Hacker News list without inference')
    parser.add_argument('--database', type=Path, default=Path('data/holocron.sqlite3'))
    print(poll_next(parser.parse_args().database), flush=True)


if __name__ == '__main__':
    main()

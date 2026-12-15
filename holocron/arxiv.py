"""One owner-selected official arXiv subject, with immutable paper revisions."""
from datetime import datetime, timezone
import re
import xml.etree.ElementTree as ET
from . import discovery_polling
from .discovery_store import ingest as discover

TERMS = 'https://info.arxiv.org/help/api/tou.html'
SUBJECTS = ('cs.AI', 'cs.LG', 'cs.CR')


def registration_form():
    return ('<h3>arXiv subject</h3><form method="post" action="/sources/arxiv">'
            '<label>Subject<select name="subject">' + ''.join(
                f'<option>{subject}</option>' for subject in SUBJECTS) + '</select></label>'
            f'<p>One subject, polled daily. <a href="{TERMS}">arXiv terms</a>. '
            'Discovery retains metadata; selected papers use their retained abstract for analysis.</p>'
            '<label><input type="checkbox" name="approved" value="yes" required>'
            'I approve the arXiv terms and this subject feed.</label><button>Enable arXiv</button></form>')


def post(connection, fields):
    if set(fields) != {'subject', 'approved'} or any(len(value) != 1 for value in fields.values()):
        raise ValueError('Submit each arXiv field once.')
    subject = fields['subject'][0]
    if subject not in SUBJECTS or fields['approved'] != ['yes']:
        raise ValueError('Approve the arXiv terms and select a supported subject.')
    url = f'https://rss.arxiv.org/atom/{subject}'
    connection.execute('BEGIN IMMEDIATE')
    existing = connection.execute("SELECT url FROM discovery_sources WHERE kind='arxiv'").fetchone()
    if existing and existing[0] != url:
        raise ValueError('Only one arXiv subject may be enabled.')
    now = datetime.now(timezone.utc).isoformat()
    connection.execute("INSERT OR IGNORE INTO discovery_sources (name,url,terms_url,kind,interval,keywords,approved_at,next_poll) VALUES (?,?,?,'arxiv',86400,'',?,?)",
                       (f'arXiv {subject}', url, TERMS, now, now))
    return '/sources'


def parse_feed(data, url):
    """Use official Atom version IDs, never the unversioned alternate link."""
    entries = discovery_polling.parse_feed(data, url)
    root = ET.fromstring(data)
    atom = '{http://www.w3.org/2005/Atom}'
    if root.tag != atom + 'feed':
        raise ValueError('Expected official arXiv Atom feed.')
    for entry, node in zip(entries, root.findall(atom + 'entry')):
        match = re.fullmatch(r'oai:arXiv.org:((?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})v[1-9]\d*)', entry['native_id'])
        if not match:
            raise ValueError('arXiv entry must include an explicit paper version ID.')
        entry['native_id'] = match[1]
        entry['url'] = 'https://arxiv.org/abs/' + match[1]
        entry['author'] = node.findtext('{http://purl.org/dc/elements/1.1/}creator') or entry['author']
    return entries


def ingest(connection, source_id, entries, observed_at):
    # The first observation of each version remains immutable, including evidence.
    new = [entry for entry in entries if not connection.execute(
        'SELECT 1 FROM discoveries WHERE source_id=? AND native_id=?',
        (source_id, entry['native_id'])).fetchone()]
    # Feeds can contain a paper twice under distinct announcement types.
    unique = {}
    for entry in new:
        unique.setdefault(entry['native_id'], entry)
    discover(connection, source_id, list(unique.values()), observed_at)


def poll_next(database, fetcher=None, *, now=None):
    """One official subject request at most daily; conditional GET and durable retry."""
    return discovery_polling.poll_next(database, fetcher=fetcher or discovery_polling.fetch_feed,
                               now=now, kind='arxiv', parser=parse_feed, ingester=ingest)


def retained_source(connection, item_id):
    """The approved descriptive abstract is evidence, never assumed full paper text."""
    row = connection.execute(
        "SELECT d.title,d.excerpt,d.published_at,s.name FROM discoveries d "
        "JOIN discovery_sources s ON s.id=d.source_id WHERE d.item_id=? AND s.kind='arxiv' "
        "ORDER BY d.id LIMIT 1", (item_id,)).fetchone()
    if row is None:
        return None
    title, excerpt, published, publisher = row
    # Official subject summaries prefix the abstract with ID and announcement type.
    text = excerpt.partition('Abstract:')[2].strip() if 'Abstract:' in excerpt else excerpt.strip()
    if not text:
        raise ValueError('This paper has no retained abstract; keep metadata and retry after owner action.')
    return {'title': title, 'text': text, 'publisher': publisher + ' · abstract metadata',
            'published_at': published, 'extraction_version': 'arxiv-abstract-v1'}


def main():
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser(description='Poll the selected official arXiv subject without inference')
    parser.add_argument('--database', type=Path, default=Path('data/holocron.sqlite3'))
    print(poll_next(parser.parse_args().database), flush=True)


if __name__ == '__main__':
    main()

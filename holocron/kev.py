"""Bounded official CISA KEV discovery with immutable record revisions."""
import hashlib
import html
import json
import re
from datetime import datetime, timedelta, timezone

CATALOG = 'https://www.cisa.gov/known-exploited-vulnerabilities-catalog'
DATA = 'https://raw.githubusercontent.com/cisagov/kev-data/develop/known_exploited_vulnerabilities.json'
TERMS = 'https://github.com/cisagov/kev-data#licensing'
SCHEMA = '''
CREATE TABLE IF NOT EXISTS kev_revisions (
 id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES discovery_sources(id),
 cve TEXT NOT NULL, fingerprint TEXT NOT NULL, version_id INTEGER NOT NULL REFERENCES source_versions(id),
 catalog_version TEXT NOT NULL, released_at TEXT NOT NULL, observed_at TEXT NOT NULL,
 record TEXT NOT NULL, UNIQUE(source_id,cve,observed_at)
);
'''


def render(connection, path):
    if path == '/sources':
        return ('<h2>CISA Known Exploited Vulnerabilities</h2><p>Official CC0 catalog; daily metadata discovery, no automatic analysis.</p>'
                '<form method="post" action="/sources/kev/register"><label><input type="checkbox" name="approved" value="yes" required>'
                'I approve daily retrieval of the official CISA KEV catalog.</label><button>Enable CISA KEV</button></form>')
    match = re.fullmatch(r'/kev/revisions/(\d+)', path)
    if match:
        row = connection.execute('SELECT cve,catalog_version,released_at,observed_at,record FROM kev_revisions WHERE id=?', (match[1],)).fetchone()
        if row:
            cve, version, released, observed, record = map(html.escape, row)
            return f'<h2>{cve}</h2><p>CISA KEV · Catalog {version} · Released {released} · Observed {observed}</p><a href="{CATALOG}">Original CISA catalog</a><pre>{record}</pre>'
    return None


def post(connection, path, fields):
    if path != '/sources/kev/register':
        return None
    if fields != {'approved': ['yes']}:
        raise ValueError('Approve the official CISA catalog before enabling discovery.')
    now = datetime.now(timezone.utc).isoformat()
    connection.execute('INSERT OR IGNORE INTO discovery_sources (name,url,terms_url,kind,interval,keywords,approved_at,next_poll) VALUES (?,?,?,?,?,?,?,?)',
                       ('CISA KEV', DATA, TERMS, 'kev', 86400, '', now, now))
    return '/sources'


def item_metadata(connection, item_id):
    rows = connection.execute('SELECT r.id,r.catalog_version,r.record FROM kev_revisions r JOIN source_versions v ON v.id=r.version_id WHERE v.item_id=? ORDER BY r.id DESC', (item_id,)).fetchall()
    if not rows:
        return ''
    body = '<h3>Changed KEV record</h3>' if len(rows) > 1 else '<h3>New KEV record</h3>'
    for rid, version, record in rows:
        body += f'<p><a href="/kev/revisions/{rid}">CISA KEV catalog {html.escape(version)} · retained revision #{rid}</a></p>'
    return body + f'<pre>{html.escape(rows[0][2])}</pre>'


def ingest(connection, source_id, data, stamp):
    from .discovery import ingest as discover
    if len(data) > 10_000_000:
        raise ValueError('KEV catalog exceeds 10 MB limit.')
    catalog = json.loads(data)
    records = catalog.get('vulnerabilities')
    if (not isinstance(records, list) or len(records) > 20000 or catalog.get('count') != len(records)
            or not isinstance(catalog.get('catalogVersion'), str) or not isinstance(catalog.get('dateReleased'), str)):
        raise ValueError('Invalid or oversized KEV catalog.')
    seen = set()
    for record in records:
        required = ('cveID', 'vendorProject', 'product', 'vulnerabilityName', 'dateAdded', 'shortDescription', 'requiredAction', 'dueDate')
        if not isinstance(record, dict) or any(not isinstance(record.get(k), str) or not record[k] for k in required):
            raise ValueError('KEV record lacks required fields.')
        cve = record['cveID']
        if not re.fullmatch(r'CVE-[0-9]{4}-[0-9]{4,19}', cve) or cve in seen:
            raise ValueError('Invalid or duplicate KEV CVE identity.')
        seen.add(cve)
        text = json.dumps(record, sort_keys=True, ensure_ascii=False, indent=2)
        if len(text) > 40000:
            raise ValueError('KEV record exceeds 40000 characters.')
        fingerprint = hashlib.sha256(text.encode()).hexdigest()
        previous = connection.execute('SELECT fingerprint FROM kev_revisions WHERE source_id=? AND cve=? ORDER BY id DESC LIMIT 1', (source_id,cve)).fetchone()
        if previous and previous[0] == fingerprint:
            continue
        title = cve + ' · ' + record['vulnerabilityName']
        discover(connection, source_id, [{'native_id': cve, 'url': CATALOG + '?search_api_fulltext=' + cve,
                 'title': title, 'excerpt': record['shortDescription'], 'author': 'CISA',
                 'published_at': record['dateAdded'], 'updated_at': catalog['dateReleased']}], stamp)
        item_id = connection.execute('SELECT item_id FROM discoveries WHERE source_id=? AND native_id=?', (source_id,cve)).fetchone()[0]
        evidence = (f'CISA KEV · Catalog {catalog["catalogVersion"]} · Released {catalog["dateReleased"]} · Observed {stamp}\n' + text)
        version_fingerprint = hashlib.sha256(evidence.encode()).hexdigest()
        connection.execute('UPDATE captures SET provenance=? WHERE item_id=? AND provenance=?',
                           ('CISA KEV catalog · ' + cve, item_id, 'Publisher feed: CISA KEV · ' + cve))
        version_id = connection.execute('INSERT INTO source_versions (item_id,title,publisher,published_at,observed_at,fingerprint,extraction_version) VALUES (?,?,?,?,?,?,?)',
                          (item_id,title,'CISA KEV',record['dateAdded'],stamp,version_fingerprint,'cisa-kev-json-v1')).lastrowid
        connection.execute('INSERT INTO passages (version_id,ordinal,text) VALUES (?,1,?)', (version_id,evidence))
        connection.execute('INSERT INTO kev_revisions (source_id,cve,fingerprint,version_id,catalog_version,released_at,observed_at,record) VALUES (?,?,?,?,?,?,?,?)',
                          (source_id,cve,fingerprint,version_id,catalog['catalogVersion'],catalog['dateReleased'],stamp,text))
    return catalog['catalogVersion']


def fetch_catalog(url, headers):
    # Fixed official endpoint, bounded read, no credentials or redirects.
    import urllib.request
    import urllib.error
    from .worker import _NoRedirect
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(urllib.request.Request(url, headers={'User-Agent': 'Holocron/0.1 (CISA KEV reader)', **headers}), timeout=20) as response:
            return response.status, response.headers, response.read(10_000_001)
    except urllib.error.HTTPError as error:
        if error.code == 304:
            return 304, error.headers, b''
        raise


def poll_next(database, fetcher=fetch_catalog, *, now=None):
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
        source = connection.execute("SELECT id,url,interval,etag,last_modified,failures FROM discovery_sources WHERE kind='kev' AND next_poll<=? AND (lease_until IS NULL OR lease_until<=?) ORDER BY next_poll,id LIMIT 1", (stamp, stamp)).fetchone()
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
        with connect(database) as connection:
            connection.execute('BEGIN IMMEDIATE')
            if not connection.execute('SELECT 1 FROM discovery_sources WHERE id=? AND claim_token=?', (source_id, token)).fetchone():
                return 'superseded'
            cursor = ingest(connection, source_id, data, stamp) if status == 200 else None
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
    parser = argparse.ArgumentParser(description="Poll at most one due official CISA KEV catalog")
    parser.add_argument("--database", type=Path, default=Path("data/holocron.sqlite3"))
    print(poll_next(parser.parse_args().database), flush=True)


if __name__ == "__main__":
    main()

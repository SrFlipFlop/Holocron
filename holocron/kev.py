"""Bounded official CISA KEV discovery with immutable record revisions."""
import hashlib
import html
import json
import re
from datetime import datetime, timezone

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


def retained_source(connection, item_id):
    """KEV refresh uses the catalog's latest retained record, never publisher HTML."""
    from .preparation import retained_version
    return retained_version(connection, item_id)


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
    """Use the common lease/validator/retry lifecycle with a KEV cursor adapter."""
    from . import discovery
    return discovery.poll_next(database, fetcher=fetcher, now=now, kind='kev',
                               parser=lambda data, _: data, ingester=ingest)



def main():
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser(description="Poll at most one due official CISA KEV catalog")
    parser.add_argument("--database", type=Path, default=Path("data/holocron.sqlite3"))
    print(poll_next(parser.parse_args().database), flush=True)


if __name__ == "__main__":
    main()

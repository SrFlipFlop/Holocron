"""Shared metadata retention for discovery adapters."""
from . import source_links

def ingest(connection, source_id, entries, observed_at):
    """Retain connector metadata in the caller's transaction; never queue analysis.

    Entries have native_id, url, title, excerpt, author, published_at, updated_at.
    A native ID identifies a publisher record; URL identity joins independent provenance.
    """
    source = connection.execute('SELECT name,keywords,kind FROM discovery_sources WHERE id=?', (source_id,)).fetchone()
    match_work = source[2] != 'arxiv'
    for entry in entries:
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
        item_id, created = source_links.ensure_source_item(
            connection, entry['url'], now=observed_at, status='discovered', match_work_identity=match_work
        )
        connection.execute('INSERT INTO discoveries (source_id,native_id,item_id,title,excerpt,author,published_at,updated_at,observed_at,relevance,novelty) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                           (source_id, entry['native_id'], item_id, entry['title'], entry.get('excerpt', ''), entry.get('author', ''), entry.get('published_at'), entry.get('updated_at'), observed_at, relevance, 'New URL' if created else 'Known URL; additional provenance'))
        connection.execute('INSERT INTO captures (item_id,original_url,note,provenance,captured_at) VALUES (?,?,?,?,?)',
                           (item_id, entry['url'], '', f'{"Hacker News discovery" if source[2] == "hn" else "Publisher feed"}: {source[0]} · {entry["native_id"]}', observed_at))

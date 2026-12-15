"""Shared metadata retention for discovery adapters."""
from .urls import canonical_url

def ingest(connection, source_id, entries, observed_at):
    """Retain connector metadata in the caller's transaction; never queue analysis.

    Entries have native_id, url, title, excerpt, author, published_at, updated_at.
    A native ID identifies a publisher record; URL identity joins independent provenance.
    """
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

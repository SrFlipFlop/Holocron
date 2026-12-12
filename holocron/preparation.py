"""Select permitted source evidence without exposing connector policy to workers."""


def retained_version(connection, item_id):
    row = connection.execute(
        'SELECT id,title,publisher,published_at,extraction_version,coverage,provenance FROM source_versions '
        'WHERE item_id=? ORDER BY id DESC LIMIT 1', (item_id,)).fetchone()
    if row is None:
        return None
    version_id, title, publisher, published, extraction, coverage, provenance = row
    passages = [p[0] for p in connection.execute(
        'SELECT text FROM passages WHERE version_id=? ORDER BY ordinal', (version_id,))]
    return {'version_id': version_id, 'title': title, 'publisher': publisher,
            'published_at': published, 'extraction_version': extraction, 'coverage': coverage,
            'provenance': provenance, 'text': '\n'.join(passages), 'passages': passages}


def prepare_source(connection, item_id, refresh=False):
    """Return retained permitted evidence, or None to request the public-page fetcher.

    Connectors own refresh and retention policy. The worker only consumes title,
    publisher, text and optional retained version identity.
    """
    retained = retained_version(connection, item_id)
    if retained and (not refresh or retained.get('provenance') == 'owner-supplied'):
        return retained
    from . import arxiv, kev
    adapters = {'arxiv': arxiv.retained_source, 'kev': kev.retained_source}
    kinds = connection.execute(
        'SELECT s.kind FROM discoveries d JOIN discovery_sources s ON s.id=d.source_id '
        'WHERE d.item_id=? ORDER BY d.id', (item_id,))
    for (kind,) in kinds:
        if kind in adapters:
            return adapters[kind](connection, item_id)
    return None

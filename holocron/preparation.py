"""Select permitted source evidence without exposing connector policy to workers."""
from . import arxiv, kev
from .source_versions import retained_version




def prepare_source(connection, item_id, refresh=False):
    """Return retained permitted evidence, or None to request the public-page fetcher.

    Connectors own refresh and retention policy. The worker only consumes title,
    publisher, text and optional retained version identity.
    """
    retained = retained_version(connection, item_id)
    if retained and (not refresh or retained.get('provenance') == 'owner-supplied'):
        return retained
    adapters = {'arxiv': arxiv.retained_source, 'kev': kev.retained_source}
    kinds = connection.execute(
        'SELECT s.kind FROM discoveries d JOIN discovery_sources s ON s.id=d.source_id '
        'WHERE d.item_id=? ORDER BY d.id', (item_id,))
    for (kind,) in kinds:
        if kind in adapters:
            return adapters[kind](connection, item_id)
    return None

"""Append immutable retained source observations inside the caller's transaction."""

import hashlib


def append_version(connection, item_id, *, previous_version_id, content_fingerprint,
                   title, publisher, published_at, observed_at, extraction_version,
                   coverage, provenance, passages):
    """Retain a new revision and its passages; callers decide whether reuse is valid."""
    # Deduplicate consecutive observations at the caller. Returning to older text
    # or changing its observed scope must retain a new historical identity.
    revision = (hashlib.sha256(f"{content_fingerprint}:{previous_version_id}".encode()).hexdigest()
                if previous_version_id is not None else content_fingerprint)
    version_id = connection.execute(
        "INSERT INTO source_versions "
        "(item_id, title, publisher, published_at, observed_at, fingerprint, extraction_version, "
        "content_fingerprint, coverage, provenance) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (item_id, title, publisher, published_at, observed_at, revision, extraction_version,
         content_fingerprint, coverage, provenance),
    ).lastrowid
    for ordinal, passage in enumerate(passages, 1):
        connection.execute(
            "INSERT INTO passages (version_id, ordinal, text) VALUES (?, ?, ?)",
            (version_id, ordinal, passage),
        )
    return version_id


def retain_or_reuse_version(connection, item_id, *, content_fingerprint, title,
                            publisher, published_at, observed_at, extraction_version,
                            coverage, provenance, passages, match_metadata=False):
    """Reuse a consecutive equivalent observation, otherwise retain its lineage.

    Supplied text treats explicit attribution/title edits as a new observation;
    fetched content preserves its existing identity when only metadata changes.
    Returning to older text still appends after the latest version.
    The caller owns the transaction and any worker lease checks.
    """
    latest = connection.execute(
        "SELECT id, content_fingerprint, coverage, provenance, title, publisher "
        "FROM source_versions WHERE item_id=? ORDER BY id DESC LIMIT 1",
        (item_id,),
    ).fetchone()
    equivalent = latest and (latest[1], latest[2]) == (content_fingerprint, coverage)
    if equivalent and match_metadata:
        equivalent = (latest[3], latest[4], latest[5]) == (provenance, title, publisher)
    if equivalent:
        return latest[0]
    return append_version(
        connection, item_id, previous_version_id=latest[0] if latest else None,
        content_fingerprint=content_fingerprint, title=title, publisher=publisher,
        published_at=published_at, observed_at=observed_at,
        extraction_version=extraction_version, coverage=coverage,
        provenance=provenance, passages=passages,
    )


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

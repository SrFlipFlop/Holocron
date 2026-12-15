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

"""Append immutable retained source observations inside the caller's transaction."""

from dataclasses import dataclass
import hashlib
import json
from typing import Literal

ReusePolicy = Literal["strict", "compatible_fetched"]

VALID_COVERAGES = ("full", "excerpt", "abstract-only")
MAX_TITLE_LENGTH = 300
MAX_ATTRIBUTION_LENGTH = 200
MIN_SOURCE_TEXT_LENGTH = 20
MAX_SOURCE_TEXT_LENGTH = 40_000
MAX_PASSAGES = 80
OWNER_SUPPLIED_EXTRACTION_VERSION = "owner-supplied-v1"
OWNER_SUPPLIED_PROVENANCE = "owner-supplied"
ARXIV_ABSTRACT_FALLBACK_PROVENANCE = "fetched-arxiv-abstract-fallback"
ARXIV_ABSTRACT_FALLBACK_LABEL = "arXiv abstract fallback (HTML unavailable)"
_VALID_REUSE_POLICIES = ("strict", "compatible_fetched")


@dataclass(frozen=True)
class PreparedSuppliedText:
    normalized_text: str
    passages: tuple[str, ...]
    fingerprint: str
    coverage: str
    explicit_title: str
    explicit_attribution: str
    default_publisher: str


@dataclass(frozen=True)
class SuppliedTextRetentionPlan:
    reused_version_id: int | None
    reused_analysis: bool
    resolved_title: str
    resolved_publisher: str
    previous_version_id: int | None


@dataclass(frozen=True)
class RetentionResult:
    version_id: int
    plan: SuppliedTextRetentionPlan
    job_status: str
    item_status: str


def normalize_source_text(source_text):
    """Normalize line endings, strip non-empty lines, and cap passages at MAX_PASSAGES."""
    if not isinstance(source_text, str):
        raise ValueError("Enter source text to retain and analyze.")
    passages = [
        part.strip()
        for part in source_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if part.strip()
    ]
    normalized = "\n".join(passages)
    if len(passages) > MAX_PASSAGES:
        passages = passages[:MAX_PASSAGES - 1] + ["\n".join(passages[MAX_PASSAGES - 1:])]
    return normalized, passages


def format_owner_supplied_publisher(attribution):
    """Format owner-supplied publisher attribution consistently across workflows."""
    clean = attribution.strip()
    if clean:
        return f"Owner-supplied ({clean})"
    return "Owner-supplied text (publisher not verified)"


def prepare_supplied_text(source_text, *, coverage, title="", attribution=""):
    """Validate and normalize pasted source text and its optional metadata."""
    if coverage not in VALID_COVERAGES:
        raise ValueError("Choose coverage: full, excerpt, or abstract-only.")
    if not isinstance(title, str) or len(title) > MAX_TITLE_LENGTH:
        raise ValueError("Title must be 300 characters or fewer.")
    if not isinstance(attribution, str) or len(attribution) > MAX_ATTRIBUTION_LENGTH:
        raise ValueError("Attribution must be 200 characters or fewer.")
    normalized, passages = normalize_source_text(source_text)
    if len(normalized) < MIN_SOURCE_TEXT_LENGTH:
        raise ValueError("Pasted source text must contain at least 20 non-whitespace characters.")
    if len(normalized) > MAX_SOURCE_TEXT_LENGTH:
        raise ValueError("Pasted source text must be 40,000 characters or fewer.")
    fingerprint = hashlib.sha256(normalized.encode()).hexdigest()
    explicit_title = title.strip()
    explicit_attribution = attribution.strip()
    return PreparedSuppliedText(
        normalized_text=normalized,
        passages=tuple(passages),
        fingerprint=fingerprint,
        coverage=coverage,
        explicit_title=explicit_title,
        explicit_attribution=explicit_attribution,
        default_publisher=format_owner_supplied_publisher(explicit_attribution),
    )


def plan_supplied_text_retention(connection, item_id, prepared, *, reuse_policy: ReusePolicy):
    """Compute a read-only retention plan for supplied text under an explicit reuse policy."""
    if reuse_policy not in _VALID_REUSE_POLICIES:
        raise ValueError(
            f"Unsupported reuse_policy: {reuse_policy!r}. Expected one of {_VALID_REUSE_POLICIES}."
        )
    latest = None
    if item_id is not None:
        latest = connection.execute(
            "SELECT id, content_fingerprint, coverage, provenance, title, publisher "
            "FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
            (item_id,),
        ).fetchone()

    previous_version_id = latest[0] if latest else None
    prior_title = ""
    if latest and latest[4] is not None:
        prior_title = latest[4]
    elif item_id is not None and (latest is None or reuse_policy == "strict"):
        row = connection.execute(
            "SELECT title FROM discoveries WHERE item_id = ? ORDER BY id LIMIT 1",
            (item_id,),
        ).fetchone()
        prior_title = (row[0] or "") if row else ""

    resolved_title = prepared.explicit_title or prior_title or prepared.passages[0][:120]
    resolved_publisher = prepared.default_publisher
    reused_version_id = None

    if latest and (latest[1], latest[2]) == (prepared.fingerprint, prepared.coverage):
        latest_id, _fp, _cov, latest_prov, latest_title, latest_pub = latest
        if reuse_policy == "strict":
            if (latest_prov, latest_title, latest_pub) == (
                OWNER_SUPPLIED_PROVENANCE,
                resolved_title,
                resolved_publisher,
            ):
                reused_version_id = latest_id
        else:
            title_compatible = (not prepared.explicit_title) or (prepared.explicit_title == latest_title)
            if latest_prov == "fetched":
                pub_compatible = (
                    (not prepared.explicit_attribution)
                    or (prepared.explicit_attribution == latest_pub)
                    or (prepared.default_publisher == latest_pub)
                )
            else:
                pub_compatible = (
                    (not prepared.explicit_attribution)
                    or (prepared.default_publisher == latest_pub)
                )
            if title_compatible and pub_compatible:
                reused_version_id = latest_id
                resolved_title = latest_title
                resolved_publisher = latest_pub

    reused_analysis = False
    if reused_version_id is not None:
        reused_analysis = connection.execute(
            "SELECT 1 FROM analyses a JOIN proposals p ON p.analysis_id = a.id WHERE a.version_id = ?",
            (reused_version_id,),
        ).fetchone() is not None

    return SuppliedTextRetentionPlan(
        reused_version_id=reused_version_id,
        reused_analysis=reused_analysis,
        resolved_title=resolved_title,
        resolved_publisher=resolved_publisher,
        previous_version_id=previous_version_id,
    )


def sync_post_retention_job(connection, item_id, version_id, *, now):
    """Align job and source item state with whether version_id already has a completed proposal."""
    completed = connection.execute(
        "SELECT 1 FROM analyses a JOIN proposals p ON p.analysis_id = a.id WHERE a.version_id = ?",
        (version_id,),
    ).fetchone()
    job_status = "proposed" if completed else "waiting"
    item_status = "proposed" if completed else "waiting_for_inference"
    existing_job = connection.execute(
        "SELECT id FROM jobs WHERE item_id = ?",
        (item_id,),
    ).fetchone()
    if existing_job:
        connection.execute(
            "DELETE FROM automatic_failures WHERE job_id = ?",
            (existing_job[0],),
        )
        connection.execute(
            "UPDATE jobs SET status = ?, last_error = NULL, retry_at = NULL, "
            "refresh_requested = 0, lease_until = NULL, claim_token = NULL, "
            "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0, "
            "blocked_size_limit = NULL, blocked_size_declared = NULL, next_max_bytes = NULL "
            "WHERE item_id = ?",
            (job_status, item_id),
        )
    else:
        connection.execute(
            "INSERT INTO jobs (item_id, status, created_at, acquisition_scope) "
            "VALUES (?, ?, ?, 'personal')",
            (item_id, job_status, now),
        )
    connection.execute(
        "UPDATE source_items SET status = ? WHERE id = ?",
        (item_status, item_id),
    )
    return job_status, item_status


def retain_supplied_text(connection, item_id, prepared, *, observed_at, reuse_policy: ReusePolicy):
    """Re-evaluate reuse inside the caller's locked transaction, retain if needed, and sync job."""
    plan = plan_supplied_text_retention(
        connection,
        item_id,
        prepared,
        reuse_policy=reuse_policy,
    )
    if plan.reused_version_id is not None:
        version_id = plan.reused_version_id
    else:
        version_id = append_version(
            connection,
            item_id,
            previous_version_id=plan.previous_version_id,
            content_fingerprint=prepared.fingerprint,
            title=plan.resolved_title,
            publisher=plan.resolved_publisher,
            published_at=None,
            observed_at=observed_at,
            extraction_version=OWNER_SUPPLIED_EXTRACTION_VERSION,
            coverage=prepared.coverage,
            provenance=OWNER_SUPPLIED_PROVENANCE,
            passages=prepared.passages,
        )
    job_status, item_status = sync_post_retention_job(
        connection,
        item_id,
        version_id,
        now=observed_at,
    )
    return RetentionResult(
        version_id=version_id,
        plan=plan,
        job_status=job_status,
        item_status=item_status,
    )


def _serialize_outbound_links(outbound_links):
    cleaned = []
    for entry in list(outbound_links or ())[:50]:
        if isinstance(entry, dict) and isinstance(entry.get("url"), str) and entry["url"].strip():
            cleaned.append({
                "url": entry["url"].strip()[:2048],
                "label": str(entry.get("label") or entry["url"]).strip()[:200],
            })
    return json.dumps(cleaned, ensure_ascii=False)


def append_version(connection, item_id, *, previous_version_id, content_fingerprint,
                   title, publisher, published_at, observed_at, extraction_version,
                   coverage, provenance, passages, provenance_note="", outbound_links=()):
    """Retain a new revision and its passages; callers decide whether reuse is valid."""
    # Deduplicate consecutive observations at the caller. Returning to older text
    # or changing its observed scope must retain a new historical identity.
    revision = (hashlib.sha256(f"{content_fingerprint}:{previous_version_id}".encode()).hexdigest()
                if previous_version_id is not None else content_fingerprint)
    outbound_json = _serialize_outbound_links(outbound_links)
    version_id = connection.execute(
        "INSERT INTO source_versions "
        "(item_id, title, publisher, published_at, observed_at, fingerprint, extraction_version, "
        "content_fingerprint, coverage, provenance, provenance_note, outbound_links_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (item_id, title, publisher, published_at, observed_at, revision, extraction_version,
         content_fingerprint, coverage, provenance, provenance_note or "", outbound_json),
    ).lastrowid
    for ordinal, passage in enumerate(passages, 1):
        connection.execute(
            "INSERT INTO passages (version_id, ordinal, text) VALUES (?, ?, ?)",
            (version_id, ordinal, passage),
        )
    return version_id


def retain_or_reuse_version(connection, item_id, *, content_fingerprint, title,
                            publisher, published_at, observed_at, extraction_version,
                            coverage, provenance, passages, match_metadata=False,
                            provenance_note="", outbound_links=()):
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
        provenance_note=provenance_note,
        outbound_links=outbound_links,
    )


def retained_version(connection, item_id):
    row = connection.execute(
        'SELECT id,title,publisher,published_at,extraction_version,coverage,provenance,provenance_note,outbound_links_json '
        'FROM source_versions WHERE item_id=? ORDER BY id DESC LIMIT 1', (item_id,)).fetchone()
    if row is None:
        return None
    version_id, title, publisher, published, extraction, coverage, provenance, provenance_note, outbound_json = row
    try:
        outbound_links = json.loads(outbound_json or "[]")
        if not isinstance(outbound_links, list):
            outbound_links = []
    except ValueError:
        outbound_links = []
    passages = [p[0] for p in connection.execute(
        'SELECT text FROM passages WHERE version_id=? ORDER BY ordinal', (version_id,))]
    return {'version_id': version_id, 'title': title, 'publisher': publisher,
            'published_at': published, 'extraction_version': extraction, 'coverage': coverage,
            'provenance': provenance, 'provenance_note': provenance_note or '',
            'outbound_links': outbound_links,
            'text': '\n'.join(passages), 'passages': passages}

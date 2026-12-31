"""Cross-domain duplicate detection, non-destructive convergence, merge, dismiss, and undo/split."""

from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
import html
import json
import re
from urllib.parse import urlsplit

from . import compilation, source_extraction, source_links
from .urls import (
    canonical_url,
    extract_doi_from_url,
    normalize_doi,
    parse_arxiv_id,
    parse_arxiv_url,
    same_work_url,
)

CONFIDENCE_RANK = {"medium": 1, "high": 2, "deterministic": 3}
MAX_CANDIDATE_WINDOW = 500
_STOP_WORDS = frozenset({
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "with", "by", "from",
    "and", "or", "as", "is", "are", "was", "were", "be", "been", "that", "this",
    "into", "over", "under", "via", "using", "towards", "toward",
})
_DECIDE_POST_RE = re.compile(r"^/duplicates/(\d+)/decide$")
_SPLIT_POST_RE = re.compile(r"^/items/(\d+)/split$")
_VALID_ACTIONS = frozenset({"merge", "swap_merge", "dismiss"})


@dataclass(frozen=True)
class DuplicateOutcome:
    outcome: str  # 'auto_converged_self' | 'auto_converged_other' | 'pending_candidate'
    primary_id: int
    secondary_id: int
    confidence: str
    reason: str
    candidate_id: int | None = None


@dataclass(frozen=True)
class _ItemSnapshot:
    id: int
    canonical_url: str
    original_url: str
    status: str
    arxiv_id: str | None
    doi: str | None
    canonical_link: str | None
    title_fingerprint: str | None
    primary_outbound_url: str | None
    author: str | None
    title: str
    primary_source_url: str | None
    primary_source_confidence: str | None
    is_arxiv_discovery: bool


def _esc(value) -> str:
    return html.escape(str(value), quote=True)


def _safe_return_to(raw, default="/review") -> str:
    if not isinstance(raw, str):
        return default
    if not raw.startswith("/") or raw.startswith("//"):
        return default
    if not raw.isascii() or not raw.isprintable() or "\\" in raw:
        return default
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return default
    if parsed.scheme or parsed.netloc:
        return default
    return raw


def _safe_canonical(value) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return canonical_url(value.strip())
    except ValueError:
        return None


def _safe_same_work(url_a: str | None, url_b: str | None) -> bool:
    if not url_a or not url_b:
        return False
    try:
        return same_work_url(url_a, url_b)
    except ValueError:
        return False


def _is_authoritative_paper_url(url: str | None) -> bool:
    if not url:
        return False
    return (parse_arxiv_url(url) is not None) or (extract_doi_from_url(url) is not None)


def title_fingerprint(title: str | None) -> str | None:
    """Return a conservative normalized title fingerprint."""
    return source_extraction.normalize_title_fingerprint(title)


def _significant_tokens(fp: str) -> set[str]:
    return {tok for tok in fp.split() if len(tok) >= 2 and tok not in _STOP_WORDS}


def title_similarity(fp_a: str | None, fp_b: str | None) -> float:
    """Return blended similarity score in [0.0, 1.0], or 0.0 when either title is too short."""
    if not fp_a or not fp_b:
        return 0.0
    if fp_a == fp_b:
        return 1.0
    toks_a = _significant_tokens(fp_a)
    toks_b = _significant_tokens(fp_b)
    if len(toks_a) < 3 or len(toks_b) < 3:
        return 0.0
    union = toks_a | toks_b
    jaccard = len(toks_a & toks_b) / len(union) if union else 0.0
    seq = SequenceMatcher(None, fp_a, fp_b).ratio()
    return 0.5 * seq + 0.5 * jaccard


def _author_tokens(raw_author: str | None) -> set[str]:
    if not raw_author or not isinstance(raw_author, str):
        return set()
    tokens = set()
    for part in re.split(r"[;,]+", raw_author.casefold()):
        for word in re.findall(r"[^\W\d_]+", part, re.UNICODE):
            if len(word) >= 3:
                tokens.add(word)
    return tokens


def authors_match(author_a: str | None, author_b: str | None) -> bool:
    """Return True when two author strings share a meaningful name token."""
    toks_a = _author_tokens(author_a)
    toks_b = _author_tokens(author_b)
    if not toks_a or not toks_b:
        return False
    return bool(toks_a & toks_b)


def record_identity_keys(
    connection,
    item_id: int,
    version_id: int | None = None,
    *,
    arxiv_id: str | None = None,
    arxiv_version: str | None = None,
    doi: str | None = None,
    canonical_link: str | None = None,
    title: str | None = None,
    title_fingerprint: str | None = None,
    primary_outbound_url: str | None = None,
    author: str | None = None,
) -> None:
    """Persist normalized duplicate-detection identity keys without clobbering existing values."""
    parsed_arxiv = parse_arxiv_id(arxiv_id) if arxiv_id else None
    norm_arxiv_id = parsed_arxiv[0] if parsed_arxiv else None
    norm_arxiv_ver = (parsed_arxiv[1] if parsed_arxiv and parsed_arxiv[1] else arxiv_version) if norm_arxiv_id else None
    norm_doi = normalize_doi(doi) if doi else None
    source_links.record_source_identifiers(
        connection,
        item_id,
        arxiv_id=norm_arxiv_id,
        arxiv_version=norm_arxiv_ver,
        doi=norm_doi,
    )
    norm_canonical = _safe_canonical(canonical_link)
    norm_outbound = _safe_canonical(primary_outbound_url)
    norm_fp = title_fingerprint if title_fingerprint else source_extraction.normalize_title_fingerprint(title)
    norm_author = (" ".join(author.split())[:200] or None) if isinstance(author, str) else None
    if not any((norm_canonical, norm_fp, norm_outbound, norm_author)):
        return
    if version_id is not None:
        connection.execute(
            "UPDATE source_versions SET "
            "canonical_link = COALESCE(canonical_link, ?), "
            "title_fingerprint = COALESCE(title_fingerprint, ?), "
            "primary_outbound_url = COALESCE(primary_outbound_url, ?), "
            "author = COALESCE(author, ?) "
            "WHERE id = ?",
            (norm_canonical, norm_fp, norm_outbound, norm_author, version_id),
        )
    connection.execute(
        "UPDATE source_items SET "
        "canonical_link = COALESCE(canonical_link, ?), "
        "title_fingerprint = COALESCE(title_fingerprint, ?), "
        "primary_outbound_url = COALESCE(primary_outbound_url, ?), "
        "author = COALESCE(author, ?) "
        "WHERE id = ?",
        (norm_canonical, norm_fp, norm_outbound, norm_author, item_id),
    )


def has_owner_state(connection, item_id: int) -> list[str]:
    """Return reasons why item_id has owner state that must never be silently overwritten."""
    reasons: list[str] = []
    if connection.execute(
        "SELECT 1 FROM captures WHERE item_id = ? AND trim(note) <> '' LIMIT 1",
        (item_id,),
    ).fetchone() or connection.execute(
        "SELECT 1 FROM pasted_posts WHERE post_id = ? OR article_id = ? LIMIT 1",
        (item_id, item_id),
    ).fetchone():
        reasons.append("personal_note")
    if connection.execute(
        "SELECT 1 FROM rating_corrections WHERE item_id = ? LIMIT 1",
        (item_id,),
    ).fetchone():
        reasons.append("rating_correction")
    if connection.execute(
        "SELECT 1 FROM topic_choices WHERE item_id = ? LIMIT 1",
        (item_id,),
    ).fetchone():
        reasons.append("topic_choice")
    if connection.execute(
        "SELECT 1 FROM proposals p "
        "JOIN analyses a ON a.id = p.analysis_id "
        "JOIN source_versions v ON v.id = a.version_id "
        "WHERE v.item_id = ? AND p.status IN ('accept', 'correct') LIMIT 1",
        (item_id,),
    ).fetchone() or connection.execute(
        "SELECT 1 FROM page_versions pv "
        "JOIN json_each(pv.citations) c "
        "JOIN source_versions v ON v.id = json_extract(c.value, '$.version') "
        "WHERE v.item_id = ? LIMIT 1",
        (item_id,),
    ).fetchone():
        reasons.append("reviewed_wiki_citation")
    return reasons


def is_analyzed(connection, item_id: int) -> bool:
    """Return True if item_id has at least one committed analysis."""
    return connection.execute(
        "SELECT 1 FROM analyses a "
        "JOIN source_versions v ON v.id = a.version_id "
        "WHERE v.item_id = ? LIMIT 1",
        (item_id,),
    ).fetchone() is not None


def assert_no_active_lease(connection, item_id: int, *, now: str, exempt_item_id: int | None = None) -> None:
    """Reject merge or split while item_id holds a live running worker lease."""
    if exempt_item_id is not None and item_id == exempt_item_id:
        return
    row = connection.execute(
        "SELECT status, lease_until FROM jobs WHERE item_id = ?",
        (item_id,),
    ).fetchone()
    if row and row[0] == "running" and row[1] and row[1] > now:
        raise ValueError(
            "Cannot merge or split while a source item has an active running worker lease. "
            "Try again after the active attempt finishes."
        )


def _load_snapshot(connection, item_id: int) -> _ItemSnapshot | None:
    row = connection.execute(
        "SELECT i.id, i.canonical_url, i.original_url, i.status, i.arxiv_id, i.doi, "
        "i.canonical_link, i.title_fingerprint, i.primary_outbound_url, i.author, "
        "COALESCE((SELECT v.title FROM source_versions v WHERE v.item_id = i.id ORDER BY v.id DESC LIMIT 1), "
        "(SELECT d.title FROM discoveries d WHERE d.item_id = i.id ORDER BY d.id LIMIT 1), i.original_url), "
        "(SELECT a.primary_source_json FROM analyses a JOIN source_versions v ON v.id = a.version_id "
        "WHERE v.item_id = i.id AND a.primary_source_json IS NOT NULL ORDER BY a.id DESC LIMIT 1), "
        "EXISTS(SELECT 1 FROM discoveries d JOIN discovery_sources ds ON ds.id = d.source_id "
        "WHERE d.item_id = i.id AND ds.kind = 'arxiv') "
        "FROM source_items i WHERE i.id = ?",
        (item_id,),
    ).fetchone()
    if not row:
        return None
    ps_url = None
    ps_conf = None
    if row[11]:
        try:
            parsed = json.loads(row[11])
            if isinstance(parsed, dict) and parsed.get("url"):
                ps_url = _safe_canonical(parsed["url"])
                conf = parsed.get("confidence")
                ps_conf = conf if conf in ("high", "medium", "low") else None
        except ValueError:
            pass
    return _ItemSnapshot(
        id=row[0],
        canonical_url=row[1],
        original_url=row[2],
        status=row[3],
        arxiv_id=row[4],
        doi=row[5],
        canonical_link=row[6],
        title_fingerprint=row[7],
        primary_outbound_url=row[8],
        author=row[9],
        title=row[10] or row[2],
        primary_source_url=ps_url,
        primary_source_confidence=ps_conf,
        is_arxiv_discovery=bool(row[12]),
    )


def _pair_key(id_a: int, id_b: int) -> tuple[int, int]:
    return (id_a, id_b) if id_a < id_b else (id_b, id_a)


def _pair_suppressed(connection, id_a: int, id_b: int) -> bool:
    low, high = _pair_key(id_a, id_b)
    if connection.execute(
        "SELECT 1 FROM duplicate_candidates WHERE item_a_id = ? AND item_b_id = ? AND status = 'dismissed'",
        (low, high),
    ).fetchone():
        return True
    if connection.execute(
        "SELECT 1 FROM source_associations WHERE relation IN (?, ?) "
        "AND ((origin_item_id = ? AND target_item_id = ?) OR (origin_item_id = ? AND target_item_id = ?)) "
        "LIMIT 1",
        (source_links.UNDONE_INTERMEDIARY_RELATION, source_links.UNDONE_DUPLICATE_RELATION, id_a, id_b, id_b, id_a),
    ).fetchone():
        return True
    return False


def _active_candidate_ids(connection, item: _ItemSnapshot) -> list[int]:
    active_filter = (
        f"i.id <> ? AND i.status <> 'resolved' "
        f"AND NOT EXISTS (SELECT 1 FROM source_associations sa "
        f"WHERE sa.origin_item_id = i.id AND sa.relation IN {source_links.RELATIONS_SQL})"
    )
    found: set[int] = set()
    exact_clauses: list[str] = []
    exact_params: list[object] = [item.id]
    if item.arxiv_id:
        exact_clauses.append("i.arxiv_id = ?")
        exact_params.append(item.arxiv_id)
    if item.doi:
        exact_clauses.append("i.doi = ?")
        exact_params.append(item.doi)
    url_keys = [u for u in (item.canonical_url, item.canonical_link, item.primary_outbound_url, item.primary_source_url) if u]
    if url_keys:
        marks = ",".join("?" for _ in url_keys)
        exact_clauses.append(
            f"(i.canonical_url IN ({marks}) OR i.canonical_link IN ({marks}) OR i.primary_outbound_url IN ({marks}))"
        )
        exact_params.extend(url_keys * 3)
    if item.title_fingerprint:
        exact_clauses.append("i.title_fingerprint = ?")
        exact_params.append(item.title_fingerprint)
    if exact_clauses:
        rows = connection.execute(
            f"SELECT i.id FROM source_items i WHERE {active_filter} AND ({' OR '.join(exact_clauses)})",
            exact_params,
        ).fetchall()
        found.update(row[0] for row in rows)
    window_rows = connection.execute(
        f"SELECT i.id FROM source_items i WHERE {active_filter} "
        "AND (i.title_fingerprint IS NOT NULL OR i.primary_outbound_url IS NOT NULL OR i.canonical_link IS NOT NULL "
        "OR EXISTS (SELECT 1 FROM analyses a JOIN source_versions v ON v.id = a.version_id "
        "WHERE v.item_id = i.id AND a.primary_source_json IS NOT NULL)) "
        "ORDER BY i.id DESC LIMIT ?",
        (item.id, MAX_CANDIDATE_WINDOW),
    ).fetchall()
    found.update(row[0] for row in window_rows)
    return sorted(found)


def _choose_primary(connection, a: _ItemSnapshot, b: _ItemSnapshot, explicit_primary_id: int | None) -> tuple[int, int]:
    if explicit_primary_id in (a.id, b.id):
        other = b.id if explicit_primary_id == a.id else a.id
        return explicit_primary_id, other
    a_paper = _is_authoritative_paper_url(a.canonical_url)
    b_paper = _is_authoritative_paper_url(b.canonical_url)
    if a_paper != b_paper:
        return (a.id, b.id) if a_paper else (b.id, a.id)
    a_rich = is_analyzed(connection, a.id) or bool(has_owner_state(connection, a.id))
    b_rich = is_analyzed(connection, b.id) or bool(has_owner_state(connection, b.id))
    if a_rich != b_rich:
        return (a.id, b.id) if a_rich else (b.id, a.id)
    return (a.id, b.id) if a.id < b.id else (b.id, a.id)


def _classify_pair(a: _ItemSnapshot, b: _ItemSnapshot) -> tuple[str, str, int | None] | None:
    """Return (confidence, reason, explicit_primary_id) or None."""
    # Deterministic matches
    if a.arxiv_id and b.arxiv_id and a.arxiv_id == b.arxiv_id:
        return ("deterministic", f"Same arXiv paper ID ({a.arxiv_id})", None)
    if a.doi and b.doi and a.doi.lower() == b.doi.lower():
        return ("deterministic", f"Same DOI ({a.doi.lower()})", None)
    if a.canonical_link and b.canonical_link and _safe_same_work(a.canonical_link, b.canonical_link):
        return ("deterministic", f"Same canonical link ({a.canonical_link})", None)
    if a.canonical_link and _safe_same_work(a.canonical_link, b.canonical_url):
        return ("deterministic", f"Canonical link matches source URL ({b.canonical_url})", b.id)
    if b.canonical_link and _safe_same_work(b.canonical_link, a.canonical_url):
        return ("deterministic", f"Canonical link matches source URL ({a.canonical_url})", a.id)
    if a.primary_outbound_url and (
        _safe_same_work(a.primary_outbound_url, b.canonical_url)
        or _safe_same_work(a.primary_outbound_url, b.canonical_link)
    ):
        return ("deterministic", f"Primary source link matches canonical URL ({b.canonical_url})", b.id)
    if b.primary_outbound_url and (
        _safe_same_work(b.primary_outbound_url, a.canonical_url)
        or _safe_same_work(b.primary_outbound_url, a.canonical_link)
    ):
        return ("deterministic", f"Primary source link matches canonical URL ({a.canonical_url})", a.id)

    sim = title_similarity(a.title_fingerprint, b.title_fingerprint)
    pct = round(sim * 100)

    # High-confidence matches
    a_points_to_b = bool(
        a.primary_source_url
        and (
            _safe_same_work(a.primary_source_url, b.canonical_url)
            or _safe_same_work(a.primary_source_url, b.canonical_link)
        )
    )
    b_points_to_a = bool(
        b.primary_source_url
        and (
            _safe_same_work(b.primary_source_url, a.canonical_url)
            or _safe_same_work(b.primary_source_url, a.canonical_link)
        )
    )
    if a.primary_source_url and a_points_to_b:
        if a.primary_source_confidence == "high" or sim >= 0.70:
            return ("high", "Analysis primary-source signal matches library item", b.id)
    if b.primary_source_url and b_points_to_a:
        if b.primary_source_confidence == "high" or sim >= 0.70:
            return ("high", "Analysis primary-source signal matches library item", a.id)

    shared_primary = bool(
        a.primary_outbound_url
        and b.primary_outbound_url
        and _safe_same_work(a.primary_outbound_url, b.primary_outbound_url)
    )
    if sim >= 0.90:
        if authors_match(a.author, b.author):
            return ("high", f"High-confidence title match ({pct}%) with matching author", None)
        if shared_primary:
            return ("high", f"High-confidence title match ({pct}%) with matching primary source link", None)
        if a_points_to_b:
            return ("high", f"High-confidence title match ({pct}%) with analysis primary-source link", b.id)
        if b_points_to_a:
            return ("high", f"High-confidence title match ({pct}%) with analysis primary-source link", a.id)

    # Medium-confidence matches
    if a_points_to_b:
        return ("medium", "Analysis flagged possible duplicate of an existing source item", b.id)
    if b_points_to_a:
        return ("medium", "Analysis flagged possible duplicate of an existing source item", a.id)
    if shared_primary:
        return ("medium", f"Both items cite the same primary source ({a.primary_outbound_url})", None)
    if sim >= 1.0:
        return ("medium", "Matching normalized title without exact identifier match", None)
    if sim >= 0.78 and a.title_fingerprint and b.title_fingerprint:
        if len(_significant_tokens(a.title_fingerprint)) >= 4 and len(_significant_tokens(b.title_fingerprint)) >= 4:
            return ("medium", f"Similar title ({pct}%) without exact identifier match", None)
    return None


def _upsert_pending_candidate(connection, primary_id: int, secondary_id: int, confidence: str, reason: str, now: str) -> int | None:
    low, high = _pair_key(primary_id, secondary_id)
    existing = connection.execute(
        "SELECT id, status, confidence FROM duplicate_candidates WHERE item_a_id = ? AND item_b_id = ?",
        (low, high),
    ).fetchone()
    if existing:
        cand_id, status, old_conf = existing
        if status != "pending":
            return None
        if CONFIDENCE_RANK[confidence] >= CONFIDENCE_RANK[old_conf]:
            connection.execute(
                "UPDATE duplicate_candidates SET primary_item_id = ?, confidence = ?, reason = ? WHERE id = ?",
                (primary_id, confidence, reason[:400], cand_id),
            )
        return cand_id
    return connection.execute(
        "INSERT INTO duplicate_candidates (item_a_id, item_b_id, primary_item_id, confidence, reason, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, 'pending', ?)",
        (low, high, primary_id, confidence, reason[:400], now),
    ).lastrowid


def _topics_for_items(connection, item_ids: tuple[int, ...]) -> set[str]:
    if not item_ids:
        return set()
    marks = ",".join("?" for _ in item_ids)
    return {
        row[0]
        for row in connection.execute(
            f"SELECT DISTINCT topic FROM topic_memberships WHERE item_id IN ({marks})",
            item_ids,
        ).fetchall()
    }


def converge_duplicate(
    connection,
    secondary_id: int,
    primary_id: int,
    *,
    mode: str,
    confidence: str,
    reason: str,
    now: str,
    exempt_item_id: int | None = None,
) -> int:
    """Non-destructively converge secondary_id onto primary_id inside the caller's transaction."""
    if mode not in ("auto", "manual"):
        raise ValueError("Unsupported convergence mode.")
    if confidence not in CONFIDENCE_RANK:
        raise ValueError("Unsupported duplicate confidence.")
    if secondary_id == primary_id:
        raise ValueError("Cannot merge a source item with itself.")
    sec_row = connection.execute("SELECT status FROM source_items WHERE id = ?", (secondary_id,)).fetchone()
    pri_row = connection.execute("SELECT status FROM source_items WHERE id = ?", (primary_id,)).fetchone()
    if not sec_row or not pri_row:
        raise ValueError("Source item not found.")
    assert_no_active_lease(connection, secondary_id, now=now, exempt_item_id=exempt_item_id)
    assert_no_active_lease(connection, primary_id, now=now, exempt_item_id=exempt_item_id)
    prior_item_status = sec_row[0]
    job_row = connection.execute("SELECT status FROM jobs WHERE item_id = ?", (secondary_id,)).fetchone()
    prior_job_status = job_row[0] if job_row else None
    prior_topics = compilation.snapshot(connection, _topics_for_items(connection, (secondary_id, primary_id)))
    resolved_primary = source_links.record_resolution_link(
        connection,
        secondary_id,
        primary_id,
        relation="duplicate_convergence",
        note=reason[:400],
        now=now,
    )
    source_links.finalize_resolved_origin(connection, secondary_id, now=now)
    connection.execute(
        "INSERT INTO duplicate_convergences "
        "(secondary_item_id, primary_item_id, mode, confidence, reason, prior_item_status, prior_job_status, converged_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (secondary_id, resolved_primary, mode, confidence, reason[:400], prior_item_status, prior_job_status, now),
    )
    for target_pair in {
        _pair_key(secondary_id, primary_id),
        _pair_key(secondary_id, resolved_primary),
    }:
        connection.execute(
            "UPDATE duplicate_candidates SET status = 'merged', primary_item_id = ?, decided_at = ? "
            "WHERE item_a_id = ? AND item_b_id = ?",
            (
                resolved_primary if target_pair == _pair_key(secondary_id, resolved_primary) else primary_id,
                now,
                target_pair[0],
                target_pair[1],
            ),
        )
    connection.execute(
        "UPDATE reading_selections SET superseded_at = ? "
        "WHERE superseded_at IS NULL AND id IN ("
        "SELECT selection_id FROM reading_selection_items WHERE item_id = ?)",
        (now, secondary_id),
    )
    compilation.refresh_changed(connection, prior_topics)
    return resolved_primary


def split_duplicate(connection, secondary_id: int, *, now: str) -> int:
    """Undo a duplicate convergence non-destructively and suppress immediate re-convergence."""
    active = source_links.active_origin_relation(connection, secondary_id)
    if not active or active[1] != "duplicate_convergence":
        raise ValueError("This source item is not currently converged as a duplicate.")
    primary_id = active[0]
    assert_no_active_lease(connection, secondary_id, now=now)
    assert_no_active_lease(connection, primary_id, now=now)
    prior_topics = compilation.snapshot(connection, _topics_for_items(connection, (secondary_id, primary_id)))
    conv = connection.execute(
        "SELECT id, prior_item_status, prior_job_status, confidence, reason "
        "FROM duplicate_convergences "
        "WHERE secondary_item_id = ? AND primary_item_id = ? AND reverted_at IS NULL "
        "ORDER BY id DESC LIMIT 1",
        (secondary_id, primary_id),
    ).fetchone()
    connection.execute(
        "UPDATE source_associations SET relation = ? "
        "WHERE origin_item_id = ? AND target_item_id = ? AND relation = 'duplicate_convergence'",
        (source_links.UNDONE_DUPLICATE_RELATION, secondary_id, primary_id),
    )
    prior_item_status = conv[1] if conv else "captured"
    prior_job_status = conv[2] if conv else "waiting"
    confidence = conv[3] if conv else "medium"
    reason = conv[4] if conv else "Split by owner"
    if conv:
        connection.execute("UPDATE duplicate_convergences SET reverted_at = ? WHERE id = ?", (now, conv[0]))
    latest_ver = connection.execute(
        "SELECT id FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
        (secondary_id,),
    ).fetchone()
    if latest_ver and connection.execute(
        "SELECT 1 FROM analyses a JOIN proposals p ON p.analysis_id = a.id WHERE a.version_id = ?",
        (latest_ver[0],),
    ).fetchone():
        item_status, job_status = "proposed", "proposed"
    elif latest_ver:
        item_status, job_status = "waiting_for_inference", "waiting"
    elif prior_item_status == "discovered" and prior_job_status is None:
        item_status, job_status = "discovered", None
    else:
        item_status, job_status = "captured", "waiting"
    connection.execute("UPDATE source_items SET status = ? WHERE id = ?", (item_status, secondary_id))
    if job_status is None:
        has_attempts = connection.execute(
            "SELECT 1 FROM processing_attempts WHERE item_id = ? LIMIT 1", (secondary_id,)
        ).fetchone()
        if not has_attempts:
            connection.execute("DELETE FROM jobs WHERE item_id = ? AND status = 'resolved' AND attempts = 0", (secondary_id,))
        else:
            connection.execute(
                "UPDATE jobs SET status = 'waiting', lease_until = NULL, claim_token = NULL, "
                "last_error = NULL, retry_at = NULL WHERE item_id = ?",
                (secondary_id,),
            )
    else:
        connection.execute(
            "UPDATE jobs SET status = ?, lease_until = NULL, claim_token = NULL, "
            "last_error = NULL, retry_at = NULL WHERE item_id = ?",
            (job_status, secondary_id),
        )
    low, high = _pair_key(secondary_id, primary_id)
    connection.execute(
        "INSERT INTO duplicate_candidates "
        "(item_a_id, item_b_id, primary_item_id, confidence, reason, status, created_at, decided_at) "
        "VALUES (?, ?, ?, ?, ?, 'dismissed', ?, ?) "
        "ON CONFLICT(item_a_id, item_b_id) DO UPDATE SET status = 'dismissed', decided_at = excluded.decided_at",
        (low, high, primary_id, confidence, reason[:400], now, now),
    )
    compilation.refresh_changed(connection, prior_topics)
    return primary_id


def decide_candidate(connection, candidate_id: int, action: str, *, now: str) -> int | None:
    """Apply an owner decision ('merge', 'swap_merge', or 'dismiss') to a pending duplicate candidate."""
    if action not in _VALID_ACTIONS:
        raise ValueError("Choose merge, swap_merge, or dismiss.")
    row = connection.execute(
        "SELECT item_a_id, item_b_id, primary_item_id, confidence, reason, status "
        "FROM duplicate_candidates WHERE id = ?",
        (candidate_id,),
    ).fetchone()
    if not row:
        raise ValueError("Duplicate suggestion not found.")
    item_a, item_b, primary_id, confidence, reason, status = row
    if status != "pending":
        raise ValueError("This duplicate suggestion has already been decided.")
    secondary_id = item_b if primary_id == item_a else item_a
    if action == "dismiss":
        connection.execute(
            "UPDATE duplicate_candidates SET status = 'dismissed', decided_at = ? WHERE id = ?",
            (now, candidate_id),
        )
        return None
    if action == "swap_merge":
        primary_id, secondary_id = secondary_id, primary_id
    return converge_duplicate(
        connection,
        secondary_id,
        primary_id,
        mode="manual",
        confidence=confidence,
        reason=reason,
        now=now,
    )


def evaluate_duplicates(
    connection,
    item_id: int,
    *,
    now: str,
    exempt_item_id: int | None = None,
) -> DuplicateOutcome | None:
    """Match item_id against active library items; auto-converge or record pending candidate."""
    if source_links.is_resolved(connection, item_id):
        return None
    subject = _load_snapshot(connection, item_id)
    if subject is None:
        return None
    best: tuple[int, _ItemSnapshot, str, str, int | None] | None = None
    for other_id in _active_candidate_ids(connection, subject):
        if _pair_suppressed(connection, subject.id, other_id):
            continue
        other = _load_snapshot(connection, other_id)
        if other is None:
            continue
        if subject.is_arxiv_discovery and other.is_arxiv_discovery:
            continue
        match = _classify_pair(subject, other)
        if match is None:
            continue
        conf, reason, explicit_primary = match
        rank = CONFIDENCE_RANK[conf]
        if best is None or rank > best[0] or (rank == best[0] and other.id < best[1].id):
            best = (rank, other, conf, reason, explicit_primary)
    if best is None:
        return None
    _rank, other, confidence, reason, explicit_primary = best
    primary_id, secondary_id = _choose_primary(connection, subject, other, explicit_primary)
    can_auto = (
        confidence in ("deterministic", "high")
        and not has_owner_state(connection, secondary_id)
        and not is_analyzed(connection, secondary_id)
    )
    if can_auto:
        try:
            resolved_primary = converge_duplicate(
                connection,
                secondary_id,
                primary_id,
                mode="auto",
                confidence=confidence,
                reason=reason,
                now=now,
                exempt_item_id=exempt_item_id,
            )
            return DuplicateOutcome(
                outcome="auto_converged_self" if secondary_id == item_id else "auto_converged_other",
                primary_id=resolved_primary,
                secondary_id=secondary_id,
                confidence=confidence,
                reason=reason,
            )
        except ValueError:
            pass
    cand_id = _upsert_pending_candidate(connection, primary_id, secondary_id, confidence, reason, now)
    if cand_id is None:
        return None
    return DuplicateOutcome(
        outcome="pending_candidate",
        primary_id=primary_id,
        secondary_id=secondary_id,
        confidence=confidence,
        reason=reason,
        candidate_id=cand_id,
    )


def _item_display(connection, item_id: int) -> dict:
    row = connection.execute(
        "SELECT i.id, i.original_url, i.status, "
        "COALESCE((SELECT v.title FROM source_versions v WHERE v.item_id = i.id ORDER BY v.id DESC LIMIT 1), "
        "(SELECT d.title FROM discoveries d WHERE d.item_id = i.id ORDER BY d.id LIMIT 1), i.original_url) "
        "FROM source_items i WHERE i.id = ?",
        (item_id,),
    ).fetchone()
    if not row:
        return {"id": item_id, "url": "", "status": "unknown", "title": f"Source item #{item_id}"}
    return {"id": row[0], "url": row[1], "status": row[2], "title": row[3] or f"Source item #{item_id}"}


def _candidate_dict(connection, row) -> dict:
    cand_id, item_a, item_b, primary_id, confidence, reason, status, created_at = row
    secondary_id = item_b if primary_id == item_a else item_a
    primary = _item_display(connection, primary_id)
    secondary = _item_display(connection, secondary_id)
    return {
        "id": cand_id,
        "item_a_id": item_a,
        "item_b_id": item_b,
        "primary_id": primary_id,
        "secondary_id": secondary_id,
        "primary": primary,
        "secondary": secondary,
        "confidence": confidence,
        "reason": reason,
        "status": status,
        "created_at": created_at,
        "secondary_owner_state": has_owner_state(connection, secondary_id),
    }


def pending_for_item(connection, item_id: int) -> list[dict]:
    """Return active pending duplicate suggestions involving item_id."""
    rows = connection.execute(
        "SELECT c.id, c.item_a_id, c.item_b_id, c.primary_item_id, c.confidence, c.reason, c.status, c.created_at "
        "FROM duplicate_candidates c "
        "JOIN source_items ia ON ia.id = c.item_a_id "
        "JOIN source_items ib ON ib.id = c.item_b_id "
        "WHERE c.status = 'pending' AND (c.item_a_id = ? OR c.item_b_id = ?) "
        "AND ia.status <> 'resolved' AND ib.status <> 'resolved' "
        f"AND NOT EXISTS (SELECT 1 FROM source_associations sa WHERE sa.origin_item_id = c.item_a_id AND sa.relation IN {source_links.RELATIONS_SQL}) "
        f"AND NOT EXISTS (SELECT 1 FROM source_associations sa WHERE sa.origin_item_id = c.item_b_id AND sa.relation IN {source_links.RELATIONS_SQL}) "
        "ORDER BY c.id DESC",
        (item_id, item_id),
    ).fetchall()
    return [_candidate_dict(connection, row) for row in rows]


def pending_all(connection, *, limit: int = 20) -> list[dict]:
    """Return pending duplicate suggestions across the library."""
    rows = connection.execute(
        "SELECT c.id, c.item_a_id, c.item_b_id, c.primary_item_id, c.confidence, c.reason, c.status, c.created_at "
        "FROM duplicate_candidates c "
        "JOIN source_items ia ON ia.id = c.item_a_id "
        "JOIN source_items ib ON ib.id = c.item_b_id "
        "WHERE c.status = 'pending' "
        "AND ia.status <> 'resolved' AND ib.status <> 'resolved' "
        f"AND NOT EXISTS (SELECT 1 FROM source_associations sa WHERE sa.origin_item_id = c.item_a_id AND sa.relation IN {source_links.RELATIONS_SQL}) "
        f"AND NOT EXISTS (SELECT 1 FROM source_associations sa WHERE sa.origin_item_id = c.item_b_id AND sa.relation IN {source_links.RELATIONS_SQL}) "
        "ORDER BY CASE c.confidence WHEN 'deterministic' THEN 0 WHEN 'high' THEN 1 ELSE 2 END, c.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [_candidate_dict(connection, row) for row in rows]


def convergence_for_secondary(connection, item_id: int) -> dict | None:
    """Return active duplicate convergence metadata when item_id is converged onto a primary."""
    active = source_links.active_origin_relation(connection, item_id)
    if not active or active[1] != "duplicate_convergence":
        return None
    primary_id = active[0]
    conv = connection.execute(
        "SELECT id, mode, confidence, reason, converged_at FROM duplicate_convergences "
        "WHERE secondary_item_id = ? AND primary_item_id = ? AND reverted_at IS NULL "
        "ORDER BY id DESC LIMIT 1",
        (item_id, primary_id),
    ).fetchone()
    primary = _item_display(connection, primary_id)
    return {
        "secondary_id": item_id,
        "primary_id": primary_id,
        "primary_title": primary["title"],
        "primary_url": f"/items/{primary_id}",
        "mode": conv[1] if conv else "manual",
        "confidence": conv[2] if conv else "medium",
        "reason": conv[3] if conv else "Merged duplicate",
        "converged_at": conv[4] if conv else "",
    }


def converged_origins_for_primary(connection, item_id: int) -> list[dict]:
    """Return items currently converged as duplicates onto item_id."""
    rows = connection.execute(
        "SELECT sa.origin_item_id, sa.note, sa.created_at "
        "FROM source_associations sa "
        "WHERE sa.target_item_id = ? AND sa.relation = 'duplicate_convergence' "
        "ORDER BY sa.id DESC",
        (item_id,),
    ).fetchall()
    result = []
    for sec_id, note, created_at in rows:
        sec = _item_display(connection, sec_id)
        result.append({
            "secondary_id": sec_id,
            "title": sec["title"],
            "original_url": sec["url"],
            "reason": note or "Merged duplicate",
            "converged_at": created_at,
        })
    return result


def match_post(path: str) -> tuple[str, int] | None:
    """Match POST routes owned by the duplicates workflow."""
    m = _DECIDE_POST_RE.fullmatch(path)
    if m:
        return ("decide", int(m[1]))
    m = _SPLIT_POST_RE.fullmatch(path)
    if m:
        return ("split", int(m[1]))
    return None


def handle_post(connection, route: tuple[str, int], fields: dict, *, now: str | None = None) -> str:
    """Validate and execute a duplicate POST action inside the caller's write transaction."""
    kind, target_id = route
    now_iso = now or datetime.now(timezone.utc).isoformat()
    if any(len(values) != 1 for values in fields.values()):
        raise ValueError("Submit each duplicate action field once.")
    if kind == "decide":
        if set(fields) - {"action", "return_to"}:
            raise ValueError("Unknown duplicate action field.")
        action = fields.get("action", [""])[0].strip()
        return_to = _safe_return_to(fields.get("return_to", ["/review"])[0], default="/review")
        resolved_primary = decide_candidate(connection, target_id, action, now=now_iso)
        if action in ("merge", "swap_merge") and resolved_primary is not None:
            return f"/items/{resolved_primary}"
        return return_to
    if set(fields) - {"return_to"}:
        raise ValueError("Split accepts only an optional return_to field.")
    return_to = _safe_return_to(fields.get("return_to", [f"/items/{target_id}"])[0], default=f"/items/{target_id}")
    split_duplicate(connection, target_id, now=now_iso)
    return return_to


def _render_candidate_card(cand: dict, *, return_to: str, current_item_id: int | None = None) -> str:
    cand_id = cand["id"]
    pri = cand["primary"]
    sec = cand["secondary"]
    owner_note = ""
    if cand["secondary_owner_state"]:
        owner_note = (
            '<p class="dup-meta">Owner state preserved: this item has '
            f'{_esc(", ".join(r.replace("_", " ") for r in cand["secondary_owner_state"]))}; '
            "merging keeps all notes, captures, and history accessible on the primary item.</p>"
        )
    heading = (
        "Possible duplicate source item"
        if current_item_id is not None
        else f"Duplicate suggestion · {cand['confidence'].capitalize()}"
    )
    ret_input = f'<input type="hidden" name="return_to" value="{_esc(return_to)}">'
    return (
        f'<article class="dup-card" data-duplicate-candidate="{cand_id}">'
        f'<div class="dup-head"><span class="pill blocked">{_esc(cand["confidence"].capitalize())}</span>'
        f'<strong>{_esc(heading)}</strong></div>'
        f'<p class="dup-reason">{_esc(cand["reason"])}</p>'
        f'<p class="dup-pair">Primary: <a href="/items/{pri["id"]}">#{pri["id"]} {_esc(pri["title"])}</a><br>'
        f'Duplicate: <a href="/items/{sec["id"]}">#{sec["id"]} {_esc(sec["title"])}</a></p>'
        f'{owner_note}'
        '<div class="dup-actions">'
        f'<form class="dup-inline-form" method="post" action="/duplicates/{cand_id}/decide">'
        f'{ret_input}<input type="hidden" name="action" value="merge">'
        '<button type="submit" class="btn primary sm">Merge into primary</button></form>'
        f'<form class="dup-inline-form" method="post" action="/duplicates/{cand_id}/decide">'
        f'{ret_input}<input type="hidden" name="action" value="swap_merge">'
        '<button type="submit" class="btn sm">Swap primary &amp; merge</button></form>'
        f'<form class="dup-inline-form" method="post" action="/duplicates/{cand_id}/decide">'
        f'{ret_input}<input type="hidden" name="action" value="dismiss">'
        '<button type="submit" class="btn ghost sm">Keep both separate</button></form>'
        '</div></article>'
    )


def render_item_banners(connection, item_id: int) -> str:
    """Render pending duplicate suggestion banners and converged-duplicate notices for an item page."""
    parts = []
    return_to = f"/items/{item_id}"
    for cand in pending_for_item(connection, item_id):
        parts.append(
            '<section class="dup-banner" aria-label="Possible duplicate source item">'
            + _render_candidate_card(cand, return_to=return_to, current_item_id=item_id)
            + "</section>"
        )
    converged = converged_origins_for_primary(connection, item_id)
    if converged:
        rows = []
        for entry in converged:
            sec_id = entry["secondary_id"]
            rows.append(
                f'<div class="dup-converged-row" data-converged-secondary="{sec_id}">'
                f'<span>Converged with <a href="/items/{sec_id}">#{sec_id} {_esc(entry["title"])}</a> '
                f'· {_esc(entry["reason"])}</span>'
                f'<form class="dup-inline-form" method="post" action="/items/{sec_id}/split">'
                f'<input type="hidden" name="return_to" value="{_esc(return_to)}">'
                '<button type="submit" class="btn sm">Undo / Split</button></form></div>'
            )
        parts.append(
            '<section class="dup-banner dup-converged-list" aria-label="Converged duplicates">'
            + "".join(rows)
            + "</section>"
        )
    return "".join(parts)


def render_pending_section(connection, *, return_to: str, heading: str = "Duplicate suggestions") -> str:
    """Render a section listing pending duplicate suggestions for Needs Fix or Review views."""
    pending = pending_all(connection)
    if not pending:
        return ""
    cards = "".join(_render_candidate_card(cand, return_to=return_to) for cand in pending)
    return (
        f'<section class="dup-section" aria-label="{_esc(heading)}">'
        f'<h2>{_esc(heading)} ({len(pending)})</h2>'
        f'<div class="dup-grid">{cards}</div></section>'
    )

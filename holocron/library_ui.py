"""R3-A Wiki Prism Library view (/library and /search).

Features:
- Collapsible left Domain -> Topic folder tree (desktop) derived deterministically
  on-device from active Priorities via ``domain_grouping`` (flat topic fallback
  when zero active priorities exist).
- Mobile collapsible folder selector (<= 820px) and compact card rows with zero
  horizontal overflow.
- SQL-side LIMIT/OFFSET paginated, sortable, URL-persisted table linking titles
  directly to ``/items/<id>``.
- Full preservation of scope search (all / sources / pages / passages), private
  note exclusion, and #84 live-region markers.
"""
from __future__ import annotations

import html
import json
from typing import Any
from urllib.parse import urlencode

from . import domain_grouping, learning, retrieval, source_links
from .pagination import PAGE_SIZE, page_number
from .workspace_queries import ANALYSIS_FAILURE_SQL, BLOCKED_SQL, extract_host, matching_source_ids

SORT_OPTIONS = (
    ("recent", "Recent"),
    ("title", "Title"),
    ("topic", "Topic"),
    ("status", "Status"),
    ("host", "Source"),
    ("rating", "Rating"),
    ("updated", "Updated"),
)
_SORT_KEYS = {key for key, _ in SORT_OPTIONS}
_DEFAULT_DIR = {
    "recent": "desc",
    "title": "asc",
    "topic": "asc",
    "status": "asc",
    "host": "asc",
    "rating": "desc",
    "updated": "desc",
}
_STATUS_FILTERS = (
    ("", "All statuses"),
    ("ready", "Ready"),
    ("working", "Working"),
    ("blocked", "5s fix"),
    ("analysis", "Analysis issue"),
    ("discovered", "Discovered"),
    ("resolved", "Resolved"),
)
_STATUS_KEYS = {key for key, _ in _STATUS_FILTERS if key}
_SCOPE_LABELS = (
    ("all", "All"),
    ("sources", "Sources"),
    ("pages", "Pages"),
    ("passages", "Passages"),
)

_RESOLVED_SQL = (
    "(i.status = 'resolved' OR EXISTS("
    "SELECT 1 FROM source_associations sa WHERE sa.origin_item_id = i.id "
    f"AND sa.relation IN {source_links.RELATIONS_SQL}))"
)
_READY_SQL = (
    f"(NOT {_RESOLVED_SQL} AND NOT {BLOCKED_SQL} AND "
    f"NOT ({ANALYSIS_FAILURE_SQL} AND NOT EXISTS(SELECT 1 FROM recovery_drafts rd WHERE rd.item_id = i.id AND rd.active = 1) "
    "AND NOT EXISTS(SELECT 1 FROM social_post_contexts spc WHERE spc.item_id = i.id AND spc.resolution_state = 'needs_selection')) "
    "AND (i.status = 'proposed' OR j.status = 'proposed'))"
)
_DISCOVERED_SQL = "(NOT " + _RESOLVED_SQL + " AND i.status = 'discovered' AND j.status IS NULL)"
_STATUS_EXPR = (
    f"CASE "
    f"WHEN {_RESOLVED_SQL} THEN 'resolved' "
    f"WHEN ({ANALYSIS_FAILURE_SQL} AND NOT EXISTS(SELECT 1 FROM recovery_drafts rd WHERE rd.item_id = i.id AND rd.active = 1) "
    f"  AND NOT EXISTS(SELECT 1 FROM social_post_contexts spc WHERE spc.item_id = i.id AND spc.resolution_state = 'needs_selection')) THEN 'analysis' "
    f"WHEN {BLOCKED_SQL} THEN 'blocked' "
    f"WHEN i.status = 'discovered' AND j.status IS NULL THEN 'discovered' "
    f"WHEN i.status = 'proposed' OR j.status = 'proposed' THEN 'ready' "
    f"ELSE 'working' END"
)
_STATUS_RANK_EXPR = (
    f"CASE {_STATUS_EXPR} "
    "WHEN 'blocked' THEN 0 "
    "WHEN 'ready' THEN 1 "
    "WHEN 'working' THEN 2 "
    "WHEN 'analysis' THEN 3 "
    "WHEN 'discovered' THEN 4 "
    "ELSE 5 END"
)
_STATUS_LABELS = {
    "ready": "Ready",
    "working": "Working",
    "blocked": "5s fix",
    "analysis": "Analysis paused",
    "discovered": "Discovered",
    "resolved": "Resolved",
}
_HOST_EXPR = (
    "CASE WHEN i.original_url LIKE 'http://%' OR i.original_url LIKE 'https://%' THEN "
    "LOWER(REPLACE("
    "CASE WHEN instr(substr(i.original_url, instr(i.original_url, '://') + 3), '/') > 0 "
    "THEN substr(substr(i.original_url, instr(i.original_url, '://') + 3), 1, instr(substr(i.original_url, instr(i.original_url, '://') + 3), '/') - 1) "
    "ELSE substr(i.original_url, instr(i.original_url, '://') + 3) END, "
    "'www.', '')) ELSE 'owner text' END"
)
_TOPIC_EXPR = (
    "COALESCE("
    "(SELECT tc.topic FROM topic_choices tc WHERE tc.item_id = i.id), "
    "(SELECT COALESCE(ta.topic, rd.topic, p.topic) "
    " FROM proposals p "
    " JOIN analyses a ON a.id = p.analysis_id "
    " JOIN source_versions sv ON sv.id = a.version_id "
    " LEFT JOIN review_decisions rd ON rd.id = (SELECT id FROM review_decisions WHERE proposal_id = p.id ORDER BY id DESC LIMIT 1) "
    " LEFT JOIN topic_aliases ta ON ta.original = COALESCE(rd.topic, p.topic) "
    " WHERE sv.item_id = i.id ORDER BY p.id DESC LIMIT 1), "
    "(SELECT kp.topic "
    " FROM grouped_pages kp "
    " JOIN page_versions pv ON pv.id = (SELECT id FROM page_versions WHERE page_id = kp.id ORDER BY id DESC LIMIT 1) "
    " JOIN json_each(pv.citations) c "
    " JOIN source_versions sv ON sv.id = json_extract(c.value, '$.version') "
    " WHERE sv.item_id = i.id ORDER BY pv.id DESC LIMIT 1), "
    "'')"
)
_TITLE_EXPR = (
    "COALESCE(lv.title, "
    "(SELECT d.title FROM discoveries d WHERE d.item_id = i.id ORDER BY d.id LIMIT 1), "
    "i.original_url)"
)
_UPDATED_EXPR = "COALESCE(lv.observed_at, i.created_at)"


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _short_date(iso_value: str | None) -> str:
    if not iso_value or not isinstance(iso_value, str):
        return "—"
    return iso_value[:10] if len(iso_value) >= 10 and iso_value[4:5] == "-" and iso_value[7:8] == "-" else iso_value


def _clean_sort(fields: dict[str, list[str]]) -> tuple[str, str]:
    raw_sort = fields.get("sort", ["recent"])[0].strip().lower()
    sort_key = raw_sort if raw_sort in _SORT_KEYS else "recent"
    raw_dir = fields.get("dir", [""])[0].strip().lower()
    if raw_dir not in ("asc", "desc"):
        sort_dir = _DEFAULT_DIR[sort_key]
    else:
        sort_dir = raw_dir
    return sort_key, sort_dir


def _build_href(path: str, params: dict[str, Any], *, keep_default_scope: bool = False) -> str:
    cleaned = {k: str(v) for k, v in params.items() if v is not None and str(v) != ""}
    # Omit defaults to keep URLs clean and readable while preserving recent+asc.
    if not keep_default_scope and cleaned.get("scope") == "all":
        cleaned.pop("scope", None)
    if cleaned.get("sort") == "recent":
        if cleaned.get("dir") != "asc":
            cleaned.pop("sort", None)
            cleaned.pop("dir", None)
    elif cleaned.get("sort") in _DEFAULT_DIR and cleaned.get("dir") == _DEFAULT_DIR[cleaned["sort"]]:
        cleaned.pop("dir", None)
    if cleaned.get("page") == "1":
        cleaned.pop("page", None)
    return path + (("?" + urlencode(cleaned)) if cleaned else "")


def _order_by_sql(sort_key: str, sort_dir: str) -> str:
    direction = "ASC" if sort_dir == "asc" else "DESC"
    if sort_key == "title":
        return f"LOWER({_TITLE_EXPR}) {direction}, i.id DESC"
    if sort_key == "topic":
        return f"CASE WHEN {_TOPIC_EXPR} = '' THEN 1 ELSE 0 END ASC, LOWER({_TOPIC_EXPR}) {direction}, i.id DESC"
    if sort_key == "status":
        return f"{_STATUS_RANK_EXPR} {direction}, i.id DESC"
    if sort_key == "host":
        return f"{_HOST_EXPR} {direction}, i.id DESC"
    if sort_key == "rating":
        return f"CASE WHEN rt.avg_score IS NULL THEN 1 ELSE 0 END ASC, rt.avg_score {direction}, i.id DESC"
    if sort_key == "updated":
        return f"{_UPDATED_EXPR} {direction}, i.id DESC"
    return f"i.id {direction}"


def query_library_page(
    connection,
    *,
    item_ids: list[int] | tuple[int, ...] | None = None,
    status_filter: str = "",
    sort_key: str = "recent",
    sort_dir: str = "desc",
    limit: int = PAGE_SIZE,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """Fetch one SQL-paginated, sorted page of source items and the total count.

    Uses ``json_each(?)`` for large ID sets so filtering any folder stays
    parameterized and SQL-side without slicing all 1,000 rows in Python.
    """
    if item_ids is not None and len(item_ids) == 0:
        return [], 0

    clauses = [
        "NOT EXISTS (SELECT 1 FROM source_associations sa "
        "WHERE sa.origin_item_id = i.id AND sa.relation = 'duplicate_convergence')"
    ]
    params: list[Any] = []
    if item_ids is not None:
        id_list = [int(i) for i in item_ids]
        if len(id_list) <= 500:
            clauses.append("i.id IN (" + ",".join("?" for _ in id_list) + ")")
            params.extend(id_list)
        else:
            clauses.append("i.id IN (SELECT value FROM json_each(?))")
            params.append(json.dumps(id_list))

    where_sql = " WHERE " + " AND ".join(clauses)
    status_where = ""
    if status_filter in _STATUS_KEYS:
        status_where = f" AND ({_STATUS_EXPR}) = ?"
        params.append(status_filter)

    joins = (
        "FROM source_items i "
        "LEFT JOIN jobs j ON j.item_id = i.id "
        "LEFT JOIN ("
        "  SELECT sv.item_id, sv.id AS version_id, sv.title, sv.observed_at, sv.coverage "
        "  FROM source_versions sv "
        "  WHERE sv.id IN (SELECT MAX(id) FROM source_versions GROUP BY item_id)"
        ") lv ON lv.item_id = i.id "
        "LEFT JOIN ("
        "  SELECT item_id, AVG(score) AS avg_score FROM ("
        "    SELECT item_id, dimension, score FROM rating_corrections "
        "    UNION ALL "
        "    SELECT a.item_id, a.dimension, a.score FROM rating_assessments a "
        "    WHERE a.score IS NOT NULL AND NOT EXISTS ("
        "      SELECT 1 FROM rating_corrections c "
        "      WHERE c.item_id = a.item_id AND c.dimension = a.dimension"
        "    )"
        "  ) GROUP BY item_id"
        ") rt ON rt.item_id = i.id "
    )

    total = connection.execute(
        f"SELECT COUNT(*) {joins}{where_sql}{status_where}",
        params,
    ).fetchone()[0]

    order_sql = _order_by_sql(sort_key, sort_dir)
    rows = connection.execute(
        "SELECT i.id, "
        f"{_TITLE_EXPR}, "
        "i.original_url, "
        f"{_STATUS_EXPR}, "
        "j.status, "
        f"{_TOPIC_EXPR}, "
        "lv.coverage, "
        "rt.avg_score, "
        f"{_UPDATED_EXPR}, "
        "j.last_error, "
        "j.blocked_host, "
        "j.blocked_size_limit, "
        f"{ANALYSIS_FAILURE_SQL} "
        f"{joins}{where_sql}{status_where} "
        f"ORDER BY {order_sql} "
        "LIMIT ? OFFSET ?",
        [*params, int(limit), int(offset)],
    ).fetchall()

    items: list[dict[str, Any]] = []
    for (
        item_id,
        title,
        original_url,
        status_key,
        job_status,
        topic_name,
        coverage,
        avg_score,
        updated_at,
        last_error,
        blocked_host,
        blocked_size_limit,
        analysis_failure,
    ) in rows:
        label = _STATUS_LABELS.get(status_key, status_key.capitalize())
        if status_key == "analysis" and job_status == "retry_at":
            label = "Retry scheduled"
        items.append({
            "id": item_id,
            "title": title,
            "original_url": original_url,
            "host": extract_host(original_url),
            "status_key": status_key,
            "status_label": label,
            "topic": (topic_name or "").strip(),
            "coverage": coverage or "",
            "rating": float(avg_score) if avg_score is not None else None,
            "updated_at": updated_at or "",
            "error": last_error or "",
            "blocked_host": blocked_host,
            "blocked_size_limit": blocked_size_limit,
            "analysis_failure": bool(analysis_failure),
            "status": status_key,
            "job": job_status,
        })
    return items, int(total)


def _tree_html(
    path: str,
    grouping: domain_grouping.LibraryGrouping,
    base_params: dict[str, Any],
    *,
    active_domain: str,
    active_topic: str,
) -> str:
    all_active = not active_domain and not active_topic
    all_href = _build_href(path, {**base_params, "domain": "", "topic": "", "page": "1"})
    parts = [
        f'<a class="wl-tree-link{" is-active" if all_active else ""}" '
        f'href="{_esc(all_href)}"{" aria-current=\"true\"" if all_active else ""}>'
        '<span class="wl-tree-label">All items</span>'
        f'<span class="wl-count">{grouping.total_items}</span></a>'
    ]

    if not grouping.has_active_priorities:
        parts.append('<div class="wl-tree-section"><p class="wl-tree-heading">Topics</p>')
        if not grouping.topics:
            parts.append('<p class="wl-tree-empty">No topics yet.</p>')
        for topic in grouping.topics:
            is_act = (not active_domain) and (
                active_topic.casefold() in (topic.slug.casefold(), topic.name.casefold())
            )
            href = _build_href(path, {**base_params, "domain": "", "topic": topic.slug, "page": "1"})
            parts.append(
                f'<a class="wl-tree-link wl-tree-sub{" is-active" if is_act else ""}" '
                f'href="{_esc(href)}" title="{_esc(topic.reason)}"'
                f'{" aria-current=\"true\"" if is_act else ""}>'
                f'<span class="wl-tree-label">{_esc(topic.name)}</span>'
                f'<span class="wl-count">{topic.item_count}</span></a>'
            )
        parts.append(
            '<p class="wl-tree-hint">Add active <a href="/priorities">priorities</a> '
            'to group topics into domains automatically.</p></div>'
        )
        return "".join(parts)

    for domain in grouping.domains:
        d_act = (active_domain.casefold() == domain.slug.casefold()) and not active_topic
        has_active_child = (active_domain.casefold() == domain.slug.casefold()) and bool(active_topic)
        if not active_domain and active_topic:
            has_active_child = any(
                active_topic.casefold() in (t.slug.casefold(), t.name.casefold()) for t in domain.topics
            )
        is_open = d_act or has_active_child or (not domain.is_unassigned) or len(grouping.domains) <= 3
        d_href = _build_href(path, {**base_params, "domain": domain.slug, "topic": "", "page": "1"})
        cls = "wl-domain-group is-unassigned" if domain.is_unassigned else "wl-domain-group"
        mp = domain.matched_priority
        subtitle = (
            f'Priority · {_esc(mp.kind.capitalize())}'
            if mp is not None
            else "No matching priority"
        )
        parts.append(
            f'<details class="{cls}" data-details-key="domain:{_esc(domain.slug)}"{" open" if is_open else ""}>'
            f'<summary class="wl-domain-summary" title="{_esc(domain.reason)}">'
            f'<span class="wl-domain-name">{_esc(domain.label)}</span>'
            f'<span class="wl-count">{domain.item_count}</span>'
            '</summary>'
            '<div class="wl-domain-body">'
            f'<a class="wl-tree-link wl-domain-all{" is-active" if d_act else ""}" '
            f'href="{_esc(d_href)}" title="{_esc(domain.reason)}"'
            f'{" aria-current=\"true\"" if d_act else ""}>'
            f'<span class="wl-tree-label">All in domain</span>'
            f'<span class="wl-domain-sub">{subtitle}</span></a>'
        )
        for topic in domain.topics:
            t_act = (
                active_topic.casefold() in (topic.slug.casefold(), topic.name.casefold())
                and (not active_domain or active_domain.casefold() == domain.slug.casefold())
            )
            t_href = _build_href(
                path,
                {**base_params, "domain": domain.slug, "topic": topic.slug, "page": "1"},
            )
            parts.append(
                f'<a class="wl-tree-link wl-tree-sub{" is-active" if t_act else ""}" '
                f'href="{_esc(t_href)}" title="{_esc(topic.reason)}"'
                f'{" aria-current=\"true\"" if t_act else ""}>'
                f'<span class="wl-tree-label">{_esc(topic.name)}</span>'
                f'<span class="wl-count">{topic.item_count}</span></a>'
            )
        parts.append("</div></details>")
    return "".join(parts)


def _scope_nav(path: str, base_params: dict[str, Any], scope: str) -> str:
    links = []
    for value, label in _SCOPE_LABELS:
        href = _build_href(path, {**base_params, "scope": value, "page": "1"}, keep_default_scope=True)
        is_act = value == scope
        cls = "btn sm primary" if is_act else "btn sm ghost"
        active_attr = ' aria-current="true"' if is_act else ""
        links.append(f'<a class="{cls}" href="{_esc(href)}"{active_attr}>{label}</a>')
    return '<nav class="wl-scopes scope-filters" aria-label="Library search scope">' + "".join(links) + "</nav>"


def _sort_header(
    path: str,
    base_params: dict[str, Any],
    col_key: str,
    label: str,
    active_sort: str,
    active_dir: str,
    extra_cls: str = "",
) -> str:
    is_active = col_key == active_sort
    if is_active:
        next_dir = "desc" if active_dir == "asc" else "asc"
        aria_sort = "ascending" if active_dir == "asc" else "descending"
        arrow = " ↑" if active_dir == "asc" else " ↓"
    else:
        next_dir = _DEFAULT_DIR[col_key]
        aria_sort = "none"
        arrow = ""
    href = _build_href(path, {**base_params, "sort": col_key, "dir": next_dir, "page": "1"})
    th_cls = f' class="{_esc(extra_cls)}"' if extra_cls else ""
    a_cls = "wl-sort-link is-active" if is_active else "wl-sort-link"
    return (
        f'<th scope="col" aria-sort="{aria_sort}"{th_cls}>'
        f'<a class="{a_cls}" href="{_esc(href)}">{_esc(label)}{arrow}</a></th>'
    )


def _items_table(
    path: str,
    base_params: dict[str, Any],
    items: list[dict[str, Any]],
    sort_key: str,
    sort_dir: str,
    grouping: domain_grouping.LibraryGrouping,
    *,
    query: str,
    scope: str,
) -> str:
    if not items:
        if query:
            clear_sources = _build_href(
                path,
                {**base_params, "q": "", "page": "1", "scope": "sources" if scope == "sources" else "all"},
            )
            return (
                '<div class="empty"><h3>No matching source items.</h3>'
                '<p>No retained source items matched your query.</p>'
                f'<a href="{_esc(clear_sources)}">Show all sources</a></div>'
            )
        return (
            '<div class="empty"><h3>No source items in this view.</h3>'
            '<p>Try another folder or filter, or capture a new link above.</p></div>'
        )

    rows_html = []
    for item in items:
        iid = item["id"]
        topic_name = item["topic"]
        if topic_name:
            t_slug = domain_grouping.slugify(topic_name)
            matched_topic = grouping.find_topic(topic_name)
            t_domain = matched_topic.domain_slug if matched_topic else ""
            if matched_topic:
                t_slug = matched_topic.slug
            t_href = _build_href(path, {**base_params, "domain": t_domain, "topic": t_slug, "page": "1"})
            topic_cell = f'<a class="wl-topic-chip" href="{_esc(t_href)}">{_esc(topic_name)}</a>'
        else:
            topic_cell = '<span class="wl-muted">—</span>'

        status_key = item["status_key"]
        status_cell = (
            f'<span class="pill {_esc(status_key)}">'
            f'<span class="dot {_esc(status_key)}" aria-hidden="true"></span>'
            f'{_esc(item["status_label"])}</span>'
        )
        rating_cell = f'{item["rating"]:.1f}' if item["rating"] is not None else "—"
        updated_cell = _short_date(item["updated_at"])
        host_cell = item["host"] or "—"

        rows_html.append(
            f'<tr class="wl-row wl-row-{_esc(status_key)}" data-item-id="{iid}">'
            '<td class="wl-cell-title" data-label="Title">'
            f'<a class="wl-title-link" href="/items/{iid}">{_esc(item["title"])}</a>'
            '</td>'
            f'<td class="wl-cell-topic" data-label="Topic">{topic_cell}</td>'
            f'<td class="wl-cell-status" data-label="Status">{status_cell}</td>'
            f'<td class="wl-cell-host" data-label="Source">{_esc(host_cell)}</td>'
            f'<td class="wl-cell-rating wl-num" data-label="Rating">{rating_cell}</td>'
            f'<td class="wl-cell-updated wl-num" data-label="Updated">{_esc(updated_cell)}</td>'
            '</tr>'
        )

    thead = (
        "<thead><tr>"
        + _sort_header(path, base_params, "title", "Title", sort_key, sort_dir, "wl-col-title")
        + _sort_header(path, base_params, "topic", "Topic", sort_key, sort_dir, "wl-col-topic")
        + _sort_header(path, base_params, "status", "Status", sort_key, sort_dir, "wl-col-status")
        + _sort_header(path, base_params, "host", "Source", sort_key, sort_dir, "wl-col-host")
        + _sort_header(path, base_params, "rating", "Rating", sort_key, sort_dir, "wl-col-rating wl-num")
        + _sort_header(path, base_params, "updated", "Updated", sort_key, sort_dir, "wl-col-updated wl-num")
        + "</tr></thead>"
    )
    return (
        '<div class="wl-table-wrap">'
        '<table class="wl-table" aria-label="Library source items">'
        f'{thead}<tbody>{"".join(rows_html)}</tbody></table></div>'
    )


def _pager_html(
    path: str,
    params: dict[str, Any],
    current_page: int,
    total_items: int,
    has_next: bool,
    *,
    show_range: bool,
) -> str:
    total_pages = max(1, (total_items + PAGE_SIZE - 1) // PAGE_SIZE) if show_range else None
    links = []
    if current_page > 1:
        prev_href = _build_href(path, {**params, "page": str(current_page - 1)}, keep_default_scope=(params.get("scope") == "all" and "scope" in params))
        links.append(f'<a class="btn sm" rel="prev" href="{_esc(prev_href)}">← Previous page</a>')
    if has_next:
        next_href = _build_href(path, {**params, "page": str(current_page + 1)}, keep_default_scope=(params.get("scope") == "all" and "scope" in params))
        links.append(f'<a class="btn sm" rel="next" href="{_esc(next_href)}">Next page →</a>')

    if show_range and total_items > 0:
        start_idx = (current_page - 1) * PAGE_SIZE + 1
        end_idx = min(total_items, current_page * PAGE_SIZE)
        meta = f'Showing <span class="wl-num">{start_idx:,}–{end_idx:,}</span> of <span class="wl-num">{total_items:,}</span> · Page <span class="wl-num">{current_page}</span> of <span class="wl-num">{total_pages}</span>'
    elif total_items > 0:
        meta = f'Page <span class="wl-num">{current_page}</span>'
    else:
        meta = ""

    if not links and not meta:
        return ""
    return (
        '<div class="wl-pager pager">'
        f'<span class="wl-pager-meta">{meta}</span>'
        f'<nav aria-label="List pages">{"".join(links)}</nav>'
        '</div>'
    )


def _passage_cards(passages: list[dict[str, Any]], query: str = "") -> str:
    if not passages:
        if query:
            return (
                '<div class="empty"><h3>No matching retained passages.</h3>'
                '<p>No retained passages matched your query. Try another phrase or browse all passages.</p>'
                '<a href="/library?scope=passages">Browse retained passages</a></div>'
            )
        return (
            '<div class="empty"><h3>No retained passages yet.</h3>'
            '<p>Acquire a source item to retain passages and search within source text.</p></div>'
        )
    cards = []
    for hit in passages:
        raw = hit["text"]
        excerpt = raw[:280]
        prefix = "…" if hit.get("truncated_start") else ""
        if "truncated_end" in hit:
            suffix = "…" if len(raw) > 280 or hit["truncated_end"] else ""
        else:
            suffix = "…" if hit.get("truncated") or len(raw) > 280 else ""
        coverage = hit.get("coverage") or "unknown"
        cards.append(
            '<article class="library-card">'
            '<p class="eyebrow">RETAINED PASSAGE</p>'
            f'<h3><a href="{_esc(hit["href"])}">{_esc(hit["title"])}</a></h3>'
            f'<p>{prefix}{_esc(excerpt)}{suffix}</p>'
            f'<p class="meta">Coverage: {_esc(coverage)}</p>'
            '</article>'
        )
    return '<div class="library-grid">' + "".join(cards) + "</div>"


def _page_cards(pages: list[dict[str, Any]], topic_url_fn) -> str:
    if not pages:
        return (
            '<div class="empty"><h3>No published knowledge pages yet.</h3>'
            '<p>Accept or correct a source-backed proposal to create a knowledge page.</p>'
            '<a href="/review">Review proposals →</a></div>'
        )
    cards = []
    for page_record in pages:
        version_link = (
            f' · <a href="/pages/{page_record["id"]}/versions/{page_record["version_id"]}">'
            f'Version #{page_record["version_id"]}</a>'
        )
        cards.append(
            '<article class="library-card"><p class="eyebrow">REVIEWED KNOWLEDGE</p>'
            f'<h3><a href="/pages/{page_record["id"]}">{_esc(page_record["title"])}</a></h3>'
            f'<p>{_esc(page_record["body"][:280])}{"…" if len(page_record["body"]) > 280 else ""}</p>'
            f'<p class="meta">Updated {_esc(page_record["at"])} · {len(page_record["citations"])} citations{version_link}</p>'
            f'<a href="{_esc(topic_url_fn(page_record["topic"]))}">Open topic index →</a> '
            + learning.link(learning.Subject("topic", None, page_record["topic"]), "Track learning")
            + "</article>"
        )
    return '<div class="library-grid">' + "".join(cards) + "</div>"


def _query_pages(
    connection,
    *,
    query: str = "",
    topics: set[str] | None = None,
    limit: int = PAGE_SIZE,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """Filter, count, and paginate published knowledge pages entirely in SQLite."""
    if topics is not None and not topics:
        return [], 0
    ctes = [
        "current_pages AS ("
        "  SELECT p.id, p.topic, p.title, pv.id AS version_id, pv.body, pv.citations, pv.created_at "
        "  FROM grouped_pages p "
        "  JOIN page_versions pv ON pv.id = ("
        "    SELECT id FROM page_versions WHERE page_id = p.id ORDER BY id DESC LIMIT 1"
        "  )"
        ")"
    ]
    clauses: list[str] = []
    params: list[Any] = []
    if query:
        connection.create_function("casefold", 1, lambda value: (value or "").casefold(), deterministic=True)
        ctes.append(
            "page_sources(page_id, version_id) AS ("
            "  SELECT pv.page_id, a.version_id FROM page_versions pv "
            "  JOIN proposals pr ON pr.id = pv.proposal_id "
            "  JOIN analyses a ON a.id = pr.analysis_id "
            "  UNION "
            "  SELECT p.id, json_extract(c.value, '$.version') FROM current_pages p, json_each(p.citations) c"
            ")"
        )
        terms = [
            "p.topic",
            "p.title",
            "p.body",
            "(SELECT group_concat(v.title, char(10)) FROM page_sources ps "
            "JOIN source_versions v ON v.id = ps.version_id WHERE ps.page_id = p.id)",
        ]
        clauses.append("(" + " OR ".join(f"instr(casefold({t}), ?) > 0" for t in terms) + ")")
        params.extend([query.casefold()] * len(terms))
    if topics is not None:
        topic_list = sorted(topics)
        if len(topic_list) <= 500:
            clauses.append("p.topic IN (" + ",".join("?" for _ in topic_list) + ")")
            params.extend(topic_list)
        else:
            clauses.append("p.topic IN (SELECT value FROM json_each(?))")
            params.append(json.dumps(topic_list))
    with_sql = "WITH " + ", ".join(ctes) + " "
    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    total = int(
        connection.execute(f"{with_sql}SELECT COUNT(*) FROM current_pages p{where_sql}", params).fetchone()[0]
    )
    rows = connection.execute(
        f"{with_sql}SELECT p.id, p.version_id, p.topic, p.title, p.body, p.citations, p.created_at "
        f"FROM current_pages p{where_sql} ORDER BY p.topic, p.id LIMIT ? OFFSET ?",
        [*params, int(limit), int(offset)],
    ).fetchall()
    return [
        dict(
            id=pid,
            version_id=vid,
            topic=topic,
            title=title,
            body=body,
            citations=json.loads(citations),
            at=at,
        )
        for pid, vid, topic, title, body, citations, at in rows
    ], total


def _query_passages(
    connection,
    *,
    query: str = "",
    item_ids: set[int] | None = None,
    limit: int = PAGE_SIZE,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """Filter, count, and paginate retained passages entirely in SQLite."""
    if item_ids is not None and not item_ids:
        return [], 0
    clauses: list[str] = []
    params: list[Any] = []
    if query:
        connection.create_function("casefold", 1, lambda value: (value or "").casefold(), deterministic=True)
        clauses.append("instr(casefold(p.text), ?) > 0")
        params.append(query.casefold())
    if item_ids is not None:
        id_list = sorted(int(i) for i in item_ids)
        if len(id_list) <= 500:
            clauses.append("v.item_id IN (" + ",".join("?" for _ in id_list) + ")")
            params.extend(id_list)
        else:
            clauses.append("v.item_id IN (SELECT value FROM json_each(?))")
            params.append(json.dumps(id_list))
    from_sql = "FROM passages p JOIN source_versions v ON v.id = p.version_id"
    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    total = int(
        connection.execute(f"SELECT COUNT(*) {from_sql}{where_sql}", params).fetchone()[0]
    )
    rows = connection.execute(
        f"SELECT p.id, v.id, v.item_id, v.title, v.coverage, p.text "
        f"{from_sql}{where_sql} ORDER BY p.id DESC LIMIT ? OFFSET ?",
        [*params, int(limit), int(offset)],
    ).fetchall()
    return [retrieval._passage(row, query, 600) for row in rows], total


def render_library(connection, path: str, fields: dict[str, list[str]], *, topic_url_fn) -> tuple[str, str]:
    """Render the Wiki Prism /library or /search page."""
    current_page = page_number(fields)
    query = fields.get("q", [""])[0].strip()
    scope = fields.get("scope", ["all"])[0].strip().lower()
    if scope not in retrieval.SCOPES:
        scope = "all"
    status_filter = fields.get("status", [""])[0].strip().lower()
    if status_filter not in _STATUS_KEYS:
        status_filter = ""
    sort_key, sort_dir = _clean_sort(fields)
    raw_domain = fields.get("domain", [""])[0].strip()
    raw_topic = fields.get("topic", [""])[0].strip()

    query_too_long = len(query) > retrieval.MAX_QUERY
    safe_query = "" if query_too_long else query
    want_sources = scope in ("all", "sources")
    want_pages = scope in ("all", "pages")
    want_passages = (scope == "passages") or (scope == "all" and bool(safe_query))
    start = (current_page - 1) * PAGE_SIZE

    grouping = domain_grouping.build_grouping(connection)

    unknown_folder = False
    selected_domain = None
    selected_topic = None
    if raw_domain:
        if grouping.has_active_priorities:
            selected_domain = grouping.find_domain(raw_domain)
            if selected_domain is None:
                unknown_folder = True
        else:
            unknown_folder = True
    if raw_topic and not unknown_folder:
        selected_topic = grouping.find_topic(
            raw_topic,
            domain_slug=selected_domain.slug if selected_domain else "",
        )
        if selected_topic is None:
            # Never silently widen an invalid topic to the entire parent domain.
            unknown_folder = True
        elif selected_domain is None and grouping.has_active_priorities:
            selected_domain = grouping.find_domain(selected_topic.domain_slug)

    active_domain_slug = selected_domain.slug if selected_domain else ""
    active_topic_slug = selected_topic.slug if selected_topic else ""

    # Determine folder-scoped item IDs and topic names (None = all non-converged items).
    folder_ids: set[int] | None = None
    folder_topics: set[str] | None = None
    if unknown_folder:
        folder_ids = set()
        folder_topics = set()
    elif selected_topic is not None:
        folder_ids = set(selected_topic.item_ids)
        folder_topics = {selected_topic.name} if not selected_topic.is_untopiced else set()
    elif selected_domain is not None:
        folder_ids = set(selected_domain.item_ids)
        folder_topics = {t.name for t in selected_domain.topics if not t.is_untopiced}

    # SQL-filtered & SQL-paginated retrieval across sources, pages, and passages.
    effective_ids: list[int] | tuple[int, ...] | None
    if query_too_long or unknown_folder:
        effective_ids = []
    elif safe_query and want_sources:
        raw_matches = matching_source_ids(connection, safe_query)
        effective_ids = [iid for iid in raw_matches if iid in folder_ids] if folder_ids is not None else raw_matches
    elif folder_ids is not None:
        effective_ids = sorted(folder_ids)
    else:
        effective_ids = None

    items: list[dict[str, Any]] = []
    source_total = 0
    has_more_sources = False
    if want_sources and not query_too_long:
        items, source_total = query_library_page(
            connection,
            item_ids=effective_ids,
            status_filter=status_filter,
            sort_key=sort_key,
            sort_dir=sort_dir,
            limit=PAGE_SIZE,
            offset=start,
        )
        has_more_sources = (start + len(items)) < source_total

    pages: list[dict[str, Any]] = []
    pages_total = 0
    has_more_pages = False
    if want_pages and not query_too_long:
        pages, pages_total = _query_pages(
            connection,
            query=safe_query,
            topics=folder_topics,
            limit=PAGE_SIZE,
            offset=start,
        )
        has_more_pages = (start + len(pages)) < pages_total

    passages: list[dict[str, Any]] = []
    passages_total = 0
    has_more_passages = False
    if want_passages and not query_too_long:
        passages, passages_total = _query_passages(
            connection,
            query=safe_query,
            item_ids=folder_ids,
            limit=PAGE_SIZE,
            offset=start,
        )
        has_more_passages = (start + len(passages)) < passages_total

    # URL state carried across links and forms.
    state_params: dict[str, Any] = {
        "scope": scope,
        "q": safe_query,
        "status": status_filter,
        "sort": sort_key,
        "dir": sort_dir,
        "domain": active_domain_slug,
        "topic": active_topic_slug,
    }

    # Breadcrumb & active folder explanation (no duplicate domain segments).
    all_crumb = _build_href(path, {**state_params, "domain": "", "topic": "", "page": "1"})
    crumbs = [f'<a href="{_esc(all_crumb)}">Library</a>']
    active_folder_label = "All items"
    active_folder_count = grouping.total_items
    active_reason = ""
    if selected_domain is not None:
        if selected_topic is not None or (raw_topic and unknown_folder):
            d_crumb = _build_href(path, {**state_params, "domain": selected_domain.slug, "topic": "", "page": "1"})
            crumbs.append(f'<a href="{_esc(d_crumb)}">{_esc(selected_domain.label)}</a>')
        else:
            crumbs.append(f'<span aria-current="page">{_esc(selected_domain.label)}</span>')
        active_folder_label = selected_domain.label
        active_folder_count = selected_domain.item_count
        active_reason = selected_domain.reason
    if selected_topic is not None:
        crumbs.append(f'<span aria-current="page">{_esc(selected_topic.name)}</span>')
        active_folder_label = (
            f"{selected_domain.label} / {selected_topic.name}"
            if selected_domain is not None
            else selected_topic.name
        )
        active_folder_count = selected_topic.item_count
        active_reason = selected_topic.reason
    elif unknown_folder:
        missing_label = raw_topic if (raw_topic and (selected_domain is not None or not raw_domain)) else raw_domain
        crumbs.append(f'<span aria-current="page">{_esc(missing_label)}</span>')
        active_folder_label = (
            f"{selected_domain.label} / {missing_label}"
            if selected_domain is not None and raw_topic
            else missing_label
        )
        active_folder_count = 0
        active_reason = ""

    map_params = {}
    if selected_domain is not None and not unknown_folder:
        map_params["domain"] = selected_domain.slug
    if selected_topic is not None:
        map_params["topic"] = selected_topic.slug
    map_href = "/map" + (("?" + urlencode(map_params)) if map_params else "")

    tree_inner = _tree_html(
        path,
        grouping,
        state_params,
        active_domain=active_domain_slug,
        active_topic=active_topic_slug,
    )

    is_filtered = bool(safe_query or status_filter)
    tree_mode_label = "Domains" if grouping.has_active_priorities else "Topics"
    tree_mode_title = ""
    if is_filtered:
        tree_mode_label += " · totals"
        tree_mode_title = ' title="Folder counts show total items in each folder before search or status filters."'

    display_count = source_total if want_sources else (pages_total if want_pages else passages_total)
    if want_sources:
        count_text = "1 item" if display_count == 1 else f"{display_count:,} items"
    elif want_pages:
        count_text = "1 page" if display_count == 1 else f"{display_count:,} pages"
    else:
        count_text = "1 passage" if display_count == 1 else f"{display_count:,} passages"

    reason_html = (
        f'<p class="wl-reason">{_esc(active_reason)}</p>' if active_reason else ""
    )
    hidden_inputs = "".join(
        f'<input type="hidden" name="{_esc(k)}" value="{_esc(v)}">'
        for k, v in (
            ("scope", scope if scope != "all" else ""),
            ("domain", active_domain_slug),
            ("topic", active_topic_slug),
        )
        if v
    )
    status_options = "".join(
        f'<option value="{_esc(val)}"{" selected" if val == status_filter else ""}>{_esc(lbl)}</option>'
        for val, lbl in _STATUS_FILTERS
    )
    sort_options = "".join(
        f'<option value="{_esc(val)}"{" selected" if val == sort_key else ""}>{_esc(lbl)}</option>'
        for val, lbl in SORT_OPTIONS
    )
    dir_options = (
        f'<option value="asc"{" selected" if sort_dir == "asc" else ""}>Asc</option>'
        f'<option value="desc"{" selected" if sort_dir == "desc" else ""}>Desc</option>'
    )
    toolbar_form = (
        '<form method="get" action="/library" class="wl-toolbar-form library-search">'
        f"{hidden_inputs}"
        '<div class="wl-search-group">'
        '<label class="visually-hidden" for="library-query">Topic, source title, retained explanation, claim, or passage</label>'
        f'<input id="library-query" type="search" name="q" value="{_esc(query)}" '
        f'maxlength="{retrieval.MAX_QUERY}" placeholder="Filter library…">'
        '</div>'
        '<div class="wl-control-group">'
        '<label class="visually-hidden" for="wl-status">Status filter</label>'
        f'<select id="wl-status" name="status" aria-label="Status filter">{status_options}</select>'
        '<label class="visually-hidden" for="wl-sort">Sort by</label>'
        f'<select id="wl-sort" name="sort" aria-label="Sort by">{sort_options}</select>'
        '<label class="visually-hidden" for="wl-dir">Sort direction</label>'
        f'<select id="wl-dir" name="dir" aria-label="Sort direction">{dir_options}</select>'
        '<button class="btn primary sm" type="submit">Apply</button>'
        '</div>'
        '</form>'
    )

    notice = (
        f'<p class="warning">Search queries are limited to {retrieval.MAX_QUERY} characters.</p>'
        if query_too_long
        else ""
    )

    sections = []
    if unknown_folder and not query_too_long:
        back_links = []
        if selected_domain is not None:
            domain_reset = _build_href(path, {**state_params, "domain": selected_domain.slug, "topic": "", "page": "1"})
            back_links.append(f'<a href="{_esc(domain_reset)}">View all in {_esc(selected_domain.label)}</a>')
        back_links.append(f'<a href="{_esc(all_crumb)}">Show all items</a>')
        sections.append(
            '<section class="wl-section" aria-label="Folder not found">'
            '<div class="empty"><h3>Folder not found.</h3>'
            f'<p>No matching folder was found for <strong>{_esc(raw_topic or raw_domain)}</strong>.</p>'
            f'<p>{" · ".join(back_links)}</p></div></section>'
        )
    else:
        if want_sources:
            sections.append(
                '<section class="wl-section" aria-label="Source library">'
                + _items_table(
                    path,
                    state_params,
                    items,
                    sort_key,
                    sort_dir,
                    grouping,
                    query=safe_query,
                    scope=scope,
                )
                + "</section>"
            )
        if want_pages:
            clear_pages = "/library?scope=pages" if scope == "pages" else "/library"
            pages_html = (
                _page_cards(pages, topic_url_fn)
                if pages or not safe_query
                else (
                    '<div class="empty"><h3>No matching knowledge pages.</h3>'
                    f'<p>No published pages found. Try a topic, or source title.</p>'
                    f'<a href="{clear_pages}">Show all pages</a></div>'
                )
            )
            sections.append(
                '<section class="wl-section wl-pages-section" aria-label="Knowledge pages">'
                '<h2 class="wl-section-title">Knowledge pages</h2>'
                + pages_html
                + "</section>"
            )
        if want_passages:
            sections.append(
                '<section class="wl-section wl-passages-section" aria-label="Retained passages">'
                '<h2 class="wl-section-title">Retained passages</h2>'
                '<p class="meta">Direct excerpts from retained source versions, including historical revisions.</p>'
                + _passage_cards(passages, safe_query)
                + "</section>"
            )

    pager_total = source_total if want_sources else (pages_total if want_pages else passages_total)
    pager = _pager_html(
        path,
        state_params,
        current_page,
        pager_total,
        has_more_sources or has_more_pages or has_more_passages,
        show_range=want_sources and not unknown_folder,
    )

    body = (
        '<div class="wl-page">'
        '<div class="wl-header">'
        '<div class="wl-header-left">'
        '<p class="eyebrow">SOURCES AND REVIEWED KNOWLEDGE</p>'
        '<h1>Your library</h1>'
        f'<div data-live-region="library-breadcrumb">'
        f'<nav class="wl-breadcrumb" aria-label="Active folder">{" <span class=\"wl-crumb-sep\" aria-hidden=\"true\">›</span> ".join(crumbs)}</nav>'
        f'{reason_html}'
        '</div>'
        '</div>'
        '<div class="wl-header-actions">'
        f'<span class="wl-total-pill" data-live-region="library-count">{_esc(count_text)}</span>'
        f'<span data-live-region="library-map-link"><a class="btn sm wl-map-link" href="{_esc(map_href)}">View on map →</a></span>'
        '<a class="btn sm ghost" href="/consult">Ask a question</a>'
        '</div>'
        '</div>'
        '<div class="wl-layout">'
        '<aside class="wl-sidebar" aria-label="Library folders">'
        '<div class="wl-tree-panel" data-live-region="library-tree">'
        '<div class="wl-tree-head">'
        '<span>Folders</span>'
        f'<span class="wl-tree-mode"{tree_mode_title}>{_esc(tree_mode_label)}</span>'
        '</div>'
        f'{tree_inner}'
        '</div>'
        '</aside>'
        '<div class="wl-content">'
        '<div class="wl-mob-folders-wrap" data-live-region="library-mob-folders">'
        f'<details class="wl-mob-folders" data-details-key="library-mob-folders">'
        f'<summary class="wl-mob-summary">'
        f'<span class="wl-mob-sum-label">Folder: <strong>{_esc(active_folder_label)}</strong></span>'
        f'<span class="wl-count">{active_folder_count}</span>'
        '</summary>'
        f'<div class="wl-mob-tree">{tree_inner}</div>'
        '</details>'
        '</div>'
        '<div class="wl-toolbar">'
        + _scope_nav(path, state_params, scope)
        + toolbar_form
        + '</div>'
        + notice
        + f'<div data-live-region="library-results">{"".join(sections)}{pager}</div>'
        '</div>'
        '</div>'
        '</div>'
    )
    return "Knowledge library", body

"""Deterministic, on-device Priority -> Domain -> Topic grouping.

Shared by the Wiki Prism Library (#103) and Knowledge Map (#105):
- Zero LLM calls, zero manual domain table, zero schema migration.
- Never reads private notes (captures.note, recovery_drafts.note, reflections).
- Excludes converged duplicates so counts match the active Library.
- When no active priorities exist, returns flat topic mode
  (``has_active_priorities=False``, ``domains=()``) without empty wrappers.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import re
from typing import Any, Iterable, Mapping

from . import priorities, source_links
from .workspace_queries import ANALYSIS_FAILURE_SQL, extract_host

UNASSIGNED_DOMAIN_SLUG = "unassigned"
UNASSIGNED_DOMAIN_LABEL = "Unassigned / Other"
UNTOPICED_SLUG = "__untopiced__"
UNTOPICED_LABEL = "Untopiced"

STATUS_KEYS = ("ready", "working", "blocked", "analysis", "discovered", "resolved")
_KIND_ORDER = {kind: idx for idx, kind in enumerate(priorities.KINDS)}

_STOPWORDS = frozenset("""
a about above after again against all also am an and any are as at be because been before being below between
both but by can could did do does doing down during each few for from further had has have having he her here
hers herself him himself his how however i if in into is it its itself just like may me might more most must my
myself new no nor not now of off on once only or other our ours ourselves out over own same she should so some
such than that the their theirs them themselves then there these they this those through to too under until up
upon us use used using very was we were what when where which while who whom why will with within without would
you your yours yourself yourselves one two many much via per vs etc
""".split())

# Meaningful short technical/domain acronyms preserved alongside len>=3 stemmed terms.
_SHORT_ACRONYMS = frozenset({
    "ai", "ml", "rl", "dl", "cv", "ir", "kv", "db", "os", "io", "ci", "cd",
    "ui", "ux", "qa", "ip", "vm", "zk", "go", "js", "ts", "py", "ci", "pr",
    "hr", "fx", "eu", "us", "uk", "un", "ip", "id",
})

_WORD_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)?")
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_TITLE_WEIGHT = 30_000
_DESC_WEIGHT = 10_000
_TOPIC_NAME_MULTIPLIER = 3
_PHRASE_BONUS = 50_000
_SCORE_UNIT = 10_000
_ITEM_TEXT_LIMIT = 400
_TOPIC_ITEM_SAMPLE = 80
_MAX_REASON_TOKENS = 4


def _stem(word: str) -> str:
    word = word.replace("’", "'")
    if word.endswith("'s"):
        word = word[:-2]
    word = word.replace("'", "")
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def extract_tokens(text: str) -> frozenset[str]:
    """Return normalized content tokens, keeping domain acronyms like AI/ML/DB."""
    found: set[str] = set()
    for raw in _WORD_RE.findall((text or "")[:12_000].casefold()):
        tok = _stem(raw)
        if tok in _STOPWORDS:
            continue
        if len(tok) >= 3 or tok in _SHORT_ACRONYMS:
            found.add(tok)
    return frozenset(found)


def _norm_phrase(text: str) -> str:
    return " ".join(_WORD_RE.findall((text or "").casefold()))


def slugify(text: str, *, fallback: str = "item") -> str:
    """Return a deterministic lowercase URL-safe slug."""
    cleaned = _SLUG_RE.sub("-", (text or "").casefold()).strip("-")
    return cleaned or fallback


def _empty_status_counts() -> dict[str, int]:
    return {key: 0 for key in STATUS_KEYS}


def _classify_status(
    item_status: str | None,
    job_status: str | None,
    *,
    is_resolved: bool,
    is_analysis_failure: bool,
    has_draft: bool,
    needs_selection: bool,
) -> str:
    """Match workspace_queries.card_status exactly."""
    if is_resolved or item_status == "resolved":
        return "resolved"
    if is_analysis_failure and not (has_draft or needs_selection):
        return "analysis"
    if (
        item_status in ("needs_owner_action", "retry_at")
        or job_status in ("needs_owner_action", "retry_at")
        or has_draft
        or needs_selection
    ):
        return "blocked"
    if item_status == "discovered" and not job_status:
        return "discovered"
    if item_status == "proposed" or job_status == "proposed":
        return "ready"
    return "working"


@dataclass(frozen=True)
class MatchedPriority:
    """Explains which active priority matched a domain, topic, or item."""

    id: int
    kind: str
    title: str
    description: str
    matched_tokens: tuple[str, ...]
    score: float
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "description": self.description,
            "matched_tokens": list(self.matched_tokens),
            "score": round(self.score, 2),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class TopicGroup:
    """A topic folder with aggregate item counts and match provenance."""

    id: str
    slug: str
    name: str
    domain_slug: str
    is_untopiced: bool
    item_count: int
    item_ids: tuple[int, ...]
    status_counts: dict[str, int]
    matched_priority: MatchedPriority | None
    reason: str

    def to_dict(self, *, include_item_ids: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "slug": self.slug,
            "name": self.name,
            "domain_slug": self.domain_slug,
            "is_untopiced": self.is_untopiced,
            "item_count": self.item_count,
            "status_counts": dict(self.status_counts),
            "matched_priority": self.matched_priority.to_dict() if self.matched_priority else None,
            "reason": self.reason,
        }
        if include_item_ids:
            data["item_ids"] = list(self.item_ids)
        return data


@dataclass(frozen=True)
class DomainGroup:
    """A priority-derived domain containing matched topic groups."""

    id: str
    slug: str
    label: str
    is_unassigned: bool
    matched_priority: MatchedPriority | None
    item_count: int
    item_ids: tuple[int, ...]
    status_counts: dict[str, int]
    topics: tuple[TopicGroup, ...]
    reason: str

    def to_dict(self, *, include_item_ids: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "slug": self.slug,
            "label": self.label,
            "is_unassigned": self.is_unassigned,
            "matched_priority": self.matched_priority.to_dict() if self.matched_priority else None,
            "item_count": self.item_count,
            "status_counts": dict(self.status_counts),
            "topics": [topic.to_dict(include_item_ids=include_item_ids) for topic in self.topics],
            "reason": self.reason,
        }
        if include_item_ids:
            data["item_ids"] = list(self.item_ids)
        return data


@dataclass(frozen=True)
class LibraryGrouping:
    """Complete deterministic Priority -> Domain -> Topic structure."""

    has_active_priorities: bool
    domains: tuple[DomainGroup, ...]
    topics: tuple[TopicGroup, ...]
    total_items: int
    active_priority_count: int
    item_topic: dict[int, str]
    item_domain: dict[int, str]
    item_topics: dict[int, tuple[str, ...]] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.item_topics is None:
            object.__setattr__(
                self,
                "item_topics",
                {iid: ((t,) if t else ()) for iid, t in self.item_topic.items()},
            )

    def find_domain(self, slug: str) -> DomainGroup | None:
        cleaned = (slug or "").strip().casefold()
        if not cleaned:
            return None
        for domain in self.domains:
            if domain.slug.casefold() == cleaned or domain.id.casefold() == cleaned:
                return domain
        return None

    def find_topic(self, slug_or_name: str, *, domain_slug: str = "") -> TopicGroup | None:
        cleaned = (slug_or_name or "").strip().casefold()
        if not cleaned:
            return None
        pool: Iterable[TopicGroup] = self.topics
        if domain_slug:
            domain = self.find_domain(domain_slug)
            if domain is not None:
                pool = domain.topics
        for topic in pool:
            if topic.slug.casefold() == cleaned or topic.name.casefold() == cleaned:
                return topic
        return None

    def to_dict(self, *, include_item_ids: bool = False) -> dict[str, Any]:
        return {
            "has_active_priorities": self.has_active_priorities,
            "active_priority_count": self.active_priority_count,
            "total_items": self.total_items,
            "domains": [d.to_dict(include_item_ids=include_item_ids) for d in self.domains],
            "topics": [t.to_dict(include_item_ids=include_item_ids) for t in self.topics],
        }


@dataclass(frozen=True)
class _PreparedPriority:
    record: dict[str, Any]
    slug: str
    norm_title: str
    title_tokens: frozenset[str]
    desc_tokens: frozenset[str]


def _prepare_priorities(active_priorities: Iterable[Mapping[str, Any]]) -> list[_PreparedPriority]:
    ordered = sorted(
        (dict(p) for p in active_priorities),
        key=lambda p: (
            _KIND_ORDER.get(p.get("kind", ""), 99),
            (p.get("title") or "").casefold(),
            int(p.get("id") or 0),
        ),
    )
    used_slugs: set[str] = {UNASSIGNED_DOMAIN_SLUG}
    prepared: list[_PreparedPriority] = []
    for record in ordered:
        title = str(record.get("title") or "").strip()
        if not title:
            continue
        base_slug = slugify(title, fallback=f"priority-{record.get('id', 0)}")
        slug = base_slug
        if slug in used_slugs:
            slug = f"{base_slug}-p{record.get('id', 0)}"
        suffix = 2
        while slug in used_slugs:
            slug = f"{base_slug}-p{record.get('id', 0)}-{suffix}"
            suffix += 1
        used_slugs.add(slug)
        title_tokens = extract_tokens(title)
        desc_tokens = extract_tokens(str(record.get("description") or "")) - title_tokens
        prepared.append(
            _PreparedPriority(
                record=record,
                slug=slug,
                norm_title=_norm_phrase(title),
                title_tokens=title_tokens,
                desc_tokens=desc_tokens,
            )
        )
    return prepared


def _score_priority(
    prepared: _PreparedPriority,
    primary_tokens: frozenset[str],
    primary_phrase: str,
    secondary_counts: Counter[str] | None = None,
    secondary_denom: int = 1,
) -> tuple[int, int, tuple[str, ...], bool]:
    """Return deterministic integer (score, title_hit_count, matched_tokens, exact_phrase_hit)."""
    title_hits_primary = prepared.title_tokens & primary_tokens
    desc_hits_primary = prepared.desc_tokens & primary_tokens

    exact_phrase = bool(
        prepared.norm_title
        and primary_phrase
        and len(prepared.norm_title) >= 3
        and (
            f" {prepared.norm_title} " in f" {primary_phrase} "
            or f" {primary_phrase} " in f" {prepared.norm_title} "
        )
    )

    score = 0
    if exact_phrase:
        score += _PHRASE_BONUS
    score += len(title_hits_primary) * _TITLE_WEIGHT * _TOPIC_NAME_MULTIPLIER
    score += len(desc_hits_primary) * _DESC_WEIGHT * _TOPIC_NAME_MULTIPLIER

    sec_title_hits: set[str] = set()
    sec_desc_hits: set[str] = set()
    if secondary_counts and secondary_denom > 0:
        for token in sorted(prepared.title_tokens):
            count = secondary_counts.get(token, 0)
            if count > 0:
                sec_title_hits.add(token)
                factor = min(_SCORE_UNIT, (count * 2 * _SCORE_UNIT) // secondary_denom)
                score += (_TITLE_WEIGHT * factor) // _SCORE_UNIT
        for token in sorted(prepared.desc_tokens):
            count = secondary_counts.get(token, 0)
            if count > 0:
                sec_desc_hits.add(token)
                factor = min(_SCORE_UNIT, (count * 2 * _SCORE_UNIT) // secondary_denom)
                score += (_DESC_WEIGHT * factor) // _SCORE_UNIT

    title_hit_count = len(title_hits_primary | sec_title_hits)
    matched = tuple(sorted(title_hits_primary | desc_hits_primary | sec_title_hits | sec_desc_hits))
    return score, title_hit_count, matched, exact_phrase


def _match_reason(title: str, matched_tokens: tuple[str, ...], exact_phrase: bool) -> str:
    if exact_phrase and matched_tokens:
        shown = ", ".join(matched_tokens[:_MAX_REASON_TOKENS])
        return f'Matched priority "{title}" (phrase + {shown})'
    if exact_phrase:
        return f'Matched priority "{title}" (phrase match)'
    if matched_tokens:
        shown = ", ".join(matched_tokens[:_MAX_REASON_TOKENS])
        extra = f" +{len(matched_tokens) - _MAX_REASON_TOKENS}" if len(matched_tokens) > _MAX_REASON_TOKENS else ""
        return f'Matched priority "{title}" on: {shown}{extra}'
    return f'Matched priority "{title}"'


def _best_priority_match(
    prepared_list: list[_PreparedPriority],
    primary_tokens: frozenset[str],
    primary_phrase: str,
    secondary_counts: Counter[str] | None = None,
    secondary_denom: int = 1,
) -> tuple[_PreparedPriority, MatchedPriority] | None:
    best_rank = None
    best_pair = None
    for prep in prepared_list:
        score, title_hits, matched, exact_phrase = _score_priority(
            prep,
            primary_tokens,
            primary_phrase,
            secondary_counts=secondary_counts,
            secondary_denom=secondary_denom,
        )
        if score <= 0:
            continue
        rank = (
            score,
            title_hits,
            -_KIND_ORDER.get(prep.record.get("kind", ""), 99),
            -(int(prep.record.get("id") or 0)),
        )
        # Tie-break alphabetically by title for complete determinism.
        if best_rank is None or rank > best_rank or (
            rank == best_rank
            and (prep.record.get("title") or "").casefold() < (best_pair[0].record.get("title") or "").casefold()
        ):
            best_rank = rank
            best_pair = (
                prep,
                MatchedPriority(
                    id=int(prep.record.get("id") or 0),
                    kind=str(prep.record.get("kind") or "interest"),
                    title=str(prep.record.get("title") or ""),
                    description=str(prep.record.get("description") or ""),
                    matched_tokens=matched,
                    score=score / _SCORE_UNIT,
                    reason=_match_reason(str(prep.record.get("title") or ""), matched, exact_phrase),
                ),
            )
    return best_pair


def _topic_slug_map(topic_names: Iterable[str]) -> dict[str, str]:
    used: set[str] = {UNTOPICED_SLUG}
    result: dict[str, str] = {}
    for name in sorted(set(topic_names), key=lambda n: (n.casefold(), n)):
        base = slugify(name, fallback="topic")
        slug = base
        if slug in used:
            digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:6]
            slug = f"{base}-{digest}"
        suffix = 2
        while slug in used:
            slug = f"{base}-{suffix}"
            suffix += 1
        used.add(slug)
        result[name] = slug
    return result


def _item_match_text(item: Mapping[str, Any]) -> str:
    parts = [
        str(item.get("title") or "")[:_ITEM_TEXT_LIMIT],
        str(item.get("host") or ""),
        str(item.get("publisher") or ""),
        str(item.get("brief_summary") or "")[:_ITEM_TEXT_LIMIT],
    ]
    return " ".join(p for p in parts if p)


def _priority_summary_match(prepared: _PreparedPriority) -> MatchedPriority:
    title = str(prepared.record.get("title") or "")
    return MatchedPriority(
        id=int(prepared.record.get("id") or 0),
        kind=str(prepared.record.get("kind") or "interest"),
        title=title,
        description=str(prepared.record.get("description") or ""),
        matched_tokens=(),
        score=0.0,
        reason=f'Active {priorities.KIND_LABELS.get(str(prepared.record.get("kind") or ""), "priority").lower()}: "{title}"',
    )


def group_items(
    active_priorities: Iterable[Mapping[str, Any]],
    items: Iterable[Mapping[str, Any]],
    item_topics: Mapping[int, str],
    *,
    include_empty_domains: bool = False,
) -> LibraryGrouping:
    """Pure in-memory Priority -> Domain -> Topic grouping.

    Each entry in ``items`` requires ``id`` and ``status_key`` (and optionally
    ``title``, ``host``, ``publisher``, ``brief_summary``). Private notes must
    never be passed in.
    """
    prepared = _prepare_priorities(active_priorities)
    has_priorities = bool(prepared)
    item_list = list(items)
    items_by_id = {int(item["id"]): item for item in item_list}

    topic_map: dict[int, str] = {}
    items_by_topic: dict[str, list[int]] = defaultdict(list)
    untopiced_ids: list[int] = []
    for item in item_list:
        iid = int(item["id"])
        raw_topic = (item_topics.get(iid) or "").strip()
        topic_map[iid] = raw_topic
        if raw_topic:
            items_by_topic[raw_topic].append(iid)
        else:
            untopiced_ids.append(iid)

    slug_for_topic = _topic_slug_map(items_by_topic.keys())

    # Flat Topic fallback when there are zero active priorities.
    if not has_priorities:
        flat_topics: list[TopicGroup] = []
        for topic_name in sorted(items_by_topic.keys(), key=lambda n: (n.casefold(), n)):
            ids = tuple(sorted(items_by_topic[topic_name], reverse=True))
            counts = _empty_status_counts()
            for iid in ids:
                key = str(items_by_id[iid].get("status_key") or "working")
                counts[key] = counts.get(key, 0) + 1
            slug = slug_for_topic[topic_name]
            flat_topics.append(
                TopicGroup(
                    id=slug,
                    slug=slug,
                    name=topic_name,
                    domain_slug="",
                    is_untopiced=False,
                    item_count=len(ids),
                    item_ids=ids,
                    status_counts=counts,
                    matched_priority=None,
                    reason="Grouped by topic (no active priorities set).",
                )
            )
        if untopiced_ids:
            ids = tuple(sorted(untopiced_ids, reverse=True))
            counts = _empty_status_counts()
            for iid in ids:
                key = str(items_by_id[iid].get("status_key") or "working")
                counts[key] = counts.get(key, 0) + 1
            flat_topics.append(
                TopicGroup(
                    id=UNTOPICED_SLUG,
                    slug=UNTOPICED_SLUG,
                    name=UNTOPICED_LABEL,
                    domain_slug="",
                    is_untopiced=True,
                    item_count=len(ids),
                    item_ids=ids,
                    status_counts=counts,
                    matched_priority=None,
                    reason="Items without an assigned topic yet.",
                )
            )
        return LibraryGrouping(
            has_active_priorities=False,
            domains=(),
            topics=tuple(flat_topics),
            total_items=len(item_list),
            active_priority_count=0,
            item_topic=topic_map,
            item_domain={int(item["id"]): "" for item in item_list},
        )

    # Priority-driven Domain -> Topic grouping.
    domain_topics: dict[str, list[TopicGroup]] = defaultdict(list)
    domain_by_slug = {prep.slug: prep for prep in prepared}
    item_domain: dict[int, str] = {}

    for topic_name in sorted(items_by_topic.keys(), key=lambda n: (n.casefold(), n)):
        ids = tuple(sorted(items_by_topic[topic_name], reverse=True))
        counts = _empty_status_counts()
        sec_counts: Counter[str] = Counter()
        for idx, iid in enumerate(ids):
            item = items_by_id[iid]
            key = str(item.get("status_key") or "working")
            counts[key] = counts.get(key, 0) + 1
            if idx < _TOPIC_ITEM_SAMPLE:
                sec_counts.update(extract_tokens(_item_match_text(item)))

        sampled = min(len(ids), _TOPIC_ITEM_SAMPLE)
        match = _best_priority_match(
            prepared,
            extract_tokens(topic_name),
            _norm_phrase(topic_name),
            secondary_counts=sec_counts,
            secondary_denom=max(1, sampled),
        )
        if match is not None:
            prep, mp = match
            d_slug = prep.slug
            reason = mp.reason
        else:
            mp = None
            d_slug = UNASSIGNED_DOMAIN_SLUG
            reason = "No active priority matched this topic's name or source metadata."

        t_slug = slug_for_topic[topic_name]
        topic_group = TopicGroup(
            id=t_slug,
            slug=t_slug,
            name=topic_name,
            domain_slug=d_slug,
            is_untopiced=False,
            item_count=len(ids),
            item_ids=ids,
            status_counts=counts,
            matched_priority=mp,
            reason=reason,
        )
        domain_topics[d_slug].append(topic_group)
        for iid in ids:
            item_domain[iid] = d_slug

    # Assign untopiced items individually using item title/host/publisher/brief_summary only.
    untopiced_by_domain: dict[str, list[int]] = defaultdict(list)
    untopiced_reasons: dict[str, Counter[str]] = defaultdict(Counter)
    untopiced_matches: dict[str, MatchedPriority] = {}
    for iid in sorted(untopiced_ids, reverse=True):
        item = items_by_id[iid]
        item_tokens = extract_tokens(_item_match_text(item))
        item_phrase = _norm_phrase(str(item.get("title") or ""))
        match = _best_priority_match(prepared, item_tokens, item_phrase)
        if match is not None:
            prep, mp = match
            d_slug = prep.slug
            untopiced_reasons[d_slug].update(mp.matched_tokens)
            untopiced_matches.setdefault(d_slug, mp)
        else:
            d_slug = UNASSIGNED_DOMAIN_SLUG
        untopiced_by_domain[d_slug].append(iid)
        item_domain[iid] = d_slug

    for d_slug, ids_list in untopiced_by_domain.items():
        ids = tuple(ids_list)
        counts = _empty_status_counts()
        for iid in ids:
            key = str(items_by_id[iid].get("status_key") or "working")
            counts[key] = counts.get(key, 0) + 1
        if d_slug == UNASSIGNED_DOMAIN_SLUG:
            mp = None
            reason = "Untopiced items that did not match any active priority."
        else:
            base_mp = untopiced_matches[d_slug]
            top_tokens = tuple(tok for tok, _ in untopiced_reasons[d_slug].most_common(_MAX_REASON_TOKENS))
            reason = _match_reason(base_mp.title, top_tokens, False)
            mp = MatchedPriority(
                id=base_mp.id,
                kind=base_mp.kind,
                title=base_mp.title,
                description=base_mp.description,
                matched_tokens=top_tokens,
                score=base_mp.score,
                reason=reason,
            )
        domain_topics[d_slug].append(
            TopicGroup(
                id=f"{d_slug}:{UNTOPICED_SLUG}",
                slug=UNTOPICED_SLUG,
                name=UNTOPICED_LABEL,
                domain_slug=d_slug,
                is_untopiced=True,
                item_count=len(ids),
                item_ids=ids,
                status_counts=counts,
                matched_priority=mp,
                reason=reason,
            )
        )

    domains: list[DomainGroup] = []
    all_topics: list[TopicGroup] = []
    for prep in prepared:
        t_list = domain_topics.get(prep.slug, [])
        if not t_list and not include_empty_domains:
            continue
        t_sorted = tuple(
            sorted(t_list, key=lambda t: (1 if t.is_untopiced else 0, -t.item_count, t.name.casefold(), t.name))
        )
        d_ids = tuple(sorted((iid for t in t_sorted for iid in t.item_ids), reverse=True))
        d_counts = _empty_status_counts()
        for t in t_sorted:
            for key, val in t.status_counts.items():
                d_counts[key] = d_counts.get(key, 0) + val
        mp = _priority_summary_match(prep)
        domains.append(
            DomainGroup(
                id=prep.slug,
                slug=prep.slug,
                label=str(prep.record.get("title") or ""),
                is_unassigned=False,
                matched_priority=mp,
                item_count=len(d_ids),
                item_ids=d_ids,
                status_counts=d_counts,
                topics=t_sorted,
                reason=mp.reason,
            )
        )
        all_topics.extend(t_sorted)

    unassigned_list = domain_topics.get(UNASSIGNED_DOMAIN_SLUG, [])
    if unassigned_list:
        t_sorted = tuple(
            sorted(
                unassigned_list,
                key=lambda t: (1 if t.is_untopiced else 0, -t.item_count, t.name.casefold(), t.name),
            )
        )
        d_ids = tuple(sorted((iid for t in t_sorted for iid in t.item_ids), reverse=True))
        d_counts = _empty_status_counts()
        for t in t_sorted:
            for key, val in t.status_counts.items():
                d_counts[key] = d_counts.get(key, 0) + val
        domains.append(
            DomainGroup(
                id=UNASSIGNED_DOMAIN_SLUG,
                slug=UNASSIGNED_DOMAIN_SLUG,
                label=UNASSIGNED_DOMAIN_LABEL,
                is_unassigned=True,
                matched_priority=None,
                item_count=len(d_ids),
                item_ids=d_ids,
                status_counts=d_counts,
                topics=t_sorted,
                reason="Topics and items that did not match any active priority.",
            )
        )
        all_topics.extend(t_sorted)

    # Sort assigned domains deterministically: non-empty first, then item count desc, then label.
    assigned = [d for d in domains if not d.is_unassigned]
    unassigned = [d for d in domains if d.is_unassigned]
    assigned.sort(key=lambda d: (0 if d.item_count > 0 else 1, -d.item_count, d.label.casefold(), d.slug))
    ordered_domains = tuple(assigned + unassigned)
    all_topics.sort(key=lambda t: (1 if t.is_untopiced else 0, t.name.casefold(), t.domain_slug, t.slug))

    return LibraryGrouping(
        has_active_priorities=True,
        domains=ordered_domains,
        topics=tuple(all_topics),
        total_items=len(item_list),
        active_priority_count=len(prepared),
        item_topic=topic_map,
        item_domain=item_domain,
    )


def _load_effective_topics(connection, item_ids: set[int]) -> tuple[dict[int, str], dict[int, tuple[str, ...]]]:
    """Load effective primary topic and full membership list per item.

    Aligned with ``schema.py``'s ``topic_memberships`` view:
    1. Explicit ``topic_choices`` owner override always takes precedence.
    2. Latest ``grouped_proposals`` assignment comes next.
    3. Latest cited ``grouped_pages`` membership fills citation-only items.
    """
    if not item_ids:
        return {}, {}
    topic_by_item: dict[int, str] = {}
    multi_by_item: dict[int, set[str]] = defaultdict(set)

    # Align with topic_memberships (includes owner topic_choices overrides on both sources).
    for t_name, t_item_id in connection.execute("SELECT topic, item_id FROM topic_memberships"):
        cleaned = (t_name or "").strip()
        if cleaned and t_item_id in item_ids:
            multi_by_item[t_item_id].add(cleaned)

    for t_item_id, t_name in connection.execute(
        "SELECT item_id, topic FROM topic_choices"
    ):
        cleaned = (t_name or "").strip()
        if cleaned and t_item_id in item_ids:
            topic_by_item[t_item_id] = cleaned

    for t_item_id, t_name in connection.execute(
        "SELECT item_id, topic FROM grouped_proposals ORDER BY id DESC"
    ):
        cleaned = (t_name or "").strip()
        if cleaned and t_item_id in item_ids and t_item_id not in topic_by_item:
            topic_by_item[t_item_id] = cleaned

    if len(topic_by_item) < len(item_ids):
        for t_item_id, t_name in connection.execute(
            "SELECT sv.item_id, COALESCE(t.topic, kp.topic) "
            "FROM grouped_pages kp "
            "JOIN page_versions pv ON pv.id = ("
            "  SELECT id FROM page_versions WHERE page_id = kp.id ORDER BY id DESC LIMIT 1"
            ") "
            "JOIN json_each(pv.citations) c "
            "JOIN source_versions sv ON sv.id = json_extract(c.value, '$.version') "
            "LEFT JOIN topic_choices t ON t.item_id = sv.item_id "
            "ORDER BY pv.id DESC"
        ):
            cleaned = (t_name or "").strip()
            if cleaned and t_item_id in item_ids and t_item_id not in topic_by_item:
                topic_by_item[t_item_id] = cleaned

    ordered_multi = {
        iid: tuple(sorted(multi_by_item.get(iid, ()), key=lambda n: (n.casefold(), n)))
        for iid in item_ids
    }
    return topic_by_item, ordered_multi


def build_grouping(connection, *, include_empty_domains: bool = False) -> LibraryGrouping:
    """Query SQLite (read-only, no private notes) and return a LibraryGrouping."""
    active_priorities = priorities.active(connection)
    rows = connection.execute(
        "SELECT i.id, i.original_url, i.status, j.status, "
        "COALESCE(lv.title, ''), COALESCE(lv.publisher, ''), COALESCE(lv.brief_summary, ''), "
        "EXISTS("
        "  SELECT 1 FROM source_associations sa "
        f"  WHERE sa.origin_item_id = i.id AND sa.relation IN {source_links.RELATIONS_SQL}"
        "), "
        "COALESCE(rd.active, 0), "
        "COALESCE(spc.resolution_state = 'needs_selection', 0), "
        f"{ANALYSIS_FAILURE_SQL} "
        "FROM source_items i "
        "LEFT JOIN jobs j ON j.item_id = i.id "
        "LEFT JOIN ("
        "  SELECT sv.item_id, sv.title, sv.publisher, a.brief_summary "
        "  FROM source_versions sv "
        "  LEFT JOIN analyses a ON a.version_id = sv.id "
        "  WHERE sv.id IN (SELECT MAX(id) FROM source_versions GROUP BY item_id)"
        ") lv ON lv.item_id = i.id "
        "LEFT JOIN recovery_drafts rd ON rd.item_id = i.id AND rd.active = 1 "
        "LEFT JOIN social_post_contexts spc ON spc.item_id = i.id "
        "WHERE NOT EXISTS ("
        "  SELECT 1 FROM source_associations sa "
        "  WHERE sa.origin_item_id = i.id AND sa.relation = 'duplicate_convergence'"
        ") "
        "ORDER BY i.id DESC"
    ).fetchall()

    items: list[dict[str, Any]] = []
    item_ids: set[int] = set()
    for (
        item_id,
        original_url,
        item_status,
        job_status,
        title,
        publisher,
        brief_summary,
        is_resolved,
        has_draft,
        needs_sel,
        is_analysis_failure,
    ) in rows:
        item_ids.add(item_id)
        items.append({
            "id": item_id,
            "title": title,
            "host": extract_host(original_url),
            "publisher": publisher,
            "brief_summary": brief_summary,
            "status_key": _classify_status(
                item_status,
                job_status,
                is_resolved=bool(is_resolved),
                is_analysis_failure=bool(is_analysis_failure),
                has_draft=bool(has_draft),
                needs_selection=bool(needs_sel),
            ),
        })

    item_topics, multi_topics = _load_effective_topics(connection, item_ids)
    grouping = group_items(
        active_priorities,
        items,
        item_topics,
        include_empty_domains=include_empty_domains,
    )
    object.__setattr__(grouping, "item_topics", multi_topics)
    return grouping

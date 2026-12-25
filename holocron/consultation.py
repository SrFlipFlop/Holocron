"""Grounded consultation Q&A over reviewed pages and retained passages, separate from publication."""

from datetime import datetime, timezone
from html import escape
import json
import re
from urllib.parse import urlsplit

from . import retrieval
from .activity_usage import redact_text

MAX_QUESTION = 500
MAX_EVIDENCE = 12
MAX_TERMS = 12
MAX_CITATIONS = 20
MAX_ANSWER = 6000
MAX_UNCERTAINTY = 2000
MAX_QUOTE = 1000

_TERM_RE = re.compile(r"[A-Za-z0-9\u00C0-\u024F]{3,}")
_STOPWORDS = frozenset({
    "about", "across", "after", "all", "also", "and", "any", "are", "been",
    "before", "being", "between", "both", "but", "can", "could", "day", "did",
    "does", "each", "for", "from", "get", "had", "has", "have", "her", "him",
    "his", "how", "into", "its", "just", "like", "many", "may", "more", "most",
    "much", "new", "not", "now", "old", "one", "only", "other", "our", "out",
    "over", "say", "see", "should", "some", "still", "such", "than", "that",
    "the", "their", "them", "then", "there", "these", "they", "this", "those",
    "two", "very", "was", "way", "were", "what", "when", "where", "which",
    "while", "who", "why", "will", "with", "would", "you", "your",
})
_EXPECTED_KEYS = frozenset({
    "status", "answer", "uncertainty", "disagreement", "weak_evidence", "citations",
})
_CITATION_KEYS = frozenset({"evidence_id", "quote"})
_PARTIAL_HINTS = ("partial", "excerpt", "abstract", "incomplete", "limited coverage")

_CSS = """<style>
.consult-wrap{max-width:52rem;display:grid;gap:1.1rem}
.consult-card{background:var(--surface,#131823);border:1px solid var(--border,rgba(255,255,255,.08));border-radius:.75rem;padding:1.1rem 1.25rem;overflow-wrap:anywhere}
.consult-card h1,.consult-card h2,.consult-card h3{margin-top:0}
.consult-form{display:grid;gap:.65rem}
.consult-form textarea{width:100%;box-sizing:border-box;min-height:5.5rem}
.consult-badges{display:flex;flex-wrap:wrap;gap:.45rem;margin:.35rem 0 .65rem}
.consult-badge{display:inline-block;padding:.18rem .55rem;border-radius:999px;font-size:.78rem;font-weight:600;border:1px solid var(--border-strong,rgba(255,255,255,.15));background:var(--surface-2,#19202e)}
.consult-badge-answered{color:var(--ok,#34d399);border-color:rgba(52,211,153,.35)}
.consult-badge-abstained,.consult-badge-warn{color:var(--gold,#e6b84c);border-color:var(--gold-ring,rgba(230,184,76,.36))}
.consult-badge-disagree{color:var(--danger,#f87171);border-color:var(--danger-ring,rgba(248,113,113,.42))}
.consult-badge-separate{color:var(--kyber,#4cc9f0);border-color:var(--kyber-ring,rgba(76,201,240,.34))}
.consult-list{list-style:none;margin:0;padding:0;display:grid;gap:.75rem}
.consult-item{border-top:1px solid var(--border,rgba(255,255,255,.08));padding-top:.7rem}
.consult-item:first-child{border-top:0;padding-top:0}
.consult-quote{margin:.3rem 0 0;padding:.4rem .75rem;border-left:3px solid var(--border-strong,rgba(255,255,255,.15));color:var(--ink-2,#a5b0c4);overflow-wrap:anywhere}
.consult-answer{white-space:pre-wrap;line-height:1.55;overflow-wrap:anywhere}
</style>"""


def _esc(value):
    return escape(str(value), quote=True)


def _validate_question(raw):
    if not isinstance(raw, str) or "\x00" in raw:
        raise ValueError(f"Enter a question of 1–{MAX_QUESTION} characters.")
    question = raw.strip()
    if not question or len(question) > MAX_QUESTION:
        raise ValueError(f"Enter a question of 1–{MAX_QUESTION} characters.")
    return question


def _normalize_evidence(item):
    if item["id"].startswith("page:"):
        return {
            "id": item["id"],
            "kind": "page",
            "href": item["href"],
            "title": item["title"],
            "topic": item["topic"],
            "coverage": "reviewed-page",
            "text": item["text"],
            "truncated": bool(item.get("truncated", False)),
            "version_id": item["version_id"],
            "page_id": item["page_id"],
        }
    return {
        "id": item["id"],
        "kind": "passage",
        "href": item["href"],
        "title": item["title"],
        "coverage": item.get("coverage") or "unknown",
        "text": item["text"],
        "truncated": bool(item.get("truncated", False)),
        "version_id": item["version_id"],
        "item_id": item["item_id"],
    }


def _extract_terms(question):
    terms = []
    seen = set()
    for match in _TERM_RE.findall(question):
        folded = match.casefold()
        if folded in _STOPWORDS or folded in seen:
            continue
        seen.add(folded)
        terms.append(folded)
        if len(terms) >= MAX_TERMS:
            break
    return terms


def _search_pages_and_passages(connection, query):
    pages = retrieval.search(connection, query, scope="pages", limit=MAX_EVIDENCE)["pages"]
    passages = retrieval.search(connection, query, scope="passages", limit=MAX_EVIDENCE)["passages"]
    return pages + passages


def _normalize_text(value):
    return " ".join(value.casefold().split())


def _retrieve_evidence(connection, question):
    """Retrieve bounded matching pages and passages strictly through retrieval.search."""
    deduped = {}
    for item in _search_pages_and_passages(connection, question):
        if item["id"] not in deduped:
            deduped[item["id"]] = _normalize_evidence(item)
        if len(deduped) >= MAX_EVIDENCE:
            return list(deduped.values())

    terms = _extract_terms(question)
    if not terms:
        return list(deduped.values())
    scored = {}
    for term in terms:
        seen_for_term = set()
        for item in _search_pages_and_passages(connection, term):
            eid = item["id"]
            if eid in deduped or eid in seen_for_term:
                continue
            seen_for_term.add(eid)
            if eid in scored:
                scored[eid] = (scored[eid][0] + 1, scored[eid][1])
            else:
                scored[eid] = (1, _normalize_evidence(item))
    ranked = sorted(
        scored.values(),
        key=lambda pair: (-pair[0], 0 if pair[1]["kind"] == "page" else 1, -pair[1]["version_id"], pair[1]["id"]),
    )
    results = list(deduped.values())
    for _, entry in ranked:
        if len(results) >= MAX_EVIDENCE:
            break
        results.append(entry)
    return results


def ask(connection, raw_question):
    """Create a consultation record (abstained immediately if no evidence matches, else queued)."""
    question = _validate_question(raw_question)
    evidence = _retrieve_evidence(connection, question)
    now = datetime.now(timezone.utc).isoformat()
    if not evidence:
        cid = connection.execute(
            "INSERT INTO consultations "
            "(question, evidence_json, status, answer, uncertainty, citations_json, "
            "disagreement, weak_evidence, model, created_at, answered_at) "
            "VALUES (?, '[]', 'abstained', ?, ?, '[]', 0, 1, NULL, ?, ?)",
            (
                question,
                "I cannot answer this question because no matching reviewed knowledge pages or retained passages were found.",
                "No matching evidence was retrieved from reviewed knowledge pages or retained passages; no model call was made.",
                now,
                now,
            ),
        ).lastrowid
        return f"/consult/{cid}"

    cid = connection.execute(
        "INSERT INTO consultations (question, evidence_json, status, created_at) "
        "VALUES (?, ?, 'waiting', ?)",
        (question, json.dumps(evidence, ensure_ascii=False), now),
    ).lastrowid
    connection.execute(
        "INSERT INTO jobs (task_type, consultation_id, status, created_at) "
        "VALUES ('consultation', ?, 'waiting', ?)",
        (cid, now),
    )
    return f"/consult/{cid}"


def payload(connection, consultation_id):
    """Return the immutable evidence snapshot payload for a consultation job."""
    row = connection.execute(
        "SELECT question, evidence_json FROM consultations WHERE id = ?",
        (consultation_id,),
    ).fetchone()
    if not row:
        raise ValueError("Consultation not found.")
    question, evidence_json = row
    return {
        "task_type": "consultation",
        "question": question,
        "evidence": json.loads(evidence_json),
    }


def validate(result, request_payload):
    """Strictly validate model consultation output against its retrieved evidence snapshot."""
    if not isinstance(result, dict):
        raise ValueError("Consultation result must be an object.")
    if set(result.keys()) != _EXPECTED_KEYS:
        raise ValueError("Consultation result has unexpected or missing fields.")
    status = result["status"]
    if status not in ("answered", "abstained"):
        raise ValueError("Consultation status must be answered or abstained.")
    answer = result["answer"]
    if not isinstance(answer, str) or not answer.strip() or len(answer) > MAX_ANSWER:
        raise ValueError(f"Consultation needs a bounded non-empty answer (1–{MAX_ANSWER} chars).")
    uncertainty = result["uncertainty"]
    if not isinstance(uncertainty, str) or not uncertainty.strip() or len(uncertainty) > MAX_UNCERTAINTY:
        raise ValueError(f"Consultation needs a bounded non-empty uncertainty note (1–{MAX_UNCERTAINTY} chars).")
    disagreement = result["disagreement"]
    weak_evidence = result["weak_evidence"]
    if type(disagreement) is not bool or type(weak_evidence) is not bool:
        raise ValueError("Consultation disagreement and weak_evidence must be booleans.")
    raw_citations = result["citations"]
    if not isinstance(raw_citations, list) or len(raw_citations) > MAX_CITATIONS:
        raise ValueError(f"Consultation citations must be a list of at most {MAX_CITATIONS} items.")

    evidence_by_id = {entry["id"]: entry for entry in request_payload.get("evidence", [])}
    citations = []
    for index, citation in enumerate(raw_citations, 1):
        if not isinstance(citation, dict) or set(citation.keys()) != _CITATION_KEYS:
            raise ValueError(f"Invalid citation #{index}.")
        eid = citation["evidence_id"]
        quote = citation["quote"]
        if not isinstance(eid, str) or eid not in evidence_by_id:
            raise ValueError(f"Citation #{index} references unknown or unretrieved evidence.")
        if not isinstance(quote, str) or not quote.strip() or len(quote) > MAX_QUOTE:
            raise ValueError(f"Citation #{index} requires a bounded non-empty quote.")
        norm_quote = _normalize_text(quote)
        norm_source = _normalize_text(evidence_by_id[eid].get("text", ""))
        if not norm_quote or norm_quote not in norm_source:
            raise ValueError(f"Citation #{index} quote does not appear in the retrieved evidence text.")
        citations.append({"evidence_id": eid, "quote": quote.strip()})

    if status == "answered" and not citations:
        raise ValueError("An answered consultation requires at least one verifiable citation.")
    if status == "abstained" and citations:
        raise ValueError("An abstained consultation must not include citations.")

    answer = answer.strip()
    uncertainty = uncertainty.strip()
    if status == "answered" and citations:
        cited_items = [evidence_by_id[c["evidence_id"]] for c in citations]
        all_non_full = all(
            item["kind"] == "passage" and item.get("coverage") != "full"
            for item in cited_items
        )
        all_truncated = all(bool(item.get("truncated", False)) for item in cited_items)
        if all_non_full or all_truncated:
            weak_evidence = True
            lower_u = uncertainty.casefold()
            if not any(hint in lower_u for hint in _PARTIAL_HINTS):
                reasons = []
                if all_non_full:
                    labels = ", ".join(sorted({item.get("coverage") or "unknown" for item in cited_items}))
                    reasons.append(f"non-full coverage ({labels})")
                if all_truncated:
                    reasons.append("truncated excerpt")
                caveat = f" Partial coverage caveat: all cited evidence is {' and '.join(reasons)}; conclusions may be incomplete."
                if len(uncertainty) + len(caveat) > MAX_UNCERTAINTY:
                    uncertainty = uncertainty[: MAX_UNCERTAINTY - len(caveat)].rstrip() + caveat
                else:
                    uncertainty += caveat

    return {
        "status": status,
        "answer": answer,
        "uncertainty": uncertainty,
        "disagreement": disagreement,
        "weak_evidence": weak_evidence,
        "citations": citations,
    }


def _status_badge(status):
    cls = "consult-badge"
    if status == "answered":
        cls += " consult-badge-answered"
    elif status in ("abstained", "needs_owner_action", "retry_at"):
        cls += " consult-badge-abstained"
    return f'<span class="{cls}">{_esc(status)}</span>'


def _render_index(connection):
    rows = connection.execute(
        "SELECT c.id, c.question, c.status, c.citations_json, c.created_at, j.status "
        "FROM consultations c LEFT JOIN jobs j ON j.consultation_id = c.id "
        "ORDER BY c.id DESC LIMIT 20"
    ).fetchall()
    recent = ""
    if rows:
        items = []
        for cid, question, c_status, citations_json, created_at, j_status in rows:
            effective = j_status if (c_status == "waiting" and j_status) else c_status
            try:
                cite_count = len(json.loads(citations_json or "[]"))
            except ValueError:
                cite_count = 0
            snippet = question if len(question) <= 180 else question[:177] + "…"
            items.append(
                '<li class="consult-item">'
                f'<a href="/consult/{cid}"><strong>{_esc(snippet)}</strong></a>'
                f'<div class="consult-badges">{_status_badge(effective)}'
                f'<span class="meta">{cite_count} {"citation" if cite_count == 1 else "citations"} · {_esc(created_at)}</span></div>'
                '</li>'
            )
        recent = f'<section class="consult-card"><h2>Recent consultations</h2><ul class="consult-list">{"".join(items)}</ul></section>'
    else:
        recent = '<section class="consult-card"><h2>Recent consultations</h2><p class="meta">No questions asked yet.</p></section>'

    body = (
        _CSS
        + '<div class="consult-wrap">'
        '<p class="meta"><a href="/library">← Knowledge library</a> · <a href="/processing">Processing &amp; usage</a></p>'
        '<section class="consult-card">'
        '<p class="eyebrow">GROUNDED CONSULTATION</p>'
        '<h1>Ask a question</h1>'
        '<div class="consult-badges"><span class="consult-badge consult-badge-separate">Generated consultation answer · separate from published knowledge</span></div>'
        '<p class="lead">Answers are drawn only from matching reviewed knowledge pages and retained passages, with clickable links and uncertainty. '
        'Asking a question never creates or modifies published knowledge pages, drafts, or proposals.</p>'
        '<form method="post" action="/consult" class="consult-form">'
        '<label for="consult-question">Question (1–500 characters)</label>'
        f'<textarea id="consult-question" name="question" maxlength="{MAX_QUESTION}" required placeholder="What does the retained evidence say about…"></textarea>'
        '<div><button type="submit" class="btn primary">Ask question</button></div>'
        '</form></section>'
        + recent
        + '</div>'
    )
    return "Ask a question", body


def _render_detail(connection, consultation_id):
    row = connection.execute(
        "SELECT c.id, c.question, c.evidence_json, c.status, c.answer, c.uncertainty, "
        "c.citations_json, c.disagreement, c.weak_evidence, c.model, c.created_at, c.answered_at, "
        "j.id, j.status, j.last_error, j.retry_at "
        "FROM consultations c LEFT JOIN jobs j ON j.consultation_id = c.id "
        "WHERE c.id = ?",
        (consultation_id,),
    ).fetchone()
    if not row:
        return None
    (
        cid, question, evidence_json, c_status, answer, uncertainty,
        citations_json, disagreement, weak_evidence, model, created_at, answered_at,
        job_id, job_status, job_error, job_retry_at,
    ) = row
    effective = job_status if (c_status == "waiting" and job_status) else c_status
    evidence = json.loads(evidence_json or "[]")
    evidence_by_id = {entry["id"]: entry for entry in evidence}
    citations = json.loads(citations_json or "[]")

    badges = [
        '<span class="consult-badge consult-badge-separate">Generated consultation answer · separate from published knowledge</span>',
        _status_badge(effective),
    ]
    if disagreement:
        badges.append('<span class="consult-badge consult-badge-disagree">Disagreement</span>')
    if weak_evidence:
        badges.append('<span class="consult-badge consult-badge-warn">Weak evidence</span>')

    status_notice = ""
    if effective in ("waiting", "running"):
        status_notice = (
            f'<p class="meta">This consultation is <strong>{_esc(effective)}</strong> in the shared worker queue. '
            '<a href="/processing">Processing &amp; usage</a></p>'
        )
    elif effective in ("retry_at", "needs_owner_action", "superseded"):
        err_text = redact_text(job_error) if job_error else "See Processing & usage for details."
        status_notice = (
            f'<p class="warning"><strong>{_esc(effective)}:</strong> {_esc(err_text)} '
            '<a href="/processing">Open Processing &amp; usage</a></p>'
        )

    answer_card = ""
    if answer is not None:
        answer_card = (
            '<section class="consult-card">'
            '<h2>Answer</h2>'
            f'<div class="consult-answer">{_esc(answer)}</div>'
            '<h3>Uncertainty &amp; limitations</h3>'
            f'<p>{_esc(uncertainty or "")}</p>'
            f'<p class="meta">Asked {_esc(created_at)}'
            + (f' · Answered {_esc(answered_at)}' if answered_at else "")
            + (f' · Model: {_esc(model)}' if model else " · No model inference")
            + '</p></section>'
        )

    citations_card = ""
    if citations:
        cite_items = []
        for cite in citations:
            entry = evidence_by_id.get(cite["evidence_id"])
            if not entry:
                continue
            kind_label = "Reviewed page" if entry["kind"] == "page" else "Retained passage"
            coverage_label = entry.get("coverage") or "unknown"
            cite_items.append(
                '<li class="consult-item">'
                f'<a href="{_esc(entry["href"])}"><strong>{_esc(entry["title"])}</strong></a>'
                f' <span class="meta">· {_esc(kind_label)} · coverage: {_esc(coverage_label)} · {_esc(entry["id"])}</span>'
                f'<blockquote class="consult-quote">{_esc(cite["quote"])}</blockquote>'
                '</li>'
            )
        citations_card = f'<section class="consult-card"><h2>Citations ({len(cite_items)})</h2><ul class="consult-list">{"".join(cite_items)}</ul></section>'

    if evidence:
        ev_items = []
        for entry in evidence:
            kind_label = "Reviewed page" if entry["kind"] == "page" else "Retained passage"
            coverage_label = entry.get("coverage") or "unknown"
            ev_items.append(
                '<li class="consult-item">'
                f'<a href="{_esc(entry["href"])}"><strong>{_esc(entry["title"])}</strong></a>'
                f' <span class="meta">· {_esc(kind_label)} · coverage: {_esc(coverage_label)} · {_esc(entry["id"])}</span>'
                f'<blockquote class="consult-quote">{_esc(entry["text"])}</blockquote>'
                '</li>'
            )
        evidence_card = f'<section class="consult-card"><h2>Retrieved evidence snapshot ({len(evidence)})</h2><ul class="consult-list">{"".join(ev_items)}</ul></section>'
    else:
        evidence_card = (
            '<section class="consult-card"><h2>Retrieved evidence snapshot (0)</h2>'
            '<p class="meta">No matching reviewed knowledge pages or retained passages were found.</p></section>'
        )

    body = (
        _CSS
        + '<div class="consult-wrap">'
        '<p class="meta"><a href="/consult">← Ask another question</a> · <a href="/library">Knowledge library</a> · '
        '<a href="/processing">Processing &amp; usage</a></p>'
        '<section class="consult-card">'
        f'<p class="eyebrow">CONSULTATION #{cid}</p>'
        f'<h1>{_esc(question)}</h1>'
        f'<div class="consult-badges">{"".join(badges)}</div>'
        + status_notice
        + (f'<p class="meta">Job #{job_id} · Retry at: {_esc(job_retry_at)}</p>' if job_id and job_retry_at else "")
        + '</section>'
        + answer_card
        + citations_card
        + evidence_card
        + '</div>'
    )
    return f"Consultation #{cid}", body


def render(connection, path):
    """Render GET /consult or GET /consult/<id>; return None for unrelated routes."""
    route = urlsplit(path).path
    if route == "/consult":
        return _render_index(connection)
    match = re.fullmatch(r"/consult/(\d+)", route)
    if match:
        raw_id = match[1]
        if len(raw_id) > 19 or not (0 < int(raw_id) <= 2**63 - 1):
            return None
        return _render_detail(connection, int(raw_id))
    return None

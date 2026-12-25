"""Read-only Library retrieval shared by browser and local consultation."""
import re

from .pagination import PAGE_SIZE
from .workspace_queries import matching_page_ids, matching_source_ids

SCOPES = ('all', 'sources', 'pages', 'passages')
MAX_QUERY = 512

_PASSAGES = """
SELECT p.id, v.id, v.item_id, v.title, v.coverage, p.text
FROM passages p JOIN source_versions v ON v.id=p.version_id
"""
_PAGES = """
SELECT v.id, p.id, p.title, v.body
FROM page_versions v JOIN grouped_pages p ON p.id=v.page_id
"""


def _excerpt(text, query, size):
    start = max(0, text.casefold().find(query.casefold()) - 80) if query else 0
    return dict(text=text[start:start + size], truncated=start > 0 or len(text) > size)


def _passage(row, query='', size=4096):
    pid, version, item, title, coverage, text = row
    return dict(id=f'passage:{pid}', href=f'/sources/{version}#passage-{pid}',
                item_id=item, version_id=version, title=title[:300], coverage=coverage,
                **_excerpt(text, query, size))


def _page(row, query='', size=4096):
    version, pid, title, text = row
    return dict(id=f'page:{version}', href=f'/pages/{pid}/versions/{version}',
                page_id=pid, title=title[:300], **_excerpt(text, query, size))


def lookup_evidence(connection, evidence_id):
    """Resolve a published page version or retained passage, including older versions."""
    if not isinstance(evidence_id, str) or not re.fullmatch(r'(page|passage):[1-9][0-9]{0,18}', evidence_id):
        return None
    kind, number = evidence_id.split(':')
    sql, render = ((_PAGES + ' WHERE v.id=?', _page) if kind == 'page' else
                   (_PASSAGES + ' WHERE p.id=?', _passage))
    row = connection.execute(sql, (number,)).fetchone()
    return render(row) if row else None


def search(connection, query, *, scope='all', limit=20, offset=0):
    """Literal search, paginated independently per scope. Blank input browses the Library."""
    if (scope not in SCOPES or not isinstance(query, str) or len(query) > MAX_QUERY
            or type(limit) is not int or not 1 <= limit <= PAGE_SIZE + 1
            or type(offset) is not int or not 0 <= offset <= PAGE_SIZE * 1000000):
        raise ValueError('Invalid Library search')
    query = query.strip()
    results = dict(sources=[], pages=[], passages=[])
    if scope in ('all', 'sources'):
        ids = matching_source_ids(connection, query, limit=limit, offset=offset)
        results['sources'] = [dict(id=f'source:{i}', item_id=i, href=f'/items/{i}') for i in ids]
    if scope in ('all', 'pages'):
        ids = matching_page_ids(connection, query, limit=limit, offset=offset)
        if ids:
            rows = connection.execute(
                _PAGES + ' WHERE p.id IN (' + ','.join('?' for _ in ids) + ') '
                'AND v.id=(SELECT MAX(id) FROM page_versions WHERE page_id=p.id) ORDER BY p.topic,p.id', ids)
            results['pages'] = [_page(row, query, 600) for row in rows]
    if scope in ('all', 'passages'):
        connection.create_function('casefold', 1, lambda value: (value or '').casefold(), deterministic=True)
        rows = connection.execute(
            _PASSAGES + ' WHERE instr(casefold(p.text),?) ORDER BY p.id DESC LIMIT ? OFFSET ?',
            (query.casefold(), limit, offset))
        results['passages'] = [_passage(row, query, 600) for row in rows]
    return results

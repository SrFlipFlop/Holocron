"""Owner priorities: editable interests, projects, goals and ongoing questions.

Priorities are the owner's statement of current work. Later curator features
(ratings, reading selections, practical exercises) read them through
``active()``, ``get()`` and ``by_kind()``; archived entries stay retained and
recoverable but are never returned as active.
"""
from datetime import datetime, timezone
from html import escape
import re
from urllib.parse import urlsplit

KINDS = ('interest', 'project', 'goal', 'question')
KIND_LABELS = {'interest': 'Interest', 'project': 'Project', 'goal': 'Goal', 'question': 'Ongoing question'}
KIND_HELP = {
    'interest': 'A subject you want to keep learning about.',
    'project': 'Work in progress that reading could inform.',
    'goal': 'An outcome you want to reach or a skill to build.',
    'question': 'Something you are still trying to answer.',
}
MAX_TITLE = 200
MAX_DESCRIPTION = 2000
MAX_LISTED = 200

_COLUMNS = 'id, kind, title, description, created_at, updated_at, archived_at'
_ORDER = ("ORDER BY CASE kind WHEN 'interest' THEN 0 WHEN 'project' THEN 1 "
          "WHEN 'goal' THEN 2 ELSE 3 END, LOWER(title), id")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _row(row):
    if row is None:
        return None
    keys = ('id', 'kind', 'title', 'description', 'created_at', 'updated_at', 'archived_at')
    record = dict(zip(keys, row))
    record['active'] = record['archived_at'] is None
    return record


def _validate_id(priority_id):
    if type(priority_id) is not int or not 1 <= priority_id < 2**63:
        raise ValueError('Choose an existing priority.')
    return priority_id


def _clean(kind, title, description):
    if kind not in KINDS:
        raise ValueError('Choose interest, project, goal or ongoing question.')
    if not isinstance(title, str) or not isinstance(description, str):
        raise ValueError(f'Enter a title of 1–{MAX_TITLE} characters.')
    title = ' '.join(title.split())
    if not title or len(title) > MAX_TITLE or not title.isprintable():
        raise ValueError(f'Enter a title of 1–{MAX_TITLE} printable characters.')
    description = description.replace('\r\n', '\n').strip()
    if len(description) > MAX_DESCRIPTION or not all(c.isprintable() or c in '\n\t' for c in description):
        raise ValueError(f'Keep the description under {MAX_DESCRIPTION} printable characters.')
    return kind, title, description


def _ensure_unique(connection, kind, title, exclude=None):
    clash = connection.execute(
        'SELECT 1 FROM priorities WHERE archived_at IS NULL AND kind=? AND LOWER(title)=LOWER(?) AND id IS NOT ?',
        (kind, title, exclude)).fetchone()
    if clash:
        raise ValueError(f'An active {KIND_LABELS[kind].lower()} with this title already exists.')


def _require(connection, priority_id):
    record = get(connection, priority_id)
    if record is None:
        raise ValueError('Choose an existing priority.')
    return record


# ---- Query API reused by ratings, selections and exercises -------------------------------------

def get(connection, priority_id):
    """Return one priority (active or archived) as a dict, or None."""
    _validate_id(priority_id)
    return _row(connection.execute(f'SELECT {_COLUMNS} FROM priorities WHERE id=?', (priority_id,)).fetchone())


def active(connection, kinds=None):
    """Return active priorities in stable kind/title order, optionally limited to some kinds."""
    kinds = tuple(KINDS if kinds is None else kinds)
    if not kinds or any(kind not in KINDS for kind in kinds):
        raise ValueError('Choose interest, project, goal or ongoing question.')
    marks = ','.join('?' * len(kinds))
    rows = connection.execute(
        f'SELECT {_COLUMNS} FROM priorities WHERE archived_at IS NULL AND kind IN ({marks}) {_ORDER}', kinds)
    return [_row(row) for row in rows]


def archived(connection):
    """Return archived priorities, most recently archived first."""
    rows = connection.execute(
        f'SELECT {_COLUMNS} FROM priorities WHERE archived_at IS NOT NULL ORDER BY archived_at DESC, id DESC LIMIT ?',
        (MAX_LISTED,))
    return [_row(row) for row in rows]


def by_kind(connection):
    """Return active priorities grouped as {kind: [priority, ...]} with every kind present."""
    grouped = {kind: [] for kind in KINDS}
    for record in active(connection):
        grouped[record['kind']].append(record)
    return grouped


def active_count(connection):
    return connection.execute('SELECT COUNT(*) FROM priorities WHERE archived_at IS NULL').fetchone()[0]


# ---- Commands (caller owns the write transaction) ----------------------------------------------

def create(connection, kind, title, description='', *, now=None):
    kind, title, description = _clean(kind, title, description)
    if active_count(connection) >= MAX_LISTED:
        raise ValueError(f'Archive a priority first; at most {MAX_LISTED} can be active.')
    _ensure_unique(connection, kind, title)
    stamp = now or _now()
    cursor = connection.execute(
        'INSERT INTO priorities(kind, title, description, created_at, updated_at) VALUES (?,?,?,?,?)',
        (kind, title, description, stamp, stamp))
    return cursor.lastrowid


def update(connection, priority_id, kind, title, description='', *, now=None):
    record = _require(connection, priority_id)
    kind, title, description = _clean(kind, title, description)
    if record['active']:
        _ensure_unique(connection, kind, title, exclude=priority_id)
    connection.execute('UPDATE priorities SET kind=?, title=?, description=?, updated_at=? WHERE id=?',
                       (kind, title, description, now or _now(), priority_id))


def archive(connection, priority_id, *, now=None):
    record = _require(connection, priority_id)
    if record['active']:
        stamp = now or _now()
        connection.execute('UPDATE priorities SET archived_at=?, updated_at=? WHERE id=?',
                           (stamp, stamp, priority_id))


def restore(connection, priority_id, *, now=None):
    record = _require(connection, priority_id)
    if not record['active']:
        if active_count(connection) >= MAX_LISTED:
            raise ValueError(f'Archive a priority first; at most {MAX_LISTED} can be active.')
        _ensure_unique(connection, record['kind'], record['title'], exclude=priority_id)
        connection.execute('UPDATE priorities SET archived_at=NULL, updated_at=? WHERE id=?',
                           (now or _now(), priority_id))


# ---- HTTP -------------------------------------------------------------------------------------

_POST_ROUTE = re.compile(r'/priorities(?:/(\d{1,19})(?:/(archive|restore))?)?')


def match_post(path):
    """Return (priority_id or None, action) for a priorities POST path, else None."""
    match = _POST_ROUTE.fullmatch(path)
    if not match:
        return None
    raw_id, action = match.groups()
    if raw_id is None:
        return None, 'create'
    if not 0 < int(raw_id) < 2**63:
        return None
    return int(raw_id), action or 'update'


def handle_post(connection, route, fields):
    """Apply one validated form under the caller's write transaction and return the redirect."""
    priority_id, action = route
    if any(len(values) != 1 for values in fields.values()):
        raise ValueError('Submit each field once.')
    values = {key: value[0] for key, value in fields.items()}
    if action in ('archive', 'restore'):
        if values:
            raise ValueError('Submit the archive form.')
        (archive if action == 'archive' else restore)(connection, priority_id)
        return '/priorities#archived' if action == 'archive' else f'/priorities#priority-{priority_id}'
    if not {'kind', 'title'} <= set(values) <= {'kind', 'title', 'description'}:
        raise ValueError('Choose a kind and enter a title.')
    args = (values['kind'], values['title'], values.get('description', ''))
    if action == 'create':
        priority_id = create(connection, *args)
    else:
        update(connection, priority_id, *args)
    return f'/priorities#priority-{priority_id}'


_CSS = """<style>
.prio-wrap{max-width:52rem;display:grid;gap:1.1rem}
.prio-card{background:var(--surface,#131823);border:1px solid var(--border,rgba(255,255,255,.08));border-radius:.75rem;padding:1.1rem 1.25rem;overflow-wrap:anywhere}
.prio-card h1,.prio-card h2,.prio-card h3{margin-top:0}
.prio-form{display:grid;gap:.65rem}
.prio-form label{display:grid;gap:.3rem}
.prio-form textarea{width:100%;box-sizing:border-box;min-height:4.5rem}
.prio-form input,.prio-form select{width:100%;box-sizing:border-box}
.prio-list{list-style:none;margin:0;padding:0;display:grid;gap:.75rem}
.prio-item{border-top:1px solid var(--border,rgba(255,255,255,.08));padding-top:.7rem}
.prio-item:first-child{border-top:0;padding-top:0}
.prio-desc{white-space:pre-wrap;margin:.3rem 0;color:var(--ink-2,#a5b0c4)}
.prio-actions{display:flex;flex-wrap:wrap;gap:.5rem;align-items:center}
.prio-actions form{margin:0}
.prio-card summary h2{display:inline}
@media (max-width:860px){.prio-card{padding:.9rem 1rem}.prio-actions .btn{flex:1 1 auto}}
</style>"""


def _esc(value):
    return escape(str(value), quote=True)


def _kind_select(selected, field_id):
    options = ''.join(
        f'<option value="{kind}"{" selected" if kind == selected else ""}>{KIND_LABELS[kind]}</option>'
        for kind in KINDS)
    return f'<label for="{field_id}">Kind<select id="{field_id}" name="kind" required>{options}</select></label>'


def _form(action, record=None, prefix='new'):
    record = record or {'kind': 'interest', 'title': '', 'description': ''}
    button = 'Save changes' if prefix != 'new' else 'Add priority'
    return (
        f'<form class="prio-form" method="post" action="{action}">'
        + _kind_select(record['kind'], f'{prefix}-kind')
        + f'<label for="{prefix}-title">Title<input id="{prefix}-title" name="title" required '
        f'maxlength="{MAX_TITLE}" value="{_esc(record["title"])}"></label>'
        f'<label for="{prefix}-description">Description (optional)<textarea id="{prefix}-description" '
        f'name="description" maxlength="{MAX_DESCRIPTION}">{_esc(record["description"])}</textarea></label>'
        f'<div class="prio-actions"><button class="btn primary" type="submit">{button}</button></div></form>'
    )


def _item(record):
    pid = record['id']
    description = f'<p class="prio-desc">{_esc(record["description"])}</p>' if record['description'] else ''
    if record['active']:
        meta = f'Added {_esc(record["created_at"][:10])} · Updated {_esc(record["updated_at"][:10])}'
        actions = (f'<a class="btn sm" href="/priorities/{pid}">Edit</a>'
                   f'<form method="post" action="/priorities/{pid}/archive">'
                   '<button class="btn ghost sm" type="submit">Archive</button></form>')
    else:
        meta = (f'{KIND_LABELS[record["kind"]]} · Archived {_esc(record["archived_at"][:10])} · '
                'Inactive: not used for suggestions')
        actions = (f'<form method="post" action="/priorities/{pid}/restore">'
                   '<button class="btn sm" type="submit">Restore</button></form>')
    return (f'<li class="prio-item" id="priority-{pid}"><strong>{_esc(record["title"])}</strong>'
            f'{description}<p class="meta">{meta}</p><div class="prio-actions">{actions}</div></li>')


_EMPTY = (
    '<section class="prio-card prio-empty"><h2>No active priorities yet</h2>'
    '<p>Priorities tell Holocron what matters to you right now. Add the interests you follow, projects you are '
    'working on, goals you want to reach and questions you are still trying to answer.</p>'
    '<p>Holocron will use active priorities to explain how well library items align with your current work and '
    'to choose short reading selections. Archived priorities are kept but ignored until you restore them.</p>'
    '</section>'
)


def _render_index(connection, draft=None):
    groups = by_kind(connection)
    sections = []
    for kind in KINDS:
        items = groups[kind]
        if not items:
            continue
        sections.append(
            f'<section class="prio-card" aria-labelledby="kind-{kind}"><h2 id="kind-{kind}">'
            f'{KIND_LABELS[kind]}s <span class="muted">({len(items)})</span></h2>'
            f'<p class="meta">{KIND_HELP[kind]}</p>'
            f'<ul class="prio-list">{"".join(_item(r) for r in items)}</ul></section>')
    hidden = archived(connection)
    archived_total = connection.execute('SELECT COUNT(*) FROM priorities WHERE archived_at IS NOT NULL').fetchone()[0]
    archive_html = (
        '<section class="prio-card" id="archived" aria-labelledby="archived-title">'
        f'<details><summary><h2 id="archived-title">Archived ({archived_total})</h2></summary>'
        '<p class="meta">Archived priorities are kept for reference but are inactive. Restore one to use it again.</p>'
        f'<ul class="prio-list">{"".join(_item(r) for r in hidden)}</ul></details></section>'
        if hidden else '')
    kinds_help = ''.join(f'<li><strong>{KIND_LABELS[k]}</strong> — {KIND_HELP[k]}</li>' for k in KINDS)
    body = (
        _CSS + '<div class="prio-wrap">'
        '<section class="prio-card"><p class="eyebrow">PRIVATE</p><h1>Priorities</h1>'
        '<p class="meta">Your current interests, projects, goals and ongoing questions. Only you can see them.</p>'
        '<p class="meta">Item ratings compare active priorities with your library on this device; '
        'priorities are not sent to a provider.</p>'
        '</section>'
        + (''.join(sections) or _EMPTY)
        + '<section class="prio-card" aria-labelledby="add-title"><h2 id="add-title">Add a priority</h2>'
        f'<ul class="meta">{kinds_help}</ul>' + _form('/priorities', draft) + '</section>'
        + archive_html + '</div>'
    )
    return 'Priorities', body


def _render_edit(connection, priority_id, draft=None):
    record = get(connection, priority_id)
    if record is None:
        return None
    draft = {**record, **draft} if draft else record
    state = '' if record['active'] else (
        '<p class="warning">This priority is archived and inactive. Saving keeps it archived.</p>')
    body = (
        _CSS + '<div class="prio-wrap"><p class="meta"><a href="/priorities">← All priorities</a></p>'
        f'<section class="prio-card"><p class="eyebrow">{_esc(KIND_LABELS[record["kind"]]).upper()}</p>'
        f'<h1>Edit priority</h1>{state}'
        + _form(f'/priorities/{priority_id}', draft, prefix=f'p{priority_id}') + '</section></div>'
    )
    return 'Edit priority', body


def render(connection, path):
    """Render GET /priorities or GET /priorities/<id>; return None for unrelated routes."""
    route = urlsplit(path).path
    if route == '/priorities':
        return _render_index(connection)
    match = re.fullmatch(r'/priorities/(\d{1,19})', route)
    if match and 0 < int(match[1]) < 2**63:
        return _render_edit(connection, int(match[1]))
    return None


def render_error(connection, route, fields, error):
    """Re-render the submitted form with the owner's input kept and the error announced."""
    priority_id, action = route
    draft = None
    if action in ('create', 'update'):
        draft = {key: (fields.get(key) or [''])[0] for key in ('title', 'description')}
        kind = (fields.get('kind') or [''])[0]
        draft['kind'] = kind if kind in KINDS else 'interest'
    rendered = None
    if priority_id is not None and action == 'update':
        rendered = _render_edit(connection, priority_id, draft)
    if rendered is None:
        rendered = _render_index(connection, draft if action == 'create' else None)
    title, body = rendered
    return title, f'<p class="warning" role="alert">{_esc(error)}</p>' + body

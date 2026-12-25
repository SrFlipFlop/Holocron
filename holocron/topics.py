"""Owner grouping is independent of evidence and publication history."""
import hashlib
from collections import defaultdict
from html import escape
from urllib.parse import urlencode
from . import compilation


def _hidden(fields):
    return ''.join(f'<input type="hidden" name="{key}" value="{escape(value)}">'
                   for key, value in fields.items())


def controls(name, items):
    options = ''.join(f'<option value="{i["id"]}">#{i["id"]} · {escape(i["title"] or i["original_url"])}</option>'
                      for i in items)
    body = '<section class="topic-card topic-controls"><h2>Organize topic</h2>'
    form = '<form method="post" action="/topics/change">' + _hidden(dict(source=name))
    if options:
        body += (form + _hidden(dict(action='move'))
                 + f'<label>Source item<select name="item">{options}</select></label>'
                 '<label>Destination topic<input required maxlength="160" name="target"></label>'
                 '<button class="btn">Preview move</button></form>')
    return (body + form + '<label>New name or existing topic<input required maxlength="160" name="target"></label>'
            '<button class="btn" name="action" value="rename">Preview rename</button>'
            '<button class="btn" name="action" value="merge">Preview merge</button></form></section>')


def change(connection, fields):
    """Validate and apply the same preview under the caller's write transaction."""
    confirm = fields.pop('confirm', None)
    action = fields.get('action')
    expected = {'action', 'source', 'target'}
    if action == 'move':
        expected.add('item')
    if action not in ('move', 'rename', 'merge') or set(fields) != expected:
        raise ValueError('Choose a topic change.')
    source = fields['source']
    target = fields['target'].strip()
    if not target or len(target) > 160 or target.casefold() == source.casefold() or not target.isprintable():
        raise ValueError('Choose a different topic of 1–160 printable characters.')

    groups = defaultdict(set)
    for name, item in connection.execute('SELECT topic,item_id FROM topic_memberships'):
        groups[name].add(item)
    pages = connection.execute('SELECT topic,id,title FROM grouped_pages ORDER BY id').fetchall()
    names = set(groups) | {name for name, _, _ in pages}
    if source not in names:
        raise ValueError('Choose a current topic.')
    reserved = {row[0] for row in connection.execute('SELECT original FROM topic_aliases')}
    if target not in names and any(n.casefold() == target.casefold() for n in names | reserved):
        raise ValueError('Name already used. Choose the exact current topic name or a new name.')
    if action == 'rename' and target in names:
        raise ValueError('Topic already exists. Preview a merge instead.')
    if action == 'merge' and target not in names:
        raise ValueError('Choose an existing destination for a merge.')

    affected = groups[source]
    if action == 'move':
        if fields['item'] not in map(str, affected):
            raise ValueError('Choose a current member.')
        affected = {int(fields['item'])}
    preview = (f'<h1>Preview {action}</h1><p>{escape(source)} → {escape(target)}</p>'
               f'<p>Destination will contain {len(groups[target] | affected)} source items.</p>')
    for item in sorted(affected):
        preview += f'<p><a href="/items/{item}">Source item #{item}</a></p>'
        for name in sorted(groups):
            if name not in (source, target) and item in groups[name]:
                preview += f'<p class="warning">Also removes item #{item} from {escape(name)}.</p>'
    if action != 'move':
        preview += '<p>Future proposals using the old name will join the destination.</p>'
        for name, pid, title in pages:
            if name in (source, target):
                preview += f'<p>Linked page <a href="/pages/{pid}">{escape(title)}</a></p>'
    preview += '<p>Published pages, history and citations stay unchanged.</p>'
    snapshot = (sorted(fields.items()), sorted(groups[source]), sorted(groups[target]), preview)
    token = hashlib.sha256(repr(snapshot).encode()).hexdigest()
    location = '/topics?' + urlencode(dict(name=target))
    if confirm is None:
        return (preview + '<form method="post" action="/topics/change">'
                + _hidden(dict(fields, confirm=token))
                + f'<button class="btn primary">Confirm {action}</button></form>'
                + f'<a href="/topics?{urlencode(dict(name=source))}">Cancel</a>'), location
    if confirm != token:
        raise ValueError('Topics changed. Preview again.')

    affected_topics = {name for name, members in groups.items() if members & affected}
    before = compilation.snapshot(connection, affected_topics | {source, target})
    connection.executemany(
        'INSERT INTO topic_choices VALUES (?,?) ON CONFLICT(item_id) DO UPDATE SET topic=excluded.topic',
        ((item, target) for item in affected))
    if action != 'move':
        # Flatten aliases so a sequence of edits always resolves in one join.
        connection.execute('UPDATE topic_aliases SET topic=? WHERE topic=?', (target, source))
        connection.execute('INSERT INTO topic_aliases VALUES (?,?)', (source, target))
    compilation.refresh_changed(connection, before)
    return None, location

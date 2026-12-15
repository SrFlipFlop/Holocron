"""Bounded list navigation shared by private views."""
import html
from urllib.parse import urlencode

PAGE_SIZE = 50


def page_number(fields, key='page'):
    try:
        return min(1000000, max(1, int(fields.get(key, ['1'])[0])))
    except (ValueError, TypeError):
        return 1


def navigation(path, fields, page, has_next, *, key='page'):
    values = {name: entries[0] for name, entries in fields.items() if entries}
    links = []
    for number, label in ((page - 1, 'Previous page'), (page + 1, 'Next page')):
        if number < 1 or (number > page and not has_next):
            continue
        values[key] = str(number)
        href = html.escape(path + '?' + urlencode(values), quote=True)
        links.append(f'<a href="{href}">{label}</a>')
    return '<nav aria-label="List pages">' + ' · '.join(links) + '</nav>' if links else ''

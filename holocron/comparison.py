"""Compare cited draft claims without changing the retained draft."""
from html import escape
import re


def render(connection, claims):
    versions = {version for _, version, _ in claims}
    coverage = dict(connection.execute(
        f"SELECT id, coverage FROM source_versions WHERE id IN ({','.join('?' for _ in versions)})",
        tuple(versions)))
    groups = {}
    for text, version, pid in claims:
        match = re.fullmatch(r'(Supports|Contradicts): ([^|]+) \| Conditions: ([^|]+)', text)
        if match and all(field.strip() for field in match.groups()):
            stance, statement, scope = match.groups()
        else:
            stance, statement, scope = '', text, ''
        scopes = groups.setdefault((statement, bool(scope)), {})
        sides = scopes.setdefault(scope, {})
        sides.setdefault(stance, {})[version, pid] = None

    body = ''
    for (statement, structured), scopes in groups.items():
        if structured:
            body += f'<h3>{escape(statement)}</h3>'
            if len(scopes) > 1:
                body += '<p>Different conditions · compare each setting separately.</p>'
        for scope, sides in scopes.items():
            if scope:
                body += f'<h4>Conditions: {escape(scope)}</h4>'
            versions = {v for citations in sides.values() for v, _ in citations}
            if len(versions) > 1:
                if len(sides) > 1:
                    body += '<p><strong>Possible disagreement</strong> under matching conditions</p>'
                else:
                    label = 'Agreement under these conditions' if scope else 'Agreement on wording'
                    body += f'<p><strong>{label}</strong></p>'
            for stance, citations in sides.items():
                body += f'<p>{escape(stance or statement)}'
                for version, pid in citations:
                    body += (f' <a href="/sources/{version}#passage-{pid}">'
                             f'Source version {version} · passage {pid} · {escape(coverage[version])}</a>')
                body += '</p>'
    return body

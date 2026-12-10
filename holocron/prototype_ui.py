"""THROWAWAY: Holocron D/E refinement on /?variant=D. Owner prefers workbench plus topic landscape.
Run: python3 -m holocron.prototype_ui [--database PATH] [--access-file PATH]
Reads the optional MVP database as a snapshot; browser actions never write to it.
"""
import argparse
import base64
import hmac
import json
import mimetypes
import os
from pathlib import Path
import secrets
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

ASSETS = Path(__file__).with_name('prototype_ui_assets')


def snapshot(database):
    if not database:
        return []
    with sqlite3.connect(f'{Path(database).resolve().as_uri()}?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute('''SELECT i.id, i.original_url, v.id AS version_id, v.title, v.publisher, v.published_at,
            a.id AS analysis_id, a.brief_summary, a.detailed_summary, p.topic
            FROM source_items i JOIN source_versions v ON v.item_id=i.id
            JOIN analyses a ON a.version_id=v.id LEFT JOIN proposals p ON p.analysis_id=a.id
            ORDER BY a.id DESC LIMIT 20''').fetchall()
        result = []
        seen = set()
        for row in rows:
            if row['id'] in seen:
                continue
            seen.add(row['id'])
            claims = []
            for claim in db.execute('SELECT text,passage_ordinal FROM claims WHERE analysis_id=?', (row['analysis_id'],)):
                evidence = db.execute('SELECT ordinal,text FROM passages WHERE version_id=? AND ordinal BETWEEN ? AND ? ORDER BY ordinal',
                    (row['version_id'], max(1, claim['passage_ordinal']-1), claim['passage_ordinal']+2)).fetchall()
                claims.append({'text': claim['text'], 'evidence': '\n'.join(f'[{p[0]}] {p[1]}' for p in evidence)})
            result.append(dict(id=str(row['id']), title=row['title'], publisher=row['publisher'], url=row['original_url'],
                topic=row['topic'] or 'Unsorted', published_at=row['published_at'], status='ready', summary=row['brief_summary'], detail=row['detailed_summary'],
                claims=claims, takeaways=[dict(kind=t[0], text=t[1]) for t in db.execute('SELECT kind,text FROM takeaways WHERE analysis_id=? ORDER BY ordinal', (row['analysis_id'],))], tags=['Database design', 'Portability'], sample=False))
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8766)
    parser.add_argument('--database', type=Path)
    parser.add_argument('--access-file', type=Path)
    args = parser.parse_args()
    if os.environ.get('HOLOCRON_ENV') == 'production':
        parser.error('This throwaway prototype is disabled in production.')
    password = json.loads(args.access_file.read_text())['password'] if args.access_file else os.environ.get('HOLOCRON_PASSWORD', secrets.token_urlsafe(12))
    data = json.dumps(snapshot(args.database), ensure_ascii=False).replace('<', '\\u003c')
    html = (ASSETS/'index.html').read_text().replace('__SNAPSHOT__', data)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            expected = 'Basic '+base64.b64encode(f'owner:{password}'.encode()).decode()
            if not hmac.compare_digest(self.headers.get('Authorization', ''), expected):
                self.send_response(401)
                self.send_header('WWW-Authenticate', 'Basic realm="Holocron prototype"')
                self.end_headers()
                return
            path = urlsplit(self.path).path
            if path == '/':
                body, mime = html.encode(), 'text/html; charset=utf-8'
            elif path.startswith('/assets/') and Path(path).name == path.removeprefix('/assets/'):
                file = ASSETS/Path(path).name
                if not file.is_file():
                    self.send_error(404)
                    return
                body, mime = file.read_bytes(), mimetypes.guess_type(file.name)[0] or 'application/octet-stream'
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'same-origin')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'none'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(('127.0.0.1', args.port), Handler) as server:
        print(f'Prototype: http://localhost:{args.port}/?variant=D&view=overview', flush=True)
        print(f'Local sign-in: owner / {password}', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()

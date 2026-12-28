"""Disposable, loopback-only browser study. Serve only the prototype assets."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import sys

assets = {"": ("index.html", "text/html"), "study.js": ("study.js", "text/javascript"),
          "study.css": ("study.css", "text/css")}


class Study(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/":
            self.send_response(302)
            self.send_header("Location", "/prototype/reading/" + self.path[1:])
            self.end_headers()
            return
        asset = assets.get(path.removeprefix("/prototype/reading/"))
        if not asset:
            self.send_error(404)
            return
        name, kind = asset
        body = Path(__file__).with_name(name).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'none'; style-src 'self' 'unsafe-inline'; form-action 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1]) if len(sys.argv)>1 else 48731), Study)
print(f"http://127.0.0.1:{server.server_port}/prototype/reading/", flush=True)
server.serve_forever()

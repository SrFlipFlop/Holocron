#!/usr/bin/env python3
"""Zero-dependency local HTTP server for the Holocron #87 UX/UI rethink prototypes.

Usage:
    python3 holocron/prototype_ux_rethink/serve.py [--port 48787]

Routes:
    /                               -> 302 redirect to /prototype/ux-rethink/?variant=R3-A
    /prototype/ux-rethink           -> 302 redirect to /prototype/ux-rethink/
    /prototype/ux-rethink/          -> index.html
    /prototype/ux-rethink/<asset>   -> static file from this directory (no-store)
"""
from __future__ import annotations

import argparse
import mimetypes
import os
import signal
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
PREFIX = "/prototype/ux-rethink"

mimetypes.add_type("text/javascript; charset=utf-8", ".js")
mimetypes.add_type("text/css; charset=utf-8", ".css")
mimetypes.add_type("text/html; charset=utf-8", ".html")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/json; charset=utf-8", ".json")


class PrototypeHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        if os.environ.get("PROTO_QUIET") == "1":
            return
        sys.stderr.write(f"[proto-87] {self.address_string()} - {format % args}\n")

    def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        path = parsed.path

        if path == "/" or path == "":
            self._redirect(f"{PREFIX}/?variant=R3-A")
            return
        if path == PREFIX:
            query = f"?{parsed.query}" if parsed.query else ""
            self._redirect(f"{PREFIX}/{query}")
            return
        if path == "/favicon.ico":
            self._send_bytes(204, "image/x-icon", b"")
            return

        if not path.startswith(f"{PREFIX}/"):
            self._send_bytes(404, "text/plain; charset=utf-8", b"Not found. Open /prototype/ux-rethink/?variant=R3-A\n")
            return

        rel = path[len(f"{PREFIX}/"):]
        if rel == "":
            rel = "index.html"

        candidate = (ROOT / rel).resolve()
        try:
            candidate.relative_to(ROOT)
        except ValueError:
            self._send_bytes(403, "text/plain; charset=utf-8", b"Forbidden\n")
            return

        if not candidate.is_file():
            self._send_bytes(404, "text/plain; charset=utf-8", b"Not found\n")
            return

        ctype, _ = mimetypes.guess_type(str(candidate))
        if not ctype:
            ctype = "application/octet-stream"
        elif ctype.startswith("text/") and "charset=" not in ctype:
            ctype = f"{ctype}; charset=utf-8"

        self._send_bytes(200, ctype, candidate.read_bytes())


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve the Holocron #87 UX/UI rethink prototypes.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "48787")), help="Port (default: 48787)")
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), PrototypeHandler)
    server.daemon_threads = True

    def _stop(_signum, _frame) -> None:
        raise SystemExit(0)

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    base = f"http://{args.host}:{args.port}{PREFIX}/"
    print(f"Holocron UX Rethink Prototype (#87) running at:")
    print(f"  Round 3 — R3-A (Wiki Prism): {base}?variant=R3-A")
    print(f"  Round 3 — R3-B (Clean Desk): {base}?variant=R3-B")
    print(f"  Round 2 preserved at ?variant=R2-A, ?variant=R2-B, ?variant=R2-C")
    print(f"  Round 1 preserved at ?variant=A, ?variant=B, ?variant=C")
    sys.stdout.flush()

    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Private browser capture backed by a durable SQLite inbox."""

import argparse
import base64
import hashlib
import hmac
import html
import json
import os
import re
import ssl
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import compilation, consultation, duplicates, exercises, priorities, ratings, reading, draft_review, learning, recall, revisits, acquisition_policy, mcp, processing_actions, topics, review, discovery, kev, source_links, activity, workspace, workspace_queries, reader_ui, runtime, recovery_http, recovery_ui
from .workspace import page
from . import capture_ui
from .agy_provider import AgyConfig, DEFAULT_AGY_HOME
from .supervisor import Supervisor
from .db import connect, initialize
from .schema import CORE_SCHEMA as SCHEMA
from .capture import (
    capture_post, capture, capture_with_outcome, capture_batch, follow_primary_source,
    recover_direct_link, select_social_source, supply_source_text,
    undo_intermediary_resolution,
)
from .urls import canonical_url


_POST_FORM_RE = re.compile(
    r'(<form\b[^>]*\bmethod=["\']?post["\']?[^>]*>)(.*?)(</form>)',
    re.IGNORECASE | re.DOTALL,
)
_CSRF_INPUT_RE = re.compile(r'<input\b[^>]*\bname=["\']csrf_token["\'][^>]*>', re.IGNORECASE)
_DEFAULT_CSP = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'"
_WORKSPACE_CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; form-action 'self'; base-uri 'none'"
_INTERACTIVE_CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'"
# A request body that is rejected unread is read and discarded (up to a cap)
# before the response is sent. Closing a socket with unread input makes the
# kernel reset the connection, so the client would see a broken pipe or reset
# instead of the error page. Larger declared bodies are not drained at all: the
# connection is simply closed. Before the owner is authenticated (and for every
# /mcp refusal) the cap is smaller, so an anonymous client cannot make the
# server read much. 256 KiB is the smallest round size above what loopback
# socket buffers already absorb (about 128 KiB), so a lapsed sign-in that posts
# a pasted text capture still sees the sign-in page. Draining also stops at the
# request timeout overall, not per read, so a trickling client cannot hold a
# thread open.
_MAX_DISCARDED_BODY = 4 * 1024 * 1024
_MAX_PRE_AUTH_DISCARDED_BODY = 256 * 1024


def _inject_csrf_tokens(body, token):
    hidden = f'<input type="hidden" name="csrf_token" value="{html.escape(token, quote=True)}">'

    def _replace(match):
        opening, inner, closing = match.groups()
        if _CSRF_INPUT_RE.search(inner):
            return match.group(0)
        return opening + hidden + inner + closing

    return _POST_FORM_RE.sub(_replace, body)


def _safe_return_to(raw, default="/settings"):
    """Accept only same-origin relative paths starting with a single slash."""
    if not isinstance(raw, str):
        return default
    if not raw.startswith("/") or raw.startswith("//"):
        return default
    if not raw.isascii() or not raw.isprintable() or "\\" in raw:
        return default
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return default
    if parsed.scheme or parsed.netloc:
        return default
    return raw


_apply_owner_retry_or_refresh = processing_actions.apply_owner_retry_or_refresh


def approve_personal_host(connection, raw_host, *, job_id=None, reason="", now=None):
    """Durably approve one exact normalized host for personal captures and resume eligible jobs."""
    host = acquisition_policy.normalize_personal_host(raw_host)
    if job_id is not None:
        job_row = connection.execute(
            "SELECT acquisition_scope FROM jobs WHERE id = ?",
            (int(job_id),),
        ).fetchone()
        if not job_row:
            raise ValueError("Job not found.")
        if job_row[0] != "personal":
            raise ValueError(
                "Personal host approval applies only to personal captures, not discovery or pre-upgrade restricted work."
            )
    if not isinstance(reason, str):
        raise ValueError("Host approval reason must be text.")
    clean_reason = reason.strip()[:200]
    now_dt = datetime.now(timezone.utc) if now is None else now
    now_iso = now_dt.isoformat()
    connection.execute(
        "INSERT INTO personal_approved_hosts (host, approved_at, reason) VALUES (?, ?, ?) "
        "ON CONFLICT(host) DO UPDATE SET approved_at = excluded.approved_at, "
        "reason = CASE WHEN excluded.reason <> '' THEN excluded.reason ELSE personal_approved_hosts.reason END",
        (host, now_iso, clean_reason),
    )
    eligible_rows = connection.execute(
        "SELECT j.id, j.item_id, j.refresh_requested FROM jobs j "
        "JOIN source_items i ON i.id = j.item_id "
        "WHERE j.status = 'needs_owner_action' "
        "AND j.acquisition_scope = 'personal' "
        "AND j.blocked_host = ? "
        "AND j.blocked_host_approvable = 1 "
        "AND i.status <> 'resolved' "
        "AND NOT EXISTS (SELECT 1 FROM source_associations sa "
        f"WHERE sa.origin_item_id = i.id AND sa.relation IN {source_links.RELATIONS_SQL}) "
        "ORDER BY j.id",
        (host,),
    ).fetchall()
    resumed = []
    deferred = []
    for jid, iid, refresh_req in eligible_rows:
        retry_at = processing_actions.apply_owner_retry_or_refresh(
            connection,
            jid,
            iid,
            refresh_requested=False,
            existing_refresh_requested=bool(refresh_req),
            now=now_dt,
        )
        if retry_at is not None:
            deferred.append(jid)
        else:
            resumed.append(jid)
    return {
        "approved": True,
        "host": host,
        "scope": "personal",
        "reason": clean_reason,
        "retention_notice": acquisition_policy.retention_notice(host),
        "resumed_job_ids": resumed,
        "deferred_job_ids": deferred,
    }


def revoke_personal_host(connection, raw_host):
    """Revoke one exact normalized personal-capture host approval without replaying jobs."""
    host = acquisition_policy.normalize_personal_host(raw_host)
    deleted = connection.execute(
        "DELETE FROM personal_approved_hosts WHERE host = ?",
        (host,),
    ).rowcount
    return {
        "revoked": bool(deleted),
        "host": host,
        "scope": "personal",
    }


class CaptureServer(ThreadingHTTPServer):
    database: Path
    password: str
    credentials: Path
    agy_config: AgyConfig
    request_timeout: float
    csrf_secret: bytes
    csrf_token: str
    supervisor: Supervisor


class CaptureHandler(BaseHTTPRequestHandler):
    server: CaptureServer

    def setup(self):
        self.request.settimeout(self.server.request_timeout)
        super().setup()

    def parse_request(self):
        self._body_pending = False
        self._discard_limit = _MAX_PRE_AUTH_DISCARDED_BODY
        if not super().parse_request():
            return False
        self._body_pending = (
            self.headers.get("Transfer-Encoding") is not None
            or self.headers.get("Content-Length", "").strip() not in ("", "0")
        )
        return True

    def mark_body_consumed(self):
        self._body_pending = False

    def discard_unread_body(self):
        """Drain a request body that will not be read, before responding.

        The connection is always closed afterwards. Bodies sent with
        Transfer-Encoding, with a missing, repeated or malformed
        Content-Length, or declared above the current cap are not read.
        """
        if not getattr(self, "_body_pending", False):
            return
        self._body_pending = False
        self.close_connection = True
        if self.headers.get("Transfer-Encoding") is not None:
            return
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1:
            return
        raw = lengths[0].strip()
        if not raw.isascii() or not raw.isdigit():
            return
        self._discard_body(int(raw))

    def _discard_body(self, size):
        """Drain a rejected request body, bounded by the current cap."""
        self._body_pending = False
        self.close_connection = True
        limit = getattr(self, "_discard_limit", _MAX_PRE_AUTH_DISCARDED_BODY)
        if size <= 0 or size > limit:
            return
        deadline = time.monotonic() + self.server.request_timeout
        remaining = size
        try:
            while remaining:
                left = deadline - time.monotonic()
                if left <= 0:
                    return
                self.connection.settimeout(left)
                chunk = self.rfile.read1(min(remaining, 65536))
                if not chunk:
                    return
                remaining -= len(chunk)
        except OSError:
            return

    def send_error(self, code, message=None, explain=None):
        self.discard_unread_body()
        super().send_error(code, message, explain)

    def authenticated(self):
        header = self.headers.get("Authorization", "")
        try:
            scheme, encoded = header.split(" ", 1)
            decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
            username, password = decoded.split(":", 1)
        except (ValueError, UnicodeError):
            password = ""
            scheme = ""
            username = ""
        if (
            scheme.lower() == "basic"
            and username == "owner"
            and hmac.compare_digest(password.encode("utf-8"), self.server.password.encode("utf-8"))
        ):
            self._discard_limit = _MAX_DISCARDED_BODY
            return True
        if self.headers.get("X-Holocron-Live") == "1":
            self.respond(
                401,
                json.dumps({"error": "Authentication required"}),
                content_type="application/json; charset=utf-8",
                csp="default-src 'none'",
            )
            return False
        self.respond(
            401,
            page("Sign in", "<p>Sign in as owner to view your private inbox.</p>", include_script=False),
            {"WWW-Authenticate": 'Basic realm="Holocron"'},
            csp="default-src 'none'" if self.path.startswith("/assets/") else None,
        )
        return False

    def respond(self, status, body, extra=None, *, content_type="text/html; charset=utf-8", csp=None, allow_connect=False):
        csrf_token = getattr(self.server, "csrf_token", None)
        if body and csrf_token and content_type.startswith("text/html"):
            body = _inject_csrf_tokens(body, csrf_token)
        if csp is None:
            if isinstance(body, str) and content_type.startswith("text/html"):
                if allow_connect or any(f'<script src="/assets/{name}.js" defer></script>' in body
                       for name in ("recovery-draft", "smart-unblock", "workspace-reader")):
                    csp = _INTERACTIVE_CSP
                elif '<script src="/assets/workspace-shell.js"' in body:
                    csp = _WORKSPACE_CSP
                else:
                    csp = _DEFAULT_CSP
            else:
                csp = _DEFAULT_CSP
        content = body.encode("utf-8") if isinstance(body, str) else body
        self.discard_unread_body()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", csp)
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(content)

    def _respond_http(self, response):
        self.respond(
            response.status,
            response.body,
            response.headers,
            content_type=response.content_type,
            csp=response.csp,
        )

    def _handle_mcp_if_matched(self):
        if urlsplit(self.path).path == "/mcp":
            mcp.handle_request(self)
            return True
        return False

    def do_PUT(self):
        if self._handle_mcp_if_matched():
            return
        self.send_error(501, "Unsupported method ('PUT')")

    def do_PATCH(self):
        if self._handle_mcp_if_matched():
            return
        self.send_error(501, "Unsupported method ('PATCH')")

    def do_DELETE(self):
        if self._handle_mcp_if_matched():
            return
        self.send_error(501, "Unsupported method ('DELETE')")

    def show_engine(self, status=200, **options):
        with connect(self.server.database) as connection:
            shell = workspace.shell_context(connection, "/engine", credentials=self.server.credentials, agy_config=self.server.agy_config)
            body = runtime.render(connection, self.server.credentials, getattr(self.server, "supervisor", None),
                                  summary=workspace.engine_summary(shell), agy_config=self.server.agy_config, **options)
            live_version = workspace_queries.live_state_version(
                connection, status_data=workspace.engine_status(shell)
            )
        self.respond(
            status,
            page("Engine", body, active="/settings", shell=shell, allow_connect=True,
                 live_route="engine", live_version=live_version),
            csp=_INTERACTIVE_CSP,
        )

    def do_GET(self):
        if self._handle_mcp_if_matched():
            return
        if not self.authenticated():
            return
        parsed_url = urlsplit(self.path)
        route = parsed_url.path
        if route == "/engine/status":
            raw_item = parse_qs(parsed_url.query).get("item", [""])[0].strip()
            item_id = (
                int(raw_item)
                if raw_item.isdigit() and raw_item.isascii() and len(raw_item) <= 19 and 0 < int(raw_item) <= 2**63 - 1
                else None
            )
            with connect(self.server.database) as connection:
                ctx = workspace.shell_context(connection, credentials=self.server.credentials, agy_config=self.server.agy_config)
                status_payload = workspace.engine_status(ctx)
                status_payload["state_version"] = workspace_queries.live_state_version(
                    connection, item_id=item_id, status_data=status_payload
                )
            self.respond(
                200, json.dumps(status_payload),
                content_type="application/json; charset=utf-8", csp="default-src 'none'",
            )
            return
        if route == "/search.json":
            raw_q = parse_qs(parsed_url.query).get("q", [""])[0]
            with connect(self.server.database) as connection:
                payload = workspace.shell_search_json(connection, raw_q, limit=8)
            self.respond(
                200, json.dumps(payload),
                content_type="application/json; charset=utf-8", csp="default-src 'none'",
            )
            return
        if route == "/assets/workspace-shell.js":
            self.respond(
                200,
                workspace.shell_script(),
                content_type="application/javascript; charset=utf-8",
                csp="default-src 'none'",
            )
            return
        if route == "/assets/workspace-reader.js":
            self.respond(
                200,
                workspace.reader_script(),
                content_type="application/javascript; charset=utf-8",
                csp="default-src 'none'",
            )
            return
        if route == "/assets/recovery-draft.js":
            self.respond(
                200,
                recovery_ui.draft_script(),
                content_type="application/javascript; charset=utf-8",
                csp="default-src 'none'",
            )
            return
        if route == "/assets/smart-unblock.js":
            self.respond(
                200,
                recovery_ui.smart_unblock_script(),
                content_type="application/javascript; charset=utf-8",
                csp="default-src 'none'",
            )
            return
        reader_json_get = re.fullmatch(r"/items/(\d+)/reader", route)
        if reader_json_get:
            raw_id = reader_json_get[1]
            payload = None
            if len(raw_id) <= 19 and 0 < int(raw_id) <= 2**63 - 1:
                with connect(self.server.database) as connection:
                    payload = reader_ui.reader_payload(connection, int(raw_id))
            if payload is None:
                self.respond(
                    404,
                    json.dumps({"error": "Not found"}),
                    content_type="application/json; charset=utf-8",
                    csp="default-src 'none'",
                )
                return
            self.respond(
                200,
                json.dumps(payload),
                content_type="application/json; charset=utf-8",
                csp="default-src 'none'",
            )
            return
        recovery_route = recovery_http.match_get_route(route)
        if recovery_route is not None:
            self._respond_http(
                recovery_http.handle_get(
                    recovery_route,
                    parsed_url.query,
                    database=self.server.database,
                    credentials=self.server.credentials,
                    request_path=self.path,
                )
            )
            return
        if route in ("/settings", "/engine"):
            self.show_engine()
            return
        with connect(self.server.database) as connection:
            shell = workspace.shell_context(connection, self.path, credentials=self.server.credentials, agy_config=self.server.agy_config)
            rendered = (
                workspace.render(connection, self.path, credentials=self.server.credentials, shell=shell, agy_config=self.server.agy_config)
                or consultation.render(connection, self.path)
                or learning.render(connection, self.path)
                or exercises.render(connection, self.path)
                or priorities.render(connection, self.path)
                or recall.render(connection, self.path)
                or ratings.render(connection, self.path)
                or reading.render(connection, self.path)
                or reader_ui.render(connection, self.path)
            )
        if rendered is not None:
            route = urlsplit(self.path).path
            item_route = re.fullmatch(r"/items/(\d+)", route)
            live_route = ""
            live_item_id = None
            if route == "/":
                live_route = "home"
            elif route == "/map":
                live_route = "map"
            elif route == "/inbox":
                live_route = "inbox"
            elif route in ("/library", "/search"):
                live_route = "library"
            elif item_route:
                live_route = "item"
                live_item_id = int(item_route[1])
            live_version = ""
            if live_route:
                with connect(self.server.database) as connection:
                    live_version = workspace_queries.live_state_version(
                        connection,
                        item_id=live_item_id,
                        status_data=workspace.engine_status(shell),
                    )
            active = ('/' if route == '/' else
                      '/map' if route == '/map' else
                      '/review' if route.startswith(('/proposals/', '/review')) else
                      '/library' if route.startswith(('/pages/', '/library', '/search', '/consult', '/learn')) else
                      '/inbox' if route.startswith(('/inbox', '/items/', '/analyses/')) else
                      '/sources' if route.startswith('/sources/') else
                      '/topics' if route.startswith('/topics') else
                      '/priorities' if route.startswith('/priorities') else
                      '/reading' if route == '/reading' else '')
            title, body = rendered
            self.respond(
                200,
                page(
                    title,
                    body,
                    active=active,
                    shell=shell,
                    include_reader=False,
                    live_route=live_route,
                    live_item_id=live_item_id,
                    live_version=live_version,
                    allow_connect=True,
                ),
                allow_connect=True,
            )
            return
        with connect(self.server.database) as connection:
            activity_page = activity.render(connection, self.path)
        if activity_page is not None:
            route = urlsplit(self.path).path
            is_live_backlog = route in ("/backlog", "/processing")
            live_version = ""
            if is_live_backlog:
                with connect(self.server.database) as connection:
                    live_version = workspace_queries.live_state_version(
                        connection,
                        status_data=workspace.engine_status(shell),
                    )
            title, body = activity_page
            self.respond(
                200,
                page(
                    title,
                    body,
                    active="/backlog",
                    shell=shell,
                    live_route="backlog" if is_live_backlog else "",
                    live_version=live_version,
                ),
                allow_connect=is_live_backlog,
            )
            return
        with connect(self.server.database) as connection:
            review_body = discovery.render(connection, self.path)
            kev_body = kev.render(connection, self.path)
            if kev_body is not None:
                review_body = (review_body or "") + kev_body
            if review_body is None:
                review_body = review.render(connection, self.path)
        if review_body is not None:
            route = urlsplit(self.path).path
            sec_active = "/review" if route.startswith("/review") else "/sources"
            sec_title = "Review proposals" if sec_active == "/review" else "Sources"
            self.respond(200, page(sec_title, review_body, active=sec_active, shell=shell))
            return
        self.respond(404, page("Not found", "<p>Page not found.</p>", shell=shell))

    def do_POST(self):
        if self._handle_mcp_if_matched():
            return
        if not self.authenticated():
            return
        control = re.fullmatch(r"/jobs/(\d+)/(priority|retry|process-now)", self.path)
        review_post = self.path.startswith("/proposals/") and self.path.endswith("/review") and self.path.split("/")[2].isdigit()
        refresh_post = self.path.startswith("/items/") and self.path.endswith("/refresh") and self.path.split("/")[2].isdigit()
        promote_post = re.fullmatch(r"/items/(\d+)/promote", self.path)
        recover_link_post = re.fullmatch(r"/items/(\d+)/recover/link", self.path)
        recover_text_post = re.fullmatch(r"/items/(\d+)/recover/text", self.path)
        recovery_route = recovery_http.match_post_route(self.path)
        select_source_post = re.fullmatch(r"/items/(\d+)/select-source", self.path)
        follow_primary_post = re.fullmatch(r"/items/(\d+)/follow-primary-source", self.path)
        undo_intermediary_post = re.fullmatch(r"/items/(\d+)/undo-intermediary", self.path)
        item_note_post = re.fullmatch(r"/items/(\d+)/notes", self.path)
        duplicate_route = duplicates.match_post(self.path)
        capture_text_post = self.path == "/capture/text"
        priority_route = priorities.match_post(self.path)
        exercise_route = exercises.match_post(self.path)
        rating_route = ratings.match_post(self.path)
        reading_route = reading.match_post(self.path)
        if (
            self.path not in ("/capture", "/capture/post", "/consult", "/learn/progress", "/learn/recall", "/learn/revisits", "/topics/change", "/topics/compile", "/topics/review")
            and not review_post
            and not refresh_post
            and not control
            and self.path not in (
                "/sources/register",
                "/sources/arxiv",
                "/sources/kev/register",
                "/settings",
                "/settings/mcp-token",
                "/engine/models",
                "/hosts/approve",
                "/hosts/revoke",
            )
            and not promote_post
            and not recover_link_post
            and not recover_text_post
            and recovery_route is None
            and not select_source_post
            and not follow_primary_post
            and not undo_intermediary_post
            and not item_note_post
            and duplicate_route is None
            and not capture_text_post
            and priority_route is None
            and exercise_route is None
            and rating_route is None
            and reading_route is None
        ):
            self.respond(404, page("Not found", "<p>Page not found.</p>"))
            return
        forwarded_proto = self.headers.get("X-Forwarded-Proto", "").split(",", 1)[0].strip().lower()
        expected_scheme = "https" if isinstance(self.connection, ssl.SSLSocket) or forwarded_proto == "https" else "http"
        host = (self.headers.get("Host") or "").strip()
        if not host or any(char in host for char in " \t\r\n/@"):
            self.respond(403, page("Forbidden", "<p>Cross-site capture rejected.</p>"))
            return
        expected_origin = f"{expected_scheme}://{host.lower()}"
        sec_fetch_site = self.headers.get("Sec-Fetch-Site")
        if sec_fetch_site is not None and sec_fetch_site.strip().lower() != "same-origin":
            self.respond(403, page("Forbidden", "<p>Cross-site capture rejected.</p>"))
            return
        origin = self.headers.get("Origin")
        if origin is not None:
            if origin.strip().lower() != expected_origin:
                self.respond(403, page("Forbidden", "<p>Cross-site capture rejected.</p>"))
                return
        else:
            referer = self.headers.get("Referer")
            if not referer:
                self.respond(403, page("Forbidden", "<p>Cross-site capture rejected.</p>"))
                return
            try:
                ref_parts = urlsplit(referer.strip())
            except ValueError:
                self.respond(403, page("Forbidden", "<p>Cross-site capture rejected.</p>"))
                return
            if (
                ref_parts.scheme.lower() != expected_scheme
                or ref_parts.netloc.lower() != host.lower()
                or ref_parts.username is not None
                or ref_parts.password is not None
            ):
                self.respond(403, page("Forbidden", "<p>Cross-site capture rejected.</p>"))
                return
        if self.headers.get("Content-Type", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
            self.respond(415, page("Unsupported form", "<p>Submit the capture form.</p>"))
            return
        wants_json = "application/json" in (self.headers.get("Accept") or "").lower()
        fields = {}
        try:
            size = int(self.headers.get("Content-Length", "0"))
            # Each Unicode character can require four UTF-8 bytes, each escaped
            # as %XX. Include every bounded text-form field plus keys/separators.
            text_form_max = 12 * (40_000 + 4096 + 300 + 200 + 2048) + 1024
            max_size = (
                text_form_max
                if (
                    self.path == "/capture"
                    or capture_text_post
                    or recover_text_post
                    or (recovery_route is not None and recovery_http.uses_large_text_limit(recovery_route))
                )
                else 65536
            )
            if self.path == "/capture/post":
                max_size = text_form_max + 12 * 2048
            if self.path == "/topics/review":
                max_size = 12 * 30 * 4000 + 4096
            if size < 0 or size > max_size:
                self._discard_body(size)
                raise ValueError("Form is too large.")
            self.mark_body_consumed()
            raw_body = self.rfile.read(size).decode("utf-8")
            fields = parse_qs(raw_body, keep_blank_values=True, strict_parsing=True) if raw_body else {}
            expected_csrf = getattr(self.server, "csrf_token", None)
            csrf_values = fields.pop("csrf_token", None)
            if (
                not expected_csrf
                or not csrf_values
                or len(csrf_values) != 1
                or not hmac.compare_digest(csrf_values[0].encode("utf-8"), expected_csrf.encode("utf-8"))
            ):
                self.respond(403, page("Forbidden", "<p>Cross-site or missing CSRF token rejected.</p>"))
                return
            if self.path == "/consult":
                if set(fields) != {"question"} or len(fields["question"]) != 1:
                    raise ValueError("Enter one question of 1–500 characters.")
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    location = consultation.ask(connection, fields["question"][0])
                self.respond(303, "", {"Location": location})
                return
            if self.path in ("/learn/progress", "/learn/recall", "/learn/revisits"):
                if any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit each field once.")
                handler = {"/learn/progress": learning.submit, "/learn/recall": recall.submit,
                           "/learn/revisits": revisits.submit}[self.path]
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    location = handler(connection, {k: v[0] for k, v in fields.items()})
                self.respond(303, "", {"Location": location})
                return
            if exercise_route is not None:
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    location = exercises.handle_post(connection, exercise_route, fields)
                self.respond(303, "", {"Location": location})
                return
            if priority_route is not None:
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    location = priorities.handle_post(connection, priority_route, fields)
                self.respond(303, "", {"Location": location})
                return
            if item_note_post is not None:
                raw_id = item_note_post[1]
                if len(raw_id) > 19 or not (0 < int(raw_id) < 2**63):
                    raise ValueError("Choose an existing source item.")
                target_id = int(raw_id)
                if set(fields) != {"note"} or len(fields["note"]) != 1:
                    raise ValueError("Enter one personal note.")
                note_text = fields["note"][0].strip()
                if not note_text:
                    raise ValueError("Enter a personal note before saving.")
                if len(note_text) > 4096:
                    raise ValueError("Keep the personal note under 4,096 characters.")
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    item_row = connection.execute(
                        "SELECT original_url FROM source_items WHERE id=?",
                        (target_id,),
                    ).fetchone()
                    if not item_row:
                        raise ValueError("Choose an existing source item.")
                    connection.execute(
                        "INSERT INTO captures (item_id, original_url, note, provenance, captured_at) "
                        "VALUES (?, ?, ?, 'personal note', ?)",
                        (target_id, item_row[0], note_text, datetime.now(timezone.utc).isoformat()),
                    )
                if wants_json:
                    self.respond(
                        200,
                        json.dumps({"ok": True, "item_id": target_id, "location": f"/items/{target_id}#personal-note"}),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                self.respond(303, "", {"Location": f"/items/{target_id}#personal-note"})
                return
            if rating_route is not None:
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    location = ratings.handle_post(connection, rating_route, fields)
                    payload = (
                        ratings.json_payload(connection, rating_route[0], dimension=rating_route[1])
                        if wants_json
                        else None
                    )
                if wants_json:
                    self.respond(
                        200,
                        json.dumps(payload),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                self.respond(303, "", {"Location": location})
                return
            if reading_route is not None:
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    location = reading.handle_post(connection, reading_route, fields)
                self.respond(303, "", {"Location": location})
                return
            if duplicate_route is not None:
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    location = duplicates.handle_post(connection, duplicate_route, fields)
                if wants_json:
                    self.respond(
                        200,
                        json.dumps({"ok": True, "location": location}),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                self.respond(303, "", {"Location": location})
                return
            if self.path in ("/topics/change", "/topics/compile", "/topics/review"):
                if any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit each field once.")
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if self.path == "/topics/review":
                        preview, location = None, draft_review.decide(connection, {k: v[0] for k, v in fields.items()})
                    elif self.path == "/topics/compile":
                        preview, location = None, compilation.queue(connection, fields.get("topic", [""])[0])
                    else:
                        preview, location = topics.change(connection, {k: v[0] for k, v in fields.items()})
                if preview:
                    self.respond(200, page("Preview topic change", preview, active="/topics"))
                else:
                    self.respond(303, "", {"Location": location})
                return
            if self.path == "/engine/models":
                if fields:
                    raise ValueError("Refresh models without additional settings.")
                with connect(self.server.database) as connection:
                    current_provider = runtime.settings(connection)["provider"]
                try:
                    models = runtime.discover_models(self.server.credentials, provider=current_provider, agy_config=self.server.agy_config)
                except Exception as exc:
                    if current_provider == "agy":
                        from .redaction import redact_text
                        detail = redact_text(str(exc), max_len=220) or "Could not refresh Antigravity models."
                        self.show_engine(error=f"{detail} Saved settings are unchanged.")
                    else:
                        # Credential, refresh and catalog errors can contain private provider details.
                        self.show_engine(error="Could not refresh models. Check the connection and owner-only file permissions, "
                                               "sign in again if needed, then refresh. Saved settings are unchanged.")
                else:
                    self.show_engine(models=models)
                return
            if self.path == "/settings/mcp-token":
                if set(fields) != {"action"} or len(fields["action"]) != 1:
                    raise ValueError("Submit a single MCP token action (generate or revoke).")
                # Respond only after the connection commits, so a client that
                # acts on the response always sees the new token state.
                with connect(self.server.database) as connection:
                    result = runtime.manage_mcp_token(connection, fields["action"][0])
                if wants_json:
                    self.respond(
                        200,
                        json.dumps(result),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                else:
                    self.show_engine(
                        mcp_token=result.get("token"),
                        mcp_notice="Local MCP bearer token revoked and endpoint disabled." if result.get("revoked") else None,
                    )
                return
            if self.path == "/settings":
                if any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit each setting once.")
                raw_return_to = fields.pop("return_to", [None])[0]
                with connect(self.server.database) as connection:
                    saved = runtime.save(connection, {key: values[0] for key, values in fields.items()}, self.server.credentials, agy_config=self.server.agy_config)
                if wants_json:
                    self.respond(
                        200,
                        json.dumps(saved),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                self.respond(303, "", {"Location": _safe_return_to(raw_return_to, default="/settings")})
                return
            if self.path == "/hosts/approve":
                if set(fields) - {"host", "item_id", "job_id", "reason"} or any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit one host and optional item_id, job_id, or reason.")
                if "host" not in fields:
                    raise ValueError("Enter an exact public hostname or public IP address.")
                raw_host = fields["host"][0]
                reason = fields.get("reason", [""])[0]
                raw_job_id = fields.get("job_id", [""])[0].strip()
                raw_item_id = fields.get("item_id", [""])[0].strip()
                job_id = None
                if raw_job_id:
                    if not raw_job_id.isascii() or not raw_job_id.isdigit():
                        raise ValueError("Invalid job_id.")
                    job_id = int(raw_job_id)
                    if not 0 < job_id <= 2**63 - 1:
                        raise ValueError("Invalid job_id.")
                item_id = None
                if raw_item_id:
                    if not raw_item_id.isascii() or not raw_item_id.isdigit():
                        raise ValueError("Invalid item_id.")
                    item_id = int(raw_item_id)
                    if not 0 < item_id <= 2**63 - 1:
                        raise ValueError("Invalid item_id.")
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if item_id is not None:
                        if not connection.execute("SELECT 1 FROM source_items WHERE id = ?", (item_id,)).fetchone():
                            raise ValueError("Source item not found.")
                    result = approve_personal_host(connection, raw_host, job_id=job_id, reason=reason)
                if wants_json:
                    self.respond(
                        200,
                        json.dumps(result),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                self.respond(303, "", {"Location": f"/items/{item_id}" if item_id is not None else "/settings"})
                return
            if self.path == "/hosts/revoke":
                if set(fields) != {"host"} or len(fields["host"]) != 1:
                    raise ValueError("Submit one host to revoke.")
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    result = revoke_personal_host(connection, fields["host"][0])
                if wants_json:
                    self.respond(
                        200,
                        json.dumps(result),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                self.respond(303, "", {"Location": "/settings"})
                return
            with connect(self.server.database) as connection:
                location = discovery.post(connection, self.path, fields) or kev.post(connection, self.path, fields)
            if location:
                self.respond(303, "", {"Location": location})
                return
            if recovery_route is not None:
                self._respond_http(
                    recovery_http.handle_post(
                        recovery_route,
                        fields,
                        database=self.server.database,
                        credentials=self.server.credentials,
                        request_path=self.path,
                        wants_json=wants_json,
                    )
                )
                return
            if self.path == "/capture/post":
                allowed = {"title", "attribution", "coverage", "source_text", "note",
                           "scope", "permalink", "destination"}
                if set(fields) - allowed or any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit each post field once.")
                target_id = capture_post(self.server.database, **{k: v[0] for k, v in fields.items()})
                self.respond(303, "", {"Location": f"/items/{target_id}"})
                return
            if capture_text_post or recover_text_post:
                allowed_fields = {"title", "attribution", "coverage", "source_text", "note"} | ({"url"} if capture_text_post else set())
                if set(fields) - allowed_fields or any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit each pasted source text field once.")
                if "source_text" not in fields or "coverage" not in fields:
                    raise ValueError("Provide both pasted source text and an explicit coverage label.")
                target_id = supply_source_text(
                    self.server.database,
                    item_id=int(recover_text_post[1]) if recover_text_post else None,
                    title=fields.get("title", [""])[0],
                    attribution=fields.get("attribution", [""])[0],
                    url=fields.get("url", [""])[0] if capture_text_post else "",
                    coverage=fields["coverage"][0].strip(),
                    source_text=fields["source_text"][0],
                    note=fields.get("note", [""])[0],
                )
                self.respond(303, "", {"Location": f"/items/{target_id}"})
                return
            if select_source_post:
                if set(fields) - {"url", "mode", "note"} or any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Choose one candidate source link or standalone mode and one optional note.")
                mode = fields.get("mode", ["link"])[0].strip() or "link"
                selected_url = fields.get("url", [""])[0].strip()
                if mode == "link" and not selected_url:
                    raise ValueError("Select one of the candidate source links.")
                target_id = select_social_source(
                    self.server.database,
                    int(select_source_post[1]),
                    selected_url=selected_url,
                    mode=mode,
                    note=fields.get("note", [""])[0],
                )
                self.respond(303, "", {"Location": f"/items/{target_id}"})
                return
            if follow_primary_post:
                if set(fields) - {"note"} or any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit at most one optional note.")
                target_id = follow_primary_source(
                    self.server.database,
                    int(follow_primary_post[1]),
                    note=fields.get("note", [""])[0],
                )
                self.respond(303, "", {"Location": f"/items/{target_id}"})
                return
            if undo_intermediary_post:
                if fields:
                    raise ValueError("Undo accepts no fields.")
                restored_id = undo_intermediary_resolution(
                    self.server.database,
                    int(undo_intermediary_post[1]),
                )
                self.respond(303, "", {"Location": f"/items/{restored_id}"})
                return
            if recover_link_post:
                if set(fields) - {"url", "note"} or len(fields.get("url", [])) != 1 or len(fields.get("note", [""])) != 1:
                    raise ValueError("Enter one direct source URL and one optional note.")
                target_id = recover_direct_link(
                    self.server.database,
                    int(recover_link_post[1]),
                    fields["url"][0].strip(),
                    fields.get("note", [""])[0],
                )
                self.respond(303, "", {"Location": f"/items/{target_id}"})
                return
            if promote_post:
                if fields:
                    raise ValueError("Promotion accepts no fields.")
                item_id = int(promote_post[1])
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if not connection.execute("SELECT 1 FROM discoveries WHERE item_id=?", (item_id,)).fetchone():
                        raise ValueError("Discovered source item not found.")
                    if source_links.is_resolved(connection, item_id):
                        raise ValueError("This capture is already linked to a direct source item; analyze the linked source instead.")
                    now = datetime.now(timezone.utc).isoformat()
                    source_links.ensure_acquisition_job(connection, item_id, "discovery", now=now)
                    connection.execute("UPDATE jobs SET status='waiting' WHERE item_id=? AND status='proposed' AND EXISTS (SELECT 1 FROM source_versions v WHERE v.item_id=? AND v.id=(SELECT MAX(id) FROM source_versions WHERE item_id=v.item_id) AND NOT EXISTS (SELECT 1 FROM analyses a WHERE a.version_id=v.id))", (item_id,item_id))
                    connection.execute(
                        "UPDATE source_items SET status=? WHERE id=? AND EXISTS (SELECT 1 FROM jobs WHERE item_id=? AND status='waiting')",
                        (processing_actions.waiting_item_status(connection, item_id), item_id, item_id),
                    )
                self.respond(303, "", {"Location": f"/items/{item_id}"})
                return
            if control:
                raw_job_id, action = control.groups()
                job_id = int(raw_job_id)
                if action == "process-now":
                    if fields:
                        raise ValueError("Process now accepts no fields.")
                    with connect(self.server.database) as connection:
                        connection.execute("BEGIN IMMEDIATE")
                        job = connection.execute("SELECT item_id, status FROM jobs WHERE id=?", (job_id,)).fetchone()
                        if not job or job[1] in ('running', 'proposed', 'resolved', 'superseded') or source_links.is_resolved(connection, job[0]):
                            raise ValueError("Select queued work; running, completed, or resolved work cannot be requested now.")
                        connection.execute("INSERT OR IGNORE INTO process_now(job_id) VALUES (?)", (job_id,))
                    self.respond(303, "", {"Location": "/processing"})
                    return
                if action == "priority":
                    if set(fields) != {"priority"} or len(fields["priority"]) != 1:
                        raise ValueError("Enter one priority.")
                    priority = int(fields["priority"][0])
                    if not -100 <= priority <= 100:
                        raise ValueError("Priority must be between -100 and 100.")
                    with connect(self.server.database) as connection:
                        connection.execute("BEGIN IMMEDIATE")
                        if not connection.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone():
                            raise ValueError("Job not found.")
                        connection.execute("UPDATE jobs SET priority = ? WHERE id = ?", (priority, job_id))
                else:
                    if fields:
                        raise ValueError("Retry accepts no fields.")
                    with connect(self.server.database) as connection:
                        connection.execute("BEGIN IMMEDIATE")
                        processing_actions.retry_job(connection, job_id)
                self.respond(303, "", {"Location": "/backlog"})
                return
            if review_post or refresh_post:
                if any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit each field once.")
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if review_post:
                        if any(k not in {"decision", "topic", "body", "acknowledge"} and not (k.startswith("claim_") and k[6:].isdigit()) for k in fields):
                            raise ValueError("Unknown review field.")
                        location = review.decide(connection, int(self.path.split("/")[2]), {k: v[0] for k,v in fields.items()})
                    else:
                        item_id = int(self.path.split("/")[2])
                        processing_actions.request_refresh(connection, item_id)
                        location = f"/items/{item_id}"
                self.respond(303, "", {"Location": location})
                return
            review_capture = fields.get("intent") == ["review"]
            if len(fields.get("note", [""])) != 1:
                raise ValueError("Submit one private note.")
            note = fields.get("note", [""])[0]
            if fields.get("intent") == ["links"]:
                lines = fields.get("link", [])
                if set(fields) - {"intent", "link", "note", "original"} or not 1 <= len(lines) <= 100:
                    raise ValueError("Select between one and 100 links.")
                for url in lines:
                    canonical_url(url)
            else:
                if review_capture:
                    fields.pop("intent")
                if set(fields) - {"url", "note"} or len(fields.get("url", [])) != 1:
                    raise ValueError("Enter one URL or batch of URLs and one optional note.")
                lines = [line.strip() for line in fields["url"][0].splitlines() if line.strip()]
            if not lines:
                raise ValueError("Enter a public HTTP or HTTPS URL (up to 2048 characters).")
            if self.path == "/capture" and wants_json and self.headers.get("X-Holocron-Live") == "1" and len(lines) == 1:
                canonical_url(lines[0])
                item_id, created = capture_with_outcome(self.server.database, lines[0], note)
                with connect(self.server.database) as connection:
                    row = connection.execute(
                        "SELECT COALESCE("
                        "(SELECT title FROM source_versions WHERE item_id=i.id ORDER BY id DESC LIMIT 1),"
                        "(SELECT title FROM discoveries WHERE item_id=i.id ORDER BY id DESC LIMIT 1),"
                        "i.original_url) FROM source_items i WHERE i.id=?",
                        (item_id,),
                    ).fetchone()
                self.respond(
                    200,
                    json.dumps({
                        "outcome": "saved" if created else "duplicate",
                        "item_id": item_id,
                        "title": row[0] if row else lines[0],
                        "url": f"/items/{item_id}",
                    }),
                    content_type="application/json; charset=utf-8",
                    csp="default-src 'none'",
                )
                return
            if review_capture:
                with connect(self.server.database) as connection:
                    body = capture_ui.render_review(connection, fields["url"][0], note)
                    shell = workspace.shell_context(connection, "/inbox", credentials=self.server.credentials)
                if body is not None:
                    self.respond(200, page("Review capture", body, active="/inbox", shell=shell))
                    return
            if len(lines) == 1:
                item_id = capture(self.server.database, lines[0], note)
                location = f"/items/{item_id}"
            else:
                batch_id = capture_batch(self.server.database, lines, note)
                location = f"/inbox?batch={batch_id}"
        except (ValueError, UnicodeError) as error:
            if recovery_route is not None:
                self._respond_http(
                    recovery_http.handle_body_error(
                        recovery_route,
                        error,
                        database=self.server.database,
                        credentials=self.server.credentials,
                        request_path=self.path,
                        wants_json=wants_json,
                    )
                )
                return
            if self.path in ("/settings", "/settings/mcp-token"):
                if wants_json:
                    self.respond(
                        400,
                        json.dumps({"error": str(error)}),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                self.show_engine(400, error=error)
                return
            if self.path in ("/hosts/approve", "/hosts/revoke") and wants_json:
                self.respond(
                    400,
                    json.dumps({"error": str(error)}),
                    content_type="application/json; charset=utf-8",
                    csp="default-src 'none'",
                )
                return
            if self.path == "/consult":
                with connect(self.server.database) as connection:
                    shell = workspace.shell_context(connection, self.path, credentials=self.server.credentials)
                    title, consult_body = consultation.render(connection, "/consult")
                self.respond(
                    400,
                    page(title, f'<p class="warning" role="alert">{html.escape(str(error))}</p>' + consult_body,
                         active="/library", shell=shell),
                )
                return
            if self.path in ("/learn/progress", "/learn/recall", "/learn/revisits"):
                with connect(self.server.database) as connection:
                    shell = workspace.shell_context(connection, self.path, credentials=self.server.credentials)
                    kept = recall.render_error(connection, fields, error) if self.path == "/learn/recall" else None
                if kept is not None:
                    title, body = kept
                    self.respond(400, page(title, body, active="/library", shell=shell))
                    return
                self.respond(400, page({"/learn/progress": "Learning progress", "/learn/recall": "Recall practice",
                                        "/learn/revisits": "Optional revisit"}[self.path], f'<p class="warning" role="alert">{html.escape(str(error))}</p>'
                                       '<a href="/learn">Back to learning</a>', active="/library", shell=shell))
                return
            if exercise_route is not None:
                back = f"/learn/exercises/{exercise_route[0]}" if exercise_route[0] else "/learn"
                with connect(self.server.database) as connection:
                    shell = workspace.shell_context(connection, self.path, credentials=self.server.credentials)
                    kept = exercises.render_error(connection, exercise_route, fields, error)
                if kept is not None:
                    title, body = kept
                    self.respond(400, page(title, body, active="/library", shell=shell))
                    return
                self.respond(400, page("Practical exercise", f'<p class="warning" role="alert">{html.escape(str(error))}</p>'
                                       f'<a href="{back}">Back</a>', active="/library", shell=shell))
                return
            if priority_route is not None:
                with connect(self.server.database) as connection:
                    shell = workspace.shell_context(connection, "/priorities", credentials=self.server.credentials)
                    title, body = priorities.render_error(connection, priority_route, fields, error)
                self.respond(400, page(title, body, active="/priorities", shell=shell))
                return
            if rating_route is not None:
                if wants_json:
                    self.respond(
                        400,
                        json.dumps({"error": str(error)}),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                with connect(self.server.database) as connection:
                    shell = workspace.shell_context(connection, "/inbox", credentials=self.server.credentials)
                    title, body = ratings.render_error(connection, rating_route, fields, error)
                self.respond(400, page(title, body, active="/inbox", shell=shell))
                return
            if item_note_post is not None:
                if wants_json:
                    self.respond(
                        400,
                        json.dumps({"error": str(error)}),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                target_id = int(item_note_post[1])
                with connect(self.server.database) as connection:
                    shell = workspace.shell_context(connection, f"/items/{target_id}", credentials=self.server.credentials)
                self.respond(
                    400,
                    page(
                        "Personal note",
                        f'<p class="warning" role="alert">{html.escape(str(error))}</p>'
                        f'<p><a href="/items/{target_id}#personal-note">← Back to source item</a></p>',
                        active="/inbox",
                        shell=shell,
                    ),
                )
                return
            if reading_route is not None:
                with connect(self.server.database) as connection:
                    shell = workspace.shell_context(connection, "/reading", credentials=self.server.credentials)
                    title, body = reading.render_error(connection, reading_route, fields, error)
                self.respond(400, page(title, body, active="/reading", shell=shell))
                return
            if duplicate_route is not None:
                if wants_json:
                    self.respond(
                        400,
                        json.dumps({"error": str(error)}),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                back_href = f"/items/{duplicate_route[1]}" if duplicate_route[0] == "split" else "/review"
                with connect(self.server.database) as connection:
                    shell = workspace.shell_context(connection, "/review", credentials=self.server.credentials)
                self.respond(
                    400,
                    page(
                        "Duplicate action rejected",
                        f'<p class="warning" role="alert">{html.escape(str(error))}</p>'
                        f'<p><a href="{back_href}">Back</a></p>',
                        active="/review",
                        shell=shell,
                    ),
                )
                return
            if self.path in ("/topics/change", "/topics/compile", "/topics/review"):
                self.respond(400, page("Topic change", f'<p role="alert">{html.escape(str(error))}</p>'
                                       '<a href="/topics">Back to topics</a>'))
                return
            if self.path == "/capture" and wants_json and self.headers.get("X-Holocron-Live") == "1":
                self.respond(
                    400,
                    json.dumps({"error": str(error)}),
                    content_type="application/json; charset=utf-8",
                    csp="default-src 'none'",
                )
                return
            if self.path in ("/capture", "/capture/text", "/capture/post"):
                with connect(self.server.database) as connection:
                    shell = workspace.shell_context(connection, "/inbox", credentials=self.server.credentials)
                body = capture_ui.rejected(fields, error, supplied=capture_text_post,
                                           post=self.path == "/capture/post")
                self.respond(400, page("Invalid capture", body, active="/inbox", shell=shell))
                return
            self.respond(400, page("Invalid capture", f'<p>{html.escape(str(error))}</p><p><a href="/">Back to inbox</a></p>'))
            return
        self.respond(303, "", {"Location": location})


def create_server(host, port, database, password, *, credentials=Path("data/chatgpt-auth.json"), agy_home=DEFAULT_AGY_HOME, agy_config=None, request_timeout=30):
    if not password:
        raise ValueError("Set a nonempty owner password.")
    database = Path(database)
    initialize(database)
    server = CaptureServer((host, port), CaptureHandler)
    server.daemon_threads = True
    server.request_timeout = request_timeout
    server.database = database
    server.password = password
    server.credentials = Path(credentials)
    server.agy_config = agy_config or AgyConfig(agy_home=Path(agy_home))
    server.csrf_secret = os.urandom(32)
    server.csrf_token = hmac.new(server.csrf_secret, b"holocron-csrf-v1", hashlib.sha256).hexdigest()
    return server


def main():
    parser = argparse.ArgumentParser(description="Run the private Holocron capture inbox")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--database", type=Path, default=Path("data/holocron.sqlite3"))
    parser.add_argument("--credentials", type=Path, default=Path("data/chatgpt-auth.json"))
    parser.add_argument("--agy-home", type=Path, default=DEFAULT_AGY_HOME)
    args = parser.parse_args()
    password = os.environ.get("HOLOCRON_PASSWORD")
    if not password:
        parser.error("set HOLOCRON_PASSWORD before starting")
    with create_server(args.host, args.port, args.database, password, credentials=args.credentials, agy_home=args.agy_home) as server:
        server.supervisor = Supervisor(args.database, args.credentials, agy_config=server.agy_config)
        server.supervisor.start()
        print(f"Holocron listening on http://{args.host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.supervisor.stop()


if __name__ == "__main__":
    main()

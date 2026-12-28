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

from . import capture_triage, capture_ui, compilation, consultation, exercises, priorities, ratings, reading, draft_review, learning, recall, revisits, acquisition_policy, mcp, processing_actions, topics, review, discovery, kev, source_links, activity, workspace, reader_ui, runtime, recovery_http, recovery_ui
from .workspace import page
from .supervisor import Supervisor
from .db import connect, initialize
from .schema import CORE_SCHEMA as SCHEMA
from .capture import capture, capture_batch, capture_pasted_social_post, recover_direct_link, select_social_source, supply_source_text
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


class CaptureHandler(BaseHTTPRequestHandler):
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
        self.respond(
            401,
            page("Sign in", "<p>Sign in as owner to view your private inbox.</p>", include_script=False),
            {"WWW-Authenticate": 'Basic realm="Holocron"'},
            csp="default-src 'none'" if self.path.startswith("/assets/") else None,
        )
        return False

    def respond(self, status, body, extra=None, *, content_type="text/html; charset=utf-8", csp=None):
        csrf_token = getattr(self.server, "csrf_token", None)
        if body and csrf_token and content_type.startswith("text/html"):
            body = _inject_csrf_tokens(body, csrf_token)
        if csp is None:
            if isinstance(body, str) and content_type.startswith("text/html"):
                if any(f'<script src="/assets/{name}.js" defer></script>' in body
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

    def do_GET(self):
        if self._handle_mcp_if_matched():
            return
        if not self.authenticated():
            return
        parsed_url = urlsplit(self.path)
        route = parsed_url.path
        if route == "/engine/status":
            with connect(self.server.database) as connection:
                ctx = workspace.shell_context(connection, credentials=self.server.credentials)
            self.respond(
                200, json.dumps(workspace.engine_status(ctx)),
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
        if route == "/assets/capture-ui.js":
            self.respond(
                200,
                capture_ui.capture_script(),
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
        if route == "/settings":
            with connect(self.server.database) as connection:
                body = runtime.render(connection, self.server.credentials, getattr(self.server, "supervisor", None))
                shell = workspace.shell_context(connection, self.path, credentials=self.server.credentials)
            self.respond(200, page("Settings", body, active="/settings", shell=shell))
            return
        with connect(self.server.database) as connection:
            shell = workspace.shell_context(connection, self.path, credentials=self.server.credentials)
            rendered = (
                workspace.render(connection, self.path, credentials=self.server.credentials, shell=shell)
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
            headers = None
            item_route = re.fullmatch(r"/items/(\d+)", urlsplit(self.path).path)
            if item_route:
                with connect(self.server.database) as connection:
                    job = connection.execute("SELECT status FROM jobs WHERE item_id=?", (item_route[1],)).fetchone()
                    enabled = runtime.settings(connection)["analysis_enabled"]
                if enabled and job and job[0] in ("waiting", "running"):
                    headers = {"Refresh": "5"}
            route = urlsplit(self.path).path
            active = ('/' if route == '/' else
                      '/review' if route.startswith(('/proposals/', '/review')) else
                      '/library' if route.startswith(('/pages/', '/library', '/search', '/consult', '/learn')) else
                      '/inbox' if route.startswith(('/inbox', '/items/', '/analyses/')) else
                      '/sources' if route.startswith('/sources/') else
                      '/topics' if route.startswith('/topics') else
                      '/priorities' if route.startswith('/priorities') else
                      '/reading' if route == '/reading' else '')
            self.respond(200, page(*rendered, active=active, shell=shell, include_reader=route in ("/", "/library", "/search")), headers)
            return
        with connect(self.server.database) as connection:
            activity_page = activity.render(connection, self.path)
        if activity_page is not None:
            self.respond(200, page(*activity_page, active="/backlog", shell=shell))
            return
        with connect(self.server.database) as connection:
            review_body = discovery.render(connection, self.path)
            kev_body = kev.render(connection, self.path)
            if kev_body is not None:
                review_body = (review_body or "") + kev_body
            if review_body is None:
                review_body = review.render(connection, self.path)
        if review_body is not None:
            self.respond(200, page("Sources", review_body, active="/sources", shell=shell))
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
        capture_text_post = self.path == "/capture/text"
        capture_preview_post = self.path == "/capture/preview"
        capture_social_post = self.path == "/capture/social"
        priority_route = priorities.match_post(self.path)
        exercise_route = exercises.match_post(self.path)
        rating_route = ratings.match_post(self.path)
        reading_route = reading.match_post(self.path)
        if (
            self.path not in ("/capture", "/capture/preview", "/capture/social", "/consult", "/learn/progress", "/learn/recall", "/learn/revisits", "/topics/change", "/topics/compile", "/topics/review")
            and not review_post
            and not refresh_post
            and not control
            and self.path not in (
                "/sources/register",
                "/sources/arxiv",
                "/sources/kev/register",
                "/settings",
                "/settings/mcp-token",
                "/hosts/approve",
                "/hosts/revoke",
            )
            and not promote_post
            and not recover_link_post
            and not recover_text_post
            and recovery_route is None
            and not select_source_post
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
                    or capture_preview_post
                    or capture_social_post
                    or capture_text_post
                    or recover_text_post
                    or (recovery_route is not None and recovery_http.uses_large_text_limit(recovery_route))
                )
                else 65536
            )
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
            if rating_route is not None:
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    location = ratings.handle_post(connection, rating_route, fields)
                self.respond(303, "", {"Location": location})
                return
            if reading_route is not None:
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    location = reading.handle_post(connection, reading_route, fields)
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
            if self.path == "/settings/mcp-token":
                if set(fields) != {"action"} or len(fields["action"]) != 1:
                    raise ValueError("Submit a single MCP token action (generate or revoke).")
                # Respond only after the connection commits, so a client that
                # acts on the response always sees the new token state.
                with connect(self.server.database) as connection:
                    result = runtime.manage_mcp_token(connection, fields["action"][0])
                    if not wants_json:
                        body = runtime.render(
                            connection,
                            self.server.credentials,
                            getattr(self.server, "supervisor", None),
                            mcp_token=result.get("token"),
                            mcp_notice="Local MCP bearer token revoked and endpoint disabled." if result.get("revoked") else None,
                        )
                        shell = workspace.shell_context(connection, "/settings", credentials=self.server.credentials)
                if wants_json:
                    self.respond(
                        200,
                        json.dumps(result),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                else:
                    self.respond(200, page("Settings", body, active="/settings", shell=shell))
                return
            if self.path == "/settings":
                if any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit each setting once.")
                raw_return_to = fields.pop("return_to", [None])[0]
                with connect(self.server.database) as connection:
                    saved = runtime.save(connection, {key: values[0] for key, values in fields.items()}, self.server.credentials)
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
            if capture_preview_post:
                if set(fields) - {"url", "note"} or len(fields.get("url", [])) != 1 or len(fields.get("note", [""])) != 1:
                    raise ValueError("Enter one URL or batch of URLs and one optional note.")
                raw_url_field = fields["url"][0]
                note = fields.get("note", [""])[0]
                with connect(self.server.database) as connection:
                    preview_payload = capture_ui.build_preview_payload(connection, raw_url_field, note)
                    if wants_json:
                        self.respond(
                            200,
                            json.dumps(preview_payload),
                            content_type="application/json; charset=utf-8",
                            csp="default-src 'none'",
                        )
                        return
                    preview_html = capture_ui.render_preview_panel(
                        preview_payload,
                        raw_text=raw_url_field,
                        note=note,
                    )
                    text_prefill = None
                    if preview_payload["kind"] in ("prose_plain", "prose_with_urls"):
                        text_prefill = {
                            "expanded": True,
                            "title": preview_payload["suggested_title"],
                            "url": preview_payload["suggested_reference_url"],
                            "attribution": "",
                            "coverage": "excerpt",
                            "source_text": raw_url_field,
                            "note": note,
                        }
                    shell = workspace.shell_context(connection, "/inbox", credentials=self.server.credentials)
                    title, body = workspace.render(
                        connection,
                        "/inbox",
                        credentials=self.server.credentials,
                        shell=shell,
                        capture_outcome_html=preview_html,
                        capture_url_value=raw_url_field,
                        capture_note_value=note,
                        text_prefill=text_prefill,
                    )
                self.respond(200, page(title, body, active="/inbox", shell=shell))
                return
            if capture_social_post:
                allowed_fields = {
                    "mode",
                    "source_text",
                    "coverage",
                    "selected_url",
                    "post_permalink",
                    "title",
                    "attribution",
                    "platform",
                    "note",
                }
                if set(fields) - allowed_fields or any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit each pasted social post field once.")
                raw_source_text = fields.get("source_text", [""])[0]
                if len(raw_source_text) > capture_triage.MAX_CAPTURE_TEXT_LENGTH:
                    raise ValueError(
                        f"Pasted post text is {len(raw_source_text):,} characters, which exceeds the "
                        f"{capture_triage.MAX_CAPTURE_TEXT_LENGTH:,}-character limit. Nothing was clipped or saved."
                    )
                detected_links = capture_triage.extract_embedded_urls(raw_source_text)
                result = capture_pasted_social_post(
                    self.server.database,
                    mode=fields.get("mode", [""])[0].strip(),
                    post_text=raw_source_text,
                    coverage=fields.get("coverage", ["excerpt"])[0].strip(),
                    selected_url=fields.get("selected_url", [""])[0],
                    post_permalink=fields.get("post_permalink", [""])[0],
                    title=fields.get("title", [""])[0],
                    attribution=fields.get("attribution", [""])[0],
                    platform=fields.get("platform", [""])[0],
                    note=fields.get("note", [""])[0],
                    outbound_links=detected_links,
                )
                if result["mode"] == "article_only":
                    location = f"/items/{result['article_item_id']}"
                elif result["mode"] == "post_only":
                    location = f"/items/{result['post_item_id']}"
                else:
                    location = f"/inbox?pair={result['post_item_id']},{result['article_item_id']}"
                self.respond(303, "", {"Location": location})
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
            if set(fields) - {"url", "note"} or len(fields.get("url", [])) != 1 or len(fields.get("note", [""])) != 1:
                raise ValueError("Enter one URL or batch of URLs and one optional note.")
            raw_url_field = fields["url"][0]
            note = fields.get("note", [""])[0]
            if len(note) > capture_triage.MAX_NOTE_LENGTH:
                raise ValueError(
                    f"Private note is {len(note):,} characters, which exceeds the "
                    f"{capture_triage.MAX_NOTE_LENGTH:,}-character limit. Nothing was clipped or saved."
                )
            classification = capture_triage.classify_capture_input(raw_url_field)
            if classification.kind == "single_url":
                item_id = capture(self.server.database, classification.lines[0].raw, note)
                location = f"/items/{item_id}"
            elif classification.kind in ("url_batch", "mixed_batch"):
                batch_id = capture_batch(self.server.database, list(classification.standalone_lines), note)
                location = f"/inbox?batch={batch_id}"
            else:
                raise ValueError(classification.error)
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
                with connect(self.server.database) as connection:
                    body = runtime.render(connection, self.server.credentials, getattr(self.server, "supervisor", None))
                    shell = workspace.shell_context(connection, "/settings", credentials=self.server.credentials)
                self.respond(400, page("Settings", f'<p class="error" role="alert">{html.escape(str(error))}</p>' + body, active="/settings", shell=shell))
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
                    self.respond(400, page(*kept, active="/library", shell=shell))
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
                    self.respond(400, page(*kept, active="/library", shell=shell))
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
                with connect(self.server.database) as connection:
                    shell = workspace.shell_context(connection, "/inbox", credentials=self.server.credentials)
                    title, body = ratings.render_error(connection, rating_route, fields, error)
                self.respond(400, page(title, body, active="/inbox", shell=shell))
                return
            if reading_route is not None:
                with connect(self.server.database) as connection:
                    shell = workspace.shell_context(connection, "/reading", credentials=self.server.credentials)
                    title, body = reading.render_error(connection, reading_route, fields, error)
                self.respond(400, page(title, body, active="/reading", shell=shell))
                return
            if self.path in ("/topics/change", "/topics/compile", "/topics/review"):
                self.respond(400, page("Topic change", f'<p role="alert">{html.escape(str(error))}</p>'
                                       '<a href="/topics">Back to topics</a>'))
                return
            if self.path == "/capture/preview" and wants_json:
                self.respond(
                    400,
                    json.dumps({"error": str(error)}),
                    content_type="application/json; charset=utf-8",
                    csp="default-src 'none'",
                )
                return
            if self.path in ("/capture", "/capture/preview"):
                raw_url_field = fields.get("url", [""])[0] if isinstance(fields.get("url"), list) else ""
                note_value = fields.get("note", [""])[0] if isinstance(fields.get("note"), list) else ""
                classification = (
                    capture_triage.classify_capture_input(raw_url_field)
                    if "url" in fields
                    else None
                )
                is_form_too_large = str(error) == "Form is too large."
                offer_text_paste = bool(
                    not is_form_too_large
                    and classification is not None
                    and (
                        classification.kind in ("prose_with_urls", "prose_plain")
                        or (
                            classification.kind in ("all_invalid", "invalid_single")
                            and len(raw_url_field.strip()) >= 20
                        )
                    )
                )
                display_message = (
                    "Form is too large. Your submission exceeded the request size limit "
                    "(up to 40,000 characters of text and a 4,096-character private note). "
                    "Nothing was clipped or saved."
                    if is_form_too_large
                    else str(error)
                )
                outcome_html = capture_ui.render_capture_error_outcome(
                    message=display_message,
                    classification=classification,
                    note=note_value,
                    offer_text_paste=offer_text_paste,
                )
                text_prefill = None
                if offer_text_paste and classification is not None:
                    meta = capture_triage.suggested_metadata(classification)
                    text_prefill = {
                        "expanded": True,
                        "title": meta["suggested_title"],
                        "url": meta["suggested_reference_url"],
                        "attribution": "",
                        "coverage": "excerpt",
                        "source_text": raw_url_field,
                        "note": note_value,
                    }
                with connect(self.server.database) as connection:
                    shell = workspace.shell_context(connection, "/inbox", credentials=self.server.credentials)
                    title, body = workspace.render(
                        connection,
                        "/inbox",
                        credentials=self.server.credentials,
                        shell=shell,
                        capture_outcome_html=outcome_html,
                        capture_url_value=raw_url_field,
                        capture_note_value=note_value,
                        text_prefill=text_prefill,
                    )
                self.respond(400, page(title, body, active="/inbox", shell=shell))
                return
            if self.path in ("/capture/text", "/capture/social"):
                is_form_too_large = str(error) == "Form is too large."
                display_message = (
                    "Form is too large. Your pasted source text exceeded the request size limit "
                    "(up to 40,000 characters of source text and a 4,096-character private note). "
                    "Nothing was clipped or saved."
                    if is_form_too_large
                    else str(error)
                )
                text_prefill = {
                    "expanded": True,
                    "title": fields.get("title", [""])[0] if isinstance(fields.get("title"), list) else "",
                    "url": (
                        fields.get("post_permalink", [""])[0]
                        if self.path == "/capture/social" and isinstance(fields.get("post_permalink"), list)
                        else (fields.get("url", [""])[0] if isinstance(fields.get("url"), list) else "")
                    ),
                    "attribution": fields.get("attribution", [""])[0] if isinstance(fields.get("attribution"), list) else "",
                    "coverage": fields.get("coverage", ["excerpt"])[0] if isinstance(fields.get("coverage"), list) else "excerpt",
                    "source_text": fields.get("source_text", [""])[0] if isinstance(fields.get("source_text"), list) else "",
                    "note": fields.get("note", [""])[0] if isinstance(fields.get("note"), list) else "",
                }
                outcome_html = capture_ui.render_capture_error_outcome(
                    message=display_message,
                    note=text_prefill["note"],
                    offer_text_paste=False,
                )
                with connect(self.server.database) as connection:
                    shell = workspace.shell_context(connection, "/inbox", credentials=self.server.credentials)
                    title, body = workspace.render(
                        connection,
                        "/inbox",
                        credentials=self.server.credentials,
                        shell=shell,
                        capture_outcome_html=outcome_html,
                        capture_url_value=text_prefill["source_text"] if self.path == "/capture/social" else "",
                        capture_note_value=text_prefill["note"] if self.path == "/capture/social" else "",
                        text_prefill=text_prefill,
                    )
                self.respond(400, page(title, body, active="/inbox", shell=shell))
                return
            self.respond(400, page("Invalid capture", f'<p>{html.escape(str(error))}</p><p><a href="/">Back to inbox</a></p>'))
            return
        self.respond(303, "", {"Location": location})


def create_server(host, port, database, password, *, credentials=Path("data/chatgpt-auth.json"), request_timeout=30):
    if not password:
        raise ValueError("Set a nonempty owner password.")
    database = Path(database)
    initialize(database)
    server = ThreadingHTTPServer((host, port), CaptureHandler)
    server.daemon_threads = True
    server.request_timeout = request_timeout
    server.database = database
    server.password = password
    server.credentials = Path(credentials)
    server.csrf_secret = os.urandom(32)
    server.csrf_token = hmac.new(server.csrf_secret, b"holocron-csrf-v1", hashlib.sha256).hexdigest()
    return server


def main():
    parser = argparse.ArgumentParser(description="Run the private Holocron capture inbox")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--database", type=Path, default=Path("data/holocron.sqlite3"))
    parser.add_argument("--credentials", type=Path, default=Path("data/chatgpt-auth.json"))
    args = parser.parse_args()
    password = os.environ.get("HOLOCRON_PASSWORD")
    if not password:
        parser.error("set HOLOCRON_PASSWORD before starting")
    with create_server(args.host, args.port, args.database, password, credentials=args.credentials) as server:
        server.supervisor = Supervisor(args.database, args.credentials)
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

"""Private browser capture backed by a durable SQLite inbox."""

import argparse
import base64
import hashlib
import hmac
import html
import json
import os
import re
import sqlite3
import ssl
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import acquisition_policy, review, discovery, kev, source_links, activity, workspace, reader_ui, runtime, recovery, recovery_ui, scheduling
from .workspace import page
from .supervisor import Supervisor
from .db import connect, initialize
from .schema import CORE_SCHEMA as SCHEMA
from .capture import capture, capture_batch, recover_direct_link, select_social_source, supply_source_text
from .urls import canonical_url


_POST_FORM_RE = re.compile(
    r'(<form\b[^>]*\bmethod=["\']?post["\']?[^>]*>)(.*?)(</form>)',
    re.IGNORECASE | re.DOTALL,
)
_CSRF_INPUT_RE = re.compile(r'<input\b[^>]*\bname=["\']csrf_token["\'][^>]*>', re.IGNORECASE)
_DEFAULT_CSP = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'"
_WORKSPACE_CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; form-action 'self'; base-uri 'none'"
_INTERACTIVE_CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'"
_RECOVERY_DRAFT_FIELDS = frozenset({"target_url", "title", "attribution", "coverage", "source_text", "note"})
_RECOVERY_DRAFT_POST_FIELDS = _RECOVERY_DRAFT_FIELDS | {"draft_revision", "client_token", "client_seq"}
_RECOVERY_REVIEW_POST_FIELDS = _RECOVERY_DRAFT_FIELDS | {"draft_revision"}
_RECOVERY_CONFIRM_POST_FIELDS = _RECOVERY_DRAFT_FIELDS | {"confirm_token"}
_SMART_RECOVERY_POST_FIELDS = frozenset({
    "smart_input",
    "title",
    "attribution",
    "coverage",
    "note",
    "draft_revision",
    "confirm_token",
})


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


def _waiting_item_status(connection, item_id):
    has_unanalyzed_version = connection.execute(
        "SELECT 1 FROM source_versions v "
        "WHERE v.item_id = ? "
        "AND v.id = (SELECT MAX(id) FROM source_versions WHERE item_id = v.item_id) "
        "AND NOT EXISTS (SELECT 1 FROM analyses a WHERE a.version_id = v.id)",
        (item_id,),
    ).fetchone() is not None
    return "waiting_for_inference" if has_unanalyzed_version else "captured"


def _apply_owner_retry_or_refresh(
    connection,
    job_id,
    item_id,
    *,
    refresh_requested=False,
    existing_refresh_requested=None,
    now=None,
):

    job_id = int(job_id)
    item_id = int(item_id)
    latest_version = connection.execute(
        "SELECT provenance FROM source_versions WHERE item_id = ? ORDER BY id DESC LIMIT 1",
        (item_id,),
    ).fetchone()
    if refresh_requested:
        effective_refresh_requested = True
    elif existing_refresh_requested is not None:
        effective_refresh_requested = bool(existing_refresh_requested)
    else:
        job_refresh = connection.execute(
            "SELECT refresh_requested FROM jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        effective_refresh_requested = bool(job_refresh and job_refresh[0])

    external_fetch_pending = (
        (effective_refresh_requested or latest_version is None)
        and (latest_version is None or latest_version[0] != "owner-supplied")
    )
    if external_fetch_pending:
        now_val = datetime.now(timezone.utc) if now is None else now
        retry_at = activity.observed_source_retry_at(connection, job_id, now_val)
    else:
        retry_at = None

    if retry_at is not None:
        if refresh_requested:
            connection.execute(
                "UPDATE jobs SET status = 'retry_at', retry_at = ?, refresh_requested = 1, "
                "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0 WHERE id = ?",
                (retry_at, job_id),
            )
        else:
            connection.execute(
                "UPDATE jobs SET status = 'retry_at', retry_at = ?, "
                "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0 WHERE id = ?",
                (retry_at, job_id),
            )
        connection.execute(
            "UPDATE source_items SET status = 'retry_at' WHERE id = ?",
            (item_id,),
        )
    else:
        if refresh_requested:
            connection.execute(
                "UPDATE jobs SET status = 'waiting', retry_at = NULL, last_error = NULL, refresh_requested = 1, "
                "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0 WHERE id = ?",
                (job_id,),
            )
            item_status = "captured"
        else:
            connection.execute(
                "UPDATE jobs SET status = 'waiting', retry_at = NULL, last_error = NULL, "
                "blocked_host = NULL, blocked_host_reason = NULL, blocked_host_approvable = 0 WHERE id = ?",
                (job_id,),
            )
            item_status = _waiting_item_status(connection, item_id)
        connection.execute(
            "UPDATE source_items SET status = ? WHERE id = ?",
            (item_status, item_id),
        )
    return retry_at


def _maybe_upgrade_restricted_scope(connection, job_id, item_id):
    """Promote pre-upgrade manual captures to 'personal' on explicit retry/refresh; never widen discovery."""
    row = connection.execute(
        "SELECT acquisition_scope FROM jobs WHERE id = ?",
        (job_id,),
    ).fetchone()
    if not row or row[0] != "restricted":
        return
    is_discovery = connection.execute(
        "SELECT 1 FROM discoveries WHERE item_id = ? LIMIT 1",
        (item_id,),
    ).fetchone() is not None
    if is_discovery:
        return
    is_manual = connection.execute(
        f"SELECT 1 FROM captures WHERE item_id = ? AND provenance IN {scheduling.MANUAL_PROVENANCES_SQL} LIMIT 1",
        (item_id,),
    ).fetchone() is not None
    if is_manual:
        connection.execute(
            "UPDATE jobs SET acquisition_scope = 'personal' WHERE id = ?",
            (job_id,),
        )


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
        retry_at = _apply_owner_retry_or_refresh(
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

    def _recovery_error_shell(self, connection):
        # Engine settings should return to a readable page after a failed POST.
        item_path = self.path.partition("/recover")[0]
        return workspace.shell_context(connection, item_path, credentials=self.server.credentials)

    def _respond_recovery_storage_error(
        self,
        item_id,
        message,
        *,
        view="guide",
        form_values=None,
        draft_revision=None,
    ):
        rendered = None
        shell = None
        try:
            with connect(self.server.database) as connection:
                shell = self._recovery_error_shell(connection)
                if view == "review":
                    rendered = recovery_ui.render_review(connection, item_id, error=message)
                else:
                    rendered = recovery_ui.render_guide(
                        connection,
                        item_id,
                        form_values=form_values,
                        error=message,
                        unsaved_edits=form_values is not None,
                        revision_override=draft_revision,
                    )
        except (sqlite3.Error, OSError):
            rendered = None
            shell = None
        if rendered is None:
            rendered = recovery_ui.render_storage_fallback(
                item_id,
                message,
                form_values=form_values,
                draft_revision=draft_revision,
            )
        self.respond(500, page(*rendered, active="/inbox", shell=shell))

    def do_GET(self):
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
        recover_get = re.fullmatch(r"/items/(\d+)/recover", route)
        if recover_get:
            qs = parse_qs(parsed_url.query)
            with connect(self.server.database) as connection:
                rendered = recovery_ui.render_guide(
                    connection,
                    int(recover_get[1]),
                    saved_notice=bool(qs.get("saved")),
                )
                shell = workspace.shell_context(connection, self.path, credentials=self.server.credentials)
            if rendered is None:
                self.respond(404, page("Not found", "<p>Page not found.</p>", shell=shell))
                return
            self.respond(200, page(*rendered, active="/inbox", shell=shell))
            return
        recover_review_get = re.fullmatch(r"/items/(\d+)/recover/review", route)
        if recover_review_get:
            with connect(self.server.database) as connection:
                rendered = recovery_ui.render_review(connection, int(recover_review_get[1]))
                shell = workspace.shell_context(connection, self.path, credentials=self.server.credentials)
            if rendered is None:
                self.respond(404, page("Not found", "<p>Page not found.</p>", shell=shell))
                return
            self.respond(200, page(*rendered, active="/inbox", shell=shell))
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
                      '/library' if route.startswith(('/pages/', '/library', '/search')) else
                      '/inbox' if route.startswith(('/inbox', '/items/', '/analyses/')) else
                      '/sources' if route.startswith('/sources/') else
                      '/topics' if route.startswith('/topics') else '')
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
        if not self.authenticated():
            return
        control = re.fullmatch(r"/jobs/(\d+)/(priority|retry|process-now)", self.path)
        review_post = self.path.startswith("/proposals/") and self.path.endswith("/review") and self.path.split("/")[2].isdigit()
        refresh_post = self.path.startswith("/items/") and self.path.endswith("/refresh") and self.path.split("/")[2].isdigit()
        promote_post = re.fullmatch(r"/items/(\d+)/promote", self.path)
        recover_link_post = re.fullmatch(r"/items/(\d+)/recover/link", self.path)
        recover_text_post = re.fullmatch(r"/items/(\d+)/recover/text", self.path)
        recover_draft_post = re.fullmatch(r"/items/(\d+)/recover/draft", self.path)
        recover_review_post = re.fullmatch(r"/items/(\d+)/recover/review", self.path)
        recover_confirm_post = re.fullmatch(r"/items/(\d+)/recover/confirm", self.path)
        recover_discard_post = re.fullmatch(r"/items/(\d+)/recover/discard", self.path)
        recover_smart_post = re.fullmatch(r"/items/([1-9][0-9]{0,18})/recover/smart", self.path)
        if recover_smart_post and int(recover_smart_post[1]) > 2**63 - 1:
            recover_smart_post = None
        select_source_post = re.fullmatch(r"/items/(\d+)/select-source", self.path)
        capture_text_post = self.path == "/capture/text"
        if (
            self.path != "/capture"
            and not review_post
            and not refresh_post
            and not control
            and self.path not in (
                "/sources/register",
                "/sources/arxiv",
                "/sources/kev/register",
                "/settings",
                "/hosts/approve",
                "/hosts/revoke",
            )
            and not promote_post
            and not recover_link_post
            and not recover_text_post
            and not recover_draft_post
            and not recover_review_post
            and not recover_confirm_post
            and not recover_discard_post
            and not recover_smart_post
            and not select_source_post
            and not capture_text_post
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
        submitted_draft_fields = None
        submitted_client_revision = None
        submitted_smart_values = None
        try:
            size = int(self.headers.get("Content-Length", "0"))
            # Each Unicode character can require four UTF-8 bytes, each escaped
            # as %XX. Include every bounded text-form field plus keys/separators.
            text_form_max = 12 * (40_000 + 4096 + 300 + 200 + 2048) + 1024
            max_size = (
                text_form_max
                if (
                    capture_text_post
                    or recover_text_post
                    or recover_draft_post
                    or recover_review_post
                    or recover_confirm_post
                    or recover_smart_post
                )
                else 65536
            )
            if size < 0 or size > max_size:
                raise ValueError("Form is too large.")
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
            if recover_draft_post:
                item_id = int(recover_draft_post[1])
                if set(fields) - _RECOVERY_DRAFT_POST_FIELDS or any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit each recovery draft field once.")
                submitted_draft_fields = {
                    "target_url": fields.get("target_url", [""])[0],
                    "title": fields.get("title", [""])[0],
                    "attribution": fields.get("attribution", [""])[0],
                    "coverage": (fields.get("coverage", ["excerpt"])[0] or "excerpt").strip(),
                    "source_text": fields.get("source_text", [""])[0],
                    "note": fields.get("note", [""])[0],
                }
                raw_rev = fields.get("draft_revision", [""])[0].strip()
                if raw_rev:
                    if not raw_rev.isascii() or not raw_rev.isdigit():
                        raise ValueError("Invalid draft revision.")
                    client_revision = int(raw_rev)
                else:
                    client_revision = None
                submitted_client_revision = client_revision
                raw_seq = fields.get("client_seq", [""])[0].strip()
                if raw_seq:
                    if not raw_seq.isascii() or not raw_seq.isdigit():
                        raise ValueError("Invalid draft sequence.")
                    client_seq = int(raw_seq)
                else:
                    client_seq = 0
                client_token = fields.get("client_token", [""])[0].strip()
                result = recovery.save_draft(
                    self.server.database,
                    item_id,
                    client_revision=client_revision,
                    client_token=client_token,
                    client_seq=client_seq,
                    **submitted_draft_fields,
                )
                if wants_json:
                    self.respond(
                        200,
                        json.dumps(result),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                self.respond(303, "", {"Location": f"/items/{item_id}/recover?saved=1"})
                return
            if recover_review_post:
                item_id = int(recover_review_post[1])
                if set(fields) - _RECOVERY_REVIEW_POST_FIELDS or any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit each recovery field once.")
                submitted_draft_fields = {
                    "target_url": fields.get("target_url", [""])[0],
                    "title": fields.get("title", [""])[0],
                    "attribution": fields.get("attribution", [""])[0],
                    "coverage": (fields.get("coverage", ["excerpt"])[0] or "excerpt").strip(),
                    "source_text": fields.get("source_text", [""])[0],
                    "note": fields.get("note", [""])[0],
                }
                raw_rev = fields.get("draft_revision", [""])[0].strip()
                if raw_rev:
                    if not raw_rev.isascii() or not raw_rev.isdigit():
                        raise ValueError("Invalid draft revision.")
                    client_revision = int(raw_rev)
                else:
                    client_revision = None
                submitted_client_revision = client_revision
                recovery.save_validated_review_draft(
                    self.server.database,
                    item_id,
                    client_revision=client_revision,
                    **submitted_draft_fields,
                )
                self.respond(303, "", {"Location": f"/items/{item_id}/recover/review"})
                return
            if recover_confirm_post:
                item_id = int(recover_confirm_post[1])
                if set(fields) - _RECOVERY_CONFIRM_POST_FIELDS or any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit each recovery confirmation field once.")
                confirm_token = fields.get("confirm_token", [None])[0]
                has_content_fields = bool(set(fields) & _RECOVERY_DRAFT_FIELDS)
                if has_content_fields:
                    target_id = recovery.commit_recovery(
                        self.server.database,
                        item_id,
                        target_url=fields.get("target_url", [""])[0],
                        title=fields.get("title", [""])[0],
                        attribution=fields.get("attribution", [""])[0],
                        coverage=(fields.get("coverage", ["excerpt"])[0] or "excerpt").strip(),
                        source_text=fields.get("source_text", [""])[0],
                        note=fields.get("note", [""])[0],
                        confirm_token=confirm_token,
                    )
                else:
                    target_id = recovery.commit_recovery(
                        self.server.database,
                        item_id,
                        confirm_token=confirm_token,
                    )
                self.respond(303, "", {"Location": f"/items/{target_id}"})
                return
            if recover_discard_post:
                item_id = int(recover_discard_post[1])
                if fields:
                    raise ValueError("Discard accepts no fields.")
                recovery.discard_draft(self.server.database, item_id)
                self.respond(303, "", {"Location": f"/items/{item_id}"})
                return
            if recover_smart_post:
                item_id = int(recover_smart_post[1])
                if set(fields) - _SMART_RECOVERY_POST_FIELDS or any(len(values) != 1 for values in fields.values()):
                    raise ValueError("Submit each smart unblock field once.")
                smart_input = fields.get("smart_input", [""])[0]
                raw_rev = fields.get("draft_revision", [""])[0].strip()
                if raw_rev:
                    if not raw_rev.isascii() or not raw_rev.isdigit():
                        raise ValueError("Invalid draft revision.")
                    submitted_client_revision = int(raw_rev)
                coverage = (fields.get("coverage", ["excerpt"])[0] or "excerpt").strip()
                title_val = fields.get("title", [""])[0]
                attribution_val = fields.get("attribution", [""])[0]
                note_val = fields.get("note", [""])[0]
                confirm_token = fields.get("confirm_token", [None])[0]
                submitted_smart_values = {
                    "smart_input": smart_input,
                    "title": title_val,
                    "attribution": attribution_val,
                    "coverage": coverage,
                    "note": note_val,
                    "confirm_token": confirm_token or "",
                }
                parsed = recovery.parse_smart_input(smart_input)
                submitted_draft_fields = {
                    "target_url": parsed["target_url"],
                    "title": title_val,
                    "attribution": attribution_val,
                    "coverage": coverage,
                    "source_text": parsed["source_text"],
                    "note": note_val,
                }
                target_id = recovery.commit_recovery(
                    self.server.database,
                    item_id,
                    target_url=parsed["target_url"],
                    title=title_val,
                    attribution=attribution_val,
                    coverage=coverage,
                    source_text=parsed["source_text"],
                    note=note_val,
                    client_revision=submitted_client_revision,
                    confirm_token=confirm_token,
                )
                location = f"/items/{target_id}"
                if wants_json:
                    self.respond(
                        200,
                        json.dumps({"ok": True, "target_item_id": target_id, "location": location}),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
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
                    connection.execute(
                        "INSERT OR IGNORE INTO jobs (item_id, created_at, acquisition_scope) VALUES (?, ?, 'discovery')",
                        (item_id, now),
                    )
                    connection.execute(
                        "UPDATE jobs SET acquisition_scope='discovery' WHERE item_id=? AND status<>'running'",
                        (item_id,),
                    )
                    connection.execute("UPDATE jobs SET status='waiting' WHERE item_id=? AND status='proposed' AND EXISTS (SELECT 1 FROM source_versions v WHERE v.item_id=? AND v.id=(SELECT MAX(id) FROM source_versions WHERE item_id=v.item_id) AND NOT EXISTS (SELECT 1 FROM analyses a WHERE a.version_id=v.id))", (item_id,item_id))
                    connection.execute(
                        "UPDATE source_items SET status=? WHERE id=? AND EXISTS (SELECT 1 FROM jobs WHERE item_id=? AND status='waiting')",
                        (_waiting_item_status(connection, item_id), item_id, item_id),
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
                        if not job or job[1] in ('running', 'proposed', 'resolved') or source_links.is_resolved(connection, job[0]):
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
                elif fields:
                    raise ValueError("Retry accepts no fields.")
                with connect(self.server.database) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    job = connection.execute(
                        "SELECT item_id, status, refresh_requested FROM jobs WHERE id = ?",
                        (job_id,),
                    ).fetchone()
                    if not job:
                        raise ValueError("Job not found.")
                    if action == "priority":
                        connection.execute("UPDATE jobs SET priority = ? WHERE id = ?", (priority, job_id))
                    elif job[1] not in ("running", "proposed", "resolved") and not source_links.is_resolved(connection, job[0]):
                        # Unknown reset/auth pauses require an explicit owner retry; a known reset cannot be bypassed.
                        connection.execute("DELETE FROM provider_auth_pause")
                        connection.execute("DELETE FROM provider_pause WHERE retry_at IS NULL")
                        connection.execute("DELETE FROM automatic_failures WHERE job_id=?", (job_id,))
                        _maybe_upgrade_restricted_scope(connection, job_id, job[0])
                        # Only the latest valid attempt may impose a publisher wait;
                        # owner retry can clear our default transient-failure delay.
                        _apply_owner_retry_or_refresh(
                            connection,
                            job_id,
                            job[0],
                            refresh_requested=False,
                            existing_refresh_requested=bool(job[2]),
                        )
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
                        job = connection.execute("SELECT status, id FROM jobs WHERE item_id=?", (item_id,)).fetchone()
                        if not job or job[0] in ("running", "resolved") or source_links.is_resolved(connection, item_id):
                            raise ValueError("Source does not exist, is currently processing, or is already resolved to another source.")
                        latest_prov = connection.execute(
                            "SELECT provenance FROM source_versions WHERE item_id=? ORDER BY id DESC LIMIT 1",
                            (item_id,),
                        ).fetchone()
                        orig = connection.execute("SELECT original_url FROM source_items WHERE id=?", (item_id,)).fetchone()
                        if (latest_prov and latest_prov[0] == "owner-supplied") or not (orig and orig[0].startswith(("http://", "https://"))):
                            raise ValueError("Owner-supplied source text cannot be refreshed from an external URL; submit updated pasted text or link a direct source URL instead.")
                        _maybe_upgrade_restricted_scope(connection, job[1], item_id)
                        _apply_owner_retry_or_refresh(connection, job[1], item_id, refresh_requested=True)
                        location = f"/items/{item_id}"
                self.respond(303, "", {"Location": location})
                return
            if set(fields) - {"url", "note"} or len(fields.get("url", [])) != 1 or len(fields.get("note", [""])) != 1:
                raise ValueError("Enter one URL or batch of URLs and one optional note.")
            note = fields.get("note", [""])[0]
            lines = [line.strip() for line in fields["url"][0].splitlines() if line.strip()]
            if not lines:
                raise ValueError("Enter a public HTTP or HTTPS URL (up to 2048 characters).")
            if len(lines) == 1:
                item_id = capture(self.server.database, lines[0], note)
                location = f"/items/{item_id}"
            else:
                batch_id = capture_batch(self.server.database, lines, note)
                location = f"/inbox?batch={batch_id}"
        except recovery.StaleDraftError as error:
            if recover_draft_post or recover_smart_post:
                if wants_json:
                    self.respond(
                        409,
                        json.dumps({
                            "saved": False,
                            "stale": True,
                            "revision": error.current_revision,
                            "error": str(error),
                        }),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                with connect(self.server.database) as connection:
                    rendered = recovery_ui.render_guide(
                        connection,
                        int((recover_draft_post or recover_smart_post)[1]),
                        form_values=submitted_draft_fields,
                        error=str(error),
                        stale_conflict=True,
                        revision_override=submitted_client_revision,
                    )
                    shell = self._recovery_error_shell(connection)
                if rendered is not None:
                    self.respond(409, page(*rendered, active="/inbox", shell=shell))
                    return
            if recover_review_post:
                with connect(self.server.database) as connection:
                    rendered = recovery_ui.render_guide(
                        connection,
                        int(recover_review_post[1]),
                        form_values=submitted_draft_fields,
                        error=str(error),
                        stale_conflict=True,
                        revision_override=submitted_client_revision,
                    )
                    shell = self._recovery_error_shell(connection)
                if rendered is not None:
                    self.respond(409, page(*rendered, active="/inbox", shell=shell))
                    return
            self.respond(409, page("Draft out of date", f'<p role="alert">{html.escape(str(error))}</p><p><a href="/">Back to inbox</a></p>'))
            return
        except (ValueError, UnicodeError) as error:
            if recover_draft_post:
                if wants_json:
                    self.respond(
                        400,
                        json.dumps({"saved": False, "error": str(error)}),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                with connect(self.server.database) as connection:
                    rendered = recovery_ui.render_guide(
                        connection,
                        int(recover_draft_post[1]),
                        form_values=submitted_draft_fields,
                        error=str(error),
                        revision_override=submitted_client_revision,
                    )
                    shell = self._recovery_error_shell(connection)
                if rendered is not None:
                    self.respond(400, page(*rendered, active="/inbox", shell=shell))
                    return
            if recover_review_post:
                with connect(self.server.database) as connection:
                    rendered = recovery_ui.render_guide(
                        connection,
                        int(recover_review_post[1]),
                        form_values=submitted_draft_fields,
                        error=str(error),
                        revision_override=submitted_client_revision,
                    )
                    shell = self._recovery_error_shell(connection)
                if rendered is not None:
                    self.respond(400, page(*rendered, active="/inbox", shell=shell))
                    return
            if recover_confirm_post:
                with connect(self.server.database) as connection:
                    rendered = recovery_ui.render_review(
                        connection,
                        int(recover_confirm_post[1]),
                        error=str(error),
                    )
                    shell = self._recovery_error_shell(connection)
                if rendered is not None:
                    self.respond(400, page(*rendered, active="/inbox", shell=shell))
                    return
            if recover_smart_post:
                if wants_json:
                    self.respond(
                        400,
                        json.dumps({"ok": False, "error": str(error)}),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                item_id = int(recover_smart_post[1])
                with connect(self.server.database) as connection:
                    rendered = reader_ui.render_item(
                        connection,
                        item_id,
                        smart_error=str(error),
                        smart_form_values=submitted_smart_values,
                        smart_revision=submitted_client_revision,
                    )
                    shell = self._recovery_error_shell(connection)
                if rendered is not None:
                    self.respond(400, page(*rendered, active="/inbox", shell=shell))
                    return
            if self.path == "/settings":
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
                    shell = workspace.shell_context(connection, self.path, credentials=self.server.credentials)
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
            self.respond(400, page("Invalid capture", f'<p>{html.escape(str(error))}</p><p><a href="/">Back to inbox</a></p>'))
            return
        except (sqlite3.Error, OSError):
            if recover_draft_post:
                item_id = int(recover_draft_post[1])
                msg = "Unable to save recovery draft to local storage. Try again."
                if wants_json:
                    self.respond(
                        500,
                        json.dumps({"saved": False, "error": msg}),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                self._respond_recovery_storage_error(
                    item_id,
                    msg,
                    view="guide",
                    form_values=submitted_draft_fields,
                    draft_revision=submitted_client_revision,
                )
                return
            if recover_review_post:
                self._respond_recovery_storage_error(
                    int(recover_review_post[1]),
                    "Unable to save recovery draft for review due to a local storage error. Your inputs remain available; retry when storage is ready.",
                    view="guide",
                    form_values=submitted_draft_fields,
                    draft_revision=submitted_client_revision,
                )
                return
            if recover_confirm_post:
                self._respond_recovery_storage_error(
                    int(recover_confirm_post[1]),
                    "Unable to commit recovery due to a local storage error. Any previously saved draft remains intact; retry or return to edit.",
                    view="review",
                )
                return
            if recover_discard_post:
                self._respond_recovery_storage_error(
                    int(recover_discard_post[1]),
                    "Unable to discard the recovery draft due to a local storage error. Your original capture is untouched; try again.",
                    view="guide",
                )
                return
            if recover_smart_post:
                item_id = int(recover_smart_post[1])
                msg = "Unable to commit recovery due to a local storage error. Any previously saved draft remains intact; retry or return to edit."
                if wants_json:
                    self.respond(
                        500,
                        json.dumps({"ok": False, "error": msg}),
                        content_type="application/json; charset=utf-8",
                        csp="default-src 'none'",
                    )
                    return
                self._respond_recovery_storage_error(
                    item_id,
                    msg,
                    view="guide",
                    form_values=submitted_draft_fields,
                    draft_revision=submitted_client_revision,
                )
                return
            raise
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

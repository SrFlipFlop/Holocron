"""Opt-in, loopback-only, bearer-authenticated read-only local MCP endpoint."""

from contextlib import closing
import hashlib
import hmac
import json
from pathlib import Path
import re
import sqlite3

from . import relationships, retrieval, settings_store
from .pagination import PAGE_SIZE

MAX_BODY_BYTES = 16384
MAX_TOPIC_LEN = 200
MAX_ITEM_ID = 2**63 - 1
MAX_OFFSET = PAGE_SIZE * 1_000_000
MAX_LIMIT = PAGE_SIZE + 1

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "holocron-local-mcp", "version": "1.0"}
CAPABILITIES = {"tools": {"listChanged": False}}

_LOOPBACK_IPS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})
# A same-host reverse proxy (README's phone access) connects from loopback; refuse what it relays.
_PROXY_HEADERS = ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "X-Real-IP")
_BRACKETED_IPV6_HOST_RE = re.compile(r"^\[([^\]]+)\](?::([0-9]{1,5}))?$")
_EVIDENCE_ID_RE = re.compile(r"^(page|passage):[1-9][0-9]{0,18}$")
_READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "openWorldHint": False,
}

TOOLS = (
    {
        "name": "search_library",
        "description": "Search captured sources, reviewed knowledge pages, and retained passages with stable IDs matching browser Library results.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["query"],
            "properties": {
                "query": {"type": "string", "maxLength": retrieval.MAX_QUERY},
                "scope": {"type": "string", "enum": list(retrieval.SCOPES)},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT},
                "offset": {"type": "integer", "minimum": 0, "maximum": MAX_OFFSET},
            },
        },
        "annotations": _READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "lookup_relationships",
        "description": "Look up one-hop topic memberships, reviewed page citations, and (for item_id) shared-topic suggestions with explicit direction and origin.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "item_id": {"type": "integer", "minimum": 1, "maximum": MAX_ITEM_ID},
                "topic": {"type": "string", "minLength": 1, "maxLength": MAX_TOPIC_LEN},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30},
            },
        },
        "annotations": _READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "get_evidence",
        "description": "Retrieve bounded evidence text and browser link for a stable page:<version_id> or passage:<passage_id> identifier.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["evidence_id"],
            "properties": {
                "evidence_id": {"type": "string", "pattern": _EVIDENCE_ID_RE.pattern},
            },
        },
        "annotations": _READ_ONLY_ANNOTATIONS,
    },
)
_TOOL_NAMES = frozenset(tool["name"] for tool in TOOLS)


class _RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _connect_readonly(database):
    """Open SQLite read-only with PRAGMA query_only = ON."""
    uri = Path(database).resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, timeout=10, uri=True)
    try:
        connection.execute("PRAGMA query_only = ON")
        connection.execute("PRAGMA foreign_keys = ON")
    except Exception:
        connection.close()
        raise
    return connection


def _get_all_headers(headers, name):
    getter = getattr(headers, "get_all", None)
    if callable(getter):
        return getter(name) or []
    value = headers.get(name)
    return [value] if value is not None else []


def _is_loopback_client(client_address):
    if not client_address:
        return False
    ip = client_address[0]
    return isinstance(ip, str) and ip in _LOOPBACK_IPS


def _is_proxied(headers):
    return any(_get_all_headers(headers, name) for name in _PROXY_HEADERS)


def _is_loopback_host(headers):
    values = _get_all_headers(headers, "Host")
    if len(values) != 1:
        return False
    raw = values[0]
    if not isinstance(raw, str):
        return False
    host = raw.strip()
    if not host or not host.isascii() or any(ord(ch) < 33 or ch in "/@\\" for ch in host):
        return False
    if host.startswith("["):
        match = _BRACKETED_IPV6_HOST_RE.fullmatch(host)
        if not match or match.group(1) != "::1":
            return False
        port = match.group(2)
        return port is None or (1 <= int(port) <= 65535)
    parts = host.split(":")
    if len(parts) > 2:
        return False
    name = parts[0].lower()
    if name not in ("127.0.0.1", "localhost"):
        return False
    if len(parts) == 2:
        if not parts[1].isdigit():
            return False
        port = int(parts[1])
        return 1 <= port <= 65535
    return True


def _extract_bearer_token(headers):
    values = _get_all_headers(headers, "Authorization")
    if len(values) != 1:
        return None
    header = values[0]
    if not isinstance(header, str):
        return None
    parts = header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1]
    if not token or any(ch.isspace() or ord(ch) < 33 for ch in token):
        return None
    return token


def _discard_unread_body(handler):
    # The app handler drains an unread body (bounded by its pre-auth cap) so
    # the refusal reaches the client instead of a connection reset.
    discard = getattr(handler, "discard_unread_body", None)
    if discard is not None:
        discard()


def _mark_body_consumed(handler):
    mark = getattr(handler, "mark_body_consumed", None)
    if mark is not None:
        mark()


def _send_json(handler, status, payload, extra=None):
    _discard_unread_body(handler)
    content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(content)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Security-Policy", "default-src 'none'")
    handler.send_header("Referrer-Policy", "same-origin")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("X-Frame-Options", "DENY")
    for key, value in (extra or {}).items():
        handler.send_header(key, value)
    handler.end_headers()
    handler.wfile.write(content)


def _send_empty(handler, status):
    _discard_unread_body(handler)
    handler.send_response(status)
    handler.send_header("Content-Length", "0")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Security-Policy", "default-src 'none'")
    handler.send_header("Referrer-Policy", "same-origin")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("X-Frame-Options", "DENY")
    handler.end_headers()


def _rpc_error(req_id, code, message):
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _rpc_result(req_id, result):
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _tool_result(data, *, is_error=False):
    return {
        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
        "structuredContent": data,
        "isError": is_error,
    }


def _is_strict_int(value):
    return type(value) is int


def _reject_extra_keys(args, allowed):
    extra = set(args) - allowed
    if extra:
        raise _RpcError(-32602, f"Unexpected argument(s): {', '.join(sorted(extra))}.")


def _call_search_library(connection, args):
    _reject_extra_keys(args, {"query", "scope", "limit", "offset"})
    if "query" not in args or not isinstance(args["query"], str):
        raise _RpcError(-32602, "query must be a string.")
    query = args["query"]
    if len(query) > retrieval.MAX_QUERY:
        raise _RpcError(-32602, f"query exceeds {retrieval.MAX_QUERY} characters.")
    scope = args.get("scope", "all")
    if not isinstance(scope, str) or scope not in retrieval.SCOPES:
        raise _RpcError(-32602, f"scope must be one of: {', '.join(retrieval.SCOPES)}.")
    limit = args.get("limit", 20)
    if not _is_strict_int(limit) or not 1 <= limit <= MAX_LIMIT:
        raise _RpcError(-32602, f"limit must be an integer between 1 and {MAX_LIMIT}.")
    offset = args.get("offset", 0)
    if not _is_strict_int(offset) or not 0 <= offset <= MAX_OFFSET:
        raise _RpcError(-32602, f"offset must be an integer between 0 and {MAX_OFFSET}.")
    results = retrieval.search(connection, query, scope=scope, limit=limit, offset=offset)
    return _tool_result({
        "scope": scope,
        "limit": limit,
        "offset": offset,
        **results,
    })


def _call_lookup_relationships(connection, args):
    _reject_extra_keys(args, {"item_id", "topic", "limit"})
    has_item = "item_id" in args
    has_topic = "topic" in args
    if has_item == has_topic:
        raise _RpcError(-32602, "Provide exactly one of item_id or topic.")
    limit = args.get("limit", 10)
    if not _is_strict_int(limit) or not 1 <= limit <= 30:
        raise _RpcError(-32602, "limit must be an integer between 1 and 30.")

    if has_item:
        item_id = args["item_id"]
        if not _is_strict_int(item_id) or not 1 <= item_id <= MAX_ITEM_ID:
            raise _RpcError(-32602, "item_id must be a positive 64-bit integer.")
        endpoint = {"item_id": item_id}
        raw_memberships = relationships.memberships(connection, item_id=item_id, limit=limit)
        raw_links = relationships.reviewed_links(connection, item_id=item_id, limit=limit)
        raw_suggestions = relationships.suggestions(connection, item_id, limit=limit)
    else:
        topic = args["topic"]
        if not isinstance(topic, str) or not topic.strip() or len(topic) > MAX_TOPIC_LEN:
            raise _RpcError(-32602, f"topic must be a nonempty string up to {MAX_TOPIC_LEN} characters.")
        endpoint = {"topic": topic}
        raw_memberships = relationships.memberships(connection, topic=topic, limit=limit)
        raw_links = relationships.reviewed_links(connection, topic=topic, limit=limit)
        raw_suggestions = []

    memberships_out = [
        {
            "type": edge["type"],
            "direction": f"item:{edge['item_id']} -> topic:{edge['topic']}",
            "origin": edge["origin"],
            "item_id": edge["item_id"],
            "topic": edge["topic"],
            "evidence_id": None,
        }
        for edge in raw_memberships
    ]
    links_out = [
        {
            "type": edge["type"],
            "direction": f"item:{edge['item_id']} -> page:{edge['page_version_id']}",
            "origin": "Reviewed page",
            "item_id": edge["item_id"],
            "page_id": edge["page_id"],
            "page_version_id": edge["page_version_id"],
            "title": edge["title"],
            "claim_index": edge["claim_index"],
            "claim": edge["claim"],
            "version_id": edge["version_id"],
            "passage_id": edge["passage_id"],
            "coverage": edge["coverage"],
            "page_evidence_id": f"page:{edge['page_version_id']}",
            "evidence_id": f"passage:{edge['passage_id']}" if edge["passage_id"] else None,
        }
        for edge in raw_links
    ]
    suggestions_out = [
        {
            "type": edge["type"],
            "direction": f"item:{edge['item_id']} -> item:{edge['target_id']}",
            "origin": f"Shared topic: {edge['topic']}",
            "item_id": edge["item_id"],
            "target_id": edge["target_id"],
            "title": edge["title"],
            "topic": edge["topic"],
            "evidence_id": None,
        }
        for edge in raw_suggestions
    ]
    return _tool_result({
        **endpoint,
        "limit": limit,
        "memberships": memberships_out,
        "reviewed_links": links_out,
        "suggestions": suggestions_out,
    })


def _call_get_evidence(connection, args):
    _reject_extra_keys(args, {"evidence_id"})
    if "evidence_id" not in args or not isinstance(args["evidence_id"], str):
        raise _RpcError(-32602, "evidence_id must be a string.")
    evidence_id = args["evidence_id"]
    if not _EVIDENCE_ID_RE.fullmatch(evidence_id):
        raise _RpcError(-32602, "evidence_id must match page:<id> or passage:<id>.")
    record = retrieval.lookup_evidence(connection, evidence_id)
    if record is None:
        return _tool_result(
            {"error": "Evidence not found.", "evidence_id": evidence_id},
            is_error=True,
        )
    return _tool_result(record)


def _dispatch(connection, method, params):
    if method == "initialize":
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": CAPABILITIES,
            "serverInfo": SERVER_INFO,
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": list(TOOLS)}
    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or name not in _TOOL_NAMES:
            raise _RpcError(-32602, "Unknown or unsupported tool.")
        arguments = params.get("arguments", {})
        if not isinstance(arguments, dict):
            raise _RpcError(-32602, "Tool arguments must be a JSON object.")
        if name == "search_library":
            return _call_search_library(connection, arguments)
        if name == "lookup_relationships":
            return _call_lookup_relationships(connection, arguments)
        if name == "get_evidence":
            return _call_get_evidence(connection, arguments)
    raise _RpcError(-32601, "Method not found.")


def _read_bounded_body(handler):
    transfer_encoding = handler.headers.get("Transfer-Encoding")
    if transfer_encoding is not None:
        return None, (400, {"error": "Transfer-Encoding is not supported."})
    lengths = _get_all_headers(handler.headers, "Content-Length")
    if len(lengths) != 1:
        return None, (400, {"error": "Missing or ambiguous Content-Length header."})
    raw_len = lengths[0].strip()
    if not raw_len or not raw_len.isascii() or not raw_len.isdigit():
        return None, (400, {"error": "Invalid Content-Length header."})
    size = int(raw_len)
    if size > MAX_BODY_BYTES:
        return None, (413, {"error": f"Request body exceeds {MAX_BODY_BYTES} byte limit."})
    _mark_body_consumed(handler)
    raw = handler.rfile.read(size)
    if len(raw) != size:
        return None, (400, _rpc_error(None, -32700, "Incomplete request body."))
    return raw, None


def handle_request(handler):
    """Handle any HTTP request targeting /mcp with strict fail-closed gates."""
    if not _is_loopback_client(handler.client_address) or _is_proxied(handler.headers):
        _send_json(handler, 403, {"error": "Local MCP accepts loopback connections only."})
        return
    if not _is_loopback_host(handler.headers):
        _send_json(handler, 403, {"error": "Local MCP requires a loopback Host header."})
        return

    try:
        ro_ctx = closing(_connect_readonly(handler.server.database))
    except sqlite3.Error:
        _send_json(handler, 403, {"error": "Local MCP is unavailable."})
        return

    with ro_ctx as connection:
        try:
            current = settings_store.settings(connection)
            expected_hash = settings_store.mcp_token_hash(connection)
        except sqlite3.Error:
            _send_json(handler, 403, {"error": "Local MCP is disabled."})
            return

        if not current["mcp_enabled"]:
            _send_json(handler, 403, {"error": "Local MCP is disabled."})
            return

        if handler.command != "POST":
            _send_json(
                handler,
                405,
                {"error": "Method not allowed. Use POST."},
                {"Allow": "POST"},
            )
            return

        token = _extract_bearer_token(handler.headers)
        actual_hash = hashlib.sha256(token.encode("utf-8")).hexdigest() if token else ""
        if not token or not expected_hash or not hmac.compare_digest(actual_hash, expected_hash):
            _send_json(
                handler,
                401,
                {"error": "Unauthorized."},
                {"WWW-Authenticate": 'Bearer realm="Holocron MCP"'},
            )
            return

        content_type = (handler.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            _send_json(handler, 415, {"error": "Content-Type must be application/json."})
            return

        raw_body, read_error = _read_bounded_body(handler)
        if read_error is not None:
            status, payload = read_error
            _send_json(handler, status, payload)
            return

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError):
            _send_json(handler, 400, _rpc_error(None, -32700, "Parse error."))
            return

        if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
            _send_json(handler, 400, _rpc_error(None, -32600, "Invalid Request."))
            return

        method = payload.get("method")
        if not isinstance(method, str) or not method:
            _send_json(handler, 400, _rpc_error(None, -32600, "Invalid Request."))
            return

        has_id = "id" in payload
        req_id = payload.get("id")
        if has_id and (isinstance(req_id, bool) or not (req_id is None or isinstance(req_id, (str, int)))):
            _send_json(handler, 400, _rpc_error(None, -32600, "Invalid Request."))
            return

        params = payload.get("params", {})
        if not isinstance(params, dict):
            _send_json(handler, 200, _rpc_error(req_id if has_id else None, -32602, "params must be a JSON object."))
            return

        if not has_id:
            if method == "notifications/initialized":
                _send_empty(handler, 202)
                return
            _send_empty(handler, 202)
            return

        try:
            result = _dispatch(connection, method, params)
        except _RpcError as error:
            _send_json(handler, 200, _rpc_error(req_id, error.code, error.message))
            return
        except ValueError as error:
            _send_json(handler, 200, _rpc_error(req_id, -32602, str(error)))
            return

        _send_json(handler, 200, _rpc_result(req_id, result))

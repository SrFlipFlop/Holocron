"""Unit and HTTP tests for R3-A Wiki Prism Needs Fix Recovery Cards & Workbench (#102)."""

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from holocron import acquisition_policy, app, recovery, workspace
from holocron.db import connect


class _ExternalLinkCounter(HTMLParser):
    """Count external <a> tags and capture <code> plain-text URLs inside a fragment."""

    def __init__(self):
        super().__init__()
        self.external_links = []
        self.plain_urls = []
        self._in_url_code = False
        self._buf = []

    def handle_starttag(self, tag, attrs):
        attr_map = dict(attrs)
        if tag == "a":
            href = attr_map.get("href", "")
            target = attr_map.get("target", "")
            if target == "_blank" or href.startswith(("http://", "https://")):
                self.external_links.append(attr_map)
        elif tag == "code" and "data-wr-url" in attr_map:
            self._in_url_code = True
            self._buf = []

    def handle_data(self, data):
        if self._in_url_code:
            self._buf.append(data)

    def handle_endtag(self, tag):
        if tag == "code" and self._in_url_code:
            self._in_url_code = False
            self.plain_urls.append("".join(self._buf))


def _extract_card(html_text, item_id):
    marker = f'id="smart-unblock-{item_id}"'
    if marker not in html_text:
        marker = f'data-su-card="{item_id}"'
    idx = html_text.index(marker)
    start = html_text.rfind("<section", 0, idx)
    end = html_text.index("</section>", idx) + len("</section>")
    return html_text[start:end]


class TestWikiRecovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.database = Path(self.tmp.name) / "test-wiki-recovery.sqlite3"
        app.initialize(self.database)
        self.password = "wiki-recovery-secret"
        self.server = app.create_server("127.0.0.1", 0, self.database, self.password)
        self.server.csrf_secret = b"test-csrf-secret-102"
        self.server.csrf_token = hmac.new(
            self.server.csrf_secret, b"holocron-csrf-v1", hashlib.sha256
        ).hexdigest()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.auth = "Basic " + base64.b64encode(f"owner:{self.password}".encode()).decode()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def _get(self, path):
        req = Request(self.base + path, headers={"Authorization": self.auth})
        try:
            with urlopen(req, timeout=10) as resp:
                return resp.status, dict(resp.headers), resp.read().decode("utf-8")
        except HTTPError as err:
            return err.code, dict(err.headers), err.read().decode("utf-8")

    def _post(self, path, data, *, include_csrf=True, accept="text/html"):
        payload = dict(data)
        if include_csrf:
            payload["csrf_token"] = self.server.csrf_token
        body = urlencode(payload).encode("utf-8")
        headers = {
            "Authorization": self.auth,
            "Origin": self.base,
            "Sec-Fetch-Site": "same-origin",
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": accept,
        }
        req = Request(self.base + path, data=body, headers=headers, method="POST")

        class _NoRedirect:
            pass

        from urllib.request import build_opener, HTTPRedirectHandler

        class _Handler(HTTPRedirectHandler):
            def redirect_request(self, *_args, **_kwargs):
                return None

        opener = build_opener(_Handler)
        try:
            with opener.open(req, timeout=10) as resp:
                return resp.status, dict(resp.headers), resp.read().decode("utf-8")
        except HTTPError as err:
            return err.code, dict(err.headers), err.read().decode("utf-8")

    def _seed_item(
        self,
        url,
        *,
        error="Article fetch: HTTP Error 403: Forbidden",
        status="needs_owner_action",
        blocked_size_limit=None,
        blocked_size_declared=None,
        attempts=1,
        next_max_bytes=None,
    ):
        now = datetime.now(timezone.utc).isoformat()
        item_id = app.capture(self.database, url, "")
        with connect(self.database) as conn:
            conn.execute(
                "UPDATE source_items SET status = ? WHERE id = ?",
                (status, item_id),
            )
            conn.execute(
                "UPDATE jobs SET status = ?, last_error = ?, attempts = ?, "
                "blocked_size_limit = ?, blocked_size_declared = ?, next_max_bytes = ? "
                "WHERE item_id = ?",
                (status, error, attempts, blocked_size_limit, blocked_size_declared, next_max_bytes, item_id),
            )
        return item_id

    def test_stylesheet_concatenates_wiki_recovery_css_with_tokens_and_mobile_rules(self):
        css = workspace._stylesheet()
        self.assertIn(".wr-url-row", css)
        self.assertIn(".wr-gauge-track", css)
        self.assertIn(".wr-ceiling-note", css)
        self.assertIn(".wr-social-flow", css)
        self.assertIn(".wr-scope-pill", css)
        self.assertIn(".wr-w-30", css)
        self.assertIn("@media (max-width: 820px)", css)
        self.assertIn("min-height: 44px", css)
        self.assertIn("flex: 1 1 auto", css)

    def test_single_external_link_and_plain_url_on_cards_and_workbenches(self):
        oversized_id = self._seed_item(
            "https://publisher.example/very-long-article",
            error="Article fetch: Response exceeds the configured size limit of 512,000 bytes (declared 1,250,000 bytes).",
            blocked_size_limit=512_000,
            blocked_size_declared=1_250_000,
        )
        social_id = self._seed_item(
            "https://www.linkedin.com/posts/alice_security-123456",
            error="Article fetch: HTTP Error 403: Forbidden",
        )
        generic_id = self._seed_item(
            "https://blog.example/unreachable-guide",
            error="Article fetch: HTTP Error 503: Service Unavailable",
        )

        # Home cards
        st, hdrs, home = self._get("/")
        self.assertEqual(st, 200)
        csp = hdrs.get("Content-Security-Policy", "")
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp.split("script-src", 1)[1].split(";", 1)[0])

        for item_id, url in (
            (oversized_id, "https://publisher.example/very-long-article"),
            (social_id, "https://www.linkedin.com/posts/alice_security-123456"),
            (generic_id, "https://blog.example/unreachable-guide"),
        ):
            with self.subTest(view="card", item_id=item_id):
                card = _extract_card(home, item_id)
                parser = _ExternalLinkCounter()
                parser.feed(card)
                self.assertEqual(len(parser.external_links), 1, card)
                self.assertEqual(parser.external_links[0].get("rel"), "noopener noreferrer")
                self.assertEqual(parser.external_links[0].get("target"), "_blank")
                self.assertEqual(parser.plain_urls, [url])
                self.assertNotIn("style=", card)

            with self.subTest(view="workbench", item_id=item_id):
                ws, _, wb_html = self._get(f"/items/{item_id}/recover")
                self.assertEqual(ws, 200)
                idx = wb_html.index(f'data-recovery-workbench="{item_id}"')
                end = wb_html.index("</article>", idx) + len("</article>")
                workbench = wb_html[idx:end]
                parser = _ExternalLinkCounter()
                parser.feed(workbench)
                self.assertEqual(len(parser.external_links), 1, workbench)
                self.assertEqual(parser.external_links[0].get("rel"), "noopener noreferrer")
                self.assertEqual(parser.plain_urls, [url])
                self.assertIn("wr-wb-summary", workbench)
                self.assertNotIn("style=", workbench)

    def test_oversized_html_gauge_known_unknown_and_hard_bound(self):
        known_id = self._seed_item(
            "https://publisher.example/heavy-1250kb",
            error="Article fetch: Response exceeds the configured size limit of 512,000 bytes (declared 1,250,000 bytes).",
            blocked_size_limit=512_000,
            blocked_size_declared=1_250_000,
            attempts=2,
        )
        unknown_id = self._seed_item(
            "https://publisher.example/heavy-chunked",
            error="Article fetch: Response exceeds the configured size limit of 512,000 bytes (length unknown).",
            blocked_size_limit=512_000,
            blocked_size_declared=None,
            attempts=1,
        )
        hard_id = self._seed_item(
            "https://publisher.example/too-huge-5mb",
            error="Article fetch: Response exceeds the configured size limit of 4,194,304 bytes (declared 5,000,000 bytes).",
            blocked_size_limit=4_194_304,
            blocked_size_declared=5_000_000,
            attempts=2,
        )

        _, _, known_html = self._get(f"/items/{known_id}/recover")
        self.assertIn("data-wr-size-gauge", known_html)
        self.assertIn("wr-w-30", known_html)
        self.assertIn("512 KB default (512,000 B)", known_html)
        self.assertIn("4 MB override (4,194,304 B)", known_html)
        self.assertIn("1,250,000 B", known_html)
        self.assertIn("data-wr-extraction-ceiling", known_html)
        self.assertIn("40,000-character", known_html)
        self.assertIn(f'action="/items/{known_id}/recover/larger-download"', known_html)
        self.assertIn('name="expected_attempts" value="2"', known_html)

        _, _, unk_html = self._get(f"/items/{unknown_id}/recover")
        self.assertIn("is-unknown", unk_html)
        self.assertIn("Size unknown", unk_html)
        self.assertIn(f'action="/items/{unknown_id}/recover/larger-download"', unk_html)

        _, _, hard_html = self._get(f"/items/{hard_id}/recover")
        self.assertIn("is-over-hard", hard_html)
        self.assertIn("hard download limit", hard_html.lower())
        self.assertIn("512 KB default (512,000 B)", hard_html)
        self.assertIn("4 MB hard limit (4,194,304 B)", hard_html)
        self.assertNotIn("512 KB default (4,194,304 B)", hard_html)
        self.assertNotIn(f'action="/items/{hard_id}/recover/larger-download"', hard_html)

        hard_unk_id = self._seed_item(
            "https://publisher.example/too-huge-unknown",
            error="Article fetch: Response exceeds the configured size limit of 4,194,304 bytes (length unknown).",
            blocked_size_limit=4_194_304,
            blocked_size_declared=None,
            attempts=2,
        )
        _, _, hard_unk_html = self._get(f"/items/{hard_unk_id}/recover")
        self.assertIn("Size unknown (&gt; 4 MB)", hard_unk_html)
        self.assertIn("no larger automatic override is available", hard_unk_html.lower())
        self.assertNotIn("override (4,194,304 bytes) available", hard_unk_html.lower())

    def test_social_two_step_flow_and_three_way_scope_picker(self):
        post_url = "https://www.linkedin.com/posts/bob_agents-999"
        id_article = self._seed_item(post_url)
        id_post = self._seed_item("https://x.com/carol/status/111")
        id_both = self._seed_item("https://x.com/dave/status/222")

        _, _, wb = self._get(f"/items/{id_article}/recover")
        self.assertIn("data-wr-social-steps", wb)
        self.assertIn("no scraping", wb.lower())
        self.assertIn("no cookie import", wb.lower())
        self.assertIn("data-su-scope-picker", wb)
        for val, label in (("article", "Article only"), ("post", "Post only"), ("both", "Both items")):
            self.assertIn(f'name="recovery_scope" value="{val}"', wb)
            self.assertIn(label, wb)

        pasted = (
            "Thoughtful summary explaining capability-scoped sandboxes for agents:\n"
            "https://research.example/sandbox-paper"
        )

        # Invalid scope rejected with 400
        st, _, raw = self._post(
            f"/items/{id_article}/recover/smart",
            {"smart_input": pasted, "recovery_scope": "scrape_everything"},
            accept="application/json",
        )
        self.assertEqual(st, 400)
        self.assertIn("valid scope", json.loads(raw)["error"].lower())

        # Missing scope on social post containing URL + text is rejected (400)
        st, _, raw = self._post(
            f"/items/{id_article}/recover/smart",
            {"smart_input": pasted},
            accept="application/json",
        )
        self.assertEqual(st, 400)
        self.assertIn("choose what holocron should save", json.loads(raw)["error"].lower())

        # Missing scope on social post workbench review when pasted post contains URL + commentary is rejected (400)
        st, _, err_wb = self._post(
            f"/items/{id_article}/recover/review",
            {
                "source_text": pasted,
                "coverage": "excerpt",
                "draft_revision": "0",
            },
        )
        self.assertEqual(st, 400)
        self.assertIn("choose what holocron should save", err_wb.lower())

        # Ambiguous multiple URLs in Article only rejected unless destination is explicit
        multi_pasted = (
            "Two interesting links:\n"
            "https://research.example/first-link\n"
            "https://research.example/second-link"
        )
        st, _, raw = self._post(
            f"/items/{id_article}/recover/smart",
            {"smart_input": multi_pasted, "recovery_scope": "article"},
            accept="application/json",
        )
        self.assertEqual(st, 400)
        self.assertIn("multiple links", json.loads(raw)["error"].lower())

        # Scope = article with explicit commentary preserves discovery context in pasted_posts
        st, hdrs, _ = self._post(
            f"/items/{id_article}/recover/smart",
            {"smart_input": pasted, "recovery_scope": "article"},
        )
        self.assertEqual(st, 303)
        article_loc = hdrs["Location"]
        article_target_id = int(article_loc.rsplit("/", 1)[1])
        self.assertNotEqual(article_target_id, id_article)
        with connect(self.database) as conn:
            self.assertEqual(
                conn.execute("SELECT status FROM source_items WHERE id = ?", (id_article,)).fetchone()[0],
                "resolved",
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM source_versions WHERE item_id = ?", (id_article,)).fetchone()[0],
                0,
            )
            self.assertEqual(
                conn.execute("SELECT canonical_url FROM source_items WHERE id = ?", (article_target_id,)).fetchone()[0],
                "https://research.example/sandbox-paper",
            )
            ctx_row = conn.execute(
                "SELECT post_id, article_id, commentary FROM pasted_posts WHERE article_id = ?",
                (article_target_id,),
            ).fetchone()
            self.assertIsNotNone(ctx_row)
            self.assertIsNone(ctx_row[0])
            self.assertEqual(ctx_row[1], article_target_id)
            self.assertIn("Thoughtful summary explaining capability-scoped sandboxes", ctx_row[2])

        # Manual draft save with recovery_scope succeeds (200 JSON / 303 HTML)
        st, _, raw = self._post(
            f"/items/{id_post}/recover/draft",
            {"source_text": "Draft text saved while post scope is selected.", "recovery_scope": "post"},
            accept="application/json",
        )
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(raw)["saved"])

        # Scope = post: keeps pasted post words on origin item, does NOT create linked article item
        pasted_post_only = (
            "Standalone post commentary referencing https://unfetched.example/do-not-fetch with enough length."
        )
        st, hdrs, _ = self._post(
            f"/items/{id_post}/recover/smart",
            {"smart_input": pasted_post_only, "recovery_scope": "post", "coverage": "full"},
        )
        self.assertEqual(st, 303)
        self.assertEqual(hdrs["Location"], f"/items/{id_post}")
        with connect(self.database) as conn:
            self.assertIsNone(
                conn.execute(
                    "SELECT id FROM source_items WHERE canonical_url = ?",
                    ("https://unfetched.example/do-not-fetch",),
                ).fetchone()
            )
            ver = conn.execute(
                "SELECT provenance, coverage FROM source_versions WHERE item_id = ?", (id_post,)
            ).fetchone()
            self.assertEqual(ver, ("owner-supplied", "full"))

        # Scope = both: keeps two distinct items linked in pasted_posts & tokenless replay is idempotent
        pasted_both = (
            "Detailed commentary on defense-in-depth sandboxes for local agents:\n"
            "https://research.example/two-item-paper"
        )
        st, hdrs, _ = self._post(
            f"/items/{id_both}/recover/smart",
            {"smart_input": pasted_both, "recovery_scope": "both", "coverage": "excerpt"},
        )
        self.assertEqual(st, 303)
        both_article_id = int(hdrs["Location"].rsplit("/", 1)[1])
        self.assertNotEqual(both_article_id, id_both)
        # Tokenless replay returns same article id and does NOT duplicate pasted_posts
        st_replay, hdrs_replay, _ = self._post(
            f"/items/{id_both}/recover/smart",
            {"smart_input": pasted_both, "recovery_scope": "both", "coverage": "excerpt"},
        )
        self.assertEqual(st_replay, 303)
        self.assertEqual(int(hdrs_replay["Location"].rsplit("/", 1)[1]), both_article_id)
        with connect(self.database) as conn:
            pairs = conn.execute(
                "SELECT post_id, article_id, coverage FROM pasted_posts WHERE post_id = ?",
                (id_both,),
            ).fetchall()
            self.assertEqual(pairs, [(id_both, both_article_id, "excerpt")])
            self.assertEqual(
                conn.execute("SELECT status FROM source_items WHERE id = ?", (both_article_id,)).fetchone()[0],
                "captured",
            )
            self.assertEqual(
                conn.execute("SELECT provenance FROM source_versions WHERE item_id = ?", (id_both,)).fetchone()[0],
                "owner-supplied",
            )

    def test_workbench_both_scope_preserves_review_boundary(self):
        origin_id = self._seed_item("https://x.com/eve/status/333")
        with connect(self.database) as conn:
            before_count = conn.execute("SELECT COUNT(*) FROM source_items").fetchone()[0]

        st, hdrs, _ = self._post(
            f"/items/{origin_id}/recover/review",
            {
                "recovery_scope": "both",
                "target_url": "https://research.example/review-both",
                "source_text": "Owner commentary about the research paper with enough text to retain separately.",
                "coverage": "excerpt",
                "draft_revision": "0",
            },
        )
        self.assertEqual(st, 303)
        self.assertEqual(hdrs["Location"], f"/items/{origin_id}/recover/review?scope=both")

        # Viewing review must NOT create items yet; heading references post item (#origin_id)
        st, _, review_html = self._get(hdrs["Location"])
        self.assertEqual(st, 200)
        self.assertIn("data-wr-both-review", review_html)
        self.assertIn('name="recovery_scope" value="both"', review_html)
        self.assertIn(f"Standalone post text to retain on Source item #{origin_id}", review_html)
        with connect(self.database) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_items").fetchone()[0], before_count)

        # Extract confirm_token & draft_revision
        token_match = re.search(r'name="confirm_token" value="([^"]+)"', review_html)
        rev_match = re.search(r'name="draft_revision" value="(\d+)"', review_html)
        self.assertIsNotNone(token_match)
        self.assertIsNotNone(rev_match)

        # Failed confirm (bad coverage) preserves scope="both"
        st_bad, _, bad_html = self._post(
            f"/items/{origin_id}/recover/confirm",
            {
                "confirm_token": token_match.group(1),
                "draft_revision": rev_match.group(1),
                "recovery_scope": "both",
                "target_url": "https://research.example/review-both",
                "source_text": "Owner commentary about the research paper with enough text to retain separately.",
                "coverage": "bogus",
            },
        )
        self.assertEqual(st_bad, 400)
        self.assertIn("data-wr-both-review", bad_html)
        self.assertIn('name="recovery_scope" value="both"', bad_html)

        # Stale revision rejected (409) and preserves scope="both"
        st_stale, _, stale_html = self._post(
            f"/items/{origin_id}/recover/confirm",
            {
                "confirm_token": token_match.group(1),
                "draft_revision": "0",
                "recovery_scope": "both",
                "target_url": "https://research.example/review-both",
                "source_text": "Owner commentary about the research paper with enough text to retain separately.",
                "coverage": "excerpt",
            },
        )
        self.assertEqual(st_stale, 409)
        self.assertIn("data-wr-both-review", stale_html)

        st, hdrs, _ = self._post(
            f"/items/{origin_id}/recover/confirm",
            {
                "confirm_token": token_match.group(1),
                "draft_revision": rev_match.group(1),
                "recovery_scope": "both",
                "target_url": "https://research.example/review-both",
                "source_text": "Owner commentary about the research paper with enough text to retain separately.",
                "coverage": "excerpt",
            },
        )
        self.assertEqual(st, 303)
        new_article_id = int(hdrs["Location"].rsplit("/", 1)[1])
        self.assertNotEqual(new_article_id, origin_id)
        with connect(self.database) as conn:
            pair = conn.execute(
                "SELECT post_id, article_id FROM pasted_posts WHERE post_id = ?", (origin_id,)
            ).fetchone()
            self.assertEqual(pair, (origin_id, new_article_id))

    def test_smart_unblock_js_scope_persistence_and_hygiene(self):
        js_path = Path(__file__).resolve().parent.parent / "holocron" / "smart_unblock.js"
        js = js_path.read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", js)
        node = shutil.which("node")
        if not node:
            self.skipTest("node runtime unavailable")

        harness = r"""
const assert = require("assert");
const vm = require("vm");
const scriptSource = process.env.TEST_SCRIPT;

function makeEmitter() {
  const listeners = new Map();
  return {
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    emit(type, ev) {
      for (const fn of listeners.get(type) || []) fn(Object.assign({ type, preventDefault() {} }, ev || {}));
    },
  };
}
function makeRadio(val, checked = false) {
  return Object.assign(makeEmitter(), { value: val, checked, name: "recovery_scope" });
}
function makeEl(name, value = "") {
  const attrs = new Map();
  return Object.assign(makeEmitter(), {
    name, value, textContent: "", className: "",
    classList: { toggle() {} },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
  });
}
function runInstance(storageMap) {
  const radios = [makeRadio("article"), makeRadio("post"), makeRadio("both")];
  const smartInput = makeEl("smart_input", "");
  const fields = {
    smart_input: smartInput,
    title: makeEl("title", ""),
    attribution: makeEl("attribution", ""),
    coverage: makeEl("coverage", "excerpt"),
    note: makeEl("note", ""),
  };
  const statusEl = makeEl("status", "");
  const detectEl = makeEl("detect", "");
  const attrs = new Map([
    ["data-draft-url", "/items/42/recover/draft"],
    ["data-item-id", "42"],
    ["data-draft-revision", "0"],
    ["data-draft-client-token", ""],
    ["data-draft-client-seq", "0"],
  ]);
  const card = {
    querySelector(sel) {
      if (sel === "[data-su-status]") return statusEl;
      if (sel === "[data-su-detect]") return detectEl;
      return null;
    },
  };
  const discardForm = makeEmitter();
  const form = Object.assign(makeEmitter(), {
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    closest(sel) { return sel === "[data-su-card]" ? card : null; },
    querySelectorAll(sel) { return sel === 'input[name="recovery_scope"]' ? radios : []; },
    querySelector(sel) {
      if (sel === "[data-su-input]") return smartInput;
      if (sel === "[data-su-detect]") return detectEl;
      if (sel === "[data-su-status]") return statusEl;
      if (sel === 'input[name="csrf_token"]') return { value: "tok" };
      if (sel === 'input[name="draft_revision"]') return { value: "0" };
      if (sel === 'input[name="confirm_token"]') return { value: "" };
      return null;
    },
    elements: { namedItem(name) { return fields[name] || null; } },
    fields, radios, detectEl, discardForm,
  });
  const localStorageMock = {
    get length() { return storageMap.size; },
    key(i) { return Array.from(storageMap.keys())[i] || null; },
    getItem(k) { return storageMap.has(k) ? storageMap.get(k) : null; },
    setItem(k, v) { storageMap.set(k, String(v)); },
    removeItem(k) { storageMap.delete(k); },
  };
  const doc = Object.assign(makeEmitter(), {
    visibilityState: "visible",
    querySelectorAll(sel) { return sel === "[data-su-form]" ? [form] : []; },
    querySelector(sel) { return sel === '[data-su-discard="42"]' ? discardForm : null; },
  });
  const win = Object.assign(makeEmitter(), { setTimeout, clearTimeout, localStorage: localStorageMock });
  const fakeFetch = () => optsFetch();
  vm.runInNewContext(scriptSource, {
    window: win, document: doc, fetch: fakeFetch,
    URLSearchParams, Date, Math, JSON, Error, console, setTimeout, clearTimeout,
  });
  return form;
}

let fetchStatus = 200;
function optsFetch() {
  if (fetchStatus === 401) {
    return Promise.resolve({ ok: false, status: 401, redirected: false, text: async () => "" });
  }
  return Promise.resolve({ ok: true, status: 200, text: async () => JSON.stringify({ saved: true, revision: 1, confirm_token: "abc" }) });
}

(async () => {
  const storage = new Map();
  const f1 = runInstance(storage);
  f1.radios[2].checked = true;
  f1.radios[2].emit("change");
  assert.strictEqual(f1.getAttribute("data-su-dirty"), "1");
  assert.strictEqual(storage.get("holocron:recovery-scope:42"), "both");

  // Unselecting back to initial scope clears dirty
  f1.radios[2].checked = false;
  f1.radios[2].emit("change");
  assert.strictEqual(f1.getAttribute("data-su-dirty"), "0");

  f1.radios[2].checked = true;
  f1.radios[2].emit("change");
  f1.fields.smart_input.value = "Great post about https://example.com/article";
  f1.fields.smart_input.emit("input");
  assert.match(f1.detectEl.textContent, /1 link/i);
  assert.match(f1.detectEl.textContent, /Article only/i);

  // Successful autosave clears dirty so #84 live refresh can reconcile
  f1.fields.smart_input.emit("blur");
  await new Promise(r => setTimeout(r, 40));
  assert.strictEqual(f1.getAttribute("data-su-dirty"), "0");

  // Reload restores scope selection cleanly
  const f2 = runInstance(storage);
  assert.strictEqual(f2.radios[2].checked, true);

  // Discard clears scope backup
  f2.discardForm.emit("submit");
  assert.strictEqual(storage.has("holocron:recovery-scope:42"), false);
  assert.strictEqual(f2.getAttribute("data-su-dirty"), "0");

  // 401 session loss removes all holocron:recovery-scope:* keys
  storage.set("holocron:recovery-scope:99", "post");
  const f3 = runInstance(storage);
  f3.radios[1].checked = true;
  f3.radios[1].emit("change");
  fetchStatus = 401;
  f3.fields.smart_input.value = "Sensitive draft";
  f3.fields.smart_input.emit("input");
  f3.fields.smart_input.emit("blur");
  await new Promise(r => setTimeout(r, 40));
  assert.strictEqual(storage.has("holocron:recovery-scope:42"), false);
  assert.strictEqual(storage.has("holocron:recovery-scope:99"), false);
})().catch(err => { console.error(err); process.exit(1); });
"""
        proc = subprocess.run(
            [node, "-e", harness],
            env={"TEST_SCRIPT": js},
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")

    def test_both_scope_rejects_active_worker_lease(self):
        origin_id = self._seed_item("https://x.com/frank/status/444")
        future_lease = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        with connect(self.database) as conn:
            conn.execute(
                "UPDATE jobs SET status = 'running', lease_until = ? WHERE item_id = ?",
                (future_lease, origin_id),
            )
        st, _, raw = self._post(
            f"/items/{origin_id}/recover/smart",
            {
                "recovery_scope": "both",
                "smart_input": "Commentary with enough length to save separately.\nhttps://research.example/leased",
            },
            accept="application/json",
        )
        self.assertEqual(st, 400)
        self.assertIn("currently processing", json.loads(raw)["error"].lower())


if __name__ == "__main__":
    unittest.main()

"""Acceptance tests for owner priorities: interests, projects, goals and ongoing questions (#69)."""
import base64
import sqlite3
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import test_capture
from holocron import db, priorities

CLOCK = "2026-12-20T09:00:00+00:00"


class PrioritiesTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def restart(self):
        self.stop_server()
        self.start_server()

    def add(self, kind, title, description=""):
        with patch("holocron.priorities._now", return_value=CLOCK):
            status, body, url = self.request(
                "/priorities", data={"kind": kind, "title": title, "description": description})
        self.assertEqual(status, 200, body)
        with db.connect(self.database) as connection:
            pid = connection.execute("SELECT MAX(id) FROM priorities").fetchone()[0]
        self.assertEqual(url.removeprefix(self.base), f"/priorities#priority-{pid}")
        return pid

    def active_titles(self):
        with db.connect(self.database) as connection:
            return [(p["kind"], p["title"]) for p in priorities.active(connection)]

    def test_empty_state_explains_priorities_on_desktop_and_mobile(self):
        status, body, _ = self.request("/priorities")
        self.assertEqual(status, 200)
        self.assertIn("<title>Priorities · Holocron</title>", body)
        self.assertIn("No active priorities yet", body)
        self.assertIn("Priorities tell Holocron what matters to you right now", body)
        self.assertIn("Archived priorities are kept but ignored until you restore them", body)
        for kind in ("Interest", "Project", "Goal", "Ongoing question"):
            self.assertIn(f"<strong>{kind}</strong>", body)
        self.assertNotIn('id="archived"', body)
        # Desktop sidebar and mobile tab bar both link to the private priorities screen.
        self.assertIn('class="sidebar desktop-only"', body)
        self.assertRegex(body, r'<a class="side-btn active" href="/priorities" aria-current="page"')
        self.assertIn('class="mob-tabbar mobile-only"', body)
        self.assertRegex(body, r'<nav class="mob-tabbar[^"]*"[^>]*>.*<a class="active" href="/priorities" '
                               r'aria-current="page">.*<span>Priorities</span>')
        self.assertIn("grid-template-columns: repeat(6, minmax(0, 1fr))", body)
        self.assertIn("@media (max-width:860px){.prio-card", body)
        self.assertIn('<form class="prio-form" method="post" action="/priorities">'
                      '<input type="hidden" name="csrf_token"', body)
        # Other screens show the link without marking it current.
        _, home, _ = self.request("/")
        self.assertIn('href="/priorities" title="Priorities"', home)
        self.assertNotIn('href="/priorities" aria-current="page"', home)

    def test_create_edit_archive_restore_persist_across_restart(self):
        interest = self.add("interest", "Memory safety", "Rust and hardened allocators")
        project = self.add("project", "Holocron curator")
        goal = self.add("goal", "Ship a threat model")
        question = self.add("question", "When do LLM agents need sandboxing?")
        self.assertEqual(self.active_titles(), [
            ("interest", "Memory safety"), ("project", "Holocron curator"),
            ("goal", "Ship a threat model"), ("question", "When do LLM agents need sandboxing?")])

        status, body, _ = self.request(f"/priorities/{goal}")
        self.assertEqual(status, 200)
        self.assertIn('value="Ship a threat model"', body)
        self.assertIn('<option value="goal" selected>Goal</option>', body)
        with patch("holocron.priorities._now", return_value="2026-12-21T10:00:00+00:00"):
            status, _, url = self.request(f"/priorities/{goal}", data={
                "kind": "goal", "title": "Ship the agent threat model", "description": "By January"})
        self.assertEqual((status, url.removeprefix(self.base)), (200, f"/priorities#priority-{goal}"))
        with patch("holocron.priorities._now", return_value="2026-12-22T11:00:00+00:00"):
            self.assertEqual(self.request(f"/priorities/{project}/archive", data={})[0], 200)

        self.restart()
        with db.connect(self.database) as connection:
            edited = priorities.get(connection, goal)
            archived = priorities.get(connection, project)
            self.assertEqual(priorities.active_count(connection), 3)
        self.assertEqual((edited["title"], edited["description"], edited["created_at"], edited["updated_at"]),
                         ("Ship the agent threat model", "By January", CLOCK, "2026-12-21T10:00:00+00:00"))
        self.assertFalse(archived["active"])
        self.assertEqual(archived["archived_at"], "2026-12-22T11:00:00+00:00")
        self.assertEqual(self.active_titles(), [
            ("interest", "Memory safety"), ("goal", "Ship the agent threat model"),
            ("question", "When do LLM agents need sandboxing?")])

        status, body, _ = self.request("/priorities")
        self.assertNotIn("No active priorities yet", body)
        active_part, archive_part = body.split('id="archived"')
        self.assertNotIn("Holocron curator", active_part)
        self.assertIn("Holocron curator", archive_part)
        self.assertIn("Inactive: not used for suggestions", archive_part)
        self.assertIn(f'action="/priorities/{project}/restore"', archive_part)
        self.assertIn("Archived (1)", archive_part)
        self.assertIn('<span class="muted side-count" data-live-count="priorities_count">3</span>', body)
        self.assertIn("Rust and hardened allocators", active_part)
        for pid in (interest, goal, question):
            self.assertIn(f'action="/priorities/{pid}/archive"', active_part)

        # Editing an archived entry keeps it inactive; restoring makes it active again.
        self.assertIn("Saving keeps it archived", self.request(f"/priorities/{project}")[1])
        self.request(f"/priorities/{project}", data={"kind": "project", "title": "Holocron curator v2"})
        self.assertEqual(len(self.active_titles()), 3)
        self.assertEqual(self.request(f"/priorities/{project}/restore", data={})[0], 200)
        self.restart()
        self.assertIn(("project", "Holocron curator v2"), self.active_titles())
        self.assertNotIn('id="archived"', self.request("/priorities")[1])

        # Archiving everything shows the empty explanation again, with the archive still recoverable.
        for pid in (interest, project, goal, question):
            self.request(f"/priorities/{pid}/archive", data={})
        body = self.request("/priorities")[1]
        self.assertIn("No active priorities yet", body)
        self.assertIn("Archived (4)", body)

    def test_private_access_and_cross_site_protection(self):
        pid = self.add("interest", "Cryptography")
        for path in ("/priorities", f"/priorities/{pid}"):
            self.assertEqual(self.request(path, password=None)[0], 401)
            self.assertEqual(self.request(path, password="wrong")[0], 401)
        posts = {"/priorities": {"kind": "goal", "title": "Leak"},
                 f"/priorities/{pid}": {"kind": "goal", "title": "Leak"},
                 f"/priorities/{pid}/archive": {}, f"/priorities/{pid}/restore": {}}
        for path, form in posts.items():
            self.assertEqual(self.request(path, data=form, password=None)[0], 401)
            self.assertEqual(self.request(path, data=form, csrf=False)[0], 403)
            credential = base64.b64encode(b"owner:test-secret").decode()
            payload = urlencode({**form, "csrf_token": self.server.csrf_token}).encode()
            request = Request(self.base + path, data=payload, headers={
                "Authorization": f"Basic {credential}", "Origin": "https://evil.example",
                "Content-Type": "application/x-www-form-urlencoded"})
            with self.assertRaises(HTTPError) as error:
                urlopen(request)
            self.assertEqual(error.exception.code, 403)
        with db.connect(self.database) as connection:
            self.assertEqual([p["title"] for p in priorities.active(connection)], ["Cryptography"])
            self.assertEqual(priorities.archived(connection), [])

    def test_validation_rejects_bad_input_and_escapes_output(self):
        pid = self.add("question", '<script>alert("x")</script> & friends', "<b>why</b>")
        body = self.request("/priorities")[1]
        self.assertNotIn("<script>alert", body)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; friends", body)
        self.assertIn("&lt;b&gt;why&lt;/b&gt;", body)

        invalid = [
            ({"kind": "interest", "title": "   "}, "Enter a title"),
            ({"kind": "hobby", "title": "Chess"}, "Choose interest, project, goal or ongoing question"),
            ({"kind": "goal", "title": "x" * 201}, "Enter a title"),
            ({"kind": "goal", "title": "Fine", "description": "y" * 2001}, "Keep the description"),
            ({"kind": "goal", "title": "Bell\x07"}, "printable"),
            ({"kind": "goal", "title": "Fine", "extra": "1"}, "Choose a kind and enter a title"),
            ({"title": "No kind"}, "Choose a kind and enter a title"),
            ({"kind": "question", "title": '<SCRIPT>alert("x")</SCRIPT> & friends'}, "already exists"),
        ]
        for form, message in invalid:
            status, body, _ = self.request("/priorities", data=form)
            self.assertEqual(status, 400, form)
            self.assertIn(message, body)
            self.assertIn('class="prio-form"', body)
        # Rejected forms keep the owner's input (escaped) so it can be corrected.
        status, body, _ = self.request("/priorities", data={
            "kind": "project", "title": "Kept <title>", "description": "z" * 2001})
        self.assertEqual(status, 400)
        self.assertIn('value="Kept &lt;title&gt;"', body)
        self.assertIn('<option value="project" selected>Project</option>', body)
        status, body, _ = self.request(f"/priorities/{pid}", data={"kind": "goal", "title": ""})
        self.assertEqual(status, 400)
        self.assertIn("Edit priority", body)
        self.assertIn('<option value="goal" selected>Goal</option>', body)
        self.assertIn(f'action="/priorities/{pid}"', body)
        status, body, _ = self.request("/priorities", data=[("kind", "goal"), ("title", "A"), ("title", "B")])
        self.assertEqual(status, 400)
        self.assertIn("Submit each field once", body)
        self.assertEqual(self.request("/priorities/999", data={"kind": "goal", "title": "Ghost"})[0], 400)
        self.assertEqual(self.request("/priorities/999/archive", data={})[0], 400)
        self.assertEqual(self.request(f"/priorities/{pid}/archive", data={"kind": "goal"})[0], 400)
        self.assertEqual(self.request("/priorities/999")[0], 404)
        self.assertEqual(self.request("/priorities/0")[0], 404)
        self.assertEqual(self.request("/priorities/99999999999999999999")[0], 404)
        self.assertEqual(self.request("/priorities/1/delete", data={})[0], 404)
        # The same title may be reused across kinds, and restoring is refused while it would duplicate.
        other = self.add("goal", "Reading habit")
        self.request(f"/priorities/{other}/archive", data={})
        self.add("goal", "reading   habit")
        status, body, _ = self.request(f"/priorities/{other}/restore", data={})
        self.assertEqual(status, 400)
        self.assertIn("already exists", body)
        self.add("interest", "Reading habit")
        with db.connect(self.database) as connection:
            self.assertEqual(priorities.active_count(connection), 3)
            self.assertFalse(priorities.get(connection, other)["active"])

    def test_query_api_for_later_curator_features(self):
        with db.connect(self.database) as connection:
            connection.execute("BEGIN IMMEDIATE")
            ids = {
                "zeta": priorities.create(connection, "interest", "Zeta", now="2026-01-01T00:00:00+00:00"),
                "alpha": priorities.create(connection, "interest", "alpha", now="2026-01-02T00:00:00+00:00"),
                "goal": priorities.create(connection, "goal", "  Learn   fuzzing ", "AFL++\r\nlibFuzzer\n",
                                          now="2026-01-03T00:00:00+00:00"),
                "old": priorities.create(connection, "question", "Old question", now="2026-01-04T00:00:00+00:00"),
            }
            priorities.archive(connection, ids["old"], now="2026-01-05T00:00:00+00:00")
            priorities.archive(connection, ids["old"], now="2026-01-06T00:00:00+00:00")  # idempotent
            connection.commit()
        with db.connect(self.database) as connection:
            self.assertEqual([p["title"] for p in priorities.active(connection)], ["alpha", "Zeta", "Learn fuzzing"])
            self.assertEqual([p["id"] for p in priorities.active(connection, kinds=("goal",))], [ids["goal"]])
            goal = priorities.get(connection, ids["goal"])
            self.assertEqual(goal, {
                "id": ids["goal"], "kind": "goal", "title": "Learn fuzzing", "description": "AFL++\nlibFuzzer",
                "created_at": "2026-01-03T00:00:00+00:00", "updated_at": "2026-01-03T00:00:00+00:00",
                "archived_at": None, "active": True})
            old = priorities.get(connection, ids["old"])
            self.assertEqual((old["active"], old["archived_at"]), (False, "2026-01-05T00:00:00+00:00"))
            self.assertEqual([p["id"] for p in priorities.archived(connection)], [ids["old"]])
            grouped = priorities.by_kind(connection)
            self.assertEqual(list(grouped), list(priorities.KINDS))
            self.assertEqual(grouped["question"], [])
            self.assertIsNone(priorities.get(connection, 12345))
            for bad in (0, -1, "1", True, 2**63):
                with self.assertRaises(ValueError):
                    priorities.get(connection, bad)
            with self.assertRaises(ValueError):
                priorities.active(connection, kinds=("hobby",))
            with self.assertRaises(ValueError):
                priorities.active(connection, kinds=())

    def test_upgrade_from_pre_priorities_database_preserves_data(self):
        status, _, url = self.request("/capture", data={"url": "https://example.com/kept", "note": "keep me"})
        self.assertEqual(status, 200)
        item_id = int(url.rsplit("/", 1)[1])
        self.stop_server()
        with sqlite3.connect(self.database) as legacy:
            legacy.execute("DROP TABLE priorities")
            before = legacy.execute("SELECT id, canonical_url FROM source_items ORDER BY id").fetchall()
            captures = legacy.execute("SELECT COUNT(*) FROM captures").fetchone()[0]
        db._initialized.clear()
        self.start_server()
        with db.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT id, canonical_url FROM source_items ORDER BY id").fetchall(),
                             before)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM captures").fetchone()[0], captures)
            self.assertEqual(priorities.active(connection), [])
            self.assertIsNone(connection.execute("PRAGMA foreign_key_check").fetchone())
        self.add("project", "Upgrade survivor")
        # A second initialization is a no-op that keeps existing priorities.
        self.stop_server()
        db._initialized.clear()
        db.initialize(self.database)
        self.start_server()
        self.assertEqual(self.active_titles(), [("project", "Upgrade survivor")])
        self.assertEqual(self.request(f"/items/{item_id}")[0], 200)


if __name__ == "__main__":
    unittest.main()

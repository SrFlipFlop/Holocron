"""Acceptance tests for time-bounded reading selections (#71)."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import re
import sqlite3
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import test_capture
from holocron import db, ratings, reading

DAY1 = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)
CLOCK = DAY1.isoformat()


def words(prefix, count):
    """Distinct deterministic vocabulary of exactly ``count`` words."""
    return " ".join(f"{prefix}{index}x" for index in range(count))


class ReadingSelectionTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def restart(self):
        self.stop_server()
        self.start_server()

    def seed(self, slug, title, minutes=None, *, text=None, coverage="full", analysis=None, status="proposed",
             publisher="Example"):
        """Retain one item whose text takes exactly ``minutes`` at the documented reading speed."""
        text = text if text is not None else words(slug, minutes * reading.WORDS_PER_MINUTE)
        content = hashlib.sha256(text.encode()).hexdigest()
        with db.connect(self.database) as connection:
            item = connection.execute(
                "INSERT INTO source_items(canonical_url, original_url, status, created_at) VALUES (?,?,?,?)",
                (f"https://example.com/{slug}", f"https://example.com/{slug}", status, CLOCK)).lastrowid
            version = connection.execute(
                "INSERT INTO source_versions(item_id, title, publisher, observed_at, fingerprint, extraction_version, "
                "content_fingerprint, coverage) VALUES (?,?,?,?,?,?,?,?)",
                (item, title, publisher, CLOCK, f"{content}:{item}", "test", content, coverage)).lastrowid
            for ordinal, passage in enumerate([p for p in text.split("\n") if p], 1):
                connection.execute("INSERT INTO passages(version_id, ordinal, text) VALUES (?,?,?)",
                                   (version, ordinal, passage))
            if analysis is not None:
                aid = connection.execute(
                    "INSERT INTO analyses(version_id, brief_summary, detailed_summary, model, prompt_version, "
                    "created_at) VALUES (?,?,?,?,?,?)",
                    (version, analysis.get("brief", "Brief."), "Detailed.", "fixture", "v1", CLOCK)).lastrowid
                for text_, ordinal, supported in analysis.get("claims", ()):
                    connection.execute(
                        "INSERT INTO claims(analysis_id, text, passage_ordinal, supported) VALUES (?,?,?,?)",
                        (aid, text_, ordinal, supported))
                for ordinal, (kind, text_) in enumerate(analysis.get("takeaways", ()), 1):
                    connection.execute("INSERT INTO takeaways(analysis_id, ordinal, kind, text) VALUES (?,?,?,?)",
                                       (aid, ordinal, kind, text_))
        return item

    def rate(self, item_id, score):
        """Pin an item's ranking with owner corrections on every dimension."""
        with db.connect(self.database) as connection:
            for dimension in ratings.DIMENSIONS:
                ratings.correct(connection, item_id, dimension, score, now=CLOCK)

    def view(self, now=DAY1, path="/reading"):
        with patch("holocron.reading._now", return_value=now):
            status, body, _ = self.request(path)
        self.assertEqual(status, 200, body)
        return body

    def post(self, path, data=None, now=DAY1):
        with patch("holocron.reading._now", return_value=now):
            return self.request(path, data=data or {})

    @staticmethod
    def card(body, item_id):
        return body.split(f'id="reading-item-{item_id}"', 1)[1].split('class="reading-item', 1)[0]

    @staticmethod
    def main(body):
        main = body.split('<div class="reading-wrap">', 1)[1].split("Edit priorities", 1)[0]
        return re.sub(r'name="csrf_token" value="[^"]*"', "", main)

    def selection(self):
        with db.connect(self.database) as connection:
            return reading.stored_current(connection)

    def ids(self):
        return [item["item_id"] for item in self.selection()["items"]]

    # ---------------------------------------------------------------------------------------------

    def test_default_budget_explains_time_relevance_and_original_on_desktop_and_mobile(self):
        self.request("/priorities", data={"kind": "interest", "title": "Memory safety", "description": "rust"})
        paper = self.seed("paper", "Allocator <paper>", text=(
            f"memory safety rust {words('paper', 457)}\nAs Figure 2 shows, hardened allocators win."),
            analysis={"claims": [("Claim.", 1, 1)], "takeaways": [("application", "Harden it.")]})
        excerpt = self.seed("excerpt", "Excerpted essay", 3, coverage="excerpt")
        with db.connect(self.database) as connection:
            self.assertEqual(reading.budget(connection), 15)

        body = self.view()
        self.assertIn("<title>Reading selection · Holocron</title>", body)
        self.assertIn("2 items · 6 of 15 minutes", body)
        self.assertIn('name="minutes" type="number" inputmode="numeric" min="5" max="240" step="1" required value="15"',
                      body)
        card = self.card(body, paper)
        self.assertIn("Allocator &lt;paper&gt;", card)
        self.assertNotIn("<paper>", body)
        self.assertIn("About 3 min at 230 words per minute (467 retained words).", card)
        self.assertNotIn("partial coverage", card)
        self.assertIn("Matches your priorities: Interest: Memory safety.", card)
        self.assertIn("Rating average", card)
        self.assertNotIn("Incomplete rating", card)
        self.assertIn("The retained text is complete, so the original adds little beyond layout and images.", card)
        self.assertIn("refers to figures, tables or equations that are only visible in the original", card)
        self.assertIn('href="https://example.com/paper" rel="noopener noreferrer" target="_blank">Open original</a>',
                      card)
        self.assertIn("How it ranked: score", card)
        for label in ("Rating average", "Priority alignment", "Missing rating dimensions"):
            self.assertIn(label, card)
        other = self.card(body, excerpt)
        self.assertIn("3 min*", other)
        self.assertIn("Estimated from partial coverage (excerpt): the original is probably longer.", other)
        self.assertIn("Only an excerpt is retained; the original has the complete text.", other)
        self.assertIn("Incomplete rating: missing quality, usefulness.", other)
        self.assertIn(f'<form method="post" action="/reading/items/{excerpt}/open"><input type="hidden" '
                      'name="csrf_token"', body)
        self.assertIn("never a backlog", body)
        # Desktop sidebar link is current; the mobile shell stacks the explanation columns.
        self.assertRegex(body, r'<a class="side-btn active" href="/reading" aria-current="page" title="Read now">')
        self.assertIn('class="mob-tabbar mobile-only"', body)
        # The mobile tab bar reaches the selection directly, alongside Priorities, in six narrow columns.
        tabbar = body.split('<nav class="mob-tabbar', 1)[1].split("</nav>", 1)[0]
        self.assertRegex(tabbar, r'<a class="active" href="/reading" aria-current="page" aria-label="Read now">.*<span>Read</span></a>')
        self.assertIn('href="/priorities"', tabbar)
        self.assertEqual(tabbar.count("<a "), 6)
        self.assertIn("grid-template-columns: repeat(6, minmax(0, 1fr))", body)
        self.assertRegex(body, r"\.mob-tabbar span \{[^}]*text-overflow: ellipsis")
        self.assertIn(".reading-why{display:grid;grid-template-columns:repeat(3,minmax(0,1fr))", body)
        self.assertIn("@media (max-width:860px){.reading-why{grid-template-columns:1fr}", body)
        # Home (reachable from the mobile tab bar) links to today's selection.
        home = self.view(path="/")
        self.assertIn('<a class="btn sm" href="/reading">Reading selection</a>', home)
        self.assertIn("2 items · about 6 min left in today’s selection", home)
        with db.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)

    def test_tight_budget_never_exceeds_and_says_what_was_left_out(self):
        self.assertEqual(self.post("/reading/budget", {"minutes": "5"})[0], 200)
        best, longer, short, shortest = (self.seed("a", "A", 3), self.seed("b", "B", 4),
                                         self.seed("c", "C", 2), self.seed("d", "D", 1))
        for item, score in ((best, 5), (longer, 4), (short, 3), (shortest, 2)):
            self.rate(item, score)
        body = self.view()
        self.assertEqual(self.ids(), [best, short])
        self.assertEqual(self.selection()["total"], 5)
        self.assertIn("2 items · 5 of 5 minutes", body)
        self.assertIn("2 other unread items were longer than the time left and stayed out of this selection.", body)
        self.assertNotIn("Longer than your budget", body)

    def test_long_item_is_offered_alone_and_marked_only_when_nothing_fits(self):
        self.assertEqual(self.post("/reading/budget", {"minutes": "5"})[0], 200)
        long_one = self.seed("long", "Long read", 40)
        self.seed("longer", "Longer read", 60)
        self.rate(long_one, 4)
        body = self.view()
        self.assertEqual(self.ids(), [long_one])
        item = self.selection()["items"][0]
        self.assertTrue(item["over_budget"])
        self.assertIn("1 item · 40 of 5 minutes", body)
        self.assertIn("Longer than your budget.</strong> Nothing shorter was available", body)
        self.assertIn("Nothing unread fits in 5 minutes. The best match is offered anyway", body)
        # Once something fits, the long item is no longer offered.
        fits = self.seed("fits", "Fits", 2)
        self.assertEqual(self.post("/reading/refresh")[0], 200)
        self.assertEqual(self.ids(), [fits])
        self.assertFalse(self.selection()["items"][0]["over_budget"])

    def test_insufficient_material_is_explained_not_padded(self):
        body = self.view()
        self.assertIn("Nothing to suggest right now", body)
        self.assertIn("Nothing is retained in your library yet.", body)
        self.assertEqual(self.selection()["items"], [])
        self.seed("x", "X", 2)
        self.seed("y", "Y", 2)
        self.seed("resolved", "Resolved encounter", 1, status="resolved")
        self.assertEqual(self.post("/reading/refresh")[0], 200)
        body = self.view()
        self.assertEqual(len(self.ids()), 2)
        self.assertIn("2 items · 4 of 15 minutes", body)
        self.assertIn("Only 4 minutes of unread material is available, so this selection is shorter than your "
                      "15-minute budget rather than padded.", body)
        self.assertIn("No active priorities yet", body)

    def test_selection_is_stable_within_the_day_and_across_restart(self):
        for slug in "abcd":
            self.seed(slug, slug.upper(), 3)
        first = self.view()
        chosen = self.selection()
        later = DAY1 + timedelta(hours=10)
        self.seed("new", "New arrival", 1)
        self.rate(chosen["items"][0]["item_id"], 1)   # material changes do not reshuffle a reload
        self.assertEqual(self.main(self.view(later)), self.main(first))
        self.restart()
        self.assertEqual(self.main(self.view(later)), self.main(first))
        self.assertEqual(self.selection()["id"], chosen["id"])
        # The owner can explicitly rebuild with current material.
        self.assertEqual(self.post("/reading/refresh", now=later)[0], 200)
        rebuilt = self.selection()
        self.assertNotEqual(rebuilt["id"], chosen["id"])
        with db.connect(self.database) as connection:
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) FROM reading_selections WHERE superseded_at IS NULL").fetchone()[0], 1)

    def test_return_after_several_days_builds_a_fresh_bounded_selection(self):
        self.assertEqual(self.post("/reading/budget", {"minutes": "6"})[0], 200)
        items = [self.seed(f"i{n}", f"Item {n}", 2) for n in range(6)]
        self.view()
        day1 = self.ids()
        self.assertEqual(len(day1), 3)
        self.assertEqual(self.post(f"/reading/items/{day1[0]}/read")[0], 200)
        later = DAY1 + timedelta(days=5)
        body = self.view(later)
        fresh = self.selection()
        self.assertEqual(fresh["period"], "2026-12-26")
        self.assertLessEqual(fresh["total"], 6)
        self.assertEqual(len(fresh["items"]), 3)
        # No pile-up: skipped days add nothing, unopened leftovers rank lower, the opened one never returns.
        self.assertTrue(set(self.ids()).isdisjoint(day1))
        self.assertTrue(set(self.ids()) <= set(items))
        for phrase in ("missed", "overdue", "catch up", "behind"):
            self.assertNotRegex(body.lower(), rf"\b{phrase}\b")   # "dismissed" is fine
        # With the fresh items opened, earlier leftovers can come back, explained by the repeat component.
        for item_id in self.ids():
            self.assertEqual(self.post(f"/reading/items/{item_id}/read", now=later)[0], 200)
        body = self.view(later + timedelta(days=1))
        again = self.selection()["items"]
        self.assertTrue({i["item_id"] for i in again} & set(day1[1:]))
        self.assertNotIn(day1[0], {i["item_id"] for i in again})
        repeat = next(i for i in again if i["item_id"] in day1)
        self.assertIn({"key": "repeat", "label": "Suggested on an earlier day, not opened", "value": -0.75},
                      repeat["components"])
        self.assertIn("Suggested on an earlier day, not opened: -0.75", body)

    def test_opened_items_are_recorded_never_duplicated_or_suggested_again(self):
        first, second, third = (self.seed("o1", "One", 2), self.seed("o2", "Two", 2), self.seed("o3", "Three", 2))
        self.view()
        self.assertEqual(sorted(self.ids()), sorted([first, second, third]))
        self.assertEqual(len(self.ids()), len(set(self.ids())))
        status, body, url = self.post(f"/reading/items/{first}/open")
        self.assertEqual((status, url.removeprefix(self.base)), (200, f"/items/{first}"))
        status, _, url = self.post(f"/reading/items/{second}/read")
        self.assertEqual((status, url.removeprefix(self.base)), (200, f"/reading#reading-item-{second}"))
        body = self.view()
        self.assertIn("Opened 2026-12-21", body)
        self.assertIn("3 items · 6 of 15 minutes · 1 not opened yet", body)
        self.assertNotIn(f'action="/reading/items/{first}/read"', body)
        # Opening twice keeps the first timestamp.
        self.post(f"/reading/items/{first}/open", now=DAY1 + timedelta(hours=2))
        opened = {i["item_id"]: i["opened_at"] for i in self.selection()["items"]}
        self.assertEqual(opened[first], CLOCK)
        self.restart()
        self.assertEqual(self.post("/reading/refresh")[0], 200)
        self.assertEqual(self.ids(), [third])
        self.view(DAY1 + timedelta(days=1))
        self.assertEqual(self.ids(), [third])
        # Items outside the current selection cannot be marked.
        status, body, _ = self.post(f"/reading/items/{first}/open")
        self.assertEqual(status, 400)
        self.assertIn("That item is not in your current reading selection.", body)
        self.assertEqual(self.post("/reading/items/999/read")[0], 400)

    def test_identical_copies_are_suggested_once_and_not_after_one_is_opened(self):
        text = words("dup", 2 * reading.WORDS_PER_MINUTE)
        copy_a = self.seed("dup-a", "Copy A", text=text)
        copy_b = self.seed("dup-b", "Copy B", text=text)
        other = self.seed("other", "Other", 2)
        self.view()
        picked = self.ids()
        self.assertIn(other, picked)
        self.assertEqual(len({copy_a, copy_b} & set(picked)), 1, picked)
        shown = copy_a if copy_a in picked else copy_b
        self.post(f"/reading/items/{shown}/read")
        self.post("/reading/refresh")
        self.view()
        self.assertEqual(self.ids(), [other])
        # Dismissing the remaining material does not refill with the unread copy either.
        self.post(f"/reading/items/{other}/dismiss")
        self.view()
        self.assertEqual(self.ids(), [])

    def test_budget_setting_validates_and_persists_across_restart(self):
        self.seed("b1", "B1", 10)
        self.seed("b2", "B2", 10)
        self.view()
        self.assertEqual(len(self.ids()), 1)
        for bad in ("4", "241", "abc", "", "10.5"):
            status, body, _ = self.post("/reading/budget", {"minutes": bad})
            self.assertEqual(status, 400, bad)
            self.assertIn("Choose a reading time from 5 to 240 minutes.", body)
            self.assertIn('role="alert"', body)
        status, body, _ = self.post("/reading/budget", {"minutes": "<b>"})
        self.assertIn('value="&lt;b&gt;"', body)
        self.assertEqual(self.post("/reading/budget", [("minutes", "20"), ("minutes", "30")])[0], 400)
        self.assertEqual(self.post("/reading/budget", {"minutes": "20", "extra": "x"})[0], 400)
        self.assertEqual(self.post("/reading/budget", {"minutes": "20"})[0], 200)
        self.restart()
        body = self.view()
        with db.connect(self.database) as connection:
            self.assertEqual(reading.budget(connection), 20)
        self.assertEqual(len(self.ids()), 2)
        self.assertIn("2 items · 20 of 20 minutes", body)
        self.assertEqual(self.post("/reading/refresh", {"x": "1"})[0], 400)

    def test_budget_can_be_set_from_settings_with_the_same_rules(self):
        self.seed("s1", "S1", 10)
        self.seed("s2", "S2", 10)
        self.view()
        first = self.selection()
        self.assertEqual(len(first["items"]), 1)
        status, body, _ = self.request("/settings")
        self.assertEqual(status, 200)
        self.assertIn('<input id="rt-reading-budget" name="reading_budget_minutes" type="number" inputmode="numeric" '
                      'min="5" max="240" step="1" required value="15">', body)
        form = body.split('<form class="rt-form" method="post" action="/settings">', 1)[1].split("</form>", 1)[0]
        self.assertIn('name="reading_budget_minutes"', form)
        self.assertIn('name="csrf_token"', form)
        for bad in ("4", "241", "abc", "", "10.5", "<b>"):
            status, body, _ = self.request("/settings", data={"reading_budget_minutes": bad})
            self.assertEqual(status, 400, bad)
            self.assertIn("Choose a reading time from 5 to 240 minutes.", body)
            self.assertNotIn('value="<b>"', body)
        self.assertEqual(self.request("/settings", data={"reading_budget_minutes": "20"}, password=None)[0], 401)
        self.assertEqual(self.request("/settings", data={"reading_budget_minutes": "20"}, csrf=False)[0], 403)
        with db.connect(self.database) as connection:
            self.assertEqual(reading.budget(connection), 15)
        # Other settings forms that omit the field keep the stored budget.
        self.assertEqual(self.request("/settings", data={"timezone": "UTC"})[0], 200)
        with db.connect(self.database) as connection:
            self.assertEqual(reading.budget(connection), 15)
        self.assertEqual(self.request("/settings", data={"reading_budget_minutes": " 20 "})[0], 200)
        self.restart()
        with db.connect(self.database) as connection:
            self.assertEqual(reading.budget(connection), 20)
        self.assertIn('name="reading_budget_minutes" type="number" inputmode="numeric" min="5" max="240" step="1" '
                      'required value="20"', self.request("/settings")[1])
        # The budget change builds a fresh selection, exactly as when it is saved on /reading.
        body = self.view()
        rebuilt = self.selection()
        self.assertNotEqual(rebuilt["id"], first["id"])
        self.assertEqual((rebuilt["budget"], len(rebuilt["items"])), (20, 2))
        self.assertIn("2 items · 20 of 20 minutes", body)
        self.assertIn('value="20"', body.split('id="reading-minutes"', 1)[1][:200])

    def test_old_unread_items_rotate_into_the_bounded_candidate_set(self):
        # Four slots: three for the most recently retained items, one rotating through older unread ones.
        old = self.seed("old", "Old but excellent", 2)
        self.rate(old, 5)
        older = [self.seed(f"m{n}", f"Middle {n}", 2) for n in range(3)]
        recent = [self.seed(f"n{n}", f"New {n}", 2) for n in range(3)]
        for item in older + recent:
            self.rate(item, 1)
        days = [DAY1 + timedelta(days=n) for n in range(4)]
        with patch.object(reading, "CANDIDATE_LIMIT", 4):
            with db.connect(self.database) as connection:
                pools = [[c["item_id"] for c in reading.candidates(connection, reading.period(connection, day))]
                         for day in days]
                # Deterministic: the same day always considers the same items.
                self.assertEqual(pools[0], [c["item_id"] for c in reading.candidates(
                    connection, reading.period(connection, days[0]))])
            for pool in pools:
                self.assertEqual(len(pool), 4)
                self.assertTrue(set(recent) <= set(pool), pool)
            # Over as many days as there are older items, each older item gets its turn exactly once.
            rotated = [next(iter(set(pool) - set(recent))) for pool in pools]
            self.assertEqual(sorted(rotated), sorted([old, *older]))
            day = days[rotated.index(old)]
            self.view(day)
            self.assertEqual(self.ids()[0], old)   # an old unread item can be suggested, and wins on its rating
            # Never-suggested older items take the rotating slot before ones already suggested.
            with db.connect(self.database) as connection:
                # Storing today's selection does not move today's window (refills see the same candidates).
                self.assertEqual([c["item_id"] for c in reading.candidates(connection, reading.period(connection, day))],
                                 pools[rotated.index(old)])
                later = [[c["item_id"] for c in reading.candidates(
                    connection, reading.period(connection, day + timedelta(days=n)))] for n in range(1, 4)]
            self.assertNotIn(old, {item for pool in later for item in pool})
            self.assertEqual(sorted(next(iter(set(pool) - set(recent))) for pool in later), sorted(older))

    def test_local_day_follows_the_scheduling_timezone(self):
        self.seed("tz", "TZ", 2)
        with db.connect(self.database) as connection:
            connection.execute("UPDATE runtime_settings SET timezone='Pacific/Auckland' WHERE id=1")
            late = datetime(2026, 12, 21, 23, 30, tzinfo=timezone.utc)
            self.assertEqual(reading.period(connection, late), "2026-12-22")
            connection.execute("UPDATE runtime_settings SET timezone='Not/AZone' WHERE id=1")
            self.assertEqual(reading.period(connection, late), "2026-12-21")

    def test_private_access_and_cross_site_protection(self):
        self.assertEqual(self.request("/reading", password=None)[0], 401)
        self.assertEqual(self.request("/reading/budget", data={"minutes": "20"}, password=None)[0], 401)
        self.assertEqual(self.request("/reading/budget", data={"minutes": "20"}, csrf=False)[0], 403)
        self.assertEqual(self.request("/reading/refresh", data={}, csrf=False)[0], 403)
        credential = base64.b64encode(b"owner:test-secret").decode()
        forged = Request(self.base + "/reading/budget", data=urlencode(
            {"minutes": "20", "csrf_token": self.server.csrf_token}).encode(), headers={
            "Authorization": f"Basic {credential}", "Origin": "https://evil.example",
            "Content-Type": "application/x-www-form-urlencoded"})
        with self.assertRaises(HTTPError) as caught:
            urlopen(forged)
        self.assertEqual(caught.exception.code, 403)
        with db.connect(self.database) as connection:
            self.assertEqual(reading.budget(connection), 15)
        self.assertEqual(self.request("/reading/items/0/open", data={})[0], 404)

    def test_upgrade_from_pre_reading_database_preserves_data(self):
        item = self.seed("u", "Upgrade", 2)
        self.stop_server()
        with sqlite3.connect(self.database) as legacy:
            legacy.execute("DROP TABLE reading_selection_items")
            legacy.execute("DROP TABLE reading_selections")
            legacy.execute("ALTER TABLE runtime_settings DROP COLUMN reading_budget_minutes")
            before = legacy.execute("SELECT id, canonical_url FROM source_items ORDER BY id").fetchall()
        db._initialized.clear()
        self.start_server()
        with db.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT id, canonical_url FROM source_items ORDER BY id").fetchall(),
                             before)
            self.assertEqual(reading.budget(connection), 15)
        self.view()
        self.assertEqual(self.ids(), [item])
        self.stop_server()
        db._initialized.clear()
        db.initialize(self.database)   # idempotent second upgrade
        self.start_server()
        self.assertEqual(self.ids(), [item])

    # ---- Ranking API reused by feedback calibration ---------------------------------------------

    def test_score_components_and_choose_rules(self):
        full = {"average": 4.0, "missing": [], "dimensions": {"alignment": {"effective": 5}}}
        result = reading.score(full)
        self.assertEqual([c["key"] for c in result["components"]], ["average", "alignment", "incomplete", "repeat"])
        self.assertEqual(result["total"], 5.0)
        self.assertEqual(reading.score(full, repeat=True)["total"], 4.25)
        thin = {"average": None, "missing": list(ratings.DIMENSIONS), "dimensions": {"alignment": {"effective": None}}}
        self.assertEqual(reading.score(thin)["total"], -1.0)
        self.assertEqual(reading.score(None)["total"], -1.0)
        ranked = [dict(minutes=m) for m in (9, 4, 4, 2)]
        picked, total, skipped, over = reading.choose(ranked, 8)
        self.assertEqual(([c["minutes"] for c in picked], total, skipped, over), ([4, 4], 8, 2, False))
        picked, total, skipped, over = reading.choose([dict(minutes=30), dict(minutes=20)], 10)
        self.assertEqual(([c["minutes"] for c in picked], total, over), ([30], 30, True))
        self.assertEqual(reading.choose([], 10), ([], 0, 0, False))
        self.assertEqual(reading.estimate(0, "full"), (1, False))
        self.assertEqual(reading.estimate(231, "truncated"), (2, True))


if __name__ == "__main__":
    unittest.main()

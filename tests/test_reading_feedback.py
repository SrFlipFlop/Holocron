"""Acceptance tests for calibrating reading selections from owner feedback (#72)."""
from datetime import timedelta
import sqlite3
import unittest

import test_capture
import test_reading
from test_reading import DAY1, words
from holocron import db, reading, reading_feedback

PROTECTED = ("source_items", "source_versions", "passages", "rating_corrections", "priorities")


class ReadingFeedbackTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request
    restart = test_reading.ReadingSelectionTest.restart
    seed = test_reading.ReadingSelectionTest.seed
    rate = test_reading.ReadingSelectionTest.rate
    view = test_reading.ReadingSelectionTest.view
    post = test_reading.ReadingSelectionTest.post
    card = staticmethod(test_reading.ReadingSelectionTest.card)
    selection = test_reading.ReadingSelectionTest.selection
    ids = test_reading.ReadingSelectionTest.ids

    def fixed_candidates(self):
        """Four 2-minute items in a 5-minute budget: base ranking a1, b2, b1, a2 picks a1 and b2."""
        self.assertEqual(self.post("/reading/budget", {"minutes": "5"})[0], 200)
        self.a1 = self.seed("a1", "Alpha one", 2, publisher="Alpha")
        self.b1 = self.seed("b1", "Beta one", 2, publisher="Beta")
        self.b2 = self.seed("b2", "Beta two", 2, publisher="Beta")
        self.a2 = self.seed("a2", "Alpha two", 2, publisher="Alpha")
        for item, value in ((self.a1, 5), (self.b1, 4), (self.b2, 4), (self.a2, 3)):
            self.rate(item, value)

    def ranking(self):
        """The full deterministic ranking of today's candidates: [(item_id, total, components)]."""
        with db.connect(self.database) as connection:
            ranked, _ = reading.rank(connection, reading.period(connection, DAY1))
        return [(c["item_id"], c["rank_score"]["total"], c["rank_score"]["components"]) for c in ranked]

    def protected(self):
        with db.connect(self.database) as connection:
            return {table: connection.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
                    for table in PROTECTED}

    def events(self):
        with db.connect(self.database) as connection:
            return [(e["item_id"], e["action"]) for e in reversed(reading_feedback.history(connection))]

    # ---------------------------------------------------------------------------------------------

    def test_rating_changes_ranking_explainably_then_reverses_exactly_and_persists(self):
        self.fixed_candidates()
        self.view()
        self.assertEqual(self.ids(), [self.a1, self.b2])
        baseline = self.ranking()
        self.assertEqual([row[0] for row in baseline], [self.a1, self.b2, self.b1, self.a2])
        untouched = self.protected()

        status, _, url = self.post(f"/reading/items/{self.b2}/rate", {"reaction": "less"})
        self.assertEqual((status, url.removeprefix(self.base)), (200, f"/reading#reading-item-{self.b2}"))
        # Today's selection stays stable; the mark is saved and announced for the next selection.
        body = self.view()
        self.assertEqual(self.ids(), [self.a1, self.b2])
        card = self.card(body, self.b2)
        self.assertIn("You marked this less like this. It shapes your next selection.", card)
        self.assertIn('value="less"><button class="btn ghost sm" type="submit" aria-pressed="true">Less like this', card)
        self.assertIn('value="clear"><button class="btn ghost sm" type="submit" aria-pressed="false">Clear mark', card)

        # The next build ranks with the feedback, and every effect is a named component with a reason.
        changed = self.ranking()
        self.assertEqual([row[0] for row in changed], [self.a1, self.b1, self.b2, self.a2])
        totals = {item: total for item, total, _ in changed}
        self.assertEqual(totals[self.b2], 3.5)
        self.assertEqual(totals[self.b1], 4.2)
        self.assertEqual(totals[self.a2], 3.0)
        self.assertEqual(self.post("/reading/refresh")[0], 200)
        body = self.view()
        self.assertEqual(self.ids(), [self.a1, self.b1])
        card = self.card(body, self.b1)
        self.assertIn("Your feedback in this ranking", card)
        self.assertIn("You marked “Beta two”, also from Beta, less like this (-0.30).", card)
        self.assertIn("Feedback on similar items: -0.30", card)
        self.assertNotIn("Your feedback in this ranking", self.card(body, self.a1))
        b2 = next(c for item, _, c in changed if item == self.b2)
        self.assertIn({"key": "feedback", "label": "Your feedback on this item", "value": -1.0,
                       "reasons": ["You marked this item less like this (-1.00)."]}, b2)
        self.assertIn('id="reading-marked-', body)
        self.assertIn("less like this · 2026-12-21", body)

        # Persistent across restart: same selection and same ranking.
        self.restart()
        self.view()
        self.assertEqual(self.ids(), [self.a1, self.b1])
        self.assertEqual(self.ranking(), changed)

        # Reversal: clearing the mark restores exactly the original ranking and selection.
        status, _, _ = self.post(f"/reading/items/{self.b2}/rate", {"reaction": "clear"})
        self.assertEqual(status, 200)
        self.assertIn("No items marked more or less like this.", self.view())
        self.assertEqual(self.ranking(), baseline)
        self.assertEqual(self.post("/reading/refresh")[0], 200)
        self.view()
        self.assertEqual(self.ids(), [self.a1, self.b2])
        self.assertEqual(self.protected(), untouched)
        self.assertEqual(self.events(), [(self.b2, "less"), (self.b2, "clear")])
        with db.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM reading_feedback").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)

    def test_marking_an_item_in_the_ranking_shows_its_own_component_and_clear_notice(self):
        self.fixed_candidates()
        self.view()
        self.assertEqual(self.post(f"/reading/items/{self.a1}/rate", {"reaction": "more"})[0], 200)
        self.assertEqual(self.post("/reading/refresh")[0], 200)
        body = self.view()
        card = self.card(body, self.a1)
        self.assertIn("You marked this more like this.</p>", card)
        self.assertNotIn("It shapes your next selection", card)
        self.assertIn("You marked this item more like this (+1.00).", card)
        self.assertIn("Your feedback on this item: +1.00", card)
        # Switching the mark after the build is announced as pending; clearing it says so too.
        self.post(f"/reading/items/{self.a1}/rate", {"reaction": "less"})
        self.assertIn("You marked this less like this. It shapes your next selection.", self.card(self.view(), self.a1))
        self.post(f"/reading/items/{self.a1}/rate", {"reaction": "clear"})
        self.assertIn("You cleared your mark; your next selection ranks without it.", self.card(self.view(), self.a1))
        self.assertEqual(self.events(), [(self.a1, "more"), (self.a1, "less"), (self.a1, "clear")])

    def test_shared_priorities_carry_feedback_to_similar_items(self):
        self.request("/priorities", data={"kind": "interest", "title": "Memory safety", "description": "rust"})
        read = self.seed("p1", "Rust allocators", text=f"memory safety rust {words('p1', 400)}", publisher="One")
        other = self.seed("p2", "Borrow checking", text=f"memory safety rust {words('p2', 400)}", publisher="Two")
        self.seed("p3", "Gardening", text=words("p3", 400), publisher="Three")
        self.view()
        self.assertEqual(self.post(f"/reading/items/{read}/read")[0], 200)
        self.assertEqual(self.post(f"/reading/items/{read}/rate", {"reaction": "more"})[0], 200)
        self.assertEqual(self.post("/reading/refresh")[0], 200)
        body = self.view()
        self.assertNotIn(read, self.ids())          # opened items stay out; their feedback still counts
        self.assertIn("You marked “Rust allocators”, which also matches Interest: Memory safety, more like this "
                      "(+0.20).", self.card(body, other))

    def test_components_are_bounded_deterministic_and_named(self):
        def rating(*priority_ids):
            evidence = [dict(text=f"Interest: P{p} — 50% · shared words: x", href=f"/priorities#priority-{p}")
                        for p in priority_ids]
            return {"dimensions": {"alignment": {"evidence": evidence}}}

        entries = [dict(item_id=n, reaction="more", sign=1, title=f"T{n}", publisher=" The  Wire ",
                        priorities={1: "Interest: P1"}) for n in range(1, 4)]
        found = reading_feedback.components(9, "the wire", rating(1), entries)
        self.assertEqual([c["key"] for c in found], ["similar"])
        self.assertEqual(found[0]["value"], 0.6)    # 3 × (0.3 + 0.2) = 1.5, capped
        self.assertIn("Similar-item feedback is capped at ±0.60.", found[0]["reasons"])
        self.assertEqual(len(found[0]["reasons"]), 7)
        self.assertEqual(reading_feedback.components(9, "", rating(), entries), [])
        own = reading_feedback.components(1, "Elsewhere", rating(), entries)
        self.assertEqual([c["key"] for c in own], ["feedback"])
        mixed = [dict(entries[0]), dict(entries[1], reaction="less", sign=-1)]
        cancelled = reading_feedback.components(9, "The Wire", rating(1), mixed)
        self.assertEqual((cancelled[0]["value"], len(cancelled[0]["reasons"])), (0.0, 4))   # shown, not hidden
        self.assertIn("You marked “T1”, also from The Wire, more like this (+0.30).", cancelled[0]["reasons"])
        self.assertNotIn("reasons", "".join(str(c) for c in reading.score(None)["components"]))
        self.assertEqual(reading.score(None, feedback_components=own)["total"], 0.0)

    def test_dismiss_frees_time_now_restore_reverses_at_the_next_build(self):
        self.fixed_candidates()
        self.view()
        baseline = self.ranking()
        untouched = self.protected()
        status, _, url = self.post(f"/reading/items/{self.b2}/dismiss")
        self.assertEqual((status, url.removeprefix(self.base)), (200, "/reading#reading-feedback"))
        # Removed at once; the freed time goes to the next best fitting item without reshuffling the rest.
        body = self.view()
        selection = self.selection()
        self.assertEqual([(i["item_id"], i["rank"]) for i in selection["items"]], [(self.a1, 1), (self.b1, 2)])
        self.assertEqual(selection["total"], 4)
        self.assertFalse(selection["refill_pending"])
        self.assertIn("2 items · 4 of 5 minutes", body)
        self.assertIn(f'<li id="reading-dismissed-{self.b2}"><a href="/items/{self.b2}">Beta two</a>', body)
        self.assertIn(f'action="/reading/items/{self.b2}/restore"', body)
        # Dismissal excludes only that item: everything else ranks exactly as before.
        self.assertEqual(self.ranking(), [row for row in baseline if row[0] != self.b2])
        self.restart()
        self.assertEqual(self.post("/reading/refresh")[0], 200)
        self.view(DAY1 + timedelta(days=1))
        self.assertNotIn(self.b2, self.ids())
        # Restore: back in the pool from the next build; today's selection is left alone.
        status, _, url = self.post(f"/reading/items/{self.b2}/restore", now=DAY1 + timedelta(days=1))
        self.assertEqual((status, url.removeprefix(self.base)), (200, "/reading#reading-feedback"))
        kept = self.ids()
        body = self.view(DAY1 + timedelta(days=1))
        self.assertEqual(self.ids(), kept)
        self.assertIn("No dismissed items.", body)
        self.assertEqual(self.ranking(), baseline)
        self.assertEqual(self.protected(), untouched)
        self.assertEqual(self.events(), [(self.b2, "dismiss"), (self.b2, "restore")])
        self.assertEqual(self.post(f"/reading/items/{self.b2}/restore")[0], 400)

    def test_refill_recomputes_notes_count_and_total(self):
        self.assertEqual(self.post("/reading/budget", {"minutes": "5"})[0], 200)
        best, longer, short = self.seed("r1", "R1", 3), self.seed("r2", "R2", 3), self.seed("r3", "R3", 2)
        for item, value in ((best, 5), (longer, 4), (short, 3)):
            self.rate(item, value)
        body = self.view()
        self.assertEqual(self.ids(), [best, short])
        left_out = "1 other unread item was longer than the time left and stayed out of this selection."
        self.assertIn(left_out, body)
        self.assertEqual(self.selection()["candidate_count"], 3)
        # Dismissing the 3-minute item frees room for the one that was left out: its note goes with it.
        self.assertEqual(self.post(f"/reading/items/{best}/dismiss")[0], 200)
        body = self.view()
        selection = self.selection()
        self.assertEqual(self.ids(), [short, longer])
        self.assertEqual((selection["total"], selection["candidate_count"]), (5, 2))
        self.assertNotIn(left_out, body)
        self.assertNotIn("longer than the time left", " ".join(selection["notes"]))
        self.assertIn("from 2 unread retained items", body)
        # With nothing left to refill from, the selection says it is shorter than the budget, and persists that.
        self.assertEqual(self.post(f"/reading/items/{longer}/dismiss")[0], 200)
        self.view()
        self.restart()
        body = self.view()
        selection = self.selection()
        self.assertEqual((self.ids(), selection["total"], selection["candidate_count"]), ([short], 2, 1))
        self.assertIn("Only 2 minutes of unread material is available, so this selection is shorter than your "
                      "5-minute budget rather than padded.", body)
        self.assertEqual(sum("Only 2 minutes" in note for note in selection["notes"]), 1)

    def test_dismiss_rules(self):
        self.fixed_candidates()
        self.view()
        self.assertEqual(self.post(f"/reading/items/{self.a1}/read")[0], 200)
        status, body, _ = self.post(f"/reading/items/{self.a1}/dismiss")
        self.assertEqual(status, 400)
        self.assertIn("You already opened that item", body)
        self.assertNotIn(f'action="/reading/items/{self.a1}/dismiss"', self.view())
        status, body, _ = self.post(f"/reading/items/{self.a2}/dismiss")
        self.assertEqual(status, 400)
        self.assertIn("That item is not in your current reading selection.", body)
        # Dismissing every unopened item refills from what is left, best first.
        self.assertEqual(self.post(f"/reading/items/{self.b2}/dismiss")[0], 200)
        self.view()
        self.assertEqual(self.ids(), [self.a1, self.b1])
        self.assertEqual(self.post(f"/reading/items/{self.b1}/dismiss")[0], 200)
        self.view()
        self.assertEqual(self.ids(), [self.a1, self.a2])
        self.assertEqual(self.post(f"/reading/items/{self.a2}/dismiss")[0], 200)
        body = self.view()
        self.assertEqual(self.ids(), [self.a1])
        self.assertIn("1 item · 2 of 5 minutes", body)
        # Marks are allowed on dismissed items from the feedback list, and on opened items.
        self.assertEqual(self.post(f"/reading/items/{self.a2}/rate", {"reaction": "less"})[0], 200)
        self.assertEqual(self.post(f"/reading/items/{self.a1}/rate", {"reaction": "more"})[0], 200)

    def test_feedback_forms_validate_and_are_private(self):
        self.fixed_candidates()
        self.view()
        for path, data in ((f"/reading/items/{self.a1}/rate", {"reaction": "more"}),
                           (f"/reading/items/{self.a1}/dismiss", {}),
                           (f"/reading/items/{self.a1}/restore", {})):
            self.assertEqual(self.request(path, data=data, password=None)[0], 401, path)
            self.assertEqual(self.request(path, data=data, csrf=False)[0], 403, path)
        for bad in ({"reaction": "maybe"}, {}, {"reaction": "more", "x": "1"}, [("reaction", "more"), ("reaction", "less")],
                    {"reaction": "<b>"}):
            status, body, _ = self.post(f"/reading/items/{self.a1}/rate", bad)
            self.assertEqual(status, 400, bad)
            self.assertIn('role="alert"', body)
            self.assertNotIn("<b>", body.split("<main", 1)[-1])
        status, body, _ = self.post(f"/reading/items/{self.a1}/rate", {"reaction": "clear"})
        self.assertEqual(status, 400)
        self.assertIn("That item has no feedback to clear.", body)
        self.assertEqual(self.post(f"/reading/items/{self.a2}/rate", {"reaction": "more"})[0], 400)
        self.assertEqual(self.post(f"/reading/items/{self.a1}/dismiss", {"x": "1"})[0], 400)
        self.assertEqual(self.post("/reading/items/0/dismiss")[0], 404)
        self.assertEqual(self.post("/reading/items/99999/restore")[0], 400)
        self.assertEqual(self.events(), [])
        with db.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM reading_feedback").fetchone()[0], 0)

    def test_page_explains_feedback_and_renders_desktop_and_mobile_hooks(self):
        item = self.seed("esc", "Tricky <b>title</b>", 2)
        body = self.view()
        self.assertIn('<section class="reading-card" id="reading-feedback"><h2>How your feedback is used</h2>', body)
        for phrase in ("Dismiss takes an item out of today’s selection at once",
                       "More like this adds +1.0 to that item’s score; less like this adds -1.0.",
                       "capped at ±0.6 in total", "They never change source content, your rating corrections or your "
                       "priorities.", "rankings return to exactly what they were",
                       "No dismissed items.", "No items marked more or less like this."):
            self.assertIn(phrase, body)
        card = self.card(body, item)
        for label in ("More like this", "Less like this", "Dismiss"):
            self.assertIn(f">{label}</button>", card)
        self.assertNotIn("Clear mark", card)
        self.assertEqual(self.post(f"/reading/items/{item}/rate", {"reaction": "more"})[0], 200)
        self.assertEqual(self.post(f"/reading/items/{item}/dismiss")[0], 200)
        body = self.view()
        self.assertIn("Tricky &lt;b&gt;title&lt;/b&gt;</a> <span class=\"meta\">dismissed", body)
        self.assertNotIn("<b>title</b>", body)
        self.assertIn(".reading-feedback-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))", body)
        self.assertIn("@media (max-width:860px){.reading-feedback-grid{grid-template-columns:1fr}", body)
        self.assertIn('class="mob-tabbar mobile-only"', body)
        self.assertRegex(body, r'<a class="side-btn active" href="/reading" aria-current="page"')
        self.assertIn(f'<form method="post" action="/reading/items/{item}/restore"><input type="hidden" '
                      'name="csrf_token"', body)

    def test_upgrade_from_pre_feedback_database_preserves_selections(self):
        self.fixed_candidates()
        self.view()
        before = self.selection()
        self.stop_server()
        with sqlite3.connect(self.database) as legacy:
            legacy.execute("DROP TABLE reading_feedback_events")
            legacy.execute("DROP TABLE reading_feedback")
            legacy.execute("ALTER TABLE reading_selections DROP COLUMN refill_pending")
        db._initialized.clear()
        self.start_server()
        self.assertEqual(self.selection(), before)
        self.assertEqual(self.post(f"/reading/items/{self.b2}/dismiss")[0], 200)
        self.view()
        self.assertEqual(self.ids(), [self.a1, self.b1])
        self.stop_server()
        db._initialized.clear()
        db.initialize(self.database)   # idempotent second upgrade keeps feedback
        self.start_server()
        self.assertEqual(self.events(), [(self.b2, "dismiss")])
        self.assertEqual(self.ids(), [self.a1, self.b1])


if __name__ == "__main__":
    unittest.main()

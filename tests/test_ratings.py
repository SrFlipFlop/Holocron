"""Acceptance tests for explainable item ratings and owner corrections (#70)."""
import base64
import hashlib
import sqlite3
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import test_capture
from holocron import db, priorities, ratings

CLOCK = "2026-12-24T08:00:00+00:00"


def words(prefix, count):
    """Distinct deterministic vocabulary; the trailing x keeps the light stemmer from changing them."""
    return " ".join(f"{prefix}{index}x" for index in range(count))


CORE = words("core", 40)


class RatingsTest(unittest.TestCase):
    setUp = test_capture.CaptureFlowTest.setUp
    tearDown = test_capture.CaptureFlowTest.tearDown
    start_server = test_capture.CaptureFlowTest.start_server
    stop_server = test_capture.CaptureFlowTest.stop_server
    request = test_capture.CaptureFlowTest.request

    def restart(self):
        self.stop_server()
        self.start_server()

    def seed(self, slug, title, text, *, analysis=None, coverage="full", note="", status="proposed"):
        """Retain one source item directly, with optional analysis claims and takeaways."""
        passages = [part for part in text.split("\n") if part]
        content = hashlib.sha256(text.encode()).hexdigest()
        with db.connect(self.database) as connection:
            item = connection.execute(
                "INSERT INTO source_items(canonical_url, original_url, status, created_at) VALUES (?,?,?,?)",
                (f"https://example.com/{slug}", f"https://example.com/{slug}", status, CLOCK)).lastrowid
            connection.execute("INSERT INTO captures(item_id, original_url, note, captured_at) VALUES (?,?,?,?)",
                               (item, f"https://example.com/{slug}", note, CLOCK))
            version = connection.execute(
                "INSERT INTO source_versions(item_id, title, publisher, observed_at, fingerprint, extraction_version, "
                "content_fingerprint, coverage) VALUES (?,?,?,?,?,?,?,?)",
                (item, title, "Example", CLOCK, f"{content}:{item}", "test", content, coverage)).lastrowid
            for ordinal, passage in enumerate(passages, 1):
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

    def add_priority(self, kind, title, description=""):
        status, body, _ = self.request("/priorities", data={"kind": kind, "title": title, "description": description})
        self.assertEqual(status, 200, body)

    def rating(self, item_id, **kwargs):
        with db.connect(self.database) as connection, patch("holocron.ratings._now", return_value=CLOCK):
            return ratings.effective(connection, item_id, **kwargs)

    def panel(self, item_id, path=None):
        status, body, _ = self.request(path or f"/items/{item_id}")
        self.assertEqual(status, 200, body)
        return body, body.split('id="ratings"', 1)[1].split("</section>", 1)[0]

    def correct(self, item_id, dimension, score, note=""):
        return self.request(f"/items/{item_id}/ratings/{dimension}", data={"score": str(score), "note": note})

    # ---------------------------------------------------------------------------------------------

    def test_four_dimensions_with_reasons_evidence_and_average_on_desktop_and_mobile(self):
        self.add_priority("interest", "Memory safety", "Rust allocator hardening")
        item = self.seed("alpha", "Alpha", f"memory safety rust {CORE}\n{words('alpha', 57)}", analysis={
            "claims": [("Claim one.", 1, 1), ("  claim   ONE. ", 1, 1), ("Claim two.", 2, 1), ("Claim three.", 9, 1)],
            "takeaways": [("application", "Apply fuzzing."), ("application", "apply  fuzzing."),
                          ("application", "Apply fuzzing."), ("interpretation", "It matters.")]})
        other = self.seed("beta", "Beta paper", f"{CORE}\n{words('beta', 60)}",
                          analysis={"claims": [("Beta claim.", 1, 1)], "takeaways": []})
        rating = self.rating(item)
        dims = rating["dimensions"]
        # Duplicated claims and takeaways count once: 2 of 3 distinct claims cite a retained passage.
        self.assertEqual(dims["quality"]["generated"], 3)
        self.assertEqual(dims["usefulness"]["generated"], 3)
        self.assertEqual(dims["novelty"]["generated"], 4)
        self.assertEqual(dims["alignment"]["generated"], 5)
        self.assertEqual({d["source"] for d in dims.values()}, {"generated"})
        self.assertEqual((rating["available"], rating["total"], rating["complete"], rating["missing"]),
                         (4, 4, True, []))
        self.assertEqual(rating["average"], round((3 + 3 + 4 + 5) / 4, 1))

        body, panel = self.panel(item)
        self.assertIn("<h2 id=\"ratings-title\">Ratings</h2>", panel)
        self.assertIn(f"Average {rating['average']:.1f} / 5</strong> · from 4 of 4 dimensions", panel)
        self.assertNotIn("Incomplete", panel)
        for label in ("Quality", "Library novelty", "Alignment", "Usefulness"):
            self.assertIn(f"<span>{label}</span>", panel)
        self.assertIn("2 of 3 distinct claims cite a retained passage.", panel)
        self.assertIn("Library median support ratio: 100% across 2 analysed items", panel)
        self.assertIn("2 distinct takeaways, 1 of them proposed applications.", panel)
        self.assertIn("Application: Apply fuzzing.", panel)
        self.assertIn("compared with 1 other retained item.", panel)
        self.assertIn("Compared only with your retained library, not the wider world.", panel)
        self.assertIn(f'<a href="/items/{other}">Beta paper — ', panel)
        self.assertIn("Matches 1 of 1 active priority; strongest match covers 80% of its key words.", panel)
        self.assertIn("Interest: Memory safety — 80% · shared words: memory, rust, safety", panel)
        self.assertIn("In effect: generated value", panel)
        self.assertIn("nothing is sent to a provider and capture notes are not used", panel)
        self.assertIn(f'action="/items/{item}/ratings/quality"><input type="hidden" name="csrf_token"', body)
        # Desktop two-column grid collapses to one column on the mobile layout used by the workspace.
        self.assertIn(".rating-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))", body)
        self.assertIn("@media (max-width:860px){.rating-grid{grid-template-columns:1fr}", body)
        self.assertEqual(body.count("<style>"), 1)  # rules live in the single workspace stylesheet
        self.assertIn('class="sidebar desktop-only"', body)
        self.assertIn('class="mob-tabbar mobile-only"', body)
        # The focused ratings page renders the same panel.
        page, focused = self.panel(item, f"/items/{item}/ratings")
        self.assertIn("<title>Ratings · Holocron</title>", page)
        self.assertIn(f'href="/items/{item}">← Back to Alpha', page)
        self.assertIn("2 of 3 distinct claims", focused)
        self.assertEqual(self.request("/items/999/ratings")[0], 404)
        # Rendering ratings never schedules provider work.
        with db.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)

    def test_missing_dimensions_are_flagged_not_zero(self):
        lone = self.seed("lone", "Lone", words("lone", 50))
        rating = self.rating(lone)
        self.assertEqual(rating["average"], None)
        self.assertEqual(rating["available"], 0)
        self.assertEqual(rating["missing"], list(ratings.DIMENSIONS))
        for dim in ratings.DIMENSIONS:
            self.assertEqual((rating["dimensions"][dim]["generated"], rating["dimensions"][dim]["source"]),
                             (None, "missing"))
        _, panel = self.panel(lone)
        self.assertIn("Average: not available", panel)
        self.assertEqual(panel.count("Missing: not counted in the average"), 4)
        self.assertIn("No analysis output yet.", panel)
        self.assertIn("Nothing else is retained in your library to compare with yet.", panel)
        self.assertIn("No active priorities.", panel)
        self.assertIn('href="/priorities">Open Priorities', panel)
        self.assertNotIn("0 / 5", panel)

        self.seed("other", "Other", words("other", 50))
        rating = self.rating(lone)
        self.assertEqual(rating["dimensions"]["novelty"]["generated"], 5)
        self.assertEqual((rating["available"], rating["average"], rating["complete"]), (1, 5.0, False))
        _, panel = self.panel(lone)
        self.assertIn("Average 5.0 / 5</strong> · from 1 of 4 dimensions · "
                      '<span class="rating-incomplete">Incomplete: missing quality, alignment, usefulness</span>',
                      panel)

        # A captured item without retained content still renders an honest, fully missing panel.
        status, _, url = self.request("/capture", data={"url": "https://example.org/pending", "note": ""})
        pending = int(url.rsplit("/", 1)[1])
        _, panel = self.panel(pending)
        self.assertIn("Average: not available", panel)
        self.assertIn("No retained content yet", panel)

    def test_duplicate_evidence_is_grouped_and_never_double_counted(self):
        item = self.seed("a", "Alpha", f"{CORE}\n{words('alpha', 60)}")
        beta = self.seed("b", "Beta", f"{CORE}\n{words('beta', 60)}")
        self.assertEqual(self.rating(item)["dimensions"]["novelty"]["generated"], 4)
        copies = [self.seed(f"b{n}", "Beta", f"{CORE}\n{words('beta', 60)}") for n in (2, 3)]
        novelty = self.rating(item)["dimensions"]["novelty"]
        self.assertEqual(novelty["generated"], 4, novelty["reason"])
        self.assertEqual(len(novelty["evidence"]), 1)
        self.assertEqual(novelty["evidence"][0]["href"], f"/items/{beta}")
        self.assertEqual([c["href"] for c in novelty["evidence"][0]["copies"]], [f"/items/{n}" for n in copies])
        self.assertIn("1 distinct retained item overlap noticeably; near-identical copies count once.",
                      novelty["reason"])
        _, panel = self.panel(item)
        self.assertIn("Near-identical copies counted once:", panel)
        self.assertIn(f'<a href="/items/{copies[0]}">Beta</a>', panel)

        # Three genuinely distinct overlapping items do lower novelty, which copies alone could not.
        for name in ("gamma", "delta"):
            self.seed(name, name.title(), f"{CORE}\n{words(name, 60)}")
        novelty = self.rating(item)["dimensions"]["novelty"]
        self.assertEqual(novelty["generated"], 3)
        self.assertIn("Lowered by 1 because 3 distinct retained items cover similar ground.", novelty["reason"])

        # An item duplicated elsewhere in the library is not novel; a linked encounter is not compared.
        twin = self.seed("twin", "Beta", f"{CORE}\n{words('beta', 60)}")
        novelty = self.rating(twin)["dimensions"]["novelty"]
        self.assertEqual(novelty["generated"], 1)
        self.assertIn("Near-identical to retained material already in your library", novelty["reason"])
        solo = self.seed("solo", "Solo", words("solo", 60))
        mirror = self.seed("mirror", "Solo", words("solo", 60), status="resolved")
        self.assertEqual(self.rating(solo)["dimensions"]["novelty"]["generated"], 5)
        with db.connect(self.database) as connection:
            connection.execute("UPDATE source_items SET status='proposed' WHERE id=?", (mirror,))
            connection.execute("INSERT INTO source_associations(origin_item_id, target_item_id, created_at) "
                               "VALUES (?,?,?)", (mirror, solo, CLOCK))
        self.assertEqual(self.rating(solo)["dimensions"]["novelty"]["generated"], 5)

    def test_large_libraries_shortlist_by_sketch_with_the_same_outcome(self):
        with patch("holocron.ratings.EXACT_LIMIT", 0):
            self.test_duplicate_evidence_is_grouped_and_never_double_counted()

    def test_owner_corrections_survive_recalculation_restart_and_can_be_cleared(self):
        self.add_priority("project", "Kernel fuzzing")
        item = self.seed("k", "Kernel", f"kernel {CORE}\n{words('kern', 60)}",
                         analysis={"claims": [("A.", 1, 1)], "takeaways": [("application", "Do it.")]})
        self.seed("o", "Other", words("other", 60))
        before = self.rating(item)
        self.assertEqual(before["dimensions"]["alignment"]["generated"], 4)  # 1 of 2 title words → 0.5
        self.assertEqual(before["dimensions"]["quality"]["generated"], 5)

        status, _, url = self.correct(item, "quality", 2, "Sloppy <methods>")
        self.assertEqual((status, url.removeprefix(self.base)), (200, f"/items/{item}#rating-quality"))
        status, _, _ = self.correct(item, "alignment", 1)
        self.assertEqual(status, 200)
        rating = self.rating(item)
        quality = rating["dimensions"]["quality"]
        self.assertEqual((quality["generated"], quality["correction"], quality["effective"], quality["source"]),
                         (5, 2, 2, "owner"))
        self.assertEqual(quality["note"], "Sloppy <methods>")
        _, panel = self.panel(item)
        self.assertIn("In effect: your correction · generated value 5 / 5", panel)
        self.assertIn("Your note: Sloppy &lt;methods&gt;", panel)
        self.assertNotIn("<methods>", panel)
        self.assertIn(f'action="/items/{item}/ratings/quality/clear"', panel)
        self.assertIn('<option value="2" selected>2</option>', panel)

        # Priorities change: the generated alignment is recalculated, the correction is kept.
        self.add_priority("interest", "Kernel")
        with patch("holocron.ratings._now", return_value="2026-12-25T08:00:00+00:00"):
            self.request(f"/items/{item}")
        self.restart()
        rating = self.rating(item)
        alignment = rating["dimensions"]["alignment"]
        self.assertEqual((alignment["generated"], alignment["correction"], alignment["effective"]), (5, 1, 1))
        self.assertEqual(rating["dimensions"]["quality"]["effective"], 2)
        with db.connect(self.database) as connection:
            stamps = {row[0] for row in connection.execute("SELECT computed_at FROM rating_assessments WHERE item_id=?",
                                                           (item,))}
            self.assertEqual(stamps, {"2026-12-25T08:00:00+00:00"})
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM rating_corrections").fetchone()[0], 2)

        # The library changes too: generated values follow, corrections stay.
        self.seed("k2", "Kernel", f"kernel {CORE}\n{words('kern', 60)}")
        rating = self.rating(item)
        self.assertEqual(rating["dimensions"]["novelty"]["generated"], 1)
        self.assertEqual(rating["dimensions"]["quality"]["effective"], 2)
        self.assertEqual(rating["average"], round((2 + 1 + 1 + rating["dimensions"]["usefulness"]["effective"]) / 4, 1))

        # Clearing falls back to the generated value; clearing again is harmless.
        for _ in range(2):
            self.assertEqual(self.request(f"/items/{item}/ratings/quality/clear", data={})[0], 200)
        quality = self.rating(item)["dimensions"]["quality"]
        self.assertEqual((quality["correction"], quality["effective"], quality["source"]), (None, 5, "generated"))

        # A correction may fill a missing dimension; it then counts towards the average.
        lone = self.seed("lone", "Lone", words("lone", 60))
        self.assertEqual(self.rating(lone)["dimensions"]["usefulness"]["source"], "missing")
        self.correct(lone, "usefulness", 4)
        rating = self.rating(lone)
        self.assertEqual(rating["dimensions"]["usefulness"]["effective"], 4)
        self.assertIn("usefulness", ratings.DIMENSIONS)
        self.assertNotIn("usefulness", rating["missing"])
        _, panel = self.panel(lone)
        self.assertIn("In effect: your correction · generated value Missing", panel)

    def test_bulk_query_api_for_reading_selections(self):
        first = self.seed("one", "One", words("one", 60), analysis={"claims": [("C.", 1, 0)]})
        second = self.seed("two", "Two", words("two", 60))
        with db.connect(self.database) as connection:
            # Without refreshing, nothing has been generated yet and every dimension reads as missing.
            cold = ratings.effective_many(connection, [first, second, 999], refresh_stale=False)
            self.assertEqual(set(cold), {first, second})
            self.assertEqual(cold[first]["available"], 0)
            rated = ratings.effective_many(connection, [second, first, first, 999])
            self.assertEqual(list(rated), [second, first])
            self.assertEqual(rated[first]["dimensions"]["quality"]["generated"], 1)
            self.assertEqual(rated[first]["dimensions"]["quality"]["evidence"][0]["href"], f"/sources/{first}")
            warm = ratings.effective_many(connection, [first, second], refresh_stale=False)
            self.assertEqual(warm, {k: v for k, v in rated.items()})
            self.assertIsNone(ratings.effective(connection, 999))
            for bad in (0, -1, "1", True, 2**63):
                with self.assertRaises(ValueError):
                    ratings.effective(connection, bad)
            partial = self.seed("part", "Part", words("part", 60), coverage="excerpt",
                                analysis={"claims": [("P.", 1, 1)]})
            quality = ratings.effective(connection, partial)["dimensions"]["quality"]
            self.assertEqual(quality["generated"], 4)
            self.assertIn("Capped at 4 because only excerpt content is retained.", quality["reason"])
            generated = ratings.assess(connection, [first])[first]
            self.assertEqual(set(generated), set(ratings.DIMENSIONS))
            for args in ((first, "quality", 0), (first, "quality", 6), (first, "quality", "3"),
                         (first, "speed", 3), (999, "quality", 3), (first, "quality", 3, "x" * 501)):
                with self.assertRaises(ValueError):
                    ratings.correct(connection, *args)

    def test_capture_notes_are_never_used(self):
        self.add_priority("interest", "Quantum cryptography")
        item = self.seed("n", "Plain", words("plain", 60), note="quantum cryptography is my secret plan")
        self.seed("m", "Other", words("other", 60))
        alignment = self.rating(item)["dimensions"]["alignment"]
        self.assertEqual(alignment["generated"], 1)
        self.assertIn("Shares no key words with any of your 1 active priorities.", alignment["reason"])

    def test_private_access_and_cross_site_protection(self):
        item = self.seed("p", "Private", words("private", 60))
        self.assertEqual(self.request(f"/items/{item}/ratings", password=None)[0], 401)
        posts = {f"/items/{item}/ratings/quality": {"score": "2"},
                 f"/items/{item}/ratings/novelty/clear": {}}
        credential = base64.b64encode(b"owner:test-secret").decode()
        for path, form in posts.items():
            self.assertEqual(self.request(path, data=form, password=None)[0], 401)
            self.assertEqual(self.request(path, data=form, password="wrong")[0], 401)
            self.assertEqual(self.request(path, data=form, csrf=False)[0], 403)
            payload = urlencode({**form, "csrf_token": self.server.csrf_token}).encode()
            request = Request(self.base + path, data=payload, headers={
                "Authorization": f"Basic {credential}", "Origin": "https://evil.example",
                "Content-Type": "application/x-www-form-urlencoded"})
            with self.assertRaises(HTTPError) as error:
                urlopen(request)
            self.assertEqual(error.exception.code, 403)
        with db.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM rating_corrections").fetchone()[0], 0)

    def test_validation_rejects_bad_input_and_escapes_output(self):
        item = self.seed("x", '<script>alert("t")</script>', words("esc", 60))
        other = self.seed("y", '<img src=x onerror=1> & co', words("esc", 60))
        _, panel = self.panel(item)
        self.assertNotIn("<img src=x", panel)
        self.assertIn("&lt;img src=x onerror=1&gt; &amp; co", panel)
        invalid = [
            ({"score": "0"}, "Choose a rating from 1 to 5"),
            ({"score": "6"}, "Choose a rating from 1 to 5"),
            ({"score": "x"}, "Choose a rating from 1 to 5"),
            ({"score": ""}, "Choose a rating from 1 to 5"),
            ({"note": "no score"}, "Choose a rating from 1 to 5"),
            ({"score": "3", "extra": "1"}, "Choose a rating from 1 to 5"),
            ({"score": "3", "note": "n" * 501}, "Keep the note under 500"),
            ({"score": "3", "note": "bell\x07"}, "printable"),
        ]
        for form, message in invalid:
            status, body, _ = self.request(f"/items/{item}/ratings/quality", data=form)
            self.assertEqual(status, 400, form)
            self.assertIn(message, body)
            self.assertIn('role="alert"', body)
            self.assertIn('id="ratings"', body)
        status, body, _ = self.request(f"/items/{item}/ratings/novelty",
                                       data={"score": "9", "note": "Kept <note>"})
        self.assertIn('value="Kept &lt;note&gt;"', body.split('id="rating-novelty"')[1])
        status, body, _ = self.request(f"/items/{item}/ratings/quality", data=[("score", "2"), ("score", "3")])
        self.assertEqual(status, 400)
        self.assertIn("Submit each field once", body)
        self.assertEqual(self.request(f"/items/{item}/ratings/quality/clear", data={"score": "1"})[0], 400)
        self.assertEqual(self.request("/items/999/ratings/quality", data={"score": "2"})[0], 400)
        self.assertEqual(self.request(f"/items/{item}/ratings/speed", data={"score": "2"})[0], 404)
        self.assertEqual(self.request("/items/0/ratings/quality", data={"score": "2"})[0], 404)
        self.assertEqual(self.request("/items/99999999999999999999/ratings/quality", data={"score": "2"})[0], 404)
        with db.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM rating_corrections").fetchone()[0], 0)
        self.assertTrue(other)

    def test_upgrade_from_pre_ratings_database_preserves_data(self):
        item = self.seed("u", "Upgrade", words("upgrade", 60))
        self.add_priority("goal", "Survive upgrades")
        self.stop_server()
        with sqlite3.connect(self.database) as legacy:
            legacy.execute("DROP TABLE rating_assessments")
            legacy.execute("DROP TABLE rating_corrections")
            before = legacy.execute("SELECT id, canonical_url FROM source_items ORDER BY id").fetchall()
        db._initialized.clear()
        self.start_server()
        with db.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT id, canonical_url FROM source_items ORDER BY id").fetchall(),
                             before)
            self.assertEqual([p["title"] for p in priorities.active(connection)], ["Survive upgrades"])
            self.assertIsNone(connection.execute("PRAGMA foreign_key_check").fetchone())
        self.assertEqual(self.correct(item, "novelty", 3)[0], 200)
        self.stop_server()
        db._initialized.clear()
        db.initialize(self.database)
        self.start_server()
        self.assertEqual(self.rating(item)["dimensions"]["novelty"]["correction"], 3)
        self.assertIn("Item ratings compare active priorities with your library on this device",
                      self.request("/priorities")[1])


if __name__ == "__main__":
    unittest.main()

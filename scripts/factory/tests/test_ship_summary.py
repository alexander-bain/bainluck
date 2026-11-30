import json
import sys
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collect import collect_pull
from ship_summary import (
    add_live_today,
    copy_fields,
    failed_release_posts,
    plain_sentence,
)


class ShipSummaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reading = json.loads(
            Path(__file__)
            .with_name("fixtures")
            .joinpath("nov30-live-today.json")
            .read_text()
        )

    def setup_floor(self, *, explicit_result=False):
        fixture = deepcopy(self.reading)
        pulls = fixture["pulls"]
        for pull in pulls:
            pull["reader_copy"] = copy_fields(pull["body"], pull["title"])
        comments = fixture["now_comments"]
        if explicit_result:
            comments[0]["body"] = (
                "**LIVE 60** · 10:48 AM PT · #14029 is live · then TURN 61: Speed merges #14028\n\n"
                "Result: not fixed\n\n— Fable (coordinator)"
            )
        api = Mock()
        api.request.return_value = {
            "data": {
                "repository": {
                    key: {"title": value}
                    for key, value in fixture["issue_titles"].items()
                }
            }
        }
        return fixture, pulls, comments, api

    def test_actual_eighteen_changes_leave_tests_and_internal_work_on_the_floor(self):
        floor, pulls, comments, api = self.setup_floor()
        add_live_today(floor, {"pulls": pulls}, api, "alexander-bain/bainluck")
        self.assertEqual(len(floor["changes"]), 18)
        visible = {
            c["number"]: c["live_today"]["text"]
            for c in floor["changes"]
            if "live_today" in c
        }
        self.assertTrue({14016, 14024, 14027, 14015}.isdisjoint(visible))
        self.assertEqual(visible[14014], "A change to team lists.")
        self.assertEqual(visible[14023], "A change to game pages.")
        self.assertEqual(
            visible[14004],
            "Golf tournament chart: draw the history in the same measure as the current number.",
        )
        self.assertEqual(visible[14037], "Show stuck only for overdue releases.")
        self.assertTrue(all(plain_sentence(text) for text in visible.values()))
        api.request.assert_called_once()

    def test_ship_reader_issue_headline_and_area_are_used_in_that_order(self):
        base = "**SHIP:** The site shows long names.\n## What a reader gets\nThe names fit."
        self.assertEqual(
            copy_fields(base, "fix(#14004): Read the chart")["ship"],
            "The site shows long names.",
        )
        floor, pulls, comments, api = self.setup_floor()
        example = next(p for p in pulls if p["number"] == 14004)
        example["reader_copy"] = copy_fields(
            "SHIP: /api/team returns raw_rows.\n**What a reader sees** — The chart shows Sunday.\nRefs #13426",
            example["title"],
        )
        add_live_today(floor, {"pulls": pulls}, api, "alexander-bain/bainluck")
        change = next(c for c in floor["changes"] if c["number"] == 14004)
        self.assertEqual(change["live_today"]["text"], "The chart shows Sunday.")

    def test_plain_copy_rejects_routes_code_names_files_http_and_long_lines(self):
        for text in (
            "Read from /api/teams.",
            "The raw_rows reached readers.",
            "Use newRows.",
            "A response used HTTP 503.",
            "Made index.ts work.",
            "The \x60names\x60 changed.",
            "A " + ("long " * 32) + "description.",
            "A cut off title...",
        ):
            with self.subTest(text=text):
                self.assertIsNone(plain_sentence(text))
        copy = copy_fields(
            "~~~markdown\nSHIP: this is an example.\n~~~\n> SHIP: that was quoted.",
            "fix(#14004): Readers can see the chart (#13955)",
        )
        self.assertNotIn("ship", copy)
        self.assertEqual(copy["headline"], "Readers can see the chart.")

    def test_result_not_fixed_uses_only_the_named_live_change_and_keeps_its_source(
        self,
    ):
        floor, pulls, comments, api = self.setup_floor(explicit_result=True)
        result = failed_release_posts(comments, 13580)
        self.assertEqual(set(result), {14029})
        add_live_today(
            floor,
            {"pulls": pulls, "live_result_failures": result},
            api,
            "alexander-bain/bainluck",
        )
        change = next(c for c in floor["changes"] if c["number"] == 14029)
        self.assertEqual(
            change["live_today"],
            {
                "text": "Live, but it did not fix the problem",
                "result": {"issue": 13580, "comment": 7288391197},
            },
        )
        quoted = {
            **comments[0],
            "body": comments[0]["body"].replace("Result:", "> Result:"),
        }
        self.assertFalse(failed_release_posts([quoted], 13580))
        self.assertFalse(
            failed_release_posts([{**comments[0], "author_association": "NONE"}], 13580)
        )
        self.assertIn(14029, failed_release_posts(self.reading["now_comments"], 13580))

    def test_edited_description_replaces_cached_copy_without_an_extra_read(self):
        api = Mock()
        record = {
            "number": 14004,
            "title": "Finished chart window",
            "head": {"sha": "head", "ref": "ios/chart"},
            "body": "- **SHIP (#14004):** the chart shows Sunday.",
        }
        cached = {
            "head_sha": "head",
            "files_complete": True,
            "commits_complete": True,
            "reader_copy": {"ship": "Earlier wording."},
        }
        self.assertEqual(
            collect_pull(api, record, cached)["reader_copy"]["ship"],
            "The chart shows Sunday.",
        )
        self.assertNotIn(
            "ship", collect_pull(api, {**record, "body": ""}, cached)["reader_copy"]
        )
        api.request.assert_not_called()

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
            pull["reader_copy"] = copy_fields(pull["body"])
            pull["title_trusted"] = True
        comments = fixture["now_comments"]
        if explicit_result:
            comments[0]["body"] = (
                "**LIVE 60** · 10:48 AM PT · #14029 is live · then TURN 61: Speed merges #14028\n\n"
                "Result: not fixed\n\n— Fable (coordinator)"
            )
        return fixture, pulls, comments

    def test_actual_eighteen_changes_leave_tests_and_internal_work_on_the_floor(self):
        floor, pulls, _ = self.setup_floor()
        add_live_today(floor, {"pulls": pulls})
        self.assertEqual(len(floor["changes"]), 18)
        visible = {
            c["number"]: c["live_today"]["text"]
            for c in floor["changes"]
            if "live_today" in c
        }
        self.assertTrue({14016, 14024, 14027, 14015}.isdisjoint(visible))
        self.assertEqual(len(visible), 14)
        self.assertEqual(visible[14037], "A change to the Factory.")
        self.assertTrue(all("#" not in text for text in visible.values()))

    def test_template_sentence_wins_and_blank_template_uses_plain_area(self):
        template = (Path(__file__).resolve().parents[3] / ".github/PULL_REQUEST_TEMPLATE.md").read_text()
        template_line, = (line for line in template.splitlines() if line.startswith("What a reader sees:"))
        self.assertIn("in your own words", template_line)
        self.assertIn("ten-year-old", template_line)
        self.assertTrue(template.startswith("Fable: needed"))
        self.assertNotIn("reader", copy_fields(template))
        author_line = "you can find the U.S. Open on one screen"
        filled = template.replace(template_line, f"What a reader sees: {author_line}")
        floor, pulls, _ = self.setup_floor()
        example = next(p for p in pulls if p["number"] == 14004)
        example["reader_copy"] = copy_fields(filled + "\nSHIP: The chart shows Sunday.")
        change = next(c for c in floor["changes"] if c["number"] == 14004)
        add_live_today(floor, {"pulls": pulls})
        self.assertEqual(change["live_today"]["text"], author_line)
        example["title_trusted"] = False
        add_live_today(floor, {"pulls": pulls})
        self.assertEqual(change["live_today"]["text"], "A change to golf charts.")
        example["title_trusted"] = True
        example["reader_copy"] = copy_fields(template + "\nSHIP: The chart shows Sunday.")
        add_live_today(floor, {"pulls": pulls})
        self.assertEqual(change["live_today"]["text"], "A change to golf charts.")

    def test_blank_or_unsafe_reader_line_uses_the_area_without_rewriting(self):
        floor, pulls, _ = self.setup_floor()
        example = next(p for p in pulls if p["number"] == 14004)
        change = next(c for c in floor["changes"] if c["number"] == 14004)

        for body in (
            "What a reader sees:\nA note for review follows.",
            "What a reader sees: You can follow #14004 on one screen.",
            "What a reader sees: You can see another card. Use newRows.",
            "What a reader sees: The chart shows Sunday in **both** views.",
        ):
            with self.subTest(body=body):
                example["reader_copy"] = copy_fields(body)
                self.assertNotIn("reader", example["reader_copy"])
                add_live_today(floor, {"pulls": pulls})
                self.assertEqual(change["live_today"]["text"], "A change to golf charts.")

    def test_titles_with_a_ruling_or_a_call_never_become_live_copy(self):
        floor, pulls, _ = self.setup_floor()
        example = next(pull for pull in pulls if pull["number"] == 14004)
        example["reader_copy"] = {}
        example["files"] = ["frontend/app/search/page.tsx", "backend/tests/test_golf_dates.py"]
        change = next(c for c in floor["changes"] if c["number"] == 14004)
        for title in ("Explain a percentage (536: A, #14280)",
                      "Remove the legend row [Call 80, follow-up to #14276]"):
            with self.subTest(title=title):
                example["title"] = title
                change["title"] = title
                add_live_today(floor, {"pulls": pulls})
                self.assertEqual(change["live_today"]["text"], "A change to search.")

    def test_an_overlong_sentence_keeps_the_live_change_with_area_copy(self):
        floor, pulls, _ = self.setup_floor()
        example = next(pull for pull in pulls if pull["number"] == 14004)
        change = next(c for c in floor["changes"] if c["number"] == 14004)
        long_sentence = "You can see " + "games and scores " * 9 + "on the page."
        browser_limit = "A" + "🏀" * 69 + "."
        over_browser_limit = "A" + "🏀" * 70 + "."

        for sentence, expected in (
            (long_sentence, "A change to golf charts."),
            (over_browser_limit, "A change to golf charts."),
            (browser_limit, browser_limit),
        ):
            with self.subTest(sentence=sentence):
                # Also exercise material already saved as reader copy on a previous run.
                for copy in (copy_fields(f"What a reader sees: {sentence}"), {"reader": sentence}):
                    example["reader_copy"] = copy
                    add_live_today(floor, {"pulls": pulls})
                    self.assertEqual(change["live_today"]["text"], expected)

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
            "~~~markdown\nSHIP: this is an example.\n~~~\n> What a reader sees: That was quoted.\n"
            "<!-- What a reader sees: That was hidden. -->",
        )
        self.assertEqual(copy, {})

    def test_result_not_fixed_uses_only_the_named_live_change_and_keeps_its_source(
        self,
    ):
        floor, pulls, comments = self.setup_floor(explicit_result=True)
        result = failed_release_posts(comments, 13580)
        self.assertEqual(set(result), {14029})
        add_live_today(
            floor,
            {"pulls": pulls, "live_result_failures": result},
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

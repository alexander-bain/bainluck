import sys
from pathlib import Path
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collect import collect_pull
from model import classify, instant
from ship_summary import ship_summary


class ShipSummaryTests(unittest.TestCase):
    def test_ship_label_on_a_pillar_line_yields_one_sentence(self):
        self.assertEqual(
            ship_summary(
                "**PILLAR:** FORMATTING · **SHIP:** readers can see long names. "
                "This is the test setup."
            ),
            "Readers can see long names.",
        )

    def test_ship_heading_skips_asides_links_and_change_references(self):
        self.assertEqual(
            ship_summary(
                "## SHIP\n\n"
                "The [finished chart](https://example.invalid/chart) "
                "shows Sunday (\x60raw_row\x60) (#14004).\n\n"
                "## Test"
            ),
            "The finished chart shows Sunday .",
        )

    def test_fenced_and_quoted_ship_lines_have_no_summary(self):
        self.assertIsNone(
            ship_summary(
                "~~~markdown\nSHIP: this is an example.\n~~~\n"
                "> SHIP: that was quoted.\n## Tests\nAll passed."
            )
        )

    def test_edited_description_replaces_cached_summary_before_deploy(self):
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
            "ship_summary": "Earlier wording.",
        }
        self.assertEqual(
            collect_pull(api, record, cached)["ship_summary"], "The chart shows Sunday."
        )
        self.assertIsNone(
            collect_pull(api, {**record, "body": ""}, cached)["ship_summary"]
        )
        api.request.assert_not_called()

    def test_a_summary_is_published_only_with_a_live_receipt(self):
        now = "2026-11-30T18:59:00Z"
        pull = {
            "number": 14004,
            "title": "Finished chart window",
            "branch": "ios/chart",
            "state": "closed",
            "updated_at": now,
            "merged_at": "2026-11-30T18:45:00Z",
            "merge_commit_sha": "merged",
            "ship_summary": "The chart shows Sunday.",
        }
        self.assertNotIn(
            "ship_summary", classify(pull, [], instant(now), "Apps", False)
        )
        receipts = [
            {"line": "Apps", "contains": ["merged"], "at": now, "kind": "reported"}
        ]
        self.assertEqual(
            classify(pull, receipts, instant(now), "Apps", False)["ship_summary"],
            "The chart shows Sunday.",
        )

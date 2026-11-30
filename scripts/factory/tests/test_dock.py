import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dock import server_dock_from


class ServerDockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).with_name("fixtures") / "nov30-server-turns.json"
        cls.posts = json.loads(path.read_text())

    def test_turn_60_uses_fables_order_and_the_first_merge_announcement(self):
        posted = [self.posts[key] for key in ("merged", "merging", "open")]
        self.assertEqual(
            server_dock_from(posted),
            {
                "at": self.posts["open"]["created_at"],
                "turns": [
                    {
                        "turn": 60,
                        "builder": "D",
                        "number": 14029,
                        "merging_at": self.posts["merging"]["created_at"],
                        "merged_at": self.posts["merged"]["created_at"],
                    },
                    {"turn": 61, "builder": "S", "number": 14028},
                    {"turn": 62, "builder": "B", "number": 14032},
                ],
            },
        )

    def test_live_with_no_new_turn_clears_the_dock(self):
        self.assertEqual(
            server_dock_from([self.posts["earlier"], self.posts["clear"]]),
            {
                "turns": [],
                "at": self.posts["clear"]["created_at"],
            },
        )

    def test_live_names_the_next_server_turn_after_the_app_slot(self):
        dock = server_dock_from(
            [self.posts[key] for key in ("open", "merging", "merged", "handoff")]
        )
        self.assertEqual(
            dock["turns"],
            [
                {"turn": 61, "builder": "S", "number": 14028},
                {"turn": 62, "builder": "B", "number": 14032},
            ],
        )

    def test_unsigned_and_quoted_turns_report_no_order(self):
        upcoming = self.posts["open"]
        self.assertIsNone(
            server_dock_from(
                [
                    {**upcoming, "body": upcoming["body"].split("\n\n— Fable")[0]},
                    {**upcoming, "author_association": "CONTRIBUTOR"},
                    {**upcoming, "body": f"```\n{upcoming['body']}\n```"},
                ]
            )
        )

    def test_fables_standalone_opening_names_speed_without_the_previous_live_line(self):
        assign = self.posts["turn_61_open"]
        self.assertEqual(
            server_dock_from([assign]),
            {
                "at": assign["created_at"],
                "turns": [{"turn": 61, "builder": "S", "number": 14028}],
            },
        )
        wrong_lane = {
            **assign,
            "body": assign["body"].replace("Speed: TURN", "Atlas: TURN"),
        }
        self.assertIsNone(server_dock_from([wrong_lane]))

    def test_a_refused_merge_clears_the_clock_and_keeps_the_assigned_turn(self):
        refused = {
            **self.posts["merging"],
            "created_at": "2026-11-30T18:29:00Z",
            "body": "Atlas · stuck #14029 in TURN 60",
        }
        dock = server_dock_from([self.posts["open"], self.posts["merging"], refused])
        self.assertEqual(
            dock["turns"][0], {"turn": 60, "builder": "D", "number": 14029}
        )

    def test_fables_now_table_replaces_the_earlier_turn_order(self):
        posted = [self.posts[key] for key in ("open", "handoff", "revised_order")]
        dock = server_dock_from(posted)
        self.assertEqual(dock["at"], self.posts["revised_order"]["created_at"])
        self.assertEqual(
            dock["turns"][:3],
            [
                {"turn": 62, "builder": "B", "number": 14032},
                {"turn": 63, "builder": "S", "number": 14044},
                {"turn": 64, "builder": "D", "number": 14038},
            ],
        )

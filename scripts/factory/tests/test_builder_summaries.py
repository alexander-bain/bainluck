from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from builder_summaries import add_builder_summaries


class BuilderSummaries(unittest.TestCase):
    def test_builders_get_plain_copy_for_current_bench_and_live_work(self):
        floor = {"generated_at": "2026-12-02T18:35:00Z", "changes": [
            {"number": 1, "builder": "D", "station": "Write"},
            {"number": 2, "builder": "D", "station": "Write", "parked": True},
            {"number": 3, "builder": "D", "station": "Live", "live_at": "2026-12-02T18:30:00Z"},
            {"number": 4, "builder": "D", "station": "Live", "live_at": "2026-12-02T07:00:00Z"},
        ]}
        pulls = [
            {"number": 1, "title_trusted": True, "reader_copy": {"reader": "Long names fit."}},
            {"number": 2, "title_trusted": True, "reader_copy": {"reader": "Old work."}},
            {"number": 3, "title_trusted": False, "reader_copy": {"reader": "Unverified words."},
             "files": ["backend/tests/test_example.py"]},
            {"number": 4, "title_trusted": True, "reader_copy": {"reader": "Yesterday's work."}},
        ]
        add_builder_summaries(floor, {"pulls": pulls})
        self.assertEqual([change.get("reader_summary") for change in floor["changes"]], [
            "Long names fit.", None, None, None,
        ])

    def test_keeps_the_whole_line_with_dotted_initials_and_rejects_a_file_name(self):
        sentence = "you can find the U.S. Open on one screen"
        floor = {"generated_at": "2026-12-02T18:35:00Z", "changes": [
            {"number": 1, "builder": "S", "station": "Write"},
            {"number": 2, "builder": "B", "station": "Write"},
        ]}
        pulls = [
            {"number": 1, "title_trusted": True, "reader_copy": {"reader": sentence}},
            {"number": 2, "title_trusted": True,
             "reader_copy": {"reader": "The table comes from U.S.csv."}},
        ]

        add_builder_summaries(floor, {"pulls": pulls})

        self.assertEqual(floor["changes"][0]["reader_summary"], sentence)
        self.assertNotIn("reader_summary", floor["changes"][1])

    def test_does_not_publish_category_copy_or_engineering_references(self):
        floor = {"generated_at": "2026-12-02T18:35:00Z", "changes": [
            {"number": 1, "builder": "S", "station": "Write"},
        ]}
        pull = {"number": 1, "title_trusted": True, "title": "Tidy the day list (Call 80)",
                "branch": "speed/day-list", "files": ["frontend/app/factory/page.tsx"]}
        for copy in (None, "A change to search.", "This change updates the tests.",
                     "The work is on speed/day-list.", "Read factory.tsx.",
                     "Read the README.", "Look at #1234."):
            with self.subTest(copy=copy):
                pull["reader_copy"] = {"reader": copy, "ship": "This is a different description."}
                add_builder_summaries(floor, {"pulls": [pull]})
                self.assertNotIn("reader_summary", floor["changes"][0])

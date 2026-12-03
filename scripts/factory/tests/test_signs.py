from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collect import history_signals
from model import instant
from signs import add_signs, switched_off, wrong_numbers


class SignRecords(unittest.TestCase):
    def test_switch_off_confirmation_counts_but_a_plan_or_label_does_not(self):
        since = "2026-11-19T22:00:00Z"
        origin = {"author_association": "OWNER", "created_at": "2026-11-19T22:58:35Z"}
        comments = [
            {
                **origin,
                "id": 7024584672,
                "body": "switched off #12288 (server + website) — Atlas",
            },
            {**origin, "id": 1, "body": "merging #12971 (server) — switched off"},
            {
                **origin,
                "id": 2,
                "body": "Switch both off now. Report 'switched off' when done.",
            },
            {**origin, "id": 3, "author_association": "NONE", "body": "switched off"},
        ]
        self.assertEqual(
            switched_off(comments, since),
            [
                {
                    "kind": "switched-off",
                    "number": 7024584672,
                    "at": origin["created_at"],
                },
            ],
        )

    def test_open_counts_and_clock_use_label_events_across_pages(self):
        older = "2026-12-02T18:12:57Z"
        latest = "2026-12-02T18:13:01Z"
        other_label = "2026-12-02T18:14:00Z"
        first = {"totalCount": 2, "pageInfo": {"hasNextPage": True, "endCursor": "next"},
                 "nodes": [{"number": 13500, "state": "OPEN", "timelineItems": {"nodes": [
                     {"label": {"name": "wrong-on-screen"}, "createdAt": older},
                     {"label": {"name": "unrelated"}, "createdAt": other_label},
                 ]}}]}
        second = {"totalCount": 2, "pageInfo": {"hasNextPage": False},
                  "nodes": [{"number": 12658, "state": "CLOSED", "timelineItems": {
                      "pageInfo": {"hasPreviousPage": True}, "nodes": [],
                  }}]}
        api = Mock()
        api.request.return_value = {"data": {"repository": {"issues": second}}}
        api.pages.return_value = [{"event": "labeled", "label": {"name": "wrong-on-screen"},
                                   "created_at": at} for at in (older, latest)]
        reports = wrong_numbers(api, {"issues": first})
        api.pages.assert_called_once_with("issues/12658/events")
        self.assertEqual(reports, {"open": 1, "events": [
            {"kind": "wrong-number", "number": 13500, "at": older},
            {"kind": "wrong-number", "number": 12658, "at": latest},
        ]})
        empty = {"totalCount": 0, "pageInfo": {"hasNextPage": False}, "nodes": []}
        self.assertEqual(wrong_numbers(api, {"issues": empty}), {"open": 0, "events": []})
        self.assertIsNone(wrong_numbers(api, {"issues": {**first, "pageInfo": {"hasNextPage": False}}}))
        api.pages.return_value = []
        self.assertIsNone(wrong_numbers(api, {"issues": first}))

    def test_label_source_replaces_title_history_and_retains_switch_offs(self):
        from_time = "2026-11-19T22:00:00Z"
        now = "2026-12-02T18:30:00Z"
        label = {"kind": "wrong-number", "number": 13500, "at": "2026-12-02T18:00:00Z"}
        switch = {"kind": "switched-off", "number": 7024584672, "at": "2026-12-02T18:20:00Z"}
        legacy = {"kind": "wrong-number", "number": 13754, "at": "2026-12-02T18:25:00Z"}
        floor = {"generated_at": now, "changes": []}
        add_signs(floor, {"injury_source": {
            "from": from_time, "wrong_numbers": {"open": 3, "events": [label]}, "switches": [],
        }}, {"injury_clock": {"events": [switch, legacy]}})
        self.assertEqual(floor["injury_clock"], {
            "from": from_time, "available": True, "open_reports": 3, "events": [label, switch],
        })

    def test_missing_injury_reports_keep_deployment_history(self):
        at = "2026-11-19T22:00:00Z"
        history = {
            "pageInfo": {"hasNextPage": False},
            "nodes": [{
                "oid": "merged",
                "committedDate": at,
                "statusCheckRollup": {"contexts": {"nodes": [{
                    "context": "Vercel", "state": "SUCCESS", "createdAt": at,
                }]}},
            }],
        }
        api = Mock()
        api.request.return_value = {
            "data": {
                "reports": None,
                "repository": {"defaultBranchRef": {"target": {"history": history}}},
            },
            "errors": [{"path": ["reports"]}],
        }
        with patch("collect.git", return_value="merged"):
            receipts, _, _, reports = history_signals(api, instant(at))
        self.assertEqual([receipt["line"] for receipt in receipts], ["Website"])
        self.assertIsNone(reports)
        api.request.assert_called_once()

    def test_clipboard_keeps_only_observed_bench_times(self):
        before = "2026-11-19T22:00:00Z"
        now = "2026-11-19T22:05:00Z"
        bench = {"number": 13069, "line": "Website", "station": "Write"}
        observed = {"generated_at": before, "changes": [bench]}
        floor = {
            "generated_at": now,
            "changes": [
                {**bench, "station": "Live"},
                {**bench, "line": "Apps", "station": "Live"},
            ],
        }
        add_signs(floor, {}, observed)
        self.assertEqual(floor["changes"][0]["bench_seen_at"], before)
        self.assertNotIn("bench_seen_at", floor["changes"][1])

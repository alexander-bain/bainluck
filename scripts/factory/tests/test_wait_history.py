from pathlib import Path
import sys
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from model import instant
from wait_history import read_test_wait


REPO = "example/factory"
NOW = instant("2026-12-03T02:00:00Z")
ENDPOINT = f"repos/{REPO}/actions/workflows/ci.yml/runs"


def passing_run(number, created, finished, **overrides):
    return {
        "id": number,
        "event": "pull_request",
        "status": "completed",
        "conclusion": "success",
        "created_at": created,
        "updated_at": finished,
        **overrides,
    }


class HistoryAPI:
    def __init__(self, runs, partial=False):
        self.runs = runs
        self.partial = partial
        self.calls = []

    def request(self, url, timeout):
        request = urlsplit(url)
        assert request.path == ENDPOINT
        query = {name: values[0] for name, values in parse_qs(request.query).items()}
        assert query["event"] == "pull_request" and query["status"] == "success"
        self.calls.append(query)
        start, end = query["created"].split("..")
        rows = [
            row
            for row in self.runs
            if row["event"] == query["event"]
            and row["conclusion"] == query["status"]
            and start <= row["created_at"] <= end
        ]
        page_size = int(query["per_page"])
        offset = (int(query["page"]) - 1) * page_size
        count = min(len(rows), 1000) + int(self.partial)
        return {
            "total_count": count,
            "workflow_runs": rows[offset : offset + page_size],
        }


def test_eight_pacific_days_use_passing_pr_runs_and_keep_recent_history():
    api = HistoryAPI(
        [
            passing_run(1, "2026-12-02T08:30:00Z", "2026-12-02T08:51:00Z"),
            passing_run(2, "2026-12-02T09:00:00Z", "2026-12-02T09:29:00Z"),
            passing_run(3, "2026-12-02T07:58:00Z", "2026-12-02T08:06:00Z"),
            passing_run(
                4, "2026-12-02T09:00:00Z", "2026-12-02T09:50:00Z", event="push"
            ),
            passing_run(
                5, "2026-12-02T09:00:00Z", "2026-12-02T09:51:00Z", conclusion="failure"
            ),
            passing_run(6, "2026-12-02T09:00:00Z", "2026-12-03T02:01:00Z"),
        ]
    )

    rows, cache = read_test_wait(api, REPO, NOW)
    assert rows[:2] == [
        {"day": "2026-12-02", "runs": 2, "median_minutes": 25},
        {"day": "2026-12-01", "runs": 1, "median_minutes": 8},
    ]
    assert rows[-1] == {"day": "2026-11-25", "runs": 0, "median_minutes": None}
    assert len(rows) == len(api.calls) == 8
    api.calls.clear()
    repeated, _ = read_test_wait(api, REPO, instant("2026-12-03T02:05:00Z"), cache)
    assert len(api.calls) == 1
    assert repeated[0] == {"day": "2026-12-02", "runs": 3, "median_minutes": 29}
    assert repeated[1:] == rows[1:]


def test_busy_day_splits_at_the_search_limit_and_reads_every_page():
    api = HistoryAPI(
        [
            *(
                passing_run(i, "2026-12-02T08:00:00Z", "2026-12-02T08:01:00Z")
                for i in range(500)
            ),
            *(
                passing_run(i, "2026-12-03T00:00:00Z", "2026-12-03T00:03:00Z")
                for i in range(500, 1001)
            ),
        ]
    )

    rows, _ = read_test_wait(api, REPO, NOW)
    assert rows[0] == {"day": "2026-12-02", "runs": 1001, "median_minutes": 3}
    assert any(call["page"] == "6" for call in api.calls)


def test_partial_read_logs_the_error_and_retains_a_previously_measured_day(capsys):
    api = HistoryAPI([passing_run(1, "2026-12-02T08:30:00Z", "2026-12-02T08:31:30Z")])
    _, cache = read_test_wait(api, REPO, NOW)
    api.partial = True

    rows, _ = read_test_wait(api, REPO, instant("2026-12-03T02:05:00Z"), cache)
    assert rows[0] == {
        "day": "2026-12-02",
        "runs": 1,
        "median_minutes": 2,
        "last_known": True,
    }
    assert capsys.readouterr().err.splitlines() == [
        "Factory could not read test waits for 2026-12-02 (ValueError)",
    ]

    unknown, _ = read_test_wait(api, REPO, NOW, {"2026-12-02": {"read_at": "bad data"}})
    assert unknown[0] == {"day": "2026-12-02", "runs": None, "median_minutes": None}


def test_a_network_outage_does_not_retry_for_each_missing_day():
    api = Mock()
    api.request.side_effect = TimeoutError
    rows, cache = read_test_wait(api, REPO, NOW)
    assert api.request.call_count == 1
    assert len(rows) == 8 and all(row["runs"] is None for row in rows)
    assert cache == {}


def test_the_fall_clock_change_uses_the_whole_pacific_day():
    api = HistoryAPI([])
    read_test_wait(api, REPO, instant("2026-11-02T16:00:00Z"))
    assert api.calls[1]["created"] == "2026-11-01T07:00:00Z..2026-11-02T07:59:59Z"

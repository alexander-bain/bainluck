"""The budget and worker halves of ``/api/admin/dashboard`` when part of them is missing.

Both come from Redis. A failed read used to come out as good news: a job whose record could
not be read had no ``health``, so nothing was wrong with it, and a budget with no count of
what was used was projected from zero.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from app.utils.admin_dashboard import build_quota_section, build_worker_section

NOW = datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc)
GOOD = {"task": "poll_kalshi", "health": "healthy"}
BAD = {"task": "poll_odds", "health": "critical", "consecutive_failures": "4"}
SHAKY = {"task": "poll_odds", "health": "degraded", "incompletes_24h": 2}
UNREAD = {"task": "poll_polymarket", "status": "error", "error": "refused"}
IDLE = {"task": "poll_futures", "health": "no_data"}
LISTING = {"status": "error", "error": "refused"}


def redis_with(check_in):
    client = MagicMock()
    if check_in == "unreadable":
        client.get.side_effect = ConnectionError("refused")
    elif check_in is None:
        client.get.return_value = None
    else:
        client.get.return_value = (
            (NOW - timedelta(seconds=check_in)).isoformat().encode()
        )
    return client


STATES = [
    # check-in, jobs, overall
    (30, [GOOD], "healthy"),
    (30, [GOOD, SHAKY], "degraded"),
    (30, [GOOD, BAD], "critical"),
    (30, [], "no_data"),
    (30, [IDLE, {**IDLE, "task": "b"}], "no_data"),
    (30, [IDLE, {**IDLE, "health": "retired"}], "no_data"),
    (30, [IDLE, GOOD], "healthy"),
    (30, [IDLE, UNREAD], "unknown"),
    (30, [GOOD, UNREAD], "unknown"),
    (30, [LISTING], "unknown"),
    (30, [BAD, UNREAD], "critical"),
    (30, [SHAKY, UNREAD], "degraded"),
    (600, [GOOD], "worker_down"),
    (None, [GOOD], "worker_down"),
    (None, [LISTING], "worker_down"),
    ("unreadable", [GOOD], "unknown"),
    ("unreadable", [BAD], "critical"),
    ("unreadable", [LISTING], "unknown"),
]


@pytest.mark.parametrize("check_in, jobs, overall", STATES)
def test_overall_is_healthy_only_when_everything_was_read(check_in, jobs, overall):
    with patch(
        "app.tasks.redis_state.get_redis_client", return_value=redis_with(check_in)
    ), patch("app.tasks.redis_state.get_all_task_metrics", return_value=jobs):
        section = build_worker_section(NOW)
    assert section["overall_health"] == overall
    missing = [job for job in jobs if job.get("status") == "error"]
    assert section["unread_count"] == len(missing)
    assert bool(section["unread_words"]) == bool(missing)
    assert "refused" not in json.dumps({**section, "tasks": []})


@pytest.mark.parametrize("check_in, jobs, overall", STATES)
async def test_the_jobs_dashboard_gives_the_same_verdict(
    client, monkeypatch, check_in, jobs, overall
):
    monkeypatch.setenv("ADMIN_TOKEN", "right-token")
    live = redis_with(check_in)
    if isinstance(check_in, int):
        at = datetime.now(timezone.utc) - timedelta(seconds=check_in)
        live.get.return_value = at.isoformat().encode()
    with patch("app.tasks.redis_state.get_redis_client", return_value=live), patch(
        "app.tasks.redis_state.get_all_task_metrics", return_value=jobs
    ):
        response = await client.get(
            "/api/admin/celery/dashboard",
            headers={"Authorization": "Bearer right-token"},
        )
    assert response.status_code == 200
    assert response.json()["overall_health"] == overall


@pytest.mark.parametrize(
    "current", [{"status": "no_data"}, {"status": "error"}, {"status": "unknown"}]
)
def test_no_count_of_what_is_used_gives_no_projection(current):
    with patch("app.tasks.redis_state.get_odds_api_quota", return_value=current), patch(
        "app.tasks.redis_state.get_odds_api_quota_history", return_value=[]
    ), patch(
        "app.tasks.redis_state.get_odds_api_task_breakdown", return_value=[]
    ), patch(
        "app.tasks.redis_state.get_odds_api_sport_breakdown", return_value=[]
    ):
        section = build_quota_section(NOW)
    assert section["current"] == current
    assert section["budget"]["projected_eom"] is None
    assert section["budget"]["projected_surplus"] is None
    assert section["budget"]["total"] > 0


def test_a_known_count_is_projected_as_before():
    with patch(
        "app.tasks.redis_state.get_odds_api_quota",
        return_value={"used": 0, "pct_used": 0.0},
    ), patch(
        "app.tasks.redis_state.get_odds_api_quota_history", return_value=[]
    ), patch(
        "app.tasks.redis_state.get_odds_api_task_breakdown", return_value=[]
    ), patch(
        "app.tasks.redis_state.get_odds_api_sport_breakdown", return_value=[]
    ):
        budget = build_quota_section(NOW)["budget"]
    # A month in which nothing was used yet is a count of zero, which is not a missing one.
    assert budget["projected_eom"] == 0
    assert budget["projected_surplus"] == budget["total"]

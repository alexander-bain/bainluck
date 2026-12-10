"""Christmas game previews. The saved readings retain their original times."""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException

from app.utils import container_machinery as machinery
from app.utils.roundup_containers import RoundupRefusal, serve_roundup
from tests.winter_game_support import (
    NBA,
    NFL,
    check_surfaces,
    definition,
    freeze,
    snapshot,
)

FIXTURE = Path(__file__).with_name("fixtures") / "winter_scheduled_games.json"
DEC_9 = datetime(2026, 12, 9, 23, tzinfo=timezone.utc)


def _games(sport: str) -> list[dict[str, Any]]:
    saved = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return sorted(
        (
            item["game"]
            for item in saved["game_details"].values()
            if item["game"]["sport"] == sport
        ),
        key=lambda game: game["commence_time"],
    )


def _refresh_for_test(games: list[dict[str, Any]]) -> None:
    for game in games:
        game["hero_probability_observed_at"] = DEC_9.isoformat()


@pytest.mark.parametrize(
    ("group", "sport", "count", "stale_count"),
    [
        ("nba-christmas-2026", NBA, 5, 5),
        ("nfl-christmas-2026", NFL, 3, 2),
    ],
)
async def test_christmas_previews_require_the_whole_schedule(
    group, sport, count, stale_count, monkeypatch
):
    freeze(monkeypatch, DEC_9)
    defn = definition(group)
    slug = defn["slug"]
    games = _games(sport)
    _, schedule_ids = machinery._SCHEDULE_GROUPS[group]
    assert len(schedule_ids) == count
    assert set(schedule_ids) == {game["espn_id"] for game in games}
    assert (
        sum(
            not machinery._current_member_stamp(
                game["hero_probability_observed_at"], DEC_9
            )
            for game in games
        )
        == stale_count
    )
    assert isinstance(
        await machinery.produce_container_machinery(snapshot(games), defn, now=DEC_9),
        RoundupRefusal,
    )

    _refresh_for_test(games)
    db = snapshot(list(reversed(games)))
    built = await machinery.produce_container_machinery(db, defn, now=DEC_9)
    feed = check_surfaces(defn, built, [game["id"] for game in games])
    assert feed["data"]["roundup"]["machinery_card"]["stage"] == "preview"
    preview = await machinery.serve_machinery_candidate_preview(slug, db, now=DEC_9)
    assert preview is not None
    assert preview["status"] == "ok"
    assert preview["container"]["member_count"] == count

    # A complete preview still cannot be read by slug or enter the public feed.
    monkeypatch.setattr(machinery, "container_machinery_enabled", lambda: True)
    assert slug not in machinery.register_machinery_slice1_candidates()
    with pytest.raises(HTTPException) as error:
        await serve_roundup(slug, db, now=DEC_9)
    assert error.value.status_code == 404


@pytest.mark.parametrize(
    "fault",
    ["missing_game", "wrong_day", "unknown_start", "missing_team", "repeated_team"],
)
async def test_christmas_preview_refuses_an_incomplete_schedule(fault, monkeypatch):
    freeze(monkeypatch, DEC_9)
    defn = definition("nfl-christmas-2026")
    games = _games(NFL)
    _refresh_for_test(games)
    match fault:
        case "missing_game":
            games.pop()
        case "wrong_day":
            games[0]["commence_time"] = "2026-12-26T20:00:00+00:00"
        case "unknown_start":
            games[0]["start_is_tbd"] = True
        case "missing_team":
            games[0]["home_team_id"] = None
        case "repeated_team":
            games[1]["home_team_id"] = games[0]["home_team_id"]

    result = await machinery.produce_container_machinery(
        snapshot(games), defn, now=DEC_9
    )
    assert isinstance(result, RoundupRefusal)
    assert result.reasons == (
        ("container_machinery", "incomplete_schedule:christmas_games"),
    )

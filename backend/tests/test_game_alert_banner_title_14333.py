"""Exercise the same title budget through both alert delivery paths (#14333)."""

import gzip
import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest

from app.routes import events
from app.services.game_alerts_dispatch import _deliver_for_targets, build_game_alert_payload
from app.utils.activitykit_projection import project_activitykit_snapshot
from app.utils.activitykit_start_payload import build_activitykit_start
from app.utils.game_alert_title import (
    BANNER_TITLE_MAX_WIDTH,
    alert_team_locations,
    banner_title_width,
    build_game_alert_title,
)
from app.utils.sport_keys import SPORT_LEAGUE_MAP
from tests.test_game_alerts_13081 import NOW, _event_detail

_DEVICE = UUID(int=1)
_CORPUS = (
    Path(__file__).parent / "fixtures" / "authority_team_name_corpus_20260903.json.gz"
)
with gzip.open(_CORPUS, "rt") as corpus:
    _NAMES = json.load(corpus)

# Leagues outside the held name corpus and the alternate ESPN keys for one tour.
_NAMES.update(
    {
        "americanfootball_ncaaf_fcs": _NAMES["americanfootball_ncaaf"],
        "aussierules_other": _NAMES["aussierules_afl"],
        "golf_pga": ["Christiaan Bezuidenhout", "Thorbjørn Olesen"],
        "golf_lpga": ["Pajaree Anannarukarn", "Pornanong Phatlum"],
        "mma_ufc": _NAMES["mma_mixed_martial_arts"],
        "soccer_england_league2": ["Milton Keynes Dons", "Cheltenham Town"],
        "soccer_mexico_ligamx": ["Atlético de San Luis", "Deportivo Toluca"],
        "soccer_uefa_nations_league": ["Bosnia and Herzegovina", "North Macedonia"],
    }
)


def _longest_names(sport: str) -> tuple[str, str]:
    names = (
        name
        for name in _NAMES[sport]
        if not name.startswith(("What will ", "At least "))
    )
    first, second = sorted(names, key=len, reverse=True)[:2]
    return first, second


@pytest.mark.parametrize("sport", sorted(_NAMES.keys() | SPORT_LEAGUE_MAP.keys()))
@pytest.mark.parametrize("kind", ("start", "close_late", "final"))
def test_long_held_names_still_get_alerts(sport, kind):
    away, home = _longest_names(sport)
    away_score, home_score = (3, 2) if sport.startswith("tennis_") else (188, 180)
    detail = _event_detail(
        sport=sport,
        status="completed" if kind == "final" else "live",
        period={"start": None, "close_late": "OT", "final": "Final"}[kind],
        away_team=away,
        home_team=home,
        away_score=away_score,
        home_score=home_score,
        commence_time=NOW - timedelta(minutes=5 if kind == "start" else 120),
        completed_at=NOW - timedelta(minutes=2),
        result="away" if kind == "final" else None,
    )
    if sport.startswith("soccer_"):
        detail.update(
            hero_probability=0.5,
            hero_probability_away=0.3,
            hero_probability_draw=0.2,
            current_odds={
                "home_probability": 0.5,
                "away_probability": 0.3,
                "draw_probability": 0.2,
            },
        )
        if kind == "close_late":
            detail["espn"] = {"period": "2nd Half", "clock": "78'"}
    push = build_game_alert_payload(
        detail, trigger_kind=kind, device_id=_DEVICE, now=NOW
    )
    assert push is not None
    if banner_title_width(push.title) > BANNER_TITLE_MAX_WIDTH:
        prefix = "Final: " if kind == "final" else ""
        between = " at " if kind == "start" else f" {away_score}–{home_score} "
        assert push.title == f"{prefix}{away}{between}{home}"
    if kind == "start":
        first, second = push.title.split(" at ")
        activity = build_activitykit_start(
            project_activitykit_snapshot(detail), sent_at=NOW
        )
        assert json.loads(activity.body)["aps"]["alert"] == {
            "title": push.title,
            "body": push.body,
        }
    else:
        assert push.title.startswith("Final: ") == (kind == "final")
        first, second = push.title.removeprefix("Final: ").split(
            f" {away_score}–{home_score} "
        )
    assert first.strip() and second.strip() and first.casefold() != second.casefold()
    assert "…" not in push.title


@pytest.mark.parametrize(
    ("kind", "period", "away_score", "home_score", "title", "body"),
    [
        (
            "start",
            "1st Half",
            0,
            0,
            "YSU at CLE",
            "Starting now · Youngstown St Penguins 52%",
        ),
        (
            "close_late",
            "2nd Half",
            76,
            75,
            "YSU 76–75 CLE",
            "Close late (2nd Half) · Youngstown St Penguins 52%",
        ),
        (
            "final",
            "Final",
            84,
            77,
            "Final: YSU 84–77 CLE",
            "Youngstown St Penguins won",
        ),
    ],
)
def test_fables_college_specimen(kind, period, away_score, home_score, title, body):
    detail = _event_detail(
        sport="basketball_ncaab",
        status="completed" if kind == "final" else "live",
        period=period,
        away_team="Youngstown St Penguins",
        home_team="Cleveland St Vikings",
        away_score=away_score,
        home_score=home_score,
        home_prob=0.48,
        away_prob=0.52,
        commence_time=NOW - timedelta(minutes=5),
        completed_at=NOW - timedelta(minutes=2),
        result="away" if kind == "final" else None,
    )
    detail.update(
        home_team_data={"abbreviation": "CLE", "location": "Cleveland State"},
        away_team_data={"abbreviation": "YSU", "location": "Youngstown State"},
    )
    push = build_game_alert_payload(
        detail, trigger_kind=kind, device_id=_DEVICE, now=NOW
    )
    assert push is not None
    assert (push.title, push.body) == (title, body)
    if kind == "start":
        activity = build_activitykit_start(
            project_activitykit_snapshot(detail),
            sent_at=NOW,
            locations=alert_team_locations(detail),
        )
        assert json.loads(activity.body)["aps"]["alert"] == {
            "title": title,
            "body": body,
        }


@pytest.mark.parametrize(
    (
        "home_team",
        "home_location",
        "home_code",
        "away_team",
        "away_location",
        "away_code",
        "title",
    ),
    [
        (
            "Boston Celtics",
            "Boston",
            "BOS",
            "Miami Heat",
            "Miami",
            "MIA",
            "Final: Boston 110–98 Miami",
        ),
        (
            "Los Angeles Lakers",
            "Los Angeles",
            "LAL",
            "Los Angeles Clippers",
            "Los Angeles",
            "LAC",
            "Final: LAL 110–98 LAC",
        ),
        (
            "Boston Celtics",
            "Boston",
            "BOS",
            "Chicago Bulls",
            "New York",
            "CHI",
            "Final: BOS 110–98 CHI",
        ),
    ],
)
def test_final_keeps_the_winner_first_and_uses_distinct_verified_labels(
    home_team, home_location, home_code, away_team, away_location, away_code, title
):
    detail = _event_detail(
        status="completed",
        completed_at=NOW - timedelta(minutes=2),
        home_team=home_team,
        away_team=away_team,
        home_score=110,
        away_score=98,
        result="home",
    )
    detail.update(
        home_team_data={"abbreviation": home_code, "location": home_location},
        away_team_data={"abbreviation": away_code, "location": away_location},
    )
    push = build_game_alert_payload(
        detail, trigger_kind="final", device_id=_DEVICE, now=NOW
    )
    assert push is not None
    assert push.title == title
    assert push.body == f"{home_team} won"


def test_wide_letters_use_the_measured_width_even_for_a_short_title():
    detail = _event_detail(
        status="completed",
        completed_at=NOW - timedelta(minutes=2),
        home_team="MMMMMM",
        away_team="WWWWWW",
        home_score=188,
        away_score=180,
        result="home",
    )
    detail.update(
        home_team_data={"abbreviation": "M", "location": "MMMMMM"},
        away_team_data={"abbreviation": "W", "location": "WWWWWW"},
    )
    push = build_game_alert_payload(
        detail, trigger_kind="final", device_id=_DEVICE, now=NOW
    )
    assert push is not None
    assert push.title == "Final: M 188–180 W"
    assert banner_title_width("Final: MMMMMM 188–180 WWWWWW") > BANNER_TITLE_MAX_WIDTH


async def test_only_alert_reads_get_locations_from_canonical_team_ids(monkeypatch):
    def detail():
        return {
            "away_team_data": {"team_id": 71, "abbreviation": "CLE"},
            "home_team_data": {"team_id": 72, "abbreviation": "BOS"},
        }

    async def get_event(*args, **kwargs):
        return detail()

    monkeypatch.setattr(events, "get_event", get_event)
    db = SimpleNamespace(
        execute=AsyncMock(
            return_value=Mock(all=lambda: [(72, "Boston"), (71, "Cleveland")])
        )
    )
    assert await events.build_event_detail_uncoalesced(db, 1) == detail()
    db.execute.assert_not_awaited()
    result = await events.build_event_detail_uncoalesced(
        db, 1, include_alert_locations=True
    )
    assert alert_team_locations(result) == ("Cleveland", "Boston")
    db.execute.assert_awaited_once()
    statement = db.execute.await_args.args[0].compile()
    assert list(statement.params.values()) == [[71, 72]]


def _fables_games():
    path = Path(__file__).parent / "fixtures" / "game_alert_titles_20261202.json"
    return json.loads(path.read_text())


@pytest.mark.parametrize(
    ("sport", "home", "away", "home_code", "away_code"),
    _fables_games(),
)
def test_fables_slate_uses_two_labels_from_the_same_source(
    sport, home, away, home_code, away_code
):
    score = " 118–115 " if sport.startswith("basketball_") else " 2–1 "
    detail = _event_detail(sport=sport, home_team=home, away_team=away)
    detail.update(
        home_team_data={"abbreviation": home_code},
        away_team_data={"abbreviation": away_code},
    )
    snapshot = project_activitykit_snapshot(detail)
    original = f"Final: {home}{score}{away}"
    title = build_game_alert_title(
        snapshot, between=score, prefix="Final: ", home_first=True
    )
    if banner_title_width(original) <= BANNER_TITLE_MAX_WIDTH:
        assert title == original
    elif home_code and away_code and home_code.casefold() != away_code.casefold():
        coded_title = f"Final: {home_code}{score}{away_code}"
        assert title == (
            coded_title if banner_title_width(coded_title) <= BANNER_TITLE_MAX_WIDTH else original
        )
    else:
        assert title == original


def test_missing_short_label_keeps_delivery_with_the_original_title():
    away = "Cultural Leonesa"
    home = "Club Deportivo Castellón"
    detail = _event_detail(
        sport="soccer_spain_copa_del_rey",
        away_team=away,
        home_team=home,
        commence_time=NOW - timedelta(minutes=5),
        period="1st Half",
        status="live",
    )
    push = build_game_alert_payload(detail, trigger_kind="start", device_id=_DEVICE, now=NOW)
    assert push is not None
    assert push.title == f"{away} at {home}"
    activity = build_activitykit_start(project_activitykit_snapshot(detail), sent_at=NOW)
    assert activity.title_not_fitted
    assert json.loads(activity.body)["aps"]["alert"] == {
        "title": push.title,
        "body": push.body,
    }


def test_matching_registered_codes_keep_the_original_title():
    away = "Cultural Leonesa"
    home = "Club Deportivo Castellón"
    detail = _event_detail(
        sport="soccer_spain_copa_del_rey", away_team=away, home_team=home
    )
    detail.update(
        away_team_data={"abbreviation": "CL"},
        home_team_data={"abbreviation": "cl"},
    )
    snapshot = project_activitykit_snapshot(detail)
    original = f"{away} at {home}"

    assert banner_title_width(original) > BANNER_TITLE_MAX_WIDTH
    assert banner_title_width("CL at cl") <= BANNER_TITLE_MAX_WIDTH
    assert build_game_alert_title(snapshot, between=" at ") == original


def test_full_names_win_when_both_fit():
    detail = _event_detail(sport="soccer_epl", home_team="Aston Villa", away_team="Everton")
    detail.update(
        home_team_data={"abbreviation": "AVL"},
        away_team_data={"abbreviation": "EVE"},
    )
    snapshot = project_activitykit_snapshot(detail)
    assert build_game_alert_title(
        snapshot, between=" 2–1 ", prefix="Final: ", home_first=True,
        locations=("Everton", "Aston"),
    ) == "Final: Aston Villa 2–1 Everton"


async def test_dispatch_counts_an_unfitted_title_and_still_sends_it():
    home, away = "Cultural Leonesa", "Club Deportivo Castellón"
    detail = _event_detail(
        sport="soccer_spain_copa_del_rey",
        status="completed",
        completed_at=NOW - timedelta(minutes=2),
        home_team=home,
        away_team=away,
        home_score=2,
        away_score=1,
        result="home",
    )
    transport = SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(outcome="accepted")))
    counts = {
        "attempted": 0, "title_not_fitted": 0, "accepted": 0, "final_accepted": 0, "failed": 0,
    }

    await _deliver_for_targets(
        sessions=None,
        transports=SimpleNamespace(for_env=lambda _: transport),
        provider_token=AsyncMock(return_value="local-test"),
        dedup=SimpleNamespace(claim=AsyncMock(return_value=True)),
        detail=detail,
        event_id=detail["id"],
        trigger_kind="final",
        targets=[SimpleNamespace(device_id=_DEVICE, apns_env="sandbox", token="test", topic="test")],
        clock=NOW,
        counters=counts,
    )

    sent = transport.send.await_args.args[0]
    assert sent.title == f"Final: {home} 2–1 {away}"
    assert sent.body == f"{home} won"
    assert counts["attempted"] == counts["title_not_fitted"] == counts["accepted"] == 1

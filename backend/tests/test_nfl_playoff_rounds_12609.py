"""#12609: each NFL playoff round is a week of its own, read from the schedule's own words.

The schedule names the rounds ("Wild Card") instead of numbering them, and lists
every earlier round again under each later one. The bracket used here is the real
capture (`statpal_nfl_post_season_placeholders_20260909.json`: 13 slots, listed 53
times) with made-up clubs written into its slots.
"""

import copy
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.services.statpal_api import StatPalAPIService
from app.tasks.container_assembly import _nfl_week_window_bounds, nfl_weeks_in_window
from app.tasks.container_nfl_assembly import NflWeekHarvest
from app.utils.container_nfl import (
    EXCLUDED_CONFLICTING_IDENTITY,
    EXCLUDED_PLACEHOLDER,
    EventRow,
    NflWeek,
    playoff_games_once,
    resolve_week_members,
    select_week_contests,
)
from app.utils.container_nfl_publication import harvest_refusal
from app.utils.container_presentation import edition_for_slug, nfl_week_title
from app.utils.nfl_week_identity import (
    POSTSEASON_ROUNDS,
    STAGE_POSTSEASON,
    parse_nfl_week_slug,
    parse_round_identity,
)

FIXTURES = Path(__file__).parent / "fixtures"
SEASON = json.loads(
    (FIXTURES / "statpal_nfl_season_schedule_20260903.json").read_text()
)
BRACKET = json.loads(
    (FIXTURES / "statpal_nfl_post_season_placeholders_20260909.json").read_text()
)
GAMES_IN_ROUND = {
    "Wild Card": 6,
    "Divisional Round": 4,
    "Conference Championships": 2,
    "Super Bowl": 1,
}


#: The round each of the bracket's 13 slots is played in, in schedule order.
ROUND_OF_SLOT = [name for name, games in GAMES_IN_ROUND.items() for _ in range(games)]


def _schedule(named_rounds, *, leave_out=0, one_id_per_day=False):
    """The season with clubs in the slots of ``named_rounds``, as the site reads it.

    ``leave_out`` slots of the last named round stay without clubs.
    """
    bracket = copy.deepcopy(BRACKET)
    open_slots = [i for i, name in enumerate(ROUND_OF_SLOT) if name not in named_rounds]
    if leave_out:
        open_slots += [
            i for i, name in enumerate(ROUND_OF_SLOT) if name == named_rounds[-1]
        ][-leave_out:]
    for week in bracket["scores"]["tournament"]["stage"][0]["week"]:
        days = [
            d["match"] if isinstance(d["match"], list) else [d["match"]]
            for d in week["matches"]
        ]
        for slot, game in enumerate(game for day in days for game in day):
            if slot in open_slots:
                continue
            if not one_id_per_day:
                game["contestid"] = f"29{slot:04d}"
            game["home"].update(id=f"h{slot}", name=f"Home Club {slot}")
            game["away"].update(id=f"a{slot}", name=f"Away Club {slot}")
            game.update(
                datetime_utc=game["datetime_utc"].replace(" 00:00", " 21:30"),
                time="4:30 PM",
            )
    service = StatPalAPIService()
    return service._parse_nfl_season_schedule(
        SEASON
    ) + service._parse_nfl_season_schedule(bracket)


def _round(name):
    return NflWeek(
        season=2026, week=POSTSEASON_ROUNDS.index(name) + 1, stage=STAGE_POSTSEASON
    )


def _refusal(fixtures, target):
    selection = select_week_contests(fixtures, target)
    rows = [
        EventRow(i, c.contest_id, "scheduled", c.kickoff, c.teams[1], c.teams[0])
        for i, c in enumerate(selection.contests, 1)
    ]
    harvest = NflWeekHarvest(
        selection=selection,
        members=resolve_week_members(selection, rows, []),
        markets_truncated=False,
        unidentified_in_span=[],
    )
    return harvest_refusal(harvest, target, fixtures, unidentified_limit=200)


@pytest.mark.parametrize(
    "name, slug, title",
    [
        ("Wild Card", "nfl-2026-postseason-week-1", "NFL 2026 · Wild Card"),
        (
            "Divisional Round",
            "nfl-2026-postseason-week-2",
            "NFL 2026 · Divisional Round",
        ),
        (
            "Conference Championships",
            "nfl-2026-postseason-week-3",
            "NFL 2026 · Conference Championships",
        ),
        ("Super Bowl", "nfl-2026-postseason-week-5", "NFL 2026 · Super Bowl"),
    ],
)
def test_a_round_has_a_name_for_the_reader_and_a_slug_both_apps_accept(
    name, slug, title
):
    assert parse_round_identity(f"Post Season / {name}") == (
        "Post Season",
        _round(name).week,
    )
    week = parse_nfl_week_slug(slug)
    assert week == _round(name)
    assert week.display_name == title
    assert edition_for_slug(slug) == {
        "kind": "nfl_week",
        "league": "nfl",
        "season": 2026,
        "stage": "Post Season",
        "week": week.week,
    }


@pytest.mark.parametrize(
    "label",
    ["Post Season / Wildcard", "Post Season / Finals", "Regular Season / Wild Card"],
)
def test_a_name_the_schedule_does_not_use_is_no_round(label):
    assert parse_round_identity(label) is None


def test_the_title_says_when_the_round_is_played():
    games = select_week_contests(_schedule(["Wild Card"]), _round("Wild Card")).contests
    kickoffs = [game.kickoff.isoformat() for game in games]
    title = nfl_week_title(
        _round("Wild Card").display_name, _round("Wild Card").slug, kickoffs
    )
    assert title == "NFL 2026 · Wild Card · Jan 16–18, 2027"


@pytest.mark.parametrize("name", list(GAMES_IN_ROUND))
def test_a_round_holds_its_own_games_and_no_earlier_rounds(name):
    rounds = list(GAMES_IN_ROUND)
    fixtures = _schedule(rounds[: rounds.index(name) + 1])
    selection = select_week_contests(fixtures, _round(name))
    assert len(selection.contests) == GAMES_IN_ROUND[name]
    assert {c.round_info for c in selection.contests} == {f"Post Season / {name}"}
    assert _refusal(fixtures, _round(name)) is None


def test_only_the_round_being_played_is_current():
    fixtures = playoff_games_once(_schedule(["Wild Card", "Divisional Round"]))

    def current(day):
        now = datetime(2027, 1, day, 12, tzinfo=timezone.utc)
        weeks, why = nfl_weeks_in_window(
            fixtures, 2026, now - timedelta(days=2), now + timedelta(days=9)
        )
        assert why is None
        return [w.display_name for w in weeks if w.stage == STAGE_POSTSEASON]

    assert current(13) == ["NFL 2026 · Wild Card"]
    assert current(22) == ["NFL 2026 · Divisional Round"]
    first, last = _nfl_week_window_bounds(fixtures, _round("Divisional Round"))
    assert (first.day, last.day) == (23, 24)


def test_a_round_with_a_slot_still_open_is_held_back():
    """Also when the open slot carries the id of a named game: one id per day is what the capture has."""
    for one_id_per_day in (False, True):
        fixtures = _schedule(["Wild Card"], leave_out=1, one_id_per_day=one_id_per_day)
        assert select_week_contests(fixtures, _round("Wild Card")).excluded[
            EXCLUDED_PLACEHOLDER
        ]
        assert _refusal(fixtures, _round("Wild Card")) is not None


def test_one_id_for_two_different_games_is_held_back_not_half_shown():
    fixtures = _schedule(["Wild Card"], one_id_per_day=True)
    selection = select_week_contests(fixtures, _round("Wild Card"))
    assert (
        len(selection.excluded[EXCLUDED_CONFLICTING_IDENTITY]) == 2
    )  # Saturday's two, Sunday's three
    assert (
        _refusal(fixtures, _round("Wild Card"))
        == "week_contest_with_conflicting_identity"
    )


def test_a_game_under_two_regular_season_weeks_still_has_no_single_week():
    fixtures = _schedule([])
    game = next(f for f in fixtures if f.round_info == "Regular Season / Week 1")
    moved = replace(game, round_info="Regular Season / Week 2")
    assert len(playoff_games_once([game, moved])) == 2
    selection = select_week_contests([*fixtures, moved], NflWeek(2026, 1))
    assert game.fixture_id in selection.withheld

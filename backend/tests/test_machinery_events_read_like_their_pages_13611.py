"""#13611: grouped Discover containers build event cards from the shared game read.

The full comparison with the event page runs on Postgres, in
`tests/integration/test_unified_game_chance_parity_13508_pg.py`. This file holds what needs
no database. Every team, id and number is made up.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils import container_machinery as cm
from app.utils import unified_game_read as ugr
from app.utils.source_mark import no_source_mark

NOW = datetime(2020, 1, 15, 18, 0, tzinfo=timezone.utc)
SPORT = "made_up_league"


def _game(event_id: int, *, espn_id: str | None = None, status: str = "scheduled"):
    return SimpleNamespace(
        id=event_id,
        espn_id=espn_id,
        sport=SimpleNamespace(key=SPORT, name="Made-Up League"),
        home_team=None,
        away_team=None,
        home_team_name="Harbor Gulls",
        away_team_name="Velmont Kites",
        commence_time=NOW + timedelta(hours=3),
        status=status,
        home_score=None,
        away_score=None,
        win_probability_sources={},
    )


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows


def _chance(home: float | None, books: int = 0):
    away = None if home is None else round(1 - home, 6)
    return SimpleNamespace(
        home_probability=home,
        away_probability=away,
        draw_probability=None,
        home_rendered_percent=None if home is None else round(home * 100),
        away_rendered_percent=None if away is None else round(away * 100),
        draw_rendered_percent=None,
        source_mark=no_source_mark("no_probability"),
        away_source_mark=no_source_mark("no_probability"),
        effective_hero=SimpleNamespace(source="blend"),
        bookmaker_count=books,
    )


async def _events(monkeypatch, rows, reads, chances, query):
    """Run the real loader with the shared read answered by `reads` and `chances`."""
    asked = {}

    async def _shared_read(_db, events, **options):
        asked.update(options, ids=[event.id for event in events])
        return SimpleNamespace(
            events=[read.event for read in reads], by_id={r.event.id: r for r in reads}
        )

    monkeypatch.setattr(ugr, "load_unified_game_reads", _shared_read)
    monkeypatch.setattr(
        ugr, "resolve_unified_card_chance", lambda read, **_k: chances[read.event.id]
    )

    async def _execute(_statement):
        return _Rows(rows)

    snapshot = await cm._load_snapshot_from_db(
        SimpleNamespace(execute=_execute),
        {"rule": {"sections": [{"atom_query": {"kind": "events", **query}}]}},
        NOW,
    )
    return snapshot["events"], asked


def _read(event, *absorbed):
    return SimpleNamespace(event=event, blend_view=event, absorbed_rows=list(absorbed))


@pytest.mark.asyncio
async def test_cards_carry_the_shared_reads_number_marks_and_book_count(monkeypatch):
    game, unpriced = _game(1), _game(2, status="completed")
    events, asked = await _events(
        monkeypatch,
        [game, unpriced],
        [_read(game), _read(unpriced)],
        {1: _chance(0.62, books=5), 2: _chance(None)},
        {"sport_key": SPORT},
    )
    # The fold and the sportsbook read are both asked for, over every row of the window.
    assert asked["ids"] == [1, 2]
    assert asked["collapse_in_page"] and asked["include_same_league_external"]
    assert asked["include_odds"] is True
    # A game with no chance (finished, result not verified) is left out, not guessed at.
    (card,) = events
    assert (card["id"], card["hero_probability"], card["hero_probability_away"]) == (
        1,
        0.62,
        0.38,
    )
    assert card["current_odds"]["bookmaker_count"] == 5
    assert card["has_sportsbook"] is True
    assert card["member_page_numbers"] == {"away_pct": 38, "home_pct": 62}
    assert {"source_mark", "away_source_mark"} <= set(card)


@pytest.mark.asyncio
async def test_a_dated_schedule_still_finds_a_game_whose_twin_held_its_espn_id(
    monkeypatch,
):
    monkeypatch.setitem(cm._SCHEDULE_GROUPS, "made_up_day", (SPORT, frozenset({"900"})))
    twin, survivor = _game(1, espn_id="900"), _game(2)
    events, _asked = await _events(
        monkeypatch,
        [twin, survivor],
        [_read(survivor, twin)],
        {2: _chance(0.55)},
        {"schedule_group": "made_up_day"},
    )
    (card,) = events
    assert (card["id"], card["espn_id"]) == (2, "900")

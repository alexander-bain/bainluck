"""The private history file, and the state of every market at one instant in it.

Every name here is invented and every date is in the past. The stager and the replay both
stand on ``as_of``: a price, a listing or a result from after the instant would let a card
know the future, so each of them has a test of its own.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import selectinload

from app.models.models import Event, FuturesMarket, FuturesOddsSnapshot, FuturesOutcome, Sport
from app.utils.container_member_rendered_percent import load_board_member_rendered_percents
from app.utils.futures_liveness import VENUE_SETTLED_KEY, leg_is_graded
from app.utils.guess_movement_card_kinds import world_of
from scripts import movement_history as mh

AT = datetime(2025, 10, 1, 7, 0, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


def _s(at: datetime) -> int:
    return int(at.timestamp())


def _reading(at, p, *, spread=0.02):
    return [_s(at), p, round(p - spread / 2, 4), round(p + spread / 2, 4), p]


def _outcome(oid, name, readings, **fields):
    return {
        "id": oid,
        "external_id": f"LEG-{oid}",
        "name": name,
        "listed_at": (AT - 60 * DAY).isoformat(),
        "decided_at": None,
        "won": None,
        "readings": readings if isinstance(readings, dict) else {"kalshi": readings},
        "volume_24h": [],
        **fields,
    }


def _market(**fields):
    steady = [_reading(AT - h * HOUR, 0.20) for h in (30, 20, 10, 2)]
    return {
        "id": 1,
        "source": "kalshi",
        "external_id": "PELL-31",
        "name": "2026 Pell Cup Winner",
        "category": "sports",
        "topic": None,
        "league": None,
        "group_id": "kalshi:PELL-31",
        "group_type": "kalshi_event",
        "event_id": None,
        "mutually_exclusive": True,
        "created_at": (AT - 90 * DAY).isoformat(),
        "settled_at": None,
        "resolution_date": (AT + 60 * DAY).isoformat(),
        "volume": [[_s(AT - 10 * DAY), 4000], [_s(AT + DAY), 9000]],
        "outcomes": [
            _outcome(11, "Harbor Seals", steady),
            _outcome(
                12, "Bayview Owls", [_reading(AT - 2 * HOUR, 0.80), _reading(AT + 2 * HOUR, 0.60)]
            ),
        ],
        **fields,
    }


GAME = {
    "id": 7,
    "name": "Harbor Seals at Bayview Owls",
    "commence_time": AT.isoformat(),
    "completed_at": (AT + 3 * HOUR).isoformat(),
    "home_team": "Bayview Owls",
    "away_team": "Harbor Seals",
    "home_score": 2,
    "away_score": 5,
    "home_team_id": 31,
    "away_team_id": 32,
}


def _file(*markets, **fields):
    return {
        "schema": mh.SCHEMA,
        "origin": "synthetic",
        "exported_at": (AT + 30 * DAY).isoformat(),
        "markets": list(markets) or [_market()],
        "events": [],
        **fields,
    }


def _load(tmp_path: Path, body) -> mh.History:
    path = tmp_path / "history.json"
    path.write_text(body if isinstance(body, str) else json.dumps(body))
    return mh.load(path)


def _state(tmp_path, *markets, at=AT, **fields):
    return mh.as_of(_load(tmp_path, _file(*markets, **fields)), at)


# --- the reader refuses what it cannot be sure of --------------------------------------


def test_a_good_file_is_read(tmp_path):
    history = _load(tmp_path, _file())
    assert history.origin == "synthetic"
    assert [m.name for m in history.markets] == ["2026 Pell Cup Winner"]
    with pytest.raises(ValidationError, match="frozen"):  # many states are made from this one copy
        history.markets[0].name = "2025 Pell Cup Winner"


def _seals(body):
    return body["markets"][0]["outcomes"][0]


def _prices(body):
    return _seals(body)["readings"]["kalshi"]


@pytest.mark.parametrize(
    "change",
    [
        lambda f: f.update(schema="movement-history/v0"),
        lambda f: f.update(origin="somewhere"),
        lambda f: f.update(extra=1),
        lambda f: f.update(exported_at="2025-10-31T00:00:00"),  # no time zone
        lambda f: f["markets"][0].update(created_at="yesterday"),
        lambda f: f["markets"][0].update(unknown_column=3),
        lambda f: f["markets"].append(_market(outcomes=[])),  # another market under the same id
        lambda f: f["markets"].append(_market(id=2)),  # the same outcomes in another market
        lambda f: f["markets"][0]["outcomes"].append(_seals(f)),
        lambda f: f.update(events=[GAME, GAME]),
        lambda f: _prices(f).reverse(),
        lambda f: _prices(f).append(_prices(f)[-1]),  # one second twice
        lambda f: _prices(f).insert(0, [0, 0.2, 0.19, 0.21, 0.2]),
        lambda f: _prices(f).append([_s(AT + 60 * DAY), 0.2, 0.19, 0.21, 0.2]),
        lambda f: _prices(f).append([_s(AT), 1.2, 0.19, 0.21, 0.2]),
        lambda f: _prices(f).append([_s(AT), -0.2, 0.19, 0.21, 0.2]),
        lambda f: _prices(f).append([_s(AT), "0.2", 0.19, 0.21, 0.2]),
        lambda f: _prices(f).append([_s(AT), 0.2]),
        lambda f: _seals(f).update(won=True),  # won, and no time for it
        lambda f: _seals(f).update(decided_at=AT.isoformat()),  # decided, and nobody knows how
        lambda f: f["markets"][0].update(event_id=7),  # a game the file does not hold
        lambda f: f["markets"][0]["volume"].reverse(),
        lambda f: _seals(f).update(volume_24h=[[_s(AT), 5], [_s(AT - HOUR), 5]]),
        lambda f: _seals(f).update(volume_24h=[[_s(AT), -5]]),
    ],
    ids=str,
)
def test_a_file_with_one_thing_wrong_is_refused(tmp_path, change):
    body = json.loads(json.dumps(_file()))
    change(body)
    with pytest.raises(mh.BadHistory):
        _load(tmp_path, body)


@pytest.mark.parametrize(
    "of, column",
    [
        ("market", "created_at"),
        ("market", "settled_at"),
        ("market", "resolution_date"),
        ("outcome", "listed_at"),
        ("outcome", "decided_at"),
        ("game", "commence_time"),
        ("game", "completed_at"),
    ],
)
def test_a_time_needs_its_zone(tmp_path, of, column):
    market, game = _market(event_id=7), dict(GAME)
    market["outcomes"][0].update(won=True, decided_at=AT.isoformat())
    row = {"market": market, "outcome": market["outcomes"][0], "game": game}[of]
    row[column] = "2025-09-30T00:00:00Z"
    _load(tmp_path, _file(market, events=[game]))
    row[column] = "2025-09-30T00:00:00"
    with pytest.raises(mh.BadHistory):
        _load(tmp_path, _file(market, events=[game]))


@pytest.mark.parametrize(
    "text",
    [
        "",
        "[]",
        "{",
        '{"schema": 1, "schema": 2}',
        "[" * 100_000,
        json.dumps(_file(_market(metadata={"share": float("nan")}))),
        json.dumps(_file()).replace("4000", "1e999"),
    ],
    ids=[
        # fmt: off
        "empty", "a list", "cut off", "a key twice", "too deep", "not a number", "no end to it",
        # fmt: on
    ],
)
def test_text_that_is_not_one_clear_document_is_refused(tmp_path, text):
    with pytest.raises(mh.BadHistory):
        _load(tmp_path, text)


def test_a_file_that_cannot_be_read_is_refused(tmp_path):
    (tmp_path / "bytes.json").write_bytes(b"\xff")
    for name in ("bytes.json", "nowhere.json"):
        with pytest.raises(mh.BadHistory):
            mh.load(tmp_path / name)


def test_a_key_given_twice_deep_inside_is_refused(tmp_path):
    text = json.dumps(_file()).replace('"league": null', '"league": null, "league": "Pell Tour"')
    with pytest.raises(mh.BadHistory):
        _load(tmp_path, text)


# --- nothing from after the instant -----------------------------------------------------


def test_prices_stop_at_the_instant(tmp_path):
    (state,) = _state(tmp_path)
    assert max(r.captured_at for r in state.rows) <= AT
    owls = next(o for o in state.market.outcomes if o.name == "Bayview Owls")
    assert float(owls.current_probability) == 0.80
    assert owls.last_updated == AT - 2 * HOUR


def test_what_happened_at_the_instant_itself_is_known(tmp_path):
    now = AT.isoformat()
    seals = _outcome(
        11, "Harbor Seals", [[_s(AT), 1, 0.99, 1, 1]], listed_at=now, decided_at=now, won=True
    )
    market = _market(outcomes=[seals], created_at=now, settled_at=now, event_id=7)
    (state,) = _state(tmp_path, market, events=[GAME], exported_at=now)
    assert (state.market.status, state.market.settled_at) == ("resolved", AT)
    (outcome,) = state.market.outcomes
    assert (outcome.current_probability, outcome.last_updated, outcome.is_winner) == (1, AT, True)
    assert [row.captured_at for row in state.rows] == [AT]
    assert state.linked_event["status"] == "live"


def test_the_state_has_what_the_file_says_of_a_market(tmp_path):
    said = {
        "id": 3,
        "source": "datagolf",
        "external_id": "PELL-31",
        "name": "2026 Pell Cup Winner",
        "category": "golf",
        "group_id": "pell",
        "group_type": "tour",
        "event_id": 7,
        "mutually_exclusive": False,
        "market_type": "futures",
        "canonical_market_key": "pell-31",
    }
    seals = _outcome(
        11, "Harbor Seals", {"datagolf_model": [[_s(AT - HOUR), 0.2, 0.18, 0.23, 0.21]]}, team_id=32
    )
    unread = _outcome(12, "Bayview Owls", [])
    market = _market(
        **said, sport="golf", league="Pell Tour", topic="entertainment", outcomes=[seals, unread]
    )
    (state,) = _state(tmp_path, market, events=[GAME])
    assert {column: getattr(state.market, column) for column in said} == said
    assert (state.market.llm_sport_category, state.market.llm_league) == ("golf", "Pell Tour")
    assert world_of(state.market) == "screen"
    assert (state.market.resolution_date, state.market.created_at) == (AT + 60 * DAY, AT - 90 * DAY)
    first, second = state.market.outcomes
    assert (first.external_id, first.team_id) == ("LEG-11", 32)
    assert (first.current_yes_bid, first.current_yes_ask, first.last_updated) == (
        0.18,
        0.23,
        AT - HOUR,
    )
    assert second.last_updated == AT - 60 * DAY  # listed then, and not read since
    (row,) = state.rows
    assert (row.outcome_id, row.bookmaker, row.probability) == (11, "datagolf_model", 0.2)
    assert (row.yes_bid, row.yes_ask, row.last_price) == (0.18, 0.23, 0.21)
    assert state.market.updated_at == AT - HOUR  # its last write


def test_the_opening_is_the_first_price_as_the_app_s_polls_date_it(tmp_path):
    """An answer can stand on the page with a dash for months before anybody bids on it."""
    bids = [[_s(AT - 3 * DAY), None, 0, 0.03, None], _reading(AT - 2 * DAY, 0.2)]
    market = _market(
        outcomes=[
            _outcome(11, "Harbor Seals", [*bids, _reading(AT - DAY, 0.3)]),
            _outcome(12, "Bayview Owls", bids[:1]),
        ]
    )
    (state,) = _state(tmp_path, market)
    assert [o.opening_captured_at for o in state.market.outcomes] == [AT - 2 * DAY, None]


def test_the_first_reading_is_the_first_price(tmp_path):
    """A replay begins a week after it, and an answer can be listed for weeks without a price."""
    empty = [[_s(AT - n * DAY), None, 0, 0.9, None] for n in (40, 30)]
    waits = _outcome(13, "Cedar Bay", [*empty, _reading(AT - DAY, 0.1)])
    market = _market()
    market["outcomes"].append(waits)
    assert _load(tmp_path, _file(market)).first_reading() == _s(AT - 30 * HOUR)
    never = _market(outcomes=[_outcome(13, "Cedar Bay", empty)])
    assert _load(tmp_path, _file(never)).first_reading() == float("inf")


def test_price_rows_go_back_five_weeks_and_each_has_its_own_id(tmp_path):
    """A month, the days before it in which its first price may have been read, and the price before those.

    Without that one, a contender who had no price for a few days looks newly added.
    """
    old = [_reading(AT - days * DAY, 0.20) for days in (40, 36, 33, 1)]
    old.insert(2, [_s(AT - 35 * DAY), None, 0, 0.03, None])
    markets = [_market(id=n, outcomes=[_outcome(10 * n, "Harbor Seals", old)]) for n in (1, 2)]
    states = _state(tmp_path, *markets)
    for state in states:
        assert [AT - row.captured_at for row in state.rows] == [36 * DAY, 33 * DAY, DAY]
    ids = [row.id for state in states for row in state.rows]
    assert len(ids) == len(set(ids)) == 6


def test_a_market_settled_later_was_open_then(tmp_path):
    settled = _market(settled_at=(AT + DAY).isoformat())
    settled["outcomes"][0].update(won=True, decided_at=(AT + DAY).isoformat())
    (state,) = _state(tmp_path, settled)
    assert (state.market.status, state.market.settled_at) == ("open", None)
    assert all(o.is_winner is None and o.resolution_source is None for o in state.market.outcomes)
    (after,) = _state(tmp_path, settled, at=AT + 2 * DAY)
    assert after.market.status == "resolved"
    assert after.market.outcomes[0].is_winner is True


def test_a_contender_knocked_out_earlier_is_out(tmp_path):
    market = _market()
    market["outcomes"][1].update(won=False, decided_at=(AT - DAY).isoformat())
    (state,) = _state(tmp_path, market)
    owls = state.market.outcomes[1]
    assert owls.is_winner is False and state.market.status == "open"
    # "False" is what every row is born with. The market's page looks for the word beside it.
    assert [leg_is_graded(o.is_winner, o.resolution_source) for o in state.market.outcomes] == [
        False,
        True,
    ]


@pytest.mark.parametrize("what", ["market", "option"])
def test_what_was_not_listed_yet_is_not_there(tmp_path, what):
    market = _market()
    later = (AT + HOUR).isoformat()
    if what == "market":
        market["created_at"] = later
        assert _state(tmp_path, market) == []
    else:
        market["outcomes"][0]["listed_at"] = later
        (state,) = _state(tmp_path, market)
        assert [o.name for o in state.market.outcomes] == ["Bayview Owls"]


def test_an_option_with_no_listing_date_exists_from_its_first_price(tmp_path):
    market = _market()
    market["outcomes"][1]["listed_at"] = None
    (state,) = _state(tmp_path, market, at=AT - 5 * HOUR)
    assert [o.name for o in state.market.outcomes] == ["Harbor Seals"]


def test_volumes_are_the_last_ones_read_by_then(tmp_path):
    market = _market()
    market["outcomes"][0]["volume_24h"] = [
        [_s(AT - 30 * HOUR), 50],
        [_s(AT - HOUR), 70],
        [_s(AT + HOUR), 900],
    ]
    (state,) = _state(tmp_path, market)
    assert (state.market.volume, state.market.volume_24h) == (4000, 70)
    seals = state.market.outcomes[0]
    assert (float(seals.volume_24h), seals.volume_24h_at) == (70, AT - HOUR)
    assert state.market.outcomes[1].volume_24h is None  # never read, which is not zero
    market["outcomes"][1]["volume_24h"] = [[_s(AT - HOUR), 30]]
    (state,) = _state(tmp_path, market)
    assert state.market.volume_24h == 100
    (state,) = _state(tmp_path, _market(volume=[]))
    assert (state.market.volume, state.market.volume_24h) == (None, None)


def test_a_moment_with_no_bid_has_no_price(tmp_path):
    market = _market()
    market["outcomes"][0]["readings"]["kalshi"].append([_s(AT - HOUR), None, 0, 0.03, None])
    (state,) = _state(tmp_path, market)
    seals = state.market.outcomes[0]
    assert seals.current_probability is None
    assert (float(seals.current_yes_bid), float(seals.current_yes_ask)) == (0, 0.03)
    assert AT - HOUR not in {r.captured_at for r in state.rows}


@pytest.mark.parametrize(
    "readings, since",
    [
        ({"kalshi": [(9, 0.20), (7, 0.30), (5, 0.30), (3, 0.30)]}, 7),
        ({"kalshi": [(9, 0.30), (7, 0.20), (5, 0.30), (3, 0.30)]}, 5),  # it had been there before
        ({"kalshi": [(9, 0.20), (7, 0.20)]}, 9),  # never another price than its first
        ({"kalshi": [(9, 0.20), (7, None), (5, None)]}, 7),  # the price went away
        ({"kalshi": [(9, 0.20), (7, None), (5, 0.20)]}, 5),  # and came back
        ({"kalshi": [(9, None), (7, None)]}, 9),  # never had one
        ({"kalshi": [(9, 0.2000001), (7, 0.2000004)]}, 9),  # the column keeps six decimals
        ({"kalshi": [(9, 0.201), (7, 0.204)]}, 7),
        ({"kalshi": [(9, 0.20), (7, 0.30), (-2, 0.40)]}, 7),  # what comes later is not known yet
        ({"first book": [(9, 0.20), (5, 0.30)], "second book": [(7, 0.30)]}, 7),
        ({"kalshi": []}, None),  # listed, and not read yet
    ],
    ids=str,
)
def test_a_price_has_stood_since_the_first_reading_of_its_run(tmp_path, readings, since):
    """The app stamps a row when its price changes, and losing the price is a change (#2023)."""
    written = {
        book: [[_s(AT - h * HOUR), p, None, None, None] for h, p in rows]
        for book, rows in readings.items()
    }
    (state,) = _state(tmp_path, _market(outcomes=[_outcome(11, "Harbor Seals", written)]))
    stamp = state.market.outcomes[0].price_changed_at
    assert stamp == (None if since is None else AT - since * HOUR)


def _at_the_books(tmp_path, books):
    """Each answer's prices at each book, as (hours before the moment, price)."""
    listed = [
        _outcome(
            number,
            name,
            {
                book: [[_s(AT - h * HOUR), p, None, None, None] for h, p in rows]
                for book, rows in own.items()
            },
        )
        for number, (name, own) in enumerate(books.items(), 11)
    ]
    (state,) = _state(tmp_path, _market(source="odds_api", outcomes=listed))
    return state


def test_a_sportsbook_list_has_the_mean_of_its_books_without_their_margins(tmp_path):
    """The price rows have each book's own price. The poll writes another number on the outcome."""
    state = _at_the_books(
        tmp_path,
        {
            "Harbor Seals": {
                "first book": [(9, 0.33), (5, 0.55), (-1, 0.11)],
                "second book": [(13, 0.40), (5, 0.72)],
            },
            "Bayview Owls": {
                "first book": [(9, 0.77), (5, 0.55), (-1, 0.99)],
                "second book": [(13, 0.80), (5, 0.48)],
            },
        },
    )
    seals, owls = state.market.outcomes
    # 50 and 60 of 100 without the margins of 10 and 20. Four hours before, 30 of 100. The first
    # book missed the oldest poll, and its next price was still to come.
    assert seals.current_probability == pytest.approx(0.55)
    assert owls.current_probability == pytest.approx(0.45)
    assert seals.probability_change_24h == 0.25
    assert seals.price_changed_at == AT - 5 * HOUR
    own = [row.probability for row in state.rows if row.outcome_id == 11]
    assert sorted(own) == [0.33, 0.40, 0.55, 0.72]


def test_a_sportsbook_counts_for_the_answers_that_it_has_a_price_for(tmp_path):
    """As in the app's poll: the second book lists the Seals alone, so they are all of its list."""
    state = _at_the_books(
        tmp_path,
        {
            "Harbor Seals": {"first book": [(5, 0.55)], "second book": [(5, 0.72)]},
            "Bayview Owls": {"first book": [(5, 0.55)], "second book": [(5, None)]},
        },
    )
    assert [o.current_probability for o in state.market.outcomes] == [0.75, 0.5]


def test_the_movement_columns_hold_what_the_poll_writes(tmp_path):
    """The change since the previous write. It is no 24-hour change, whatever its name says."""
    market = _market()
    market["outcomes"][1]["readings"]["kalshi"][:0] = [
        _reading(AT - 6 * HOUR, 0.20),
        _reading(AT - 4 * HOUR, 0.87),
    ]
    (state,) = _state(tmp_path, market)
    assert (
        state.market.outcomes[1].probability_change_24h == -0.07
    )  # six decimals, as the column keeps
    assert state.market.max_movement_24h == 0.07


def test_a_price_that_came_back_has_not_changed_by_a_number(tmp_path):
    """The poll takes the new price minus the one in the row, and the row had none."""
    market = _market()
    market["outcomes"][1]["readings"]["kalshi"][:0] = [
        _reading(AT - 6 * HOUR, 0.74),
        [_s(AT - 4 * HOUR), None, 0, 0.9, None],
    ]
    (state,) = _state(tmp_path, market)
    assert state.market.outcomes[1].probability_change_24h is None
    assert float(state.market.max_movement_24h) == 0  # the Seals were read twice at 20%


#: What a market is, which no day changes.
SHAPE = {"expected_winners": 1, "exhaustive": True, "evidence": ["one_winner"]}


@pytest.mark.parametrize(
    "value",
    [
        "2025-10-01T08:00:00",  # how the app stamps a market: in UTC, without saying so
        "2025-10-01T08:00:00Z",
        "2025-10-01T00:00:01-07:00",
        "2025-10-01 01:00:00-07",
        "2025-10-01 08:00:00 UTC",
        "2025-10-01",  # earlier that day or later on, nobody can say
        "2025-10-01T24:00:00Z",  # no clock reads it, so nobody knows that it was before
        {"rounds": [{"at": "2025-09-30T08:00:00Z"}, {"at": "2025-10-01T08:00:00Z"}]},
        {"2025-10-02": 0.4},
        "the venue settled it at 2025-10-01T08:00:00Z",
    ],
    ids=str,
)
def test_metadata_with_a_later_time_in_it_is_not_in_the_state(tmp_path, value):
    """The file has one copy of it, from the end of the recording."""
    (state,) = _state(tmp_path, _market(metadata={VENUE_SETTLED_KEY: value, "shape": SHAPE}))
    assert state.market.market_metadata == {"shape": SHAPE}


@pytest.mark.parametrize(
    "value",
    [
        "2025-10-01T07:00:00",
        "2025-10-01 06:00:00",
        "2025-10-01T00:00:00-07:00",
        "2025-09-30",
        {"rounds": [{"at": "2025-09-30T08:00:00Z", "number": 1, "over": True, "note": None}]},
        "PELL-31",
    ],
    ids=str,
)
def test_metadata_from_before_the_instant_is_in_the_state(tmp_path, value):
    (state,) = _state(tmp_path, _market(metadata={VENUE_SETTLED_KEY: value, "shape": SHAPE}))
    assert state.market.market_metadata == {VENUE_SETTLED_KEY: value, "shape": SHAPE}


def test_metadata_can_have_its_dates_in_the_names_of_its_keys(tmp_path):
    (state,) = _state(tmp_path, _market(metadata={"2025-09-30": 0.3, "2025-10-02": 0.4}))
    assert state.market.market_metadata == {"2025-09-30": 0.3}


def test_a_game_is_scheduled_played_and_over(tmp_path):
    history = _load(tmp_path, _file(_market(event_id=7), events=[GAME]))
    always = {
        "id": 7,
        "name": "Harbor Seals at Bayview Owls",
        "commence_time": AT,
        "home_team_name": "Bayview Owls",
        "away_team_name": "Harbor Seals",
        "home_team_id": 31,
        "away_team_id": 32,
    }
    unknown = {"completed_at": None, "home_score": None, "away_score": None}
    over = {"status": "completed", "completed_at": AT + 3 * HOUR, "home_score": 2, "away_score": 5}
    for hours, then in (
        (-1, {"status": "scheduled", **unknown}),
        (1, {"status": "live", **unknown}),
        (4, over),
    ):
        (state,) = mh.as_of(history, AT + hours * HOUR)
        assert state.linked_event == {**always, **then}


# --- the same state as a database ----------------------------------------------------------


def _list_with_pages(change=lambda listed, pages: None):
    """A list of separate chances, and the yes-or-no page that each of its two answers has."""
    listed = _market(
        source="polymarket",
        group_id="polymarket:77",
        group_type=None,
        market_type="field",
        mutually_exclusive=False,
    )
    pages = []
    for place, answer in enumerate(listed["outcomes"]):
        answer["readings"] = {"polymarket": [_reading(AT - 2 * HOUR, 0.20 + place * 0.475)]}
        price, oid = 0.20 + place * 0.475, 100 + 10 * place
        pages.append(
            _market(
                id=2 + place,
                source="polymarket",
                group_id="polymarket:77",
                group_type="polymarket_sub_market",
                external_id=answer["external_id"],
                name=f"Will the {answer['name']} win?",
                market_type="container_member",
                outcomes=[
                    _outcome(oid, "Yes", {"polymarket": [_reading(AT - 2 * HOUR, price)]}),
                    _outcome(
                        oid + 1,
                        "No",
                        {"polymarket": [_reading(AT - 2 * HOUR, round(1 - price, 4))]},
                    ),
                ],
            )
        )
    change(listed, pages)
    return [listed, *pages]


def _reads(answer, price):
    answer["readings"] = {"polymarket": [_reading(AT - 2 * HOUR, price)]}


PAGES = [
    # fmt: off
    ("both have one", lambda it, pages: None, {11, 12}),
    (
        "the page's id ends in yes", lambda it, pages: pages[1].update(external_id="LEG-12_yes"),
        {11, 12}),
    (
        "the answer's id ends in yes", lambda it,
        pages: it["outcomes"][1].update(external_id="LEG-12_YES"), {11, 12}),
    (
        "the page is of another answer", lambda it, pages: pages[1].update(external_id="LEG-13"),
        {11}),
    (
        "the page is of another list", lambda it, pages: pages[1].update(group_id="polymarket:78"),
        {11}),
    (
        "the page is another kind of market", lambda it,
        pages: pages[1].update(market_type="claim"), {11}),
    (
        "the page is settled", lambda it, pages: pages[1].update(settled_at=(AT - DAY).isoformat()),
        {11}),
    (
        "the page is not there yet", lambda it,
        pages: pages[1].update(created_at=(AT + DAY).isoformat()), {11}),
    ("the page says another price", lambda it, pages: _reads(pages[1]["outcomes"][0], 0.67), {11}),
    (
        "the page says nearly the same", lambda it, pages: _reads(pages[1]["outcomes"][0], 0.671),
        {11, 12}),
    ("the page has no No", lambda it, pages: pages[1]["outcomes"].pop(), {11}),
    ("the answer has no price", lambda it, pages: it["outcomes"][1].update(readings={}), {11}),
    ("one of them wins", lambda it, pages: it.update(mutually_exclusive=True), set()),
    ("the list is not a list", lambda it, pages: it.update(market_type="quantity"), set()),
    ("the list stands alone", lambda it, pages: [m.update(group_id=None) for m in (it, *pages)], set()),
    # fmt: on
]


@pytest.mark.parametrize(
    "change, expected", [row[1:] for row in PAGES], ids=[row[0] for row in PAGES]
)
async def test_the_state_says_which_answers_have_a_page_of_their_own(tmp_path, change, expected):
    """The app's own query gives the same answer."""
    history = _load(tmp_path, _file(*_list_with_pages(change)))
    states = mh.as_of(history, AT)
    assert {oid for state in states for oid in state.own_pages} == expected
    async with mh.database(states, history, AT) as db:
        markets = (
            (await db.execute(select(FuturesMarket).options(selectinload(FuturesMarket.outcomes))))
            .scalars()
            .all()
        )
        found = await load_board_member_rendered_percents(db, markets)
    assert {state.market.id: set(state.own_pages) for state in states if state.own_pages} == {
        market: set(answers) for market, answers in found.items()
    }


def test_the_state_says_what_another_venue_has_decided(tmp_path):
    """Its market has the same words in its title there, and the recording the hour of a result."""
    out = {"decided_at": (AT - HOUR).isoformat(), "won": False}

    def listed(number, source, graded=None, **fields):
        outcomes = [
            _outcome(
                number * 10 + place,
                name,
                [_reading(AT - HOUR, 0.4)],
                **(out if name == graded else {}),
            )
            for place, name in enumerate(("Harbor Seals", "Bayview Owls"))
        ]
        fields |= {"source": source, "outcomes": outcomes, "mutually_exclusive": False}
        return _market(id=number, **fields)

    markets = (
        listed(1, "kalshi"),
        listed(2, "polymarket", "Bayview Owls", name='2026 "Pell Cup": winner'),
        listed(3, "polymarket", "Harbor Seals", name="2026 Rowan Shield Winner"),
    )
    for at, decided in ((AT - 2 * HOUR, set()), (AT, {11})):
        assert _state(tmp_path, *markets, at=at)[0].settled_elsewhere == decided


@pytest.mark.asyncio
async def test_the_state_can_be_read_through_the_app_s_own_queries(tmp_path):
    history = _load(tmp_path, _file())
    async with mh.database(mh.as_of(history, AT), history, AT) as db:
        market = (await db.execute(select(FuturesMarket))).scalar_one()
        assert market.status == "open"
        outcomes = (
            (await db.execute(select(FuturesOutcome).order_by(FuturesOutcome.id))).scalars().all()
        )
        assert [o.name for o in outcomes] == ["Harbor Seals", "Bayview Owls"]
        rows = (await db.execute(select(FuturesOddsSnapshot))).scalars().all()
        assert len(rows) == 5
        written = text("SELECT name FROM futures_markets WHERE id = :id")
        assert (await db.execute(written, {"id": 1})).scalar_one() == "2026 Pell Cup Winner"
        assert (await db.execute(select(Event))).scalars().all() == []


def _plain(value):
    """SQLite gives a time without its zone, and a column of decimals gives no float."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc)
    return float(value) if isinstance(value, Decimal) else value


async def test_the_database_holds_every_price_and_the_game_as_they_stood(tmp_path):
    market, at = _market(event_id=7), AT + HOUR
    market["outcomes"][0]["readings"] = {"datagolf_model": [[_s(AT - HOUR), 0.2, 0.18, 0.23, 0.21]]}
    history = _load(tmp_path, _file(market, events=[GAME]))
    states = mh.as_of(history, at)
    async with mh.database(states, history, at) as db:
        stored = (
            (await db.execute(select(FuturesOddsSnapshot).order_by(FuturesOddsSnapshot.id)))
            .scalars()
            .all()
        )
        columns = (
            # fmt: off
            "id", "outcome_id", "bookmaker", "probability", "yes_bid", "yes_ask", "last_price",
            "captured_at",
            # fmt: on
        )
        assert [[_plain(getattr(row, c)) for c in columns] for row in stored] == [
            [getattr(row, c) for c in columns] for row in states[0].rows
        ]
        assert {row.reading_count for row in stored} == {1}  # the file has each reading apart
        ((game, sport),) = (
            await db.execute(select(Event, Sport).join(Sport, Event.sport_id == Sport.id))
        ).all()
        assert (game.id, game.status, game.home_score, sport.key) == (7, "live", None, "offline")
        # What a query returns was read from the database. It is not the row that was put in.
        assert (await db.execute(select(FuturesMarket))).scalar_one() is not states[0].market


async def test_a_market_that_was_never_read_is_there_without_a_price(tmp_path):
    history = _load(tmp_path, _file(_market(outcomes=[_outcome(11, "Harbor Seals", [])])))
    async with mh.database(mh.as_of(history, AT), history, AT) as db:
        prices = select(FuturesOutcome.name, FuturesOutcome.current_probability)
        assert (await db.execute(prices)).all() == [("Harbor Seals", None)]
        assert (await db.execute(select(FuturesOddsSnapshot))).all() == []


def test_the_clock_of_the_market_page_stands_still_and_is_set_back():
    from app.routes import futures

    own = futures.datetime
    with pytest.raises(LookupError), mh.page_clock(AT):
        assert futures.datetime.now(timezone.utc) == AT
        assert futures.datetime.now(timezone(timedelta(hours=-7))).hour == AT.hour - 7
        # A stored time is still a time to the page, and nothing else is.
        assert [futures._parse_board_timestamp(stored) for stored in (AT - HOUR, 5)] == [
            AT - HOUR,
            None,
        ]
        raise LookupError
    assert futures.datetime is own


async def test_the_market_page_s_price_screen_runs_on_it_without_redis(tmp_path, monkeypatch):
    """Two states at one instant apart. A cached trade from the first would answer the second."""
    from app.utils import withheld_trades_cache as cache
    from app.utils.futures_price_screen import withheld_price_outcome_ids_for_markets

    asked = []

    async def redis(*_a, **_k):
        asked.append(1)  # the cache swallows an error, so a raise here would prove nothing

    monkeypatch.setattr("app.utils.request_cache.get_shared_async_redis", redis)
    monkeypatch.setattr("app.utils.request_cache.bounded_redis_call", redis)
    monkeypatch.setenv(cache.WITHHELD_TRADES_CACHE_ENV, "1")
    market = _market()
    market["outcomes"][0]["readings"]["kalshi"].append([_s(AT - HOUR), None, 0, 0.03, None])
    history = _load(tmp_path, _file(market))
    seen = []
    for at in (AT - 2 * HOUR, AT):
        async with mh.database(mh.as_of(history, at), history, at) as db:
            assert not cache.withheld_trades_cache_enabled()
            rows = (await db.execute(select(FuturesMarket))).scalars().all()
            seen.append(await withheld_price_outcome_ids_for_markets(db, rows))
    assert [set(s.get(1, ())) for s in seen] == [set(), {11}]
    assert cache.withheld_trades_cache_enabled()
    assert asked == []


async def test_the_page_of_a_division_board_is_read_without_redis(tmp_path, monkeypatch):
    """Such a page drops the divisions that are out on today's playoff grid, which Redis keeps."""
    from app.utils.movement_readings import load_markets, pages_now

    asked = []

    async def redis(*_a, **_k):
        asked.append(1)  # an error is swallowed there, so raising one would prove nothing

    monkeypatch.setattr("app.utils.request_cache.get_shared_async_redis", redis)
    monkeypatch.setattr("app.utils.request_cache.bounded_redis_call", redis)
    board = _market(
        # The app's own title and key for this board. No other page asks for the grid.
        name="MLB 2025: World Series Division Winner",
        canonical_market_key="baseball:MLB:division_winner:2025",
    )
    history = _load(tmp_path, _file(board))
    with mh.page_clock(AT):
        async with mh.database(mh.as_of(history, AT), history, AT) as db:
            pages = await pages_now(db, await load_markets(db, [1]), now=AT)
    assert {a["name"] for a in pages[1].answers} == {"Harbor Seals", "Bayview Owls"}
    assert asked == []


# --- where a private file may be written ------------------------------------------------------


def test_a_private_file_is_new_and_for_its_owner_only(tmp_path, monkeypatch):
    path = tmp_path / "out.json"
    monkeypatch.setenv("HOME", str(tmp_path))
    assert mh.write_private("~/out.json", b"{}") == path
    assert path.read_bytes() == b"{}"
    assert os.stat(path).st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        mh.write_private(path, b"{}")
    for nowhere in (tmp_path / "nowhere" / "out.json", "~no-such-user/out.json"):
        with pytest.raises(FileNotFoundError):
            mh.write_private(nowhere, b"{}")
    assert not (tmp_path / "nowhere").exists()


@pytest.mark.parametrize("says_so", [True, False])
def test_a_drive_that_keeps_no_modes_gets_no_file(tmp_path, monkeypatch, says_so):
    """Some refuse the call, and others take it and change nothing."""
    opened = os.open

    def no_modes(*_):
        if says_so:
            raise PermissionError(1, "not on this drive")

    monkeypatch.setattr(os, "fchmod", no_modes)
    monkeypatch.setattr(os, "open", lambda path, how, mode: opened(path, how, 0o644))
    with pytest.raises(PermissionError):
        mh.write_private(tmp_path / "out.json", b"{}")
    assert list(tmp_path.iterdir()) == []


def test_a_private_file_is_never_written_into_a_checkout(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path / "repo")], check=True)
    inside = tmp_path / "repo" / "deep" / "er"
    inside.mkdir(parents=True)
    (tmp_path / "link").symlink_to(inside)
    worktree = tmp_path / "tree"
    worktree.mkdir()
    (worktree / ".git").write_text("gitdir: elsewhere\n")  # how a worktree marks its root
    away = tmp_path / "away"  # a checkout whose git folder is on a drive that is not there now
    away.mkdir()
    (away / ".git").symlink_to(tmp_path / "drive")
    for folder in (inside, tmp_path / "link", worktree, away):
        with pytest.raises(mh.InsideARepository):
            mh.write_private(folder / "out.json", b"{}")
        assert not (folder / "out.json").exists()


@pytest.mark.parametrize("umask", [0, 0o777])
def test_the_mode_does_not_depend_on_the_umask(tmp_path, monkeypatch, umask):
    """It is right from the first moment on, and not only once the file is written."""
    set_mode, others = os.fchmod, []

    def watched(handle, mode):
        others.append(os.fstat(handle).st_mode & 0o077)
        set_mode(handle, mode)

    monkeypatch.setattr(os, "fchmod", watched)
    before = os.umask(umask)
    try:
        mh.write_private(tmp_path / "out.json", b"{}")
    finally:
        os.umask(before)
    assert os.stat(tmp_path / "out.json").st_mode & 0o777 == 0o600
    assert not any(others)


# --- the practice history ------------------------------------------------------------------------


def test_the_practice_history_is_a_valid_file_of_the_past(tmp_path):
    body = mh.practice()
    history = _load(tmp_path, body)
    assert history.origin == "synthetic"
    assert history.exported_at < datetime(2025, 12, 1, tzinfo=timezone.utc)
    assert mh.practice() == body  # the same file every time

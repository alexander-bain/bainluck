"""#2231 — a season-long market is not served on one game's page.

## The ship

Two finished single-game pages still listed a season-long market under their
game markets: a division winner on a basketball game (event 14611830) and Home
Run Derby selections on a baseball game (event 14970359). Both rows are Kalshi,
both `status='resolved'`, both still carry the game's `event_id`.

## Why they were still there

The shared ticker rule already says these are not game markets, and the
matcher's Phase 1.5 pass unlinks them — but that pass reads `status='open'` rows
only (#2362), so a resolved row keeps its link, and `_build_game_markets` served
every linked row it was handed.

## The rule, and why it is the narrow one

`filter_shadowed_futures_markets` drops exactly what that unlink would take, by
the same two tests: a Kalshi ticker whose game prefix is shadowed by a longer
futures prefix (`is_kalshi_shadowed_futures_ticker`), and a name that is not one
game's (`is_game_level_market`). Each wider rule has a population it would take
by mistake, and each is asserted below:

  * "not game-level" alone takes every market linked by name under a ticker
    with no game prefix at all (`kxboxing` bouts) — walked over the whole map;
  * the ticker test alone takes a per-game prop filed under a futures prefix,
    which is what `kxnbaptsleader` was until its map entry was corrected.

Nothing here unlinks or writes. The page fixture uses invented teams and people.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.routes import events as events_route
from app.utils import prediction_market_matching as pmm
from app.utils.prediction_market_matching import filter_shadowed_futures_markets
from app.utils.sport_keys import (
    KALSHI_FUTURES_TICKER_TO_SPORT_KEY,
    KALSHI_GAME_TICKER_PREFIXES,
    is_kalshi_shadowed_futures_ticker,
)

# ── the rule ─────────────────────────────────────────────────────────────────

# (ticker as stored, market name as stored, the game family the ticker extends).
# The first two are the rows still served; the third is the one the open-only
# unlink could reach.
SEASON_MARKETS = [
    ("KXNBAPACIFIC-25", "Pro Basketball Pacific Division Winner", "kxnbapa"),
    ("KXMLBHRDERBYQUAL-26", "Pro Baseball Home Run Derby Selections", "kxmlbhr"),
    (
        "KXWNBAGAMESPLAYED-26BINARY",
        "Will at least 1 game be played in the Women's Pro Basketball season?",
        "kxwnbagame",
    ),
]

# Real game markets of the families those three extend, plus the per-game
# points-leader prop the ticker test alone once would have taken.
GAME_TICKERS = [
    "KXNBAPA-20JUL12PROHCG",
    "KXMLBHR-20JUL122010PROHCG",
    "KXWNBAGAME-20JUL12PROHCG",
    "KXNBAPTSLEADER-20JUL12PROHCG",
]

# A name no matchup pattern reads as one game's.
SEASON_NAME = "Season Award Winner"


class _Row:
    """The columns the filter reads."""

    def __init__(self, external_id, name=SEASON_NAME, *, source="kalshi"):
        self.external_id = external_id
        self.name = name
        self.source = source
        self.status = "resolved"


def _kept(rows):
    return [r.external_id for r in filter_shadowed_futures_markets(rows)]


def _futures_families_extending_a_game_family() -> list[str]:
    game = set(KALSHI_GAME_TICKER_PREFIXES)
    return sorted(
        {
            f
            for f in KALSHI_FUTURES_TICKER_TO_SPORT_KEY
            if any(f != g and f.startswith(g) for g in game)
        }
    )


@pytest.mark.parametrize("ticker,name,_game_family", SEASON_MARKETS)
def test_a_season_long_market_is_dropped(ticker, name, _game_family):
    assert _kept([_Row(ticker, name)]) == []


@pytest.mark.parametrize("status", ["resolved", "closed", "open"])
def test_the_rule_does_not_read_the_markets_status(status):
    """`resolved` is the population the unlink cannot reach; the rule is the same."""
    ticker, name, _game_family = SEASON_MARKETS[0]
    row = _Row(ticker, name)
    row.status = status
    assert _kept([row]) == []


@pytest.mark.parametrize("ticker,_name,game_family", SEASON_MARKETS)
def test_each_specimen_really_extends_a_game_family(ticker, _name, game_family):
    """Non-vacuous: the collision the rule exists for is still in the maps."""
    assert game_family in set(KALSHI_GAME_TICKER_PREFIXES)
    assert ticker.lower().startswith(game_family)
    assert is_kalshi_shadowed_futures_ticker(ticker)


@pytest.mark.parametrize("ticker", GAME_TICKERS)
def test_a_real_game_market_with_the_similar_prefix_is_kept(ticker):
    """Whatever it is called: the ticker is a game family's own."""
    assert _kept([_Row(ticker)]) == [ticker]


def test_every_game_family_is_kept():
    """The half that fails quietly: no registered game family may leave a page."""
    tickers = [f"{g.upper()}-20JUL12PROHCG" for g in KALSHI_GAME_TICKER_PREFIXES]
    assert tickers, "the game map is empty"
    kept = set(_kept([_Row(t) for t in tickers]))
    assert sorted(set(tickers) - kept) == []


def test_every_futures_family_that_extends_a_game_family_is_dropped():
    families = _futures_families_extending_a_game_family()
    assert families, "no futures family extends a game family: the class is gone"
    assert _kept([_Row(f"{f.upper()}-20") for f in families]) == []


def test_a_market_under_a_ticker_with_no_game_prefix_is_kept():
    """Linked by name, correctly. "Not game-level" alone would take all of these."""
    game = set(KALSHI_GAME_TICKER_PREFIXES)
    name_linked = sorted(
        f
        for f in KALSHI_FUTURES_TICKER_TO_SPORT_KEY
        if not any(f.startswith(g) for g in game)
    )
    assert "kxboxing" in name_linked
    tickers = [f"{f.upper()}-20JUL12PROHCG" for f in name_linked]
    assert _kept([_Row(t) for t in tickers]) == tickers


def test_a_prop_named_for_one_game_is_kept_under_a_futures_family_ticker():
    """The ticker test alone would take it; the matcher would not unlink it.

    `kxmlbhits` is a futures family that extends the game family `kxmlbhit`. A
    row filed under it but named for one game is what a mis-filed map entry
    looks like, and the page must not be where that mistake becomes visible.
    """
    ticker = "KXMLBHITS-20JUL122010PROHCG"
    assert is_kalshi_shadowed_futures_ticker(ticker)

    assert _kept([_Row(ticker, "Pine Ridge at Harbor City: Hits")]) == [ticker]
    assert _kept([_Row(ticker, SEASON_NAME)]) == []


def test_other_venues_and_odd_rows_never_throw():
    """A Kalshi ticker rule reads Kalshi tickers, and never throws on a row."""
    ticker, name, _game_family = SEASON_MARKETS[0]
    rows = [
        _Row(ticker, name, source="polymarket"),
        _Row(ticker, name, source=None),
        _Row(None, name),
        _Row("", name),
        _Row(MagicMock(), name),
    ]
    assert filter_shadowed_futures_markets(rows) == rows
    # A missing or non-text name is not one game's name.
    assert _kept([_Row(ticker, None), _Row(ticker, MagicMock())]) == []


def test_the_rows_that_stay_keep_their_order():
    rows = [
        _Row(GAME_TICKERS[1]),
        _Row(SEASON_MARKETS[1][0], SEASON_MARKETS[1][1]),
        _Row(GAME_TICKERS[0]),
    ]
    assert _kept(rows) == [GAME_TICKERS[1], GAME_TICKERS[0]]


# ── the page ─────────────────────────────────────────────────────────────────
#
# A finished baseball game between two invented clubs, driven through the real
# `_build_game_markets`. A correct helper nobody calls changes nothing, so the
# claim is asserted on the payload a reader's page is drawn from.

EVENT_ID = 77
HOME, AWAY = "Harbor City Gulls", "Pine Ridge Owls"
START = datetime(2020, 7, 12, 20, 10, tzinfo=timezone.utc)
END = datetime(2020, 7, 12, 23, 20, tzinfo=timezone.utc)

# (id, market name, ticker, [(outcome, price, won)])
SEASON = (
    501,
    "Midsummer Home Run Contest Winner",
    "KXMLBHRDERBYQUAL-20",
    [("Milo Farrow", "0.990000", True), ("Dane Whitlock", "0.010000", False)],
)
WINNER = (
    502,
    "Pine Ridge vs Harbor City",
    "KXMLBGAME-20JUL122010PROHCG",
    [("Pine Ridge", "0.990000", True), ("Harbor City", "0.010000", False)],
)
HOME_RUNS = (
    503,
    "Pine Ridge vs Harbor City: Home Runs",
    "KXMLBHR-20JUL122010PROHCG",
    [("Milo Farrow: 1+", "0.990000", True), ("Otis Pell: 1+", "0.010000", False)],
)


def _market(spec, *, event_id=EVENT_ID):
    mid, name, ticker, _legs = spec
    market = MagicMock()
    market.id, market.name, market.external_id = mid, name, ticker
    market.source, market.status = "kalshi", "resolved"
    market.sport_id, market.llm_sport_category = 1, "baseball"
    market.category, market.group_id, market.group_type = "game_prop", None, None
    market.event_id, market.market_tier, market.market_type = event_id, 5, None
    market.commence_time, market.resolution_date = START, None
    market.market_metadata = None
    return market


def _outcomes(specs):
    rows = []
    for mid, _name, _ticker, legs in specs:
        for leg, price, won in legs:
            outcome = MagicMock()
            outcome.id = mid * 10 + len(rows)
            outcome.market_id, outcome.name = mid, leg
            outcome.current_probability = Decimal(price)
            outcome.opening_probability = Decimal("0.500000")
            outcome.is_winner, outcome.resolution_source = won, "api_settlement"
            outcome.current_yes_bid = outcome.current_yes_ask = None
            rows.append(outcome)
    return rows


def _serve(linked=(), unlinked=()):
    """Run the real build. Returns `(payload, market_ids)`."""
    sport = MagicMock()
    sport.key, sport.id = "baseball_mlb", 1
    event = MagicMock()
    event.id, event.status = EVENT_ID, "completed"
    event.sport, event.sport_id = sport, 1
    event.home_team_name, event.away_team_name = HOME, AWAY
    event.home_score, event.away_score = 3, 5
    event.home_team_id = event.away_team_id = None
    event.period = event.game_clock = event.box_score_data = None
    event.llm_league = None
    event.commence_time, event.completed_at = START, END

    linked_rows = [_market(spec) for spec in linked]
    unlinked_rows = [_market(spec, event_id=None) for spec in unlinked]
    outcomes = _outcomes([*linked, *unlinked])

    def _list(data):
        result = MagicMock()
        result.scalars.return_value.all.return_value = data
        result.all.return_value = [(x,) for x in data]
        result.first.return_value = (data[0],) if data else None
        result.scalar_one_or_none.return_value = None
        return result

    async def execute(stmt, *args, **kwargs):
        sql = " ".join(str(stmt).lower().split())
        if "futures_odds_snapshots" in sql:
            return _list([])
        if "futures_outcomes" in sql:
            return _list(outcomes)
        if "futures_markets.event_id is null" in sql:
            return _list(unlinked_rows)  # the name-and-time fallback arm
        if "futures_markets.event_id in" in sql:
            return _list(linked_rows)  # the linked arm
        if "futures_markets" in sql:
            return _list([])  # the Polymarket parent lookup
        if "events" in sql:
            result = MagicMock()
            result.scalar_one_or_none.return_value = event
            result.scalars.return_value.all.return_value = [event]
            return result
        return _list([])

    db = AsyncMock()
    db.execute = execute
    payload, _status, market_ids = asyncio.run(
        events_route._build_game_markets(EVENT_ID, db)
    )
    return payload, market_ids


def _served_rows(payload) -> list[tuple[str, str, str]]:
    """Every row the page is handed: `(section, market name, outcome name)`."""
    rows = []
    for section in (
        "totals",
        "team_totals",
        "spreads",
        "period_markets",
        "player_props",
        "other",
    ):
        for row in payload.get(section) or []:
            rows.append((section, row.get("market_name"), row.get("outcome_name")))
    for matchup in payload.get("matchups") or []:
        for row in matchup.get("outcomes") or []:
            rows.append(("matchups", matchup.get("market_name"), row.get("name")))
    return rows


GAME_ROWS = [
    ("player_props", HOME_RUNS[1], "Milo Farrow: 1+"),
    ("player_props", HOME_RUNS[1], "Otis Pell: 1+"),
    ("other", WINNER[1], "Pine Ridge"),
    ("other", WINNER[1], "Harbor City"),
]
SEASON_ROWS = [
    ("other", SEASON[1], "Milo Farrow"),
    ("other", SEASON[1], "Dane Whitlock"),
]


def test_a_linked_resolved_season_market_is_not_served_on_the_game_page():
    payload, market_ids = _serve(linked=[SEASON, WINNER, HOME_RUNS])

    assert sorted(_served_rows(payload)) == sorted(GAME_ROWS)
    assert SEASON[0] not in market_ids
    assert sorted(market_ids) == [WINNER[0], HOME_RUNS[0]]


def test_without_the_filter_the_same_page_serves_the_season_market(monkeypatch):
    """Non-vacuous: nothing else in the build withholds this row.

    It is resolved and graded, so the settled-but-ungraded and still-trading
    gates both let it through. If this ever fails, the test above has stopped
    proving the filter and started proving some other gate.
    """
    monkeypatch.setattr(pmm, "filter_shadowed_futures_markets", lambda rows: rows)
    payload, market_ids = _serve(linked=[SEASON, WINNER, HOME_RUNS])

    assert sorted(_served_rows(payload)) == sorted(GAME_ROWS + SEASON_ROWS)
    assert SEASON[0] in market_ids


def test_a_season_market_found_by_the_fallback_arm_is_not_served_either(monkeypatch):
    """The unlinked arm selects by a bare ticker prefix too (`kxmlbhr%`)."""
    payload, market_ids = _serve(linked=[WINNER], unlinked=[SEASON])
    assert sorted(_served_rows(payload)) == sorted(GAME_ROWS[2:])
    assert market_ids == [WINNER[0]]

    monkeypatch.setattr(pmm, "filter_shadowed_futures_markets", lambda rows: rows)
    payload, _market_ids = _serve(linked=[WINNER], unlinked=[SEASON])
    assert sorted(_served_rows(payload)) == sorted(GAME_ROWS[2:] + SEASON_ROWS)


def test_a_page_whose_only_market_was_a_season_market_serves_an_empty_list():
    """An empty page, not an error: every section is present and empty."""
    payload, market_ids = _serve(linked=[SEASON])

    assert market_ids == []
    assert _served_rows(payload) == []
    assert payload["event_id"] == EVENT_ID
    assert payload["status"] == "completed"
    assert (payload["home_team"], payload["away_team"]) == (HOME, AWAY)
    for section in ("totals", "player_props", "spreads", "matchups", "other"):
        assert payload[section] == []

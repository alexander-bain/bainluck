"""#12540: the three Super Bowl pages give one number after the venues' dates moved.

The NFL title is one market on three pages. Each page stopped combining the three
sources because a date it leaned on moved while the season was being played:

  sportsbooks  the board's event came to be dated in the year BEFORE the game
  Kalshi       the row fell back to its last legal expiry, two years AFTER it, and
               the column that says "this is only the backstop" is empty, because
               Kalshi stopped sending the field that filled it
  Polymarket   unchanged, but refused with nobody left to date the game

So one team showed three different chances. Every date below is taken from the
reviewed calendar or from the shared #9387 fixtures, and every clock is theirs.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from zoneinfo import ZoneInfo

import pytest

import app.routes.futures as futures_routes
from app.services.kalshi_api import KalshiAPIService
from app.tasks import kalshi_resolution_sweep as sweep
from app.utils.futures_verified_title import (
    NFL_TITLE,
    TITLE_QUESTIONS,
    Refusal,
    member_of,
)
from app.utils.guess_rodeo_bank import _market_edition_year
from app.utils.kalshi_resolution_window import derive_resolution_window
from app.utils.majors_calendar import load_calendar
from tests.test_futures_verified_title_9387 import (
    _DB,
    KALSHI_ID,
    NOW,
    ODDS_ID,
    PM_ID,
    VERIFIED,
    _anchor,
    _at,
    _route_io,  # noqa: F401 -- real-route IO fixture, shared with the existing suite
    detail,
    kalshi_market,
    odds_market,
    pm_market,
    same_key_negatives,
    timeline,
    trio,
)
from tests.test_kalshi_resolution_sweep_998 import (  # noqa: F401 -- autouse cursor
    _FakeSession,
    _in_memory_cursor,
)

GAME = NFL_TITLE.game_for("2027")
#: Kalshi's last legal expiry for this title, as the venue sends it.
LAST_LEGAL_DAY = GAME.game_at + timedelta(days=730)
LAST_YEARS_GAME = GAME.game_at - timedelta(days=371)
NEXT_YEARS_GAME = GAME.game_at + timedelta(days=364)
MID_SEASON = GAME.game_at - timedelta(days=60)
ALL_THREE = ["odds_api", "kalshi", "polymarket"]
PAGES = [ODDS_ID, KALSHI_ID, PM_ID]


def moved(
    *, sportsbook=MID_SEASON, kalshi_date=LAST_LEGAL_DAY, backstop=None, extra=()
):
    """The three real rows' shape in December; ``backstop=None`` is the live one."""
    return trio(
        odds=odds_market(anchor=_anchor(commence_time=sportsbook.isoformat())),
        kalshi=kalshi_market(resolution_date=kalshi_date, expiration_time=backstop),
        extra=extra,
    )


def _why(payload):
    return f"served {payload['representation']!r}, {payload.get('representation_fallback')!r}"


def _numbers(payload, key="probability"):
    return {o["name"]: o[key] for o in payload["outcomes"] if o[key] is not None}


# ── the three pages agree ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "backstop", [None, LAST_LEGAL_DAY], ids=["no_backstop", "backstop"]
)
async def test_all_three_pages_answer_with_one_combined_number(backstop):
    pages = [
        (await detail(mid, moved(backstop=backstop), VERIFIED))[0] for mid in PAGES
    ]
    for payload in pages:
        assert payload["representation"] == VERIFIED, _why(payload)
        assert payload["contributing_sources"] == ALL_THREE
        assert payload["question_identity"]["edition"] == "2027"
        assert payload["resolution_date"] == GAME.game_at.isoformat()
    sportsbook, kalshi, polymarket = (_numbers(p) for p in pages)
    assert len(sportsbook) == 7
    assert sportsbook == kalshi == polymarket
    # Three voices, one middle: 11.3%, 13% and 13.5% for the same club.
    assert sportsbook["Buffalo Bills"] == pytest.approx(0.13 / 0.4715, abs=1e-8)


async def test_before_the_dates_moved_the_number_was_the_same():
    """The calendar only decides WHO joins; it never touches the arithmetic."""
    for mid in PAGES:
        then, _ = await detail(mid, trio(), VERIFIED)
        now, _ = await detail(mid, moved(), VERIFIED)
        assert _numbers(now) == _numbers(then)


@pytest.mark.parametrize("mid", PAGES)
async def test_the_chart_ends_on_the_number_its_page_prints(mid):
    page, _ = await detail(mid, moved(), VERIFIED)
    chart, _ = await timeline(mid, moved(), VERIFIED)
    assert chart["representation"] == VERIFIED
    printed = {o["id"]: o["probability"] for o in page["outcomes"]}
    for row in chart["outcomes"]:
        if row.get("id") is not None:
            assert row["current_probability"] == printed[row["id"]], row["name"]


@pytest.mark.parametrize("representation", ["source", VERIFIED])
async def test_the_sportsbook_page_is_titled_with_the_year_of_its_game(representation):
    payload, _ = await detail(ODDS_ID, moved(), representation)
    assert payload["edition_year"] == "2027"


def test_the_game_card_and_search_read_the_same_edition():
    board = moved()[0]
    assert _market_edition_year(board, now=NOW) == "2027"
    with _at():
        assert futures_routes._is_current_2027_super_bowl(board)


# ── which season a sportsbook date belongs to ────────────────────────────────


@pytest.mark.parametrize(
    "sportsbook",
    [
        GAME.opens,
        GAME.game_at - timedelta(days=158),
        GAME.game_at,
        GAME.game_at + NFL_TITLE.instant_tolerance,
    ],
    ids=["season_opens", "first_week", "kickoff", "game_night"],
)
async def test_any_date_inside_the_season_is_that_seasons_board(sportsbook):
    payload, _ = await detail(ODDS_ID, moved(sportsbook=sportsbook), VERIFIED)
    assert payload["contributing_sources"] == ALL_THREE, _why(payload)


@pytest.mark.parametrize(
    "sportsbook,reason,titled",
    [
        (LAST_YEARS_GAME, "no_corroborating_venue", "2026"),
        (GAME.opens - timedelta(seconds=1), "no_corroborating_venue", "2026"),
        (GAME.game_at + timedelta(hours=7), "edition_mismatch", None),
        (GAME.game_at + timedelta(days=24), "edition_mismatch", None),
        (NEXT_YEARS_GAME, "no_corroborating_venue", "2028"),
    ],
    ids=[
        "last_years_game",
        "before_the_season",
        "morning_after",
        "march",
        "next_years_game",
    ],
)
async def test_another_editions_sportsbook_board_is_refused(sportsbook, reason, titled):
    markets = moved(sportsbook=sportsbook)
    own, _ = await detail(ODDS_ID, markets, VERIFIED)
    assert own["representation"] == "source"
    assert own["representation_fallback"] == reason
    assert own["edition_year"] == titled
    # And it is no voice on the two pages that do ask about the 2027 game.
    for mid in (KALSHI_ID, PM_ID):
        payload, _ = await detail(mid, markets, VERIFIED)
        assert payload["representation"] == VERIFIED, _why(payload)
        assert payload["contributing_sources"] == ["kalshi", "polymarket"]
    with _at():
        assert not futures_routes._is_current_2027_super_bowl(markets[0])


# ── the Kalshi ticker names the edition ──────────────────────────────────────


def _other_editions():
    """Last year's and next year's boards, each on its own last legal day."""
    boards = []
    for n, (year, game_at) in enumerate(
        ((2026, LAST_YEARS_GAME), (2028, NEXT_YEARS_GAME))
    ):
        yy = year % 100
        boards.append(
            kalshi_market(
                mid=910001 + n,
                ticker=f"KXSB-{yy}",
                resolution_date=game_at + timedelta(days=730),
                expiration_time=None,
                rows=[(910011 + n, "Buffalo", f"KXSB-{yy}-BUF", 0.5)],
            )
        )
        boards.append(
            pm_market(
                mid=910101 + n,
                event_id=f"91{n}",
                slug=f"pro-football-{year}-champion",
                resolution_date=game_at + timedelta(days=45),
                rows=[(910111 + n, "Buffalo Bills", 0.5)],
            )
        )
    return boards


@pytest.mark.parametrize("mid", PAGES)
async def test_last_years_and_next_years_boards_never_join(mid):
    alone, _ = await detail(mid, moved(), VERIFIED)
    beside, _ = await detail(mid, moved(extra=_other_editions()), VERIFIED)
    assert beside["contributing_sources"] == ALL_THREE
    assert _numbers(beside) == _numbers(alone)


@pytest.mark.parametrize("mid", [910001, 910002, 910101, 910102])
async def test_another_editions_own_page_never_borrows_this_ones_number(mid):
    payload, _ = await detail(mid, moved(extra=_other_editions()), VERIFIED)
    assert payload["representation"] == "source", payload["question_identity"]


@pytest.mark.parametrize(
    "kalshi_date,backstop",
    [
        (NEXT_YEARS_GAME, LAST_LEGAL_DAY),
        (GAME.game_at - timedelta(days=69), LAST_LEGAL_DAY),
        (GAME.game_at - timedelta(days=69), None),
    ],
    ids=["next_years_game", "before_the_game", "before_the_game_no_backstop"],
)
async def test_a_date_that_is_a_claim_still_refuses(kalshi_date, backstop):
    markets = moved(kalshi_date=kalshi_date, backstop=backstop)
    payload, _ = await detail(KALSHI_ID, markets, VERIFIED)
    assert payload["representation_fallback"] == "edition_mismatch"
    sportsbook, _ = await detail(ODDS_ID, markets, VERIFIED)
    assert sportsbook["contributing_sources"] == ["odds_api", "polymarket"]


def test_the_candidate_read_carries_both_dates_membership_compares():
    stmt = futures_routes._verified_title_candidates_stmt(NFL_TITLE, "2027", ODDS_ID)
    assert {"resolution_date", "expiration_time"} <= {
        c["name"] for c in stmt.column_descriptions
    }


def test_an_edition_nobody_reviewed_still_refuses():
    row = moved()[1]
    facts = futures_routes._verified_title_facts(row)
    assert member_of(NFL_TITLE, facts, NOW).instant == GAME.game_at
    unreviewed = replace(NFL_TITLE, games=())
    assert member_of(unreviewed, facts, NOW) == Refusal("edition_mismatch")


# ── the calendar is written by hand, so hold it to what is recorded ──────────


def test_the_reviewed_kickoff_is_the_one_both_venues_gave_in_october():
    assert kalshi_market().resolution_date == GAME.game_at
    sportsbook = datetime.fromisoformat(_anchor()["commence_time"])
    assert abs(sportsbook - GAME.game_at) <= NFL_TITLE.instant_tolerance


@pytest.mark.parametrize("spec", TITLE_QUESTIONS, ids=lambda s: s.competition)
def test_reviewed_seasons_carry_their_own_year_and_never_overlap(spec):
    assert spec.games
    for game in spec.games:
        assert game.opens < game.game_at
        assert game.edition == str(game.game_at.year)
    for earlier, later in pairwise(spec.games):
        assert earlier.game_at + spec.instant_tolerance < later.opens


def test_the_majors_calendar_gives_the_same_day_once_it_is_confirmed():
    rows = [
        e
        for e in load_calendar()
        if e.get("competition") == "super-bowl" and str(e["start"])[:4] == GAME.edition
    ]
    assert len(rows) == 1
    day = GAME.game_at.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    assert rows[0]["date_confidence"] != "confirmed" or str(rows[0]["start"]) == day


# ── a refusal is heard ───────────────────────────────────────────────────────


async def _refusals_logged(monkeypatch, caplog, markets, market) -> list[str]:
    monkeypatch.setenv("VERIFIED_TITLE_CACHE_SECONDS", "3600")
    futures_routes._VERIFIED_TITLE_CACHE.clear()
    try:
        with _at(), caplog.at_level(logging.WARNING, logger=futures_routes.logger.name):
            for _ in range(3):
                await futures_routes._resolve_verified_title(_DB(markets), market)
    finally:
        futures_routes._VERIFIED_TITLE_CACHE.clear()
    return [
        r.getMessage()
        for r in caplog.records
        if "verified_title refused" in r.getMessage()
    ]


async def test_a_title_left_on_one_source_is_logged_once_while_its_verdict_is_held(
    monkeypatch, caplog
):
    markets = moved(sportsbook=LAST_YEARS_GAME)
    (line,) = await _refusals_logged(monkeypatch, caplog, markets, markets[0])
    assert f"market_id={ODDS_ID} source=odds_api" in line
    assert line.endswith("reason=no_corroborating_venue")


@pytest.mark.parametrize(
    "market",
    [moved()[0], odds_market(status="resolved"), same_key_negatives()[0]],
    ids=["combined", "settled", "not_a_title"],
)
async def test_an_expected_answer_is_not_logged(monkeypatch, caplog, market):
    markets = [market, *moved()[1:]]
    assert await _refusals_logged(monkeypatch, caplog, markets, market) == []


# ── every other championship had the same Kalshi date fault ──────────────────

#: Made-up 2021 editions in the shape Kalshi sends today: no `expiration_time`,
#: `close_time` on the last legal day, and the venue's own estimate beside it.
CHAMPIONSHIPS = [
    "KXSB-21",
    "KXNBA-21",
    "KXNHL-21",
    "KXMLB-21",
    "KXNCAAF-21",
    "KXMARMAD-21",
]
ESTIMATE = datetime(2021, 6, 20, 14, tzinfo=timezone.utc)
LEGAL_END = datetime(2023, 6, 20, 14, tzinfo=timezone.utc)


def _leg(ticker, **over):
    leg = {
        "ticker": f"{ticker}-AAA",
        "event_ticker": ticker,
        "title": "Made-up Club",
        "status": "active",
        "close_time": LEGAL_END.isoformat(),
        "latest_expiration_time": LEGAL_END.isoformat(),
        "expected_expiration_time": ESTIMATE.isoformat(),
    }
    leg.update(over)
    return leg


@pytest.mark.parametrize("ticker", CHAMPIONSHIPS)
def test_the_poll_dates_a_championship_by_the_estimate_not_the_legal_end(ticker):
    parsed = KalshiAPIService()._parse_market(_leg(ticker))
    window = derive_resolution_window([parsed])
    assert window.resolution_date == ESTIMATE
    assert window.expiration_time == LEGAL_END, "the row keeps its backstop"


@pytest.mark.parametrize("ticker", CHAMPIONSHIPS)
def test_the_daily_sweep_dates_it_the_same_way(ticker):
    class _Venue:
        async def get_event(self, _ticker, with_nested_markets=True):
            return {"markets": [_leg(ticker)]}

        async def close(self):
            return None

    recorder: list = []
    row = (1, ticker, LEGAL_END, LEGAL_END, 1)
    asyncio.run(
        sweep.run_sweep(
            apply=True,
            limit=500,
            client_factory=_Venue,
            session_maker=lambda: _FakeSession(recorder, [row], (1, 0, 0, 1, 0)),
        )
    )
    (update,) = [p for s, p in recorder if s.strip().upper().startswith("UPDATE")]
    assert update["resolution_date"] == ESTIMATE
    assert update["expiration_time"] == LEGAL_END


def test_a_real_close_still_outranks_the_estimate():
    """Control: a leg that stopped trading keeps the day it stopped."""
    stopped = ESTIMATE - timedelta(days=30)
    parsed = KalshiAPIService()._parse_market(
        _leg("KXNBA-21", close_time=stopped.isoformat())
    )
    assert derive_resolution_window([parsed]).resolution_date == stopped


def test_the_old_field_name_is_still_read_when_it_is_sent():
    parsed = KalshiAPIService()._parse_market(
        _leg(
            "KXNBA-21",
            expiration_time=LEGAL_END.isoformat(),
            latest_expiration_time=None,
        )
    )
    assert parsed.expiration_time == LEGAL_END

"""#16549 (Call 582) — live NBA player lines exclude observed untradeable books.

Covers:
1. Unit rules for `live_player_book_is_untradeable(bid, ask)` — distinguishing
   an observed empty/one-sided/wide/crossed book from a missed read `(None, None)`.
2. Full `_build_game_markets` replay comparing `player_props` (list),
   `props_script`, `during_player_props` (grid), and `source_mark` /
   `contributors` (source sheet) on invented live NBA player lines:
   - one valid tight book beside an observed empty/missing-side/wide book
   - symmetric (Kalshi untradeable beside Polymarket tight)
   - missed read `(None, None)` not excluded
   - both valid tight books (combined blend)
   - both untradeable with leftover moved prices (fallback kept with age)
   - both missing `prob=None, bid=0, ask=1` (list omitted, grid unavailable)
   - recovery when the tight book returns
   - non-live & non-player-prop controls untouched
3. Stream (`_poly_book_is_untradeable` / `book_refutes_price`) and poll
   (`socket_book_price`) transitions across usable -> missing side / wide ->
   recovery, documenting the separate writer-side book-column persistence gap.
"""

import importlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest

from app.routes import events
from app.utils.event_props_matrix import live_player_book_is_untradeable
from app.utils.kalshi_empty_book import book_refutes_price
from tests.test_event_props_matrix_10236 import _db, _event, _market, _outcome

pm_task = importlib.import_module("app.tasks.polymarket")
pm_clob = importlib.import_module("app.tasks.venue_poll_pm_clob")

TIP = datetime(2026, 12, 23, 23, 0, tzinfo=timezone.utc)


@dataclass(frozen=True)
class Quote:
    current: float | None
    pin: float | None
    observed_minute: float
    changed_minute: float
    book: tuple[float | None, float | None] | None = None
    pin_minute: float = -10


def _at(minute: float) -> datetime:
    return TIP + timedelta(minutes=minute)


@pytest.fixture
def replay(monkeypatch):
    async def page(player, count, stat, kalshi, polymarket, *, live=True, extra_markets=()):
        now = _at(75 if live else -1)

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz) if tz else now.replace(tzinfo=None)

        monkeypatch.setattr(events, "datetime", FrozenDateTime)
        event = _event(status="live" if live else "scheduled", commence=TIP)
        event.sport.key = "basketball_nba"
        event.home_team_name, event.away_team_name = "Test Home", "Test Away"
        event.period = None
        event.home_score, event.away_score = (72, 63) if live else (None, None)

        series = {"Assists": "KXNBAAST", "Points": "KXNBAPTS"}[stat]
        markets, outcomes, observations = [], [], {}
        for mid, source, quote, market_name, outcome_name in (
            (
                61,
                "kalshi",
                kalshi,
                f"Test Away vs Test Home: {stat}",
                f"{player}: {count}+",
            ),
            (
                62,
                "polymarket",
                polymarket,
                f"{player}: {stat} O/U {count - 0.5}",
                "Over",
            ),
        ):
            if quote is None:
                continue
            oid = mid * 10 + 1
            pin = None
            if quote.pin is not None:
                pin = {
                    "outcomes": {str(oid): quote.pin},
                    "commence_time": TIP.isoformat(),
                    "observed_at": _at(quote.pin_minute).isoformat(),
                }
            market = _market(
                id=mid, name=market_name, source=source, commence=TIP, pin=pin
            )
            market.llm_sport_category = "basketball"
            if source == "kalshi":
                market.external_id = f"{series}-26DEC23TST"
            markets.append(market)
            outcome = _outcome(
                id=oid, market_id=mid, name=outcome_name, prob=quote.current
            )
            outcome.opening_probability = (
                quote.pin if quote.pin is not None else quote.current
            )
            outcome.price_changed_at = _at(quote.changed_minute)
            if quote.book is not None:
                outcome.current_yes_bid, outcome.current_yes_ask = quote.book
            else:
                outcome.current_yes_bid, outcome.current_yes_ask = None, None
            outcomes.append(outcome)
            observations[oid] = _at(quote.observed_minute)

        for em, eo, eobs in extra_markets:
            markets.append(em)
            outcomes.extend(eo)
            observations.update(eobs)

        payload, _, _ = await events._build_game_markets(
            event.id, _db(event, markets, outcomes, observations)
        )
        return payload

    return page


def _assert_all_surfaces(payload, chance, sources):
    (row,) = payload["player_props"]
    (script,) = payload["props_script"]
    assert row["over_probability"] == script["current"] == chance
    assert row["all_sources"] == sources
    assert row["source_count"] == len(sources)
    assert payload["during_player_props"] is not None
    (grid,) = payload["during_player_props"]["rows"]
    assert grid["current"]["probability"] == chance
    assert [c["source"] for c in grid["contributors"]] == sources
    expected_mark = "single" if len(sources) == 1 else "blend"
    assert row["source_mark"]["state"] == expected_mark
    assert script["source_mark"]["state"] == expected_mark
    assert grid["source_mark"]["state"] == expected_mark
    assert grid["current"]["basis"] == (
        "single_source" if len(sources) == 1 else "blend_mean"
    )
    assert grid["contributor_outcome_ids"] == row["contributor_outcome_ids"]
    assert "_untradeable_live_player_book" not in row
    assert "_untradeable_live_player_book" not in grid
    return row, script, grid


class TestLivePlayerBookPredicate:
    @pytest.mark.parametrize(
        "bid,ask",
        [
            (None, None),       # missed read: unknown book
            (0.52, 0.53),       # tight
            (0.50, 0.54),       # tight
            (0.31, 0.50),       # spread 0.19 < 0.20
        ],
    )
    def test_tradeable_or_unknown_book_returns_false(self, bid, ask):
        assert live_player_book_is_untradeable(bid, ask) is False

    @pytest.mark.parametrize(
        "bid,ask",
        [
            (None, 1.0),        # no bid, ask 100
            (None, 0.74),       # no bid, ask 74
            (0.25, None),       # bid present, no ask
            (0.0, 1.0),         # empty numeric 0/1
            (0.0, 0.74),        # zero bid, ask 74
            (0.05, 0.97),       # wide 0.92
            (0.30, 0.50),       # exact boundary 0.20
            (0.55, 0.50),       # crossed
        ],
    )
    def test_observed_empty_or_wide_book_returns_true(self, bid, ask):
        assert live_player_book_is_untradeable(bid, ask) is True


class TestLivePlayerLineReplay:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_book",
        [
            (None, 1.0),   # no bid, ask 100
            (0.0, 1.0),    # empty numeric
            (0.0, 0.74),   # zero bid, ask 74
            (0.05, 0.97),  # wide bid 5 / ask 97
        ],
    )
    async def test_valid_book_alone_beside_observed_empty_or_wide_book(self, replay, bad_book):
        payload = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.525, 0.40, 74, 70, book=(0.52, 0.53)),
            polymarket=Quote(0.036, 0.40, 73, 65, book=bad_book),
        )
        _assert_all_surfaces(payload, 0.525, ["kalshi"])

    @pytest.mark.asyncio
    async def test_symmetric_kalshi_untradeable_keeps_polymarket(self, replay):
        payload = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.10, 0.40, 74, 70, book=(0.05, 0.97)),
            polymarket=Quote(0.50, 0.40, 73, 65, book=(0.48, 0.52)),
        )
        _assert_all_surfaces(payload, 0.50, ["polymarket"])

    @pytest.mark.asyncio
    async def test_missed_read_none_none_is_not_excluded(self, replay):
        payload = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.525, 0.40, 74, 70, book=(0.52, 0.53)),
            polymarket=Quote(0.50, 0.40, 73, 65, book=None),
        )
        _assert_all_surfaces(payload, 0.5125, ["kalshi", "polymarket"])

    @pytest.mark.asyncio
    async def test_both_valid_tight_books_still_combine(self, replay):
        payload = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.525, 0.40, 74, 70, book=(0.52, 0.53)),
            polymarket=Quote(0.50, 0.40, 73, 65, book=(0.49, 0.51)),
        )
        _assert_all_surfaces(payload, 0.5125, ["kalshi", "polymarket"])

    @pytest.mark.asyncio
    async def test_both_untradeable_with_leftover_prices_keeps_fallback_with_age(self, replay):
        payload = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.525, 0.40, 74, 70, book=(0.05, 0.97)),
            polymarket=Quote(0.036, 0.40, 73, 65, book=(0.0, 0.74)),
        )
        row, _, grid = _assert_all_surfaces(payload, 0.2805, ["kalshi", "polymarket"])
        assert row["observed_at"] is not None
        assert grid["current"]["observed_at"] is not None

    @pytest.mark.asyncio
    async def test_both_missing_empty_books_omit_list_and_mark_grid_unavailable(self, replay):
        payload = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(None, None, 74, 70, book=(0.0, 1.0)),
            polymarket=Quote(None, None, 73, 65, book=(0.0, 1.0)),
        )
        assert payload["player_props"] == []
        # Grid only carries the Polymarket empty_live_player_ids leg as unavailable.
        (grid,) = payload["during_player_props"]["rows"]
        assert grid["current"]["state"] == "unavailable"
        assert grid["current"]["reason"] == "no_recent_probability"
        assert [c["probability"] for c in grid["contributors"]] == [None]

    @pytest.mark.asyncio
    async def test_recovery_recombines_both_sources(self, replay):
        empty_payload = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.525, 0.40, 74, 70, book=(0.52, 0.53)),
            polymarket=Quote(0.036, 0.40, 73, 65, book=(0.0, 0.74)),
        )
        _assert_all_surfaces(empty_payload, 0.525, ["kalshi"])

        recovered_payload = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.525, 0.40, 74, 70, book=(0.52, 0.53)),
            polymarket=Quote(0.52, 0.40, 75, 75, book=(0.50, 0.54)),
        )
        _assert_all_surfaces(recovered_payload, 0.5225, ["kalshi", "polymarket"])

    @pytest.mark.asyncio
    async def test_pregame_player_prop_and_non_prop_spread_are_untouched(self, replay):
        # Pregame NBA player prop (non-0.50 price so it avoids the existing
        # placeholder filter): live-only flag stays off, so both venues blend.
        pregame_payload = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.525, 0.525, -5, -10, book=(0.52, 0.53)),
            polymarket=Quote(0.44, 0.44, -5, -10, book=(0.05, 0.97)),
            live=False,
        )
        assert pregame_payload["during_player_props"] is None
        (pre_row,) = pregame_payload["player_props"]
        (pre_script,) = pregame_payload["props_script"]
        assert pre_row["over_probability"] == pre_script["current"] == 0.4825
        assert pre_row["all_sources"] == ["kalshi", "polymarket"]
        assert pre_row["source_count"] == 2
        assert pre_row["source_mark"]["state"] == "blend"
        assert pre_script["source_mark"]["state"] == "blend"
        assert "_untradeable_live_player_book" not in pre_row

        # Non-player-prop market (spread) with a wide book stays served untouched.
        spread_m = _market(
            id=99,
            name="Test Away vs Test Home: Spread",
            source="polymarket",
            commence=TIP,
            pin=None,
        )
        spread_m.llm_sport_category = "basketball"
        spread_o = _outcome(id=991, market_id=99, name="Test Home -3.5", prob=0.45)
        spread_o.current_yes_bid, spread_o.current_yes_ask = 0.05, 0.97
        live_payload = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.525, 0.40, 74, 70, book=(0.52, 0.53)),
            polymarket=Quote(0.036, 0.40, 73, 65, book=(0.0, 0.74)),
            extra_markets=[(spread_m, [spread_o], {991: _at(73)})],
        )
        _assert_all_surfaces(live_payload, 0.525, ["kalshi"])
        assert len(live_payload["spreads"]) == 1


class TestStreamAndPollBookTransitions:
    def test_usable_to_missing_or_wide_and_back_transitions(self):
        # Usable tight book
        assert pm_task._poly_book_is_untradeable(0.50, 0.54) is False
        assert pm_clob.socket_book_price(0.50, 0.54) == ("price", 0.52)

        # Missing side (no bid, ask 100)
        assert pm_task._poly_book_is_untradeable(None, 1.0) is True
        assert pm_clob.socket_book_price(None, 1.0) == ("no_book", None)
        assert book_refutes_price(None, 1.0, 0.036) is False

        # Empty / zero bid, ask 74 (0.005 lies inside)
        assert pm_task._poly_book_is_untradeable(0.0, 0.74) is True
        assert pm_clob.socket_book_price(0.0, 0.74) == ("wide", None)
        assert book_refutes_price(0.0, 0.74, 0.005) is False

        # Wide book (bid 5, ask 97 refutes 0.036)
        assert pm_task._poly_book_is_untradeable(0.05, 0.97) is True
        assert pm_clob.socket_book_price(0.05, 0.97) == ("wide", None)
        assert book_refutes_price(0.05, 0.97, 0.036) is True

        # Recovery back to tight book
        assert pm_task._poly_book_is_untradeable(0.50, 0.54) is False
        assert pm_clob.socket_book_price(0.50, 0.54) == ("price", 0.52)

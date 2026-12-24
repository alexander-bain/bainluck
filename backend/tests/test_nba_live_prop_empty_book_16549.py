"""#16549 (Call 582) — live NBA player lines exclude observed untradeable books.

Covers:
1. Unit rules for `live_player_book_is_untradeable(bid, ask)` — distinguishing
   an observed empty/one-sided/wide/crossed book from a missed read `(None, None)`.
2. Unit rules for `recent_live_prop_readings(...)` — preferring live tight
   books, then verified fallback readings, and returning `()` when both books
   are untradeable and unverified (never falling through to movement/recency).
3. Full `_build_game_markets` replay comparing `player_props` (list),
   `props_script`, `during_player_props` (grid), and `source_mark` /
   `contributors` (source sheet) on invented live NBA player lines:
   - one valid tight book beside an observed empty/missing-side/wide book
   - symmetric (Kalshi untradeable beside Polymarket tight)
   - missed read `(None, None)` not excluded
   - both valid tight books (combined blend)
   - 1 valid + 1 empty -> both untradeable (preserves last verified value &
     original clock, never blends leftovers) -> recovery (both directions)
   - both valid -> 1 drops while other moves -> other also drops (superseded
     dropped venue's earlier quote does not sneak back in)
   - both valid -> both drop simultaneously (preserves verified blend & clock)
   - never verified (both untradeable from start with leftover moved prices) ->
     list/script omitted, grid unavailable -> recovery to valid source
   - both missing `prob=None, bid=0, ask=1` -> list omitted, grid unavailable
   - single-venue NBA prop: untradeable -> unavailable; valid -> drop ->
     preserves verified value & clock -> recovery
   - non-live & non-player-prop controls untouched
4. Stream (`_poly_book_is_untradeable` / `book_refutes_price`) and poll
   (`socket_book_price`) transitions across usable -> missing side / wide ->
   recovery, documenting the separate writer-side book-column persistence gap.
"""

import importlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest

from app.routes import events
from app.utils.event_props_matrix import (
    clear_live_nba_verified_prop_cache,
    live_player_book_is_untradeable,
    recent_live_prop_readings,
)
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
    # Clear once per test — NEVER between sequential steps inside one test.
    clear_live_nba_verified_prop_cache()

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

    yield page
    clear_live_nba_verified_prop_cache()


def _assert_all_surfaces(payload, chance, sources, *, observed_at=None):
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
    if observed_at is not None:
        assert row["observed_at"] == observed_at
        assert grid["current"]["observed_at"] == observed_at
    assert "_untradeable_live_player_book" not in row
    assert "_verified_live_player_fallback" not in row
    assert "_untradeable_live_player_book" not in grid
    assert "_verified_live_player_fallback" not in grid
    return row, script, grid


def _assert_unavailable_all_surfaces(payload):
    assert payload["player_props"] == []
    assert payload["props_script"] == []
    assert payload["during_player_props"] is not None
    (grid,) = payload["during_player_props"]["rows"]
    assert grid["current"]["state"] == "unavailable"
    assert grid["current"]["reason"] == "no_recent_probability"
    assert grid["current"]["probability"] is None
    assert grid["current"]["observed_at"] is None
    assert all(c["probability"] is None for c in grid["contributors"])
    assert all(c["observed_at"] is None for c in grid["contributors"])
    assert grid["source_mark"]["state"] != "quote"
    assert grid["source_mark"]["state"] != "blend"
    assert grid["source_mark"]["state"] != "single"
    return grid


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


class TestRecentLivePropReadingsPrecedence:
    def test_two_untradeable_unverified_returns_empty_not_movement_fallback(self):
        first = {
            "contributor_outcome_ids": [1],
            "observed_at": _at(74).isoformat(),
            "_untradeable_live_player_book": True,
            "_verified_live_player_fallback": False,
        }
        second = {
            "contributor_outcome_ids": [2],
            "observed_at": _at(70).isoformat(),
            "_untradeable_live_player_book": True,
            "_verified_live_player_fallback": False,
        }
        # Even when movement and recency clearly favor `first`, return ().
        assert (
            recent_live_prop_readings(
                first, second, movements={1: True, 2: False}
            )
            == ()
        )

    def test_one_verified_fallback_wins_over_unverified_untradeable(self):
        unverified = {
            "contributor_outcome_ids": [1],
            "observed_at": _at(75).isoformat(),
            "_untradeable_live_player_book": True,
            "_verified_live_player_fallback": False,
        }
        verified = {
            "contributor_outcome_ids": [2],
            "observed_at": _at(70).isoformat(),
            "_untradeable_live_player_book": True,
            "_verified_live_player_fallback": True,
        }
        assert recent_live_prop_readings(unverified, verified) == (verified,)
        assert recent_live_prop_readings(verified, unverified) == (verified,)

    def test_two_verified_fallbacks_preserve_both_within_recency(self):
        first = {
            "contributor_outcome_ids": [1],
            "observed_at": _at(74).isoformat(),
            "_untradeable_live_player_book": True,
            "_verified_live_player_fallback": True,
        }
        second = {
            "contributor_outcome_ids": [2],
            "observed_at": _at(73).isoformat(),
            "_untradeable_live_player_book": True,
            "_verified_live_player_fallback": True,
        }
        assert recent_live_prop_readings(first, second) == (first, second)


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
        _assert_all_surfaces(payload, 0.525, ["kalshi"], observed_at=_at(74).isoformat())

    @pytest.mark.asyncio
    async def test_symmetric_kalshi_untradeable_keeps_polymarket(self, replay):
        payload = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.10, 0.40, 74, 70, book=(0.05, 0.97)),
            polymarket=Quote(0.50, 0.40, 73, 65, book=(0.48, 0.52)),
        )
        _assert_all_surfaces(payload, 0.50, ["polymarket"], observed_at=_at(73).isoformat())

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
    async def test_last_valid_kalshi_drops_preserves_verified_value_and_original_time(self, replay):
        # Step 1: Kalshi valid tight at t=74, Poly empty with leftover 0.036 at t=73.
        s1 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.525, 0.40, 74, 70, book=(0.52, 0.53)),
            polymarket=Quote(0.036, 0.40, 73, 65, book=(0.0, 0.74)),
        )
        _assert_all_surfaces(s1, 0.525, ["kalshi"], observed_at=_at(74).isoformat())

        # Step 2: Kalshi also loses its book at t=75 (junk leftover 0.12); Poly still empty.
        # Must preserve Kalshi's verified 0.525 at ORIGINAL t=74 (NOT blend 0.2805, NOT t=75).
        s2 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.12, 0.40, 75, 75, book=(0.05, 0.97)),
            polymarket=Quote(0.036, 0.40, 75, 65, book=(0.0, 0.74)),
        )
        _assert_all_surfaces(s2, 0.525, ["kalshi"], observed_at=_at(74).isoformat())

        # Step 3: Both recover with tight books -> combines fresh values & clocks.
        s3 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.525, 0.40, 76, 76, book=(0.52, 0.53)),
            polymarket=Quote(0.52, 0.40, 76, 76, book=(0.50, 0.54)),
        )
        _assert_all_surfaces(s3, 0.5225, ["kalshi", "polymarket"], observed_at=_at(76).isoformat())

    @pytest.mark.asyncio
    async def test_symmetric_last_valid_polymarket_drops_preserves_verified_and_recovers(self, replay):
        s1 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.10, 0.40, 74, 70, book=(0.05, 0.97)),
            polymarket=Quote(0.50, 0.40, 73, 65, book=(0.48, 0.52)),
        )
        _assert_all_surfaces(s1, 0.50, ["polymarket"], observed_at=_at(73).isoformat())

        s2 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.10, 0.40, 75, 70, book=(0.05, 0.97)),
            polymarket=Quote(0.036, 0.40, 75, 75, book=(0.0, 0.74)),
        )
        _assert_all_surfaces(s2, 0.50, ["polymarket"], observed_at=_at(73).isoformat())

        s3 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.54, 0.40, 76, 76, book=(0.52, 0.56)),
            polymarket=Quote(0.52, 0.40, 76, 76, book=(0.50, 0.54)),
        )
        _assert_all_surfaces(s3, 0.53, ["kalshi", "polymarket"], observed_at=_at(76).isoformat())

    @pytest.mark.asyncio
    async def test_dropped_venue_earlier_verified_quote_does_not_sneak_back_in(self, replay):
        # Step 1: Both valid tight (Kalshi 0.525 @ 74, Poly 0.50 @ 73).
        s1 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.525, 0.40, 74, 70, book=(0.52, 0.53)),
            polymarket=Quote(0.50, 0.40, 73, 65, book=(0.49, 0.51)),
        )
        _assert_all_surfaces(s1, 0.5125, ["kalshi", "polymarket"], observed_at=_at(73).isoformat())

        # Step 2: Poly drops its book while Kalshi stays tight and moves to 0.53 @ 74.5.
        # Poly's earlier verified quote (t=73) is evicted because Kalshi is active.
        s2 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.53, 0.40, 74.5, 74.5, book=(0.52, 0.54)),
            polymarket=Quote(0.036, 0.40, 74.5, 74.5, book=(0.0, 0.74)),
        )
        _assert_all_surfaces(s2, 0.53, ["kalshi"], observed_at=_at(74.5).isoformat())

        # Step 3: Kalshi also drops at t=75 -> preserves Kalshi's 0.53 @ 74.5 ONLY.
        s3 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.11, 0.40, 75, 75, book=(0.05, 0.97)),
            polymarket=Quote(0.036, 0.40, 75, 74.5, book=(0.0, 0.74)),
        )
        _assert_all_surfaces(s3, 0.53, ["kalshi"], observed_at=_at(74.5).isoformat())

    @pytest.mark.asyncio
    @pytest.mark.parametrize("last_good", ["kalshi", "polymarket"])
    async def test_last_good_empty_midpoint_repeated_preserves_verified_then_recovers(
        self, replay, last_good
    ):
        # Coordinator 8018484712: one tight book + other already empty ->
        # last good venue gets (0.0, 1.0) + 0.50 midpoint TWICE -> restore both.
        if last_good == "kalshi":
            s1 = await replay(
                "Test Guard",
                8,
                "Assists",
                kalshi=Quote(0.525, 0.40, 74, 70, book=(0.52, 0.53)),
                polymarket=Quote(0.036, 0.40, 73, 65, book=(0.0, 0.74)),
            )
            _assert_all_surfaces(s1, 0.525, ["kalshi"], observed_at=_at(74).isoformat())

            for minute in (75, 75.5):
                empty_read = await replay(
                    "Test Guard",
                    8,
                    "Assists",
                    kalshi=Quote(0.50, 0.40, minute, minute, book=(0.0, 1.0)),
                    polymarket=Quote(0.036, 0.40, minute, 65, book=(0.0, 0.74)),
                )
                _assert_all_surfaces(
                    empty_read, 0.525, ["kalshi"], observed_at=_at(74).isoformat()
                )
        else:
            s1 = await replay(
                "Test Guard",
                8,
                "Assists",
                kalshi=Quote(0.10, 0.40, 74, 70, book=(0.05, 0.97)),
                polymarket=Quote(0.50, 0.40, 73, 65, book=(0.48, 0.52)),
            )
            _assert_all_surfaces(
                s1, 0.50, ["polymarket"], observed_at=_at(73).isoformat()
            )

            for minute in (75, 75.5):
                empty_read = await replay(
                    "Test Guard",
                    8,
                    "Assists",
                    kalshi=Quote(0.10, 0.40, minute, 70, book=(0.05, 0.97)),
                    polymarket=Quote(0.50, 0.40, minute, minute, book=(0.0, 1.0)),
                )
                _assert_all_surfaces(
                    empty_read, 0.50, ["polymarket"], observed_at=_at(73).isoformat()
                )

        recovered = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.54, 0.40, 76, 76, book=(0.52, 0.56)),
            polymarket=Quote(0.52, 0.40, 76, 76, book=(0.50, 0.54)),
        )
        _assert_all_surfaces(
            recovered, 0.53, ["kalshi", "polymarket"], observed_at=_at(76).isoformat()
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("stat,line", [("Assists", 8), ("Points", 25)])
    @pytest.mark.parametrize(
        "sibling_book", [(0.0, 0.74), (0.05, 0.97), (None, 1.0)]
    )
    @pytest.mark.parametrize(
        "cleared_book", [(0.0, 1.0), (0.0, 0.74), (None, 0.74)]
    )
    async def test_kalshi_null_empty_or_one_sided_book_repeated_preserves_verified_and_original_time(
        self, replay, stat, line, sibling_book, cleared_book
    ):
        # Coordinator 8021565797 & 8021938418: Kalshi tight beside empty
        # Polymarket sibling, then 3 consecutive reads with prob=None and an
        # empty (0, 1) or one-sided (0, 0.74) / (None, 0.74) book (matching
        # `ask_with_zero_bid` + `record_kalshi_ask_ceilings` clearing the price).
        s1 = await replay(
            "Test Guard",
            line,
            stat,
            kalshi=Quote(0.525, 0.40, 74, 70, book=(0.52, 0.53)),
            polymarket=Quote(0.036, 0.40, 73, 65, book=sibling_book),
        )
        _assert_all_surfaces(s1, 0.525, ["kalshi"], observed_at=_at(74).isoformat())

        for minute in (75, 76, 77):
            null_read = await replay(
                "Test Guard",
                line,
                stat,
                kalshi=Quote(None, 0.40, minute, minute, book=cleared_book),
                polymarket=Quote(0.036, 0.40, minute, 65, book=sibling_book),
            )
            _assert_all_surfaces(
                null_read, 0.525, ["kalshi"], observed_at=_at(74).isoformat()
            )

        recovered = await replay(
            "Test Guard",
            line,
            stat,
            kalshi=Quote(0.54, 0.40, 78, 78, book=(0.52, 0.56)),
            polymarket=Quote(0.52, 0.40, 78, 78, book=(0.50, 0.54)),
        )
        _assert_all_surfaces(
            recovered, 0.53, ["kalshi", "polymarket"], observed_at=_at(78).isoformat()
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("cleared_book", [(0.0, 0.74), (None, 0.74), (0.25, None)])
    async def test_polymarket_null_one_sided_book_preserves_verified_and_cold_start_unavailable(
        self, replay, cleared_book
    ):
        # Cold start: never verified + one-sided null book -> unavailable.
        cold = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=None,
            polymarket=Quote(None, 0.40, 75, 75, book=cleared_book),
        )
        _assert_unavailable_all_surfaces(cold)

        # Verified then cleared to one-sided null book -> keeps verified + original time.
        s1 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.10, 0.40, 74, 70, book=(0.05, 0.97)),
            polymarket=Quote(0.50, 0.40, 73, 65, book=(0.48, 0.52)),
        )
        _assert_all_surfaces(s1, 0.50, ["polymarket"], observed_at=_at(73).isoformat())

        for minute in (75, 76, 77):
            null_read = await replay(
                "Test Guard",
                8,
                "Assists",
                kalshi=Quote(0.10, 0.40, minute, 70, book=(0.05, 0.97)),
                polymarket=Quote(None, 0.40, minute, minute, book=cleared_book),
            )
            _assert_all_surfaces(
                null_read, 0.50, ["polymarket"], observed_at=_at(73).isoformat()
            )

    @pytest.mark.asyncio
    async def test_kalshi_null_empty_first_visit_unavailable_and_real_team_total_excluded(
        self, replay
    ):
        # First visit: Kalshi null empty or one-sided book with no verified quote stays unavailable.
        for cleared_book in ((0.0, 1.0), (0.0, 0.74), (None, 0.74)):
            first_visit = await replay(
                "Test Guard",
                8,
                "Assists",
                kalshi=Quote(None, 0.40, 75, 75, book=cleared_book),
                polymarket=None,
            )
            _assert_unavailable_all_surfaces(first_visit)

        # Real team total with prob=None and empty or one-sided book must stay out of player grid.
        for tt_book in ((0.0, 1.0), (0.0, 0.74)):
            tt_m = _market(
                id=88,
                name="Test Away vs Test Home: Team Total Points",
                source="kalshi",
                commence=TIP,
                pin=None,
            )
            tt_m.llm_sport_category = "basketball"
            tt_m.external_id = "KXNBATEAMTOTAL-26DEC23TST"
            tt_o = _outcome(id=881, market_id=88, name="Test Home over 110.5", prob=None)
            tt_o.current_yes_bid, tt_o.current_yes_ask = tt_book
            with_tt = await replay(
                "Test Guard",
                8,
                "Assists",
                kalshi=Quote(0.525, 0.40, 74, 70, book=(0.52, 0.53)),
                polymarket=Quote(0.036, 0.40, 73, 65, book=(0.0, 0.74)),
                extra_markets=[(tt_m, [tt_o], {881: _at(74)})],
            )
            _assert_all_surfaces(
                with_tt, 0.525, ["kalshi"], observed_at=_at(74).isoformat()
            )
            assert len(with_tt["during_player_props"]["rows"]) == 1

    @pytest.mark.asyncio
    async def test_first_visit_empty_midpoint_without_verified_quote_is_unavailable(
        self, replay
    ):
        for k_quote, p_quote in (
            (
                Quote(0.50, 0.40, 75, 75, book=(0.0, 1.0)),
                Quote(0.50, 0.40, 75, 75, book=(0.0, 1.0)),
            ),
            (
                Quote(0.50, 0.40, 75, 75, book=(0.0, 1.0)),
                None,
            ),
            (
                None,
                Quote(0.50, 0.40, 75, 75, book=(0.0, 1.0)),
            ),
        ):
            payload = await replay("Test Guard", 8, "Assists", kalshi=k_quote, polymarket=p_quote)
            _assert_unavailable_all_surfaces(payload)

    @pytest.mark.asyncio
    async def test_both_valid_drop_simultaneously_preserves_verified_blend_and_clock(self, replay):
        s1 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.525, 0.40, 74, 70, book=(0.52, 0.53)),
            polymarket=Quote(0.50, 0.40, 73, 65, book=(0.49, 0.51)),
        )
        _assert_all_surfaces(s1, 0.5125, ["kalshi", "polymarket"], observed_at=_at(73).isoformat())

        s2 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.01, 0.40, 75, 75, book=(0.0, 1.0)),
            polymarket=Quote(0.99, 0.40, 75, 75, book=(0.05, 0.97)),
        )
        _assert_all_surfaces(s2, 0.5125, ["kalshi", "polymarket"], observed_at=_at(73).isoformat())

    @pytest.mark.asyncio
    async def test_both_untradeable_never_verified_shows_unavailable_then_recovers(self, replay):
        s1 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.525, 0.40, 74, 70, book=(0.05, 0.97)),
            polymarket=Quote(0.036, 0.40, 73, 65, book=(0.0, 0.74)),
        )
        _assert_unavailable_all_surfaces(s1)

        s2 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.525, 0.40, 75, 75, book=(0.52, 0.53)),
            polymarket=Quote(0.036, 0.40, 75, 65, book=(0.0, 0.74)),
        )
        _assert_all_surfaces(s2, 0.525, ["kalshi"], observed_at=_at(75).isoformat())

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
        # Grid carries both Kalshi and Polymarket empty_live_player_ids legs as unavailable.
        (grid,) = payload["during_player_props"]["rows"]
        assert grid["current"]["state"] == "unavailable"
        assert grid["current"]["reason"] == "no_recent_probability"
        assert [c["source"] for c in grid["contributors"]] == ["kalshi", "polymarket"]
        assert [c["probability"] for c in grid["contributors"]] == [None, None]

    @pytest.mark.asyncio
    async def test_single_venue_untradeable_unavailable_then_verified_preserved(self, replay):
        # Unverified single venue with wide book -> unavailable across all surfaces.
        s1 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.525, 0.40, 74, 70, book=(0.05, 0.97)),
            polymarket=None,
        )
        _assert_unavailable_all_surfaces(s1)

        # Valid tight book arrives -> served fresh.
        s2 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.54, 0.40, 75, 75, book=(0.52, 0.56)),
            polymarket=None,
        )
        (row,) = s2["player_props"]
        assert row["over_probability"] == 0.54
        assert row["observed_at"] == _at(75).isoformat()
        (grid,) = s2["during_player_props"]["rows"]
        assert grid["current"]["probability"] == 0.54
        assert grid["current"]["observed_at"] == _at(75).isoformat()

        # Book drops at t=76 with leftover 0.12 -> preserves 0.54 @ t=75.
        s3 = await replay(
            "Test Guard",
            8,
            "Assists",
            kalshi=Quote(0.12, 0.40, 76, 76, book=(0.05, 0.97)),
            polymarket=None,
        )
        (row,) = s3["player_props"]
        assert row["over_probability"] == 0.54
        assert row["observed_at"] == _at(75).isoformat()
        (grid,) = s3["during_player_props"]["rows"]
        assert grid["current"]["probability"] == 0.54
        assert grid["current"]["observed_at"] == _at(75).isoformat()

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
        assert "_verified_live_player_fallback" not in pre_row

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

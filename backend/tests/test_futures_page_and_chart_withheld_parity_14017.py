"""#14017 — futures page and chart share one withheld/completeness rule.

Before #13738 (`0a59f99220`), both `_format_market_detail` and
`get_futures_history` set `field_complete = not withheld_ids` (#7103 / #7747).
#13738 added `zero_bid_outcome_ids` to `_withheld_price_outcome_ids` and taught
`_format_market_detail` (and `_apply_verified_title_to_detail` and Discover
cards) that fresh Kalshi zero-bid asks carry zero share and leave the priced
distribution complete (`field_complete = True`, `book_backed = True`), while
leaving `get_futures_history` on the old `_field_complete = not _withheld_ids`
gate — causing market 181 to show Georgia at 0.27898551 on the page and 0.385
on the chart.

These tests hold `_format_market_detail` / `_apply_verified_title_to_detail`
and `get_futures_history` together across all five parity regimes.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.routes import futures as futures_route
from app.utils.futures_verified_title import Refusal


class _Result:
    def __init__(self, value=None, rows=()):
        self._value = value
        self._rows = list(rows)

    def scalar_one_or_none(self):
        return self._value

    def scalar(self):
        return self._value

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)

    def unique(self):
        return self


class _Session:
    """Routes futures market and snapshot queries cleanly without external DB."""

    def __init__(self, market, snapshots=()):
        self._market = market
        self._snapshots = list(snapshots)

    async def execute(self, statement):
        sql = str(statement).upper()
        if "FROM FUTURES_MARKETS" in sql and "JOIN FUTURES_OUTCOMES" not in sql:
            return _Result(value=self._market)
        if "FROM FUTURES_ODDS_SNAPSHOTS" in sql:
            return _Result(rows=self._snapshots)
        return _Result(rows=())


def _outcome(
    oid: int,
    name: str,
    prob: float | None,
    *,
    yes_bid: float | None,
    yes_ask: float | None,
    last_updated: datetime,
    price_changed_at: datetime | None = None,
    is_winner: bool | None = None,
    resolution_source: str | None = None,
    last_price: float | None = None,
):
    return SimpleNamespace(
        id=oid,
        name=name,
        external_id=f"KXCFP-27-{oid}",
        team_id=None,
        current_probability=prob,
        current_american_odds=None,
        opening_probability=None,
        opening_american_odds=None,
        probability_change_24h=None,
        rank=oid,
        rank_change_24h=None,
        current_yes_bid=yes_bid,
        current_yes_ask=yes_ask,
        last_price=last_price,
        is_winner=is_winner,
        resolution_source=resolution_source,
        opening_captured_at=None,
        last_updated=last_updated,
        price_changed_at=price_changed_at,
    )


def _market(outcomes, *, source: str = "kalshi", name: str = "College Football National Championship Winner"):
    return SimpleNamespace(
        id=181,
        name=name,
        description=name,
        sport=None,
        sport_name=None,
        category="sports",
        llm_sport_category="football",
        status="open",
        source=source,
        external_id="KXCFP-27",
        market_type="championship",
        mutually_exclusive=True,
        commence_time=None,
        resolution_date=None,
        outcomes=list(outcomes),
        bookmakers=[source],
        category_tags=[],
        created_at=None,
        updated_at=None,
        group_id=None,
        canonical_market_key=None,
        hook_description=None,
        image_url=None,
        market_metadata={
            "shape": {
                "shape": "field",
                "exhaustive": True,
                "expected_winners": 1,
                "outcome_relation": "competitors",
                "confidence": "high",
            }
        },
        group_type=None,
    )


def _snap(
    oid: int,
    captured_at: datetime,
    prob: float,
    *,
    bookmaker: str = "kalshi",
    yes_bid: float | None = 0.01,
    yes_ask: float | None = 0.02,
    last_price: float | None = None,
):
    return SimpleNamespace(
        outcome_id=oid,
        bookmaker=bookmaker,
        probability=prob,
        yes_bid=yes_bid,
        yes_ask=yes_ask,
        last_price=last_price,
        captured_at=captured_at,
    )


def _patch_history_io(monkeypatch, *, venue=None):
    async def _no_grammy(*_a, **_kw):
        return {}

    async def _no_refuted(*_a, **_kw):
        return set()

    async def _empty_trade(*_a, **_kw):
        return {}

    async def _empty_out(*_a, **_kw):
        return {}

    async def _stub_venue(*_a, **_kw):
        if venue is not None:
            return venue
        v = futures_route._GenericVenueHistory()
        v.applicable = False
        return v

    monkeypatch.setattr(futures_route, "grammy_nominee_fields", _no_grammy)
    monkeypatch.setattr(futures_route, "_refuted_midpoint_outcome_ids", _no_refuted)
    monkeypatch.setattr(futures_route, "_newest_kalshi_trades", _empty_trade)
    monkeypatch.setattr(futures_route, "out_legs_by_market", _empty_out)
    monkeypatch.setattr(futures_route, "_load_generic_venue_history", _stub_venue)


async def _detail_and_chart(monkeypatch, market, snapshots, *, outcome_id=None, top_n=10, venue=None):
    _patch_history_io(monkeypatch, venue=venue)
    db = _Session(market, snapshots)
    withheld = await futures_route._withheld_price_outcome_ids(db, market)
    detail = futures_route._format_market_detail(
        market,
        None,
        withheld,
        unsupported_opening_ids=set(),
    )
    futures_route._apply_verified_title_to_detail(
        detail, Refusal("no_corroborating_venue"), market
    )
    history = await futures_route.get_futures_history(
        market.id,
        outcome_id=outcome_id,
        hours=24,
        top_n=top_n,
        champion=None,
        db=db,
    )
    return detail, history


def _last_by_name(history_payload: dict) -> dict[str, float]:
    return {
        entry["name"]: entry["history"][-1]["probability"]
        for entry in history_payload["outcomes"]
        if entry["history"]
    }


def _detail_by_name(detail_payload: dict) -> dict[str, float | None]:
    return {row["name"]: row["probability"] for row in detail_payload["outcomes"]}


class TestMarket181FreshZeroBidParity:
    """Market 181 shape: 51 bid-backed legs summing to 1.38 + 2 fresh zero-bid legs."""

    @staticmethod
    def _build_181_board():
        now = datetime.now(timezone.utc) - timedelta(minutes=5)
        # Georgia 0.385, Notre Dame 0.185, Texas 0.125, Miami 0.075, Utah 0.045,
        # Indiana 0.045, Tennessee 0.035, Wake 0.035, 4 at 0.015 (= 0.060),
        # and 39 bid-backed legs at 0.010 (= 0.390). Total priced = 1.380.
        priced_specs = [
            (973, "Georgia", 0.385),
            (988, "Notre Dame", 0.185),
            (977, "Texas", 0.125),
            (994, "Miami (FL)", 0.075),
            (969, "Utah", 0.045),
            (1000, "Indiana", 0.045),
            (978, "Tennessee", 0.035),
            (1001, "Wake Forest", 0.035),
            (976, "Texas Tech", 0.015),
            (1014, "Alabama", 0.015),
            (1008, "BYU", 0.015),
            (999, "Iowa", 0.015),
        ]
        for idx in range(39):
            priced_specs.append((2000 + idx, f"Contender {idx}", 0.01))

        outcomes = [
            _outcome(
                oid,
                name,
                prob,
                yes_bid=max(0.001, prob - 0.005),
                yes_ask=min(0.999, prob + 0.005),
                last_updated=now,
            )
            for oid, name, prob in priced_specs
        ]
        t_cleared = now - timedelta(minutes=20)
        outcomes.extend(
            [
                _outcome(
                    254415640,
                    "UCLA",
                    None,
                    yes_bid=0,
                    yes_ask=0.01,
                    last_updated=now,
                    price_changed_at=t_cleared,
                ),
                _outcome(
                    235955303,
                    "Mississippi St.",
                    None,
                    yes_bid=0,
                    yes_ask=0.01,
                    last_updated=now,
                    price_changed_at=t_cleared,
                ),
            ]
        )
        market = _market(outcomes)

        # Two historical ticks inside 24h:
        # - t1: full board plus zero-bid legs recorded at yes_bid=0.0
        # - t2 (final): only Georgia ticks (cleared zero-bid legs absent from column)
        t1 = now - timedelta(hours=3)
        t2 = now - timedelta(minutes=2)
        snaps = [
            _snap(
                oid,
                t1,
                prob,
                yes_bid=max(0.001, prob - 0.005),
                yes_ask=min(0.999, prob + 0.005),
                last_price=prob,
            )
            for oid, _name, prob in priced_specs
        ]
        # Before UCLA was cleared it had a yes_bid=0 / yes_ask=0.01 row
        snaps.append(_snap(254415640, t1, 0.01, yes_bid=0.0, yes_ask=0.01, last_price=0.01))
        snaps.append(_snap(235955303, t1, 0.01, yes_bid=0.0, yes_ask=0.01, last_price=0.01))
        snaps.append(_snap(973, t2, 0.385, yes_bid=0.38, yes_ask=0.39, last_price=0.385))
        return market, snaps

    @pytest.mark.parametrize("outcome_id", [None, 973])
    async def test_page_and_chart_both_divide_181_by_1_38(self, monkeypatch, outcome_id):
        market, snaps = self._build_181_board()
        detail, history = await _detail_and_chart(
            monkeypatch, market, snaps, outcome_id=outcome_id, top_n=10
        )
        detail_probs = _detail_by_name(detail)
        chart_probs = _last_by_name(history)

        assert detail["prices_withheld"] == 2
        assert detail_probs["Georgia"] == pytest.approx(0.385 / 1.38, abs=1e-7)
        assert chart_probs["Georgia"] == pytest.approx(detail_probs["Georgia"], abs=1e-7)
        if outcome_id is None:
            for team in ("Notre Dame", "Texas"):
                assert chart_probs[team] == pytest.approx(detail_probs[team], abs=1e-7)


class TestOtherWithheldAndScaleParityCases:
    async def test_dropped_zero_bid_snapshot_does_not_poison_field_scaling(self, monkeypatch):
        """A historical yes_bid=0, yes_ask=0.05 point refused by #5898 leaves the field scalable."""
        now = datetime.now(timezone.utc) - timedelta(minutes=5)
        outcomes = [
            _outcome(1, "Alpha", 0.72, yes_bid=0.70, yes_ask=0.74, last_updated=now),
            _outcome(2, "Beta", 0.48, yes_bid=0.46, yes_ask=0.50, last_updated=now),
            _outcome(3, "Gamma", None, yes_bid=0, yes_ask=0.05, last_updated=now, price_changed_at=now - timedelta(minutes=10)),
        ]
        market = _market(outcomes)
        t1 = now - timedelta(hours=2)
        snaps = [
            _snap(1, t1, 0.72, yes_bid=0.70, yes_ask=0.74, last_price=0.72),
            _snap(2, t1, 0.48, yes_bid=0.46, yes_ask=0.50, last_price=0.48),
            # yes_bid=0, prob=0.05 triggers #5898 drop when in_exclusive_field=True
            _snap(3, t1, 0.05, yes_bid=0.0, yes_ask=0.05, last_price=None),
        ]
        detail, history = await _detail_and_chart(monkeypatch, market, snaps, top_n=10)
        detail_probs = _detail_by_name(detail)
        chart_probs = _last_by_name(history)

        assert detail_probs["Alpha"] == pytest.approx(0.72 / 1.20, abs=1e-7)
        assert chart_probs["Alpha"] == pytest.approx(detail_probs["Alpha"], abs=1e-7)
        assert chart_probs["Beta"] == pytest.approx(detail_probs["Beta"], abs=1e-7)

    async def test_downward_only_with_zero_bid_keeps_both_page_and_chart_raw(self, monkeypatch):
        """Under-round priced mass (0.625 + 0.185 = 0.81) beside a zero-bid refuses scaling on both."""
        now = datetime.now(timezone.utc) - timedelta(minutes=5)
        outcomes = [
            _outcome(1, "Alpha", 0.625, yes_bid=0.61, yes_ask=0.64, last_updated=now),
            _outcome(2, "Beta", 0.185, yes_bid=0.17, yes_ask=0.20, last_updated=now),
            _outcome(3, "Ceiling", None, yes_bid=0, yes_ask=0.05, last_updated=now),
        ]
        market = _market(outcomes)
        t1 = now - timedelta(hours=2)
        snaps = [
            _snap(1, t1, 0.625, yes_bid=0.61, yes_ask=0.64, last_price=0.625),
            _snap(2, t1, 0.185, yes_bid=0.17, yes_ask=0.20, last_price=0.185),
        ]
        detail, history = await _detail_and_chart(monkeypatch, market, snaps, top_n=10)
        detail_probs = _detail_by_name(detail)
        chart_probs = _last_by_name(history)

        assert detail_probs["Alpha"] == pytest.approx(0.625, abs=1e-7)
        assert chart_probs["Alpha"] == pytest.approx(0.625, abs=1e-7)
        assert chart_probs["Beta"] == pytest.approx(0.185, abs=1e-7)

    @pytest.mark.parametrize(
        "withhold_kind",
        ["stale_zero_bid", "non_zero_bid_unbacked_ask", "bookless_null"],
    )
    async def test_unknown_mass_keeps_both_page_and_chart_raw(self, monkeypatch, withhold_kind):
        """Unknown withheld mass disables scaling on BOTH page and chart."""
        now = datetime.now(timezone.utc) - timedelta(minutes=5)
        if withhold_kind == "stale_zero_bid":
            withheld_row = _outcome(
                3, "StaleLeg", None, yes_bid=0, yes_ask=0.05,
                last_updated=now - timedelta(days=10),
            )
            snaps = [
                _snap(1, now - timedelta(hours=2), 0.72, yes_bid=0.70, yes_ask=0.74, last_price=0.72),
                _snap(2, now - timedelta(hours=2), 0.48, yes_bid=0.46, yes_ask=0.50, last_price=0.48),
                _snap(3, now - timedelta(days=10), 0.05, yes_bid=0.0, yes_ask=0.05, last_price=0.05),
            ]
        elif withhold_kind == "non_zero_bid_unbacked_ask":
            withheld_row = _outcome(
                3, "UnbackedAsk", 0.74, yes_bid=0.04, yes_ask=0.74, last_updated=now, last_price=0.74,
            )
            snaps = [
                _snap(1, now - timedelta(hours=2), 0.72, yes_bid=0.70, yes_ask=0.74, last_price=0.72),
                _snap(2, now - timedelta(hours=2), 0.48, yes_bid=0.46, yes_ask=0.50, last_price=0.48),
                _snap(3, now - timedelta(hours=2), 0.74, yes_bid=0.04, yes_ask=0.74, last_price=0.74),
            ]
        else:
            # Bookless null leg (no yes_bid/yes_ask evidence) cannot prove zero share
            withheld_row = _outcome(
                3, "MissingQuote", None, yes_bid=None, yes_ask=None, last_updated=now,
                price_changed_at=now - timedelta(minutes=30),
            )
            snaps = [
                _snap(1, now - timedelta(hours=2), 0.72, yes_bid=0.70, yes_ask=0.74, last_price=0.72),
                _snap(2, now - timedelta(hours=2), 0.48, yes_bid=0.46, yes_ask=0.50, last_price=0.48),
                _snap(3, now - timedelta(hours=2), 0.05, yes_bid=None, yes_ask=None, last_price=None),
                # Current tick after MissingQuote went unpriced
                _snap(1, now - timedelta(minutes=2), 0.72, yes_bid=0.70, yes_ask=0.74, last_price=0.72),
            ]

        outcomes = [
            _outcome(1, "Alpha", 0.72, yes_bid=0.70, yes_ask=0.74, last_updated=now),
            _outcome(2, "Beta", 0.48, yes_bid=0.46, yes_ask=0.50, last_updated=now),
            withheld_row,
        ]
        market = _market(outcomes)
        detail, history = await _detail_and_chart(monkeypatch, market, snaps, top_n=10)
        detail_probs = _detail_by_name(detail)
        chart_probs = _last_by_name(history)

        assert detail_probs["Alpha"] == pytest.approx(0.72, abs=1e-7)
        assert chart_probs["Alpha"] == pytest.approx(detail_probs["Alpha"], abs=1e-7)
        assert chart_probs["Beta"] == pytest.approx(detail_probs["Beta"], abs=1e-7)

    async def test_venue_history_without_book_is_refused_if_it_would_leave_line_unscaled(self, monkeypatch):
        """Raw candlesticks lacking yes_bid cannot splice a 0.385 sawtooth onto a 0.279 chart."""
        market, snaps = TestMarket181FreshZeroBidParity._build_181_board()
        t_candle = datetime.now(timezone.utc) - timedelta(minutes=1)
        venue = futures_route._GenericVenueHistory()
        venue.applicable = True
        venue.state = "warm"
        venue.tier = "cache"
        # Even if candles covered every leg of the market, 39 legs at 0.01 lack
        # yes_bid so display_probability_divisor returns None (0.99 < 1.0).
        venue.rows = {
            o.id: [
                SimpleNamespace(
                    outcome_id=o.id,
                    captured_at=t_candle,
                    probability=o.current_probability if o.current_probability is not None else 0.01,
                    bookmaker="kalshi",
                )
            ]
            for o in market.outcomes
        }

        detail, history = await _detail_and_chart(
            monkeypatch, market, snaps, outcome_id=973, venue=venue
        )
        detail_probs = _detail_by_name(detail)
        chart_probs = _last_by_name(history)

        assert history["venue_history"]["points_served"] == 0
        assert chart_probs["Georgia"] == pytest.approx(detail_probs["Georgia"], abs=1e-7)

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
from tests.test_futures_verified_title_9387 import _at as freeze_time


@pytest.fixture
def rain_book_observed_at():
    observed_at = datetime(2026, 12, 4, 1, tzinfo=timezone.utc)
    with freeze_time(observed_at + timedelta(minutes=2)):
        yield observed_at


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
        if "FROM FUTURES_MARKETS" in sql and (
            "JOIN FUTURES_OUTCOMES" not in sql or "WHERE FUTURES_MARKETS.ID =" in sql
        ):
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

        if withhold_kind == "non_zero_bid_unbacked_ask":
            assert detail_probs["Alpha"] == pytest.approx(0.72, abs=1e-7)
            assert chart_probs["Alpha"] == pytest.approx(0.72, abs=1e-7)
            assert chart_probs["Beta"] == pytest.approx(0.48, abs=1e-7)
        else:
            # Call 299 amended (#12538 / #15539): when the board is capped (> 100%, <= 160%),
            # both the page and the chart draw on the board's scale (0.60 and 0.40).
            assert detail_probs["Alpha"] == pytest.approx(0.60, abs=1e-7)
            assert chart_probs["Alpha"] == pytest.approx(0.60, abs=1e-7)
            assert chart_probs["Beta"] == pytest.approx(0.40, abs=1e-7)

    async def test_flat_line_draws_no_step_when_peer_crosses_100(self, monkeypatch):
        """Deciding scale per board means a flat line draws no step when a peer crosses 100%."""
        now = datetime.now(timezone.utc) - timedelta(minutes=5)
        snaps = [
            # t1: Alpha=0.50, Beta=0.45 (sum=0.95 <= 1.0)
            _snap(1, now - timedelta(hours=2), 0.50, yes_bid=0.48, yes_ask=0.52, last_price=0.50),
            _snap(2, now - timedelta(hours=2), 0.45, yes_bid=0.43, yes_ask=0.47, last_price=0.45),
            # t2: Alpha=0.50 (flat!), Beta=0.55 (sum=1.05 > 1.0)
            _snap(1, now - timedelta(minutes=2), 0.50, yes_bid=0.48, yes_ask=0.52, last_price=0.50),
            _snap(2, now - timedelta(minutes=2), 0.55, yes_bid=0.53, yes_ask=0.57, last_price=0.55),
        ]
        outcomes = [
            _outcome(1, "Alpha", 0.50, yes_bid=0.48, yes_ask=0.52, last_updated=now),
            _outcome(2, "Beta", 0.55, yes_bid=0.53, yes_ask=0.57, last_updated=now),
            _outcome(3, "MissingQuote", None, yes_bid=None, yes_ask=None, last_updated=now, price_changed_at=now - timedelta(minutes=30)),
        ]
        market = _market(outcomes)
        detail, history = await _detail_and_chart(monkeypatch, market, snaps, top_n=10)
        detail_probs = _detail_by_name(detail)
        alpha_entry = next(e for e in history["outcomes"] if e["name"] == "Alpha")
        alpha_points = [pt["probability"] for pt in alpha_entry["history"]]
        assert len(alpha_points) == 2
        expected = 0.50 / 1.05
        assert alpha_points[0] == pytest.approx(expected, abs=1e-6)
        assert alpha_points[1] == pytest.approx(expected, abs=1e-6)
        assert alpha_points[1] == pytest.approx(detail_probs["Alpha"], abs=1e-6)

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


class TestMarket181ProductionShapeParity:
    """Exact Nov 30 production shape of market 181: 12 bid-backed (0.990) + 41 zero-bid (39 ungradeable_result + 2 NULL)."""

    @staticmethod
    def _build_prod_181_board(*, georgia_prob: float = 0.385, notre_dame_prob: float = 0.185):
        now = datetime.now(timezone.utc) - timedelta(minutes=2)
        ungradeable_bid_backed = [
            (973, "Georgia", georgia_prob, round(georgia_prob - 0.005, 4), round(georgia_prob + 0.005, 4)),
            (988, "Notre Dame", notre_dame_prob, round(notre_dame_prob - 0.005, 4), round(notre_dame_prob + 0.005, 4)),
            (977, "Texas", 0.125, 0.12, 0.13),
            (994, "Miami (FL)", 0.075, 0.07, 0.08),
            (969, "Utah", 0.045, 0.04, 0.05),
            (1000, "Indiana", 0.045, 0.04, 0.05),
            (978, "Tennessee", 0.035, 0.03, 0.04),
            (976, "Texas Tech", 0.015, 0.01, 0.02),
            (999, "Iowa", 0.015, 0.01, 0.02),
            (1008, "BYU", 0.015, 0.01, 0.02),
            (1014, "Alabama", 0.015, 0.01, 0.02),
        ]
        null_bid_backed = [
            (1015, "Oregon St.", 0.035, 0.03, 0.04),
        ]
        null_zero_bid = [
            (235955303, "Mississippi St."),
            (254415640, "UCLA"),
        ]

        outcomes = [
            _outcome(
                oid,
                name,
                prob,
                yes_bid=bid,
                yes_ask=ask,
                last_updated=now,
                resolution_source="ungradeable_result",
                is_winner=False,
            )
            for oid, name, prob, bid, ask in ungradeable_bid_backed
        ]
        for oid, name, prob, bid, ask in null_bid_backed:
            outcomes.append(
                _outcome(
                    oid,
                    name,
                    prob,
                    yes_bid=bid,
                    yes_ask=ask,
                    last_updated=now,
                    resolution_source=None,
                    is_winner=None,
                )
            )
        # First of ungradeable_zero_bid is (965, "Washington")
        outcomes.append(
            _outcome(
                965,
                "Washington",
                0.01,
                yes_bid=0.0,
                yes_ask=0.01,
                last_updated=now,
                resolution_source="ungradeable_result",
                is_winner=False,
            )
        )
        for idx in range(38):
            outcomes.append(
                _outcome(
                    2000 + idx,
                    f"Team {idx}",
                    0.01,
                    yes_bid=0.0,
                    yes_ask=0.01,
                    last_updated=now,
                    resolution_source="ungradeable_result",
                    is_winner=False,
                )
            )
        for oid, name in null_zero_bid:
            outcomes.append(
                _outcome(
                    oid,
                    name,
                    0.01,
                    yes_bid=0.0,
                    yes_ask=0.01,
                    last_updated=now,
                    resolution_source=None,
                    is_winner=None,
                )
            )

        market = _market(outcomes)
        t1 = now - timedelta(hours=3)
        t2 = now - timedelta(minutes=1)
        snaps = []
        for ts in (t1, t2):
            for o in outcomes:
                snaps.append(
                    _snap(
                        o.id,
                        ts,
                        float(o.current_probability),
                        yes_bid=float(o.current_yes_bid),
                        yes_ask=float(o.current_yes_ask),
                        last_price=float(o.current_probability),
                    )
                )
        return market, snaps, t1, t2

    async def test_market_181_production_shape_page_and_chart_agree_and_no_bid_chart_empty(
        self, monkeypatch
    ):
        market, snaps, _t1, _t2 = self._build_prod_181_board()
        detail, history = await _detail_and_chart(monkeypatch, market, snaps, top_n=10)
        detail_probs = _detail_by_name(detail)
        chart_probs = _last_by_name(history)

        assert detail["prices_withheld"] == 41
        no_bid_rows = [r for r in detail["outcomes"] if r.get("kalshi_no_bid")]
        assert len(no_bid_rows) == 41
        assert all(r["probability"] is None for r in no_bid_rows)

        assert detail_probs["Georgia"] == pytest.approx(0.385, abs=1e-7)
        for team in ("Georgia", "Notre Dame", "Texas", "Miami (FL)"):
            assert chart_probs[team] == pytest.approx(detail_probs[team], abs=1e-7)

        # Georgia single-outcome chart also ends at 0.385 (matching the page).
        _, georgia_single = await _detail_and_chart(
            monkeypatch, market, snaps, outcome_id=973, top_n=10
        )
        assert _last_by_name(georgia_single)["Georgia"] == pytest.approx(0.385, abs=1e-7)

        # Withheld zero-bid legs (both NULL and 'ungradeable_result') do not print 0.01 on their own charts.
        for no_bid_oid in (254415640, 235955303, 965):
            _, single = await _detail_and_chart(
                monkeypatch, market, snaps, outcome_id=no_bid_oid, top_n=10
            )
            assert _last_by_name(single) == {}
            assert all(not entry["history"] for entry in single["outcomes"])

    async def test_no_bid_outcome_keeps_prior_bid_backed_points_and_drops_zero_bid_tail(
        self, monkeypatch
    ):
        market, snaps, t1, t2 = self._build_prod_181_board()
        # UCLA (254415640) had a real two-sided quote at t1, then went zero-bid at t2.
        snaps = [
            _snap(254415640, t1, 0.025, yes_bid=0.02, yes_ask=0.03, last_price=0.025)
            if (s.outcome_id == 254415640 and s.captured_at == t1)
            else s
            for s in snaps
        ]
        # Give t1 a 0.990 + 0.015? Wait: at t1 UCLA has yes_bid=0.02, total = 0.990 + 0.025 = 1.015 (over 100%, downward scale applies cleanly!).
        _, ucla_single = await _detail_and_chart(
            monkeypatch, market, snaps, outcome_id=254415640, top_n=10
        )
        ucla_pts = next(e["history"] for e in ucla_single["outcomes"] if e["outcome_id"] == 254415640)
        assert len(ucla_pts) == 1
        assert ucla_pts[0]["timestamp"] == t1.isoformat()
        assert ucla_pts[0]["probability"] == pytest.approx(0.025 / 1.015, abs=1e-7)
        assert all(pt["timestamp"] != t2.isoformat() for pt in ucla_pts)

    async def test_ungradeable_result_zero_bid_excluded_from_downward_scale_divisor(
        self, monkeypatch
    ):
        # 12 bid-backed legs summing to 1.150 (Georgia 0.485, Notre Dame 0.245, rest 0.420)
        # + 39 ungradeable_result zero-bid + 2 NULL zero-bid.
        # Both page and chart must divide by 1.150 (NOT 1.150 + 0.390 = 1.540).
        market, snaps, _t1, _t2 = self._build_prod_181_board(
            georgia_prob=0.485, notre_dame_prob=0.245
        )
        detail, history = await _detail_and_chart(monkeypatch, market, snaps, top_n=10)
        detail_probs = _detail_by_name(detail)
        chart_probs = _last_by_name(history)

        assert detail["prices_withheld"] == 41
        assert detail_probs["Georgia"] == pytest.approx(0.485 / 1.15, abs=1e-7)
        assert chart_probs["Georgia"] == pytest.approx(detail_probs["Georgia"], abs=1e-7)
        assert chart_probs["Notre Dame"] == pytest.approx(0.245 / 1.15, abs=1e-7)

        _, wash_single = await _detail_and_chart(
            monkeypatch, market, snaps, outcome_id=965, top_n=10
        )
        assert _last_by_name(wash_single) == {}

    async def test_genuinely_graded_outcome_not_treated_as_open_no_bid(self, monkeypatch):
        from app.utils.outcome_display import open_kalshi_yes_bid

        now = datetime.now(timezone.utc) - timedelta(minutes=5)
        graded_loser = _outcome(
            1, "GradedLoser", 0.0, yes_bid=0.0, yes_ask=0.01, last_updated=now,
            resolution_source="api_settlement", is_winner=False,
        )
        ungradeable_zero = _outcome(
            2, "UngradeableZero", 0.01, yes_bid=0.0, yes_ask=0.01, last_updated=now,
            resolution_source="ungradeable_result", is_winner=False,
        )
        open_market = _market([graded_loser, ungradeable_zero])
        assert open_kalshi_yes_bid(open_market, graded_loser) is None
        assert open_kalshi_yes_bid(open_market, ungradeable_zero) == 0.0

        # Settled market preserves its historical settled journey (even at yes_bid=0.0).
        settled_winner = _outcome(
            10, "Champion", 1.0, yes_bid=0.0, yes_ask=0.0, last_updated=now,
            resolution_source="api_settlement", is_winner=True,
        )
        settled_loser = _outcome(
            11, "RunnerUp", 0.0, yes_bid=0.0, yes_ask=0.0, last_updated=now,
            resolution_source="api_settlement", is_winner=False,
        )
        settled_market = _market([settled_winner, settled_loser])
        settled_market.status = "resolved"
        t1 = now - timedelta(hours=3)
        snaps = [
            _snap(10, t1, 0.99, yes_bid=0.98, yes_ask=1.0, last_price=0.99),
            _snap(11, t1, 0.01, yes_bid=0.0, yes_ask=0.01, last_price=0.01),
        ]
        _, settled_history = await _detail_and_chart(monkeypatch, settled_market, snaps, top_n=10)
        chart_probs = _last_by_name(settled_history)
        assert chart_probs["Champion"] == pytest.approx(1.0, abs=1e-7)
        assert chart_probs["RunnerUp"] == pytest.approx(0.0, abs=1e-7)
        runner_pts = next(e["history"] for e in settled_history["outcomes"] if e["outcome_id"] == 11)
        assert len(runner_pts) == 2
        assert runner_pts[0]["probability"] == pytest.approx(0.01, abs=1e-7)


class TestUnscaledOneWinnerRenderedPercent14017:
    """Fable #14017 follow-up: unscaled open one-winner fields allocate to floor(raw_mass * 100)."""

    @staticmethod
    def _prod_181_twelve_halves_market():
        now = datetime.now(timezone.utc) - timedelta(minutes=2)
        priced_specs = [
            (973, "Georgia", 0.385),
            (988, "Notre Dame", 0.185),
            (977, "Texas", 0.125),
            (994, "Miami (FL)", 0.075),
            (969, "Utah", 0.045),
            (1000, "Indiana", 0.045),
            (978, "Tennessee", 0.035),
            (1015, "Wake Forest", 0.035),
            (1008, "BYU", 0.015),
            (1014, "Alabama", 0.015),
            (976, "Texas Tech", 0.015),
            (999, "Iowa", 0.015),
        ]
        outcomes = [
            _outcome(
                oid,
                name,
                prob,
                yes_bid=round(prob - 0.005, 4),
                yes_ask=round(prob + 0.005, 4),
                last_updated=now,
                resolution_source="ungradeable_result" if oid != 1015 else None,
                is_winner=False if oid != 1015 else None,
            )
            for oid, name, prob in priced_specs
        ]
        for idx in range(39):
            outcomes.append(
                _outcome(
                    2000 + idx,
                    f"Team {idx}",
                    0.01,
                    yes_bid=0.0,
                    yes_ask=0.01,
                    last_updated=now,
                    resolution_source="ungradeable_result",
                    is_winner=False,
                )
            )
        for oid, name in ((235955303, "Mississippi St."), (254415640, "UCLA")):
            outcomes.append(
                _outcome(
                    oid,
                    name,
                    0.01,
                    yes_bid=0.0,
                    yes_ask=0.01,
                    last_updated=now,
                    resolution_source=None,
                    is_winner=None,
                )
            )
        market = _market(outcomes)
        market.market_type = "field"
        return market

    @staticmethod
    async def _route_detail(
        monkeypatch, market, *, representation="source", fleet_newest_observation=None
    ):
        _patch_history_io(monkeypatch)

        async def _no_board(*_a, **_kw):
            return None

        async def _kalshi_only(*_a, **_kw):
            return ["kalshi"], []

        async def _empty_set(*_a, **_kw):
            return set()

        async def _empty_dict(*_a, **_kw):
            return {}

        async def _no_none(*_a, **_kw):
            return None

        async def _fleet_read(*_a, **_kw):
            return fleet_newest_observation

        async def _refused_title(*_a, **_kw):
            return Refusal("no_corroborating_venue")

        monkeypatch.setattr(futures_route, "grammy_pre_nomination_board", _no_board)
        monkeypatch.setattr(futures_route, "_load_market_sources", _kalshi_only)
        monkeypatch.setattr(futures_route, "load_unsupported_opening_ids", _empty_set)
        monkeypatch.setattr(futures_route, "_fleet_newest_observation", _fleet_read)
        monkeypatch.setattr(futures_route, "_game_container_leg_sides", _empty_dict)
        monkeypatch.setattr(futures_route, "_game_container_lead_leg", _no_none)
        monkeypatch.setattr(futures_route, "_game_container_of_event_id", _no_none)
        monkeypatch.setattr(futures_route, "_resolve_verified_title", _refused_title)
        return await futures_route.get_futures_market(
            market.id, db=_Session(market), representation=representation
        )

    async def test_market_181_twelve_halves_totals_99_and_drops_independent_flag(
        self, monkeypatch
    ):
        market = self._prod_181_twelve_halves_market()
        detail = await self._route_detail(monkeypatch, market)

        priced = [r for r in detail["outcomes"] if r["probability"] is not None]
        withheld = [r for r in detail["outcomes"] if r["probability"] is None]
        assert len(priced) == 12
        assert len(withheld) == 41
        assert sum(r["probability"] for r in priced) == pytest.approx(0.990, abs=1e-9)

        by_name = {r["name"]: r for r in priced}
        assert by_name["Georgia"]["rendered_percent"] == 39
        assert [r["rendered_percent"] for r in priced] == [
            39, 19, 13, 8, 5, 5, 3, 3, 1, 1, 1, 1,
        ]
        assert sum(r["rendered_percent"] for r in priced) == 99
        assert all("rendered_percent" not in r for r in withheld)
        assert not detail.get("outcome_prices_are_independent", False)

    async def test_non_exclusive_and_incomplete_controls_stay_independent(
        self, monkeypatch
    ):
        non_me = self._prod_181_twelve_halves_market()
        non_me.mutually_exclusive = False
        non_me_detail = await self._route_detail(monkeypatch, non_me)
        assert non_me_detail["outcome_prices_are_independent"] is True
        assert all("rendered_percent" not in r for r in non_me_detail["outcomes"])

        now = datetime.now(timezone.utc) - timedelta(minutes=2)
        incomplete = _market([
            _outcome(1, "Alpha", 0.52, yes_bid=0.51, yes_ask=0.53, last_updated=now),
            _outcome(2, "Beta", 0.31, yes_bid=0.30, yes_ask=0.32, last_updated=now),
            _outcome(3, "Gamma", None, yes_bid=None, yes_ask=None, last_updated=now),
        ])
        incomplete.market_type = "field"
        inc_detail = await self._route_detail(monkeypatch, incomplete)
        assert inc_detail["outcome_prices_are_independent"] is True
        assert all("rendered_percent" not in r for r in inc_detail["outcomes"])

    @pytest.mark.parametrize("representation", ["source", "verified_title"])
    async def test_independent_rain_market_shows_only_fresh_one_cent_bounds(
        self, monkeypatch, representation, rain_book_observed_at
    ):
        observed = rain_book_observed_at
        market = _market([
            _outcome(1, "Trenton", None, yes_bid=0, yes_ask=0.01, last_updated=observed),
            _outcome(2, "Columbus", None, yes_bid=0, yes_ask=0.005, last_updated=observed),
            _outcome(3, "Tampa", None, yes_bid=0, yes_ask=0.02, last_updated=observed),
            _outcome(4, "Empty", None, yes_bid=0, yes_ask=None, last_updated=observed),
            _outcome(5, "Zero ask", None, yes_bid=0, yes_ask=0, last_updated=observed),
            _outcome(
                6, "Old", None, yes_bid=0, yes_ask=0.01,
                last_updated=observed - timedelta(days=8),
            ),
            _outcome(7, "Never read", None, yes_bid=0, yes_ask=0.01, last_updated=None),
            _outcome(8, "Quoted", 0.01, yes_bid=0.01, yes_ask=0.02, last_updated=observed),
            _outcome(
                9, "Settled", 0, yes_bid=0, yes_ask=0.01, last_updated=observed,
                is_winner=False, resolution_source="api_settlement",
            ),
            _outcome(10, "Dallas", 0.995, yes_bid=0.99, yes_ask=1, last_updated=observed),
        ], name="Where will it rain on Dec 3, 2026?")
        market.market_type = "field"
        market.mutually_exclusive = False
        detail = await self._route_detail(monkeypatch, market, representation=representation)
        rows = {row["name"]: row for row in detail["outcomes"]}
        assert detail["outcome_prices_are_independent"] is True
        for name, ask in [("Trenton", 0.01), ("Columbus", 0.005)]:
            row = rows[name]
            assert row["kalshi_no_bid"] is True
            assert row["ask_ceiling"] == ask
            assert row["probability_bound"] == "<1%"
            assert row["probability"] is None
            assert "rendered_percent" not in row
            assert row["probability_change_24h"] is None
            assert row["opening_probability"] is None
        for name in ("Tampa", "Empty", "Zero ask", "Old", "Never read"):
            assert rows[name]["probability"] is None
            assert "probability_bound" not in rows[name]
        assert rows["Quoted"]["probability"] == 0.01
        assert rows["Dallas"]["probability"] == 0.995
        assert "probability_bound" not in rows["Quoted"]
        assert "probability_bound" not in rows["Dallas"]
        assert rows["Settled"]["is_winner"] is False
        assert rows["Settled"]["resolution_source"] == "api_settlement"
        assert "probability_bound" not in rows["Settled"]

        # The shared serializer also feeds chart and verified-title inputs.
        withheld = await futures_route._withheld_price_outcome_ids(_Session(market), market)
        raw = futures_route._format_market_detail(market, None, withheld)
        assert _detail_by_name(raw)["Trenton"] is None
        assert market.outcomes[0].current_probability is None

    async def test_independent_one_cent_ask_on_unobserved_board_stays_withheld(
        self, monkeypatch, rain_book_observed_at
    ):
        observed = rain_book_observed_at
        market = _market([
            _outcome(1, "Trenton", None, yes_bid=0, yes_ask=0.01, last_updated=observed),
            _outcome(2, "Dallas", 0.995, yes_bid=0.99, yes_ask=1, last_updated=observed),
        ], name="Where will it rain on Dec 3, 2026?")
        market.market_type = "field"
        market.mutually_exclusive = False
        market.updated_at = observed
        detail = await self._route_detail(
            monkeypatch, market, fleet_newest_observation=observed + timedelta(days=31)
        )
        rows = {row["name"]: row for row in detail["outcomes"]}
        assert rows["Dallas"]["probability"] is None
        assert rows["Trenton"]["probability"] is None
        assert "probability_bound" not in rows["Trenton"]

    async def test_fractional_996_total_caps_allocated_percents_at_99(
        self, monkeypatch
    ):
        now = datetime.now(timezone.utc) - timedelta(minutes=2)
        market = _market([
            _outcome(1, "Alpha", 0.498, yes_bid=0.49, yes_ask=0.50, last_updated=now),
            _outcome(2, "Beta", 0.498, yes_bid=0.49, yes_ask=0.50, last_updated=now),
            _outcome(3, "Longshot", 0.01, yes_bid=0.0, yes_ask=0.01, last_updated=now),
        ])
        market.market_type = "field"
        detail = await self._route_detail(monkeypatch, market)
        priced = [r for r in detail["outcomes"] if r["probability"] is not None]
        assert sum(r["probability"] for r in priced) == pytest.approx(0.996, abs=1e-9)
        assert sum(r["rendered_percent"] for r in priced) == 99
        assert sorted(r["rendered_percent"] for r in priced) == [49, 50]
        assert not detail.get("outcome_prices_are_independent", False)


class TestNoBidVerdictAndBoundMutants14017:
    """Fable #14053 follow-up: pin remaining encode/resolved_ids/exempt/open-gate behavior."""

    def test_encode_one_cent_kalshi_bounds_encodes_ungradeable_and_skips_verdict(self):
        from math import nextafter
        from app.utils.outcome_display import encode_one_cent_kalshi_bounds

        now = datetime.now(timezone.utc) - timedelta(minutes=2)
        ungradeable = _outcome(
            1, "Ungradeable Ask", 0.01, yes_bid=0.0, yes_ask=0.01, last_updated=now,
            resolution_source="ungradeable_result", is_winner=False,
        )
        graded = _outcome(
            2, "Graded Ask", 0.01, yes_bid=0.0, yes_ask=0.01, last_updated=now,
            resolution_source="api_settlement", is_winner=False,
        )
        market = _market([ungradeable, graded])
        rows = [
            {
                "id": 1,
                "probability": 0.01,
                "kalshi_no_bid": True,
                "source_mark": {"state": "single", "sources": [{"key": "kalshi"}]},
            },
            {
                "id": 2,
                "probability": 0.01,
                "kalshi_no_bid": True,
                "source_mark": {"state": "single", "sources": [{"key": "kalshi"}]},
            },
        ]
        encode_one_cent_kalshi_bounds(market, rows, {1: ungradeable, 2: graded})
        assert rows[0]["probability"] == nextafter(0.01, 0.0)
        assert rows[0]["rendered_percent"] == 0
        assert rows[1]["probability"] == 0.01
        assert "rendered_percent" not in rows[1]

    async def test_open_ungradeable_result_line_reaches_last_instant_while_verdict_does_not(
        self, monkeypatch
    ):
        now = datetime.now(timezone.utc) - timedelta(minutes=5)
        t1 = now - timedelta(hours=3)
        t2 = now - timedelta(hours=1)
        active = _outcome(
            1, "Active", 0.65, yes_bid=0.64, yes_ask=0.66, last_updated=t2,
        )
        ungradeable_open = _outcome(
            2, "UngradeableActive", 0.25, yes_bid=0.24, yes_ask=0.26, last_updated=t2,
            resolution_source="ungradeable_result", is_winner=None,
        )
        settled_loser = _outcome(
            3, "GradedLoser", 0.10, yes_bid=0.09, yes_ask=0.11, last_updated=t1,
            resolution_source="api_settlement", is_winner=False,
        )
        market = _market([active, ungradeable_open, settled_loser])
        snaps = [
            _snap(1, t1, 0.55, yes_bid=0.54, yes_ask=0.56, last_price=0.55),
            _snap(2, t1, 0.25, yes_bid=0.24, yes_ask=0.26, last_price=0.25),
            _snap(3, t1, 0.20, yes_bid=0.19, yes_ask=0.21, last_price=0.20),
            # Only Active prints at t2; UngradeableActive carries to t2, GradedLoser freezes to 0.
            _snap(1, t2, 0.65, yes_bid=0.64, yes_ask=0.66, last_price=0.65),
        ]
        _, history = await _detail_and_chart(monkeypatch, market, snaps, top_n=10)
        by_oid = {e["outcome_id"]: e["history"] for e in history["outcomes"]}
        assert [pt["timestamp"] for pt in by_oid[2]] == [t1.isoformat(), t2.isoformat()]
        assert by_oid[2][-1]["probability"] == pytest.approx(0.25 / 0.90, abs=1e-6)
        assert by_oid[3][-1]["probability"] == pytest.approx(0.0, abs=1e-7)

    async def test_open_market_with_graded_loser_keeps_journey_to_zero(self, monkeypatch):
        now = datetime.now(timezone.utc) - timedelta(minutes=5)
        t1 = now - timedelta(hours=2)
        leader = _outcome(
            1, "Leader", 0.70, yes_bid=0.69, yes_ask=0.71, last_updated=t1,
        )
        contender = _outcome(
            2, "Contender", 0.30, yes_bid=0.29, yes_ask=0.31, last_updated=t1,
        )
        graded_loser = _outcome(
            3, "GradedLoser", 0.0, yes_bid=0.0, yes_ask=0.01, last_updated=t1,
            resolution_source="api_settlement", is_winner=False,
        )
        declared_winner_no_source = _outcome(
            4, "DeclaredNoSource", 1.0, yes_bid=0.0, yes_ask=1.0, last_updated=t1,
            resolution_source=None, is_winner=True,
        )
        market = _market([leader, contender, graded_loser, declared_winner_no_source])
        snaps = [
            _snap(1, t1, 0.70, yes_bid=0.69, yes_ask=0.71, last_price=0.70),
            _snap(2, t1, 0.30, yes_bid=0.29, yes_ask=0.31, last_price=0.30),
            _snap(3, t1, 0.0, yes_bid=0.0, yes_ask=0.01, last_price=0.0),
            _snap(4, t1, 0.99, yes_bid=0.0, yes_ask=1.0, last_price=0.99),
        ]
        _, history = await _detail_and_chart(monkeypatch, market, snaps, top_n=10)
        by_oid = {e["outcome_id"]: e["history"] for e in history["outcomes"]}
        assert any(pt["timestamp"] == t1.isoformat() and pt["probability"] == pytest.approx(0.0, abs=1e-7) for pt in by_oid[3])
        assert any(pt["timestamp"] == t1.isoformat() and pt.get("bookmaker") != "settlement" for pt in by_oid[4])

    async def test_resolved_market_with_no_verdicts_keeps_zero_bid_points(self, monkeypatch):
        now = datetime.now(timezone.utc) - timedelta(minutes=5)
        t1 = now - timedelta(hours=2)
        alpha = _outcome(
            1, "Alpha", 0.60, yes_bid=0.59, yes_ask=0.61, last_updated=t1,
            resolution_source=None, is_winner=None,
        )
        beta = _outcome(
            2, "Beta", 0.39, yes_bid=0.38, yes_ask=0.40, last_updated=t1,
            resolution_source=None, is_winner=None,
        )
        zero_bid_no_verdict = _outcome(
            3, "ZeroBidNoVerdict", 0.01, yes_bid=0.0, yes_ask=0.01, last_updated=t1,
            resolution_source=None, is_winner=None,
        )
        market = _market([alpha, beta, zero_bid_no_verdict])
        market.status = "resolved"
        snaps = [
            _snap(1, t1, 0.60, yes_bid=0.59, yes_ask=0.61, last_price=0.60),
            _snap(2, t1, 0.39, yes_bid=0.38, yes_ask=0.40, last_price=0.39),
            _snap(3, t1, 0.01, yes_bid=0.0, yes_ask=0.01, last_price=0.01),
        ]
        _, history = await _detail_and_chart(monkeypatch, market, snaps, top_n=10)
        by_oid = {e["outcome_id"]: e["history"] for e in history["outcomes"]}
        assert [pt["timestamp"] for pt in by_oid[3]] == [t1.isoformat()]
        assert by_oid[3][0]["probability"] == pytest.approx(0.01, abs=1e-7)

    async def test_incomplete_history_times_requires_open_market_and_respects_exempt_ids(
        self, monkeypatch
    ):
        now = datetime.now(timezone.utc) - timedelta(minutes=5)
        t1 = now - timedelta(hours=2)

        # Open market: a graded loser (api_settlement) whose snapshot was refused at yes_bid=0.0
        # makes t1 incomplete rather than being treated as an open zero-bid ceiling.
        open_a = _outcome(1, "ContenderA", 0.55, yes_bid=0.54, yes_ask=0.56, last_updated=t1)
        open_b = _outcome(2, "ContenderB", 0.55, yes_bid=0.54, yes_ask=0.56, last_updated=t1)
        open_loser = _outcome(
            3, "RefusedLoser", 0.0, yes_bid=0.0, yes_ask=0.01, last_updated=t1,
            resolution_source="api_settlement", is_winner=False,
        )
        open_mkt = _market([open_a, open_b, open_loser])
        open_snaps = [
            _snap(1, t1, 0.55, yes_bid=0.54, yes_ask=0.56, last_price=0.55),
            _snap(2, t1, 0.55, yes_bid=0.54, yes_ask=0.56, last_price=0.55),
            _snap(3, t1, 0.30, yes_bid=0.0, yes_ask=0.10, last_price=0.30),
        ]
        _, open_hist = await _detail_and_chart(monkeypatch, open_mkt, open_snaps, top_n=10)
        assert _last_by_name(open_hist)["ContenderA"] == pytest.approx(0.55, abs=1e-6)

        # Resolved market: an unverified zero-bid leg whose snapshot was refused keeps t1 incomplete
        # (so ContenderA stays unscaled at 0.50 rather than dividing by 1.45).
        res_a = _outcome(
            1, "ContenderA", 0.50, yes_bid=0.49, yes_ask=0.51, last_updated=t1,
            resolution_source=None, is_winner=None,
        )
        res_b = _outcome(
            2, "ContenderB", 0.50, yes_bid=0.49, yes_ask=0.51, last_updated=t1,
            resolution_source=None, is_winner=None,
        )
        res_refused = _outcome(
            3, "RefusedZeroBid", 0.05, yes_bid=0.04, yes_ask=0.06, last_updated=t1,
            resolution_source=None, is_winner=None,
        )
        res_mkt = _market([res_a, res_b, res_refused])
        res_mkt.status = "resolved"
        res_snaps = [
            _snap(1, t1, 0.50, yes_bid=0.49, yes_ask=0.51, last_price=0.50),
            _snap(2, t1, 0.50, yes_bid=0.49, yes_ask=0.51, last_price=0.50),
            _snap(3, t1, 0.45, yes_bid=0.0, yes_ask=0.10, last_price=0.45),
        ]
        _, res_hist = await _detail_and_chart(monkeypatch, res_mkt, res_snaps, top_n=10)
        assert _last_by_name(res_hist)["ContenderA"] == pytest.approx(0.50, abs=1e-6)


class TestUnscaledGuardsPinned14017:
    """Fable #14066 follow-up: pin incomplete, >160%, cumulative ladder, and 1-bid guards."""

    def test_incomplete_field_guard_pins_unscaled_path(self):
        from app.utils.outcome_display import normalize_display_probs

        rows = [
            {"id": 1, "name": "Alpha", "probability": 0.45, "kalshi_no_bid": False},
            {"id": 2, "name": "Beta", "probability": 0.45, "kalshi_no_bid": False},
            {"id": 3, "name": "Gamma", "probability": 0.01, "kalshi_no_bid": True},
        ]
        scaled = normalize_display_probs(rows, mutually_exclusive=True, field_complete=False)
        assert scaled is False
        assert all("rendered_percent" not in r for r in rows)

    async def test_over_160_mass_refuses_scaling_and_rendered_percent(self, monkeypatch):
        now = datetime.now(timezone.utc) - timedelta(minutes=2)
        market = _market([
            _outcome(1, "Alpha", 0.90, yes_bid=0.89, yes_ask=0.91, last_updated=now),
            _outcome(2, "Beta", 0.80, yes_bid=0.79, yes_ask=0.81, last_updated=now),
            _outcome(3, "Longshot", 0.01, yes_bid=0.0, yes_ask=0.01, last_updated=now),
        ])
        market.market_type = "field"
        detail = await TestUnscaledOneWinnerRenderedPercent14017._route_detail(monkeypatch, market)
        by_name = {r["name"]: r for r in detail["outcomes"]}
        assert by_name["Alpha"]["probability"] == pytest.approx(0.90, abs=1e-9)
        assert by_name["Beta"]["probability"] == pytest.approx(0.80, abs=1e-9)
        assert all("rendered_percent" not in r for r in detail["outcomes"])
        assert detail["outcome_prices_are_independent"] is True

    async def test_cumulative_ladder_refuses_unscaled_rendered_percent(self, monkeypatch):
        now = datetime.now(timezone.utc) - timedelta(minutes=2)
        market = _market([
            _outcome(1, "Before 2027", 0.45, yes_bid=0.44, yes_ask=0.46, last_updated=now),
            _outcome(2, "Before 2028", 0.45, yes_bid=0.44, yes_ask=0.46, last_updated=now),
            _outcome(3, "Before 2029", 0.01, yes_bid=0.0, yes_ask=0.01, last_updated=now),
        ])
        market.name = "When will Mars mission launch?"
        market.question = "When will Mars mission launch?"
        market.market_type = "field"
        detail = await TestUnscaledOneWinnerRenderedPercent14017._route_detail(monkeypatch, market)
        assert all("rendered_percent" not in r for r in detail["outcomes"])
        assert detail["outcome_prices_are_independent"] is True

    async def test_one_bid_backed_row_has_no_current_probability(self, monkeypatch):
        now = datetime.now(timezone.utc) - timedelta(minutes=2)
        market = _market([
            _outcome(1, "Alpha", 0.85, yes_bid=0.84, yes_ask=0.86, last_updated=now),
            _outcome(2, "Beta", 0.01, yes_bid=0.0, yes_ask=0.01, last_updated=now),
            _outcome(3, "Gamma", 0.01, yes_bid=0.0, yes_ask=0.01, last_updated=now),
        ])
        market.market_type = "field"
        detail = await TestUnscaledOneWinnerRenderedPercent14017._route_detail(monkeypatch, market)
        assert all("rendered_percent" not in r for r in detail["outcomes"])
        assert all(row["probability"] is None for row in detail["outcomes"])
        assert detail["lone_quote_withheld_outcome_id"] == 1

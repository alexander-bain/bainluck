"""#137 calibration regrade pack — guard tests.

Covers the pure, CI-testable invariants behind the #137 fixes:
  Item 1/2b  the polymarket opening writer never stamps a degenerate (0/1) price
             → a binary's two sides can never both open at 1.0.
  Item 3     `_compute_horizon_mce` is n-weighted (the durable fix that kills the
             r108 tail-bucket artifact), with the legacy equal-weighted number
             still available for the transition.

The SQL data-repairs (`_unresolve_datagolf_premature`,
`_null_impossible_both_sides_openings`) run against production Postgres and are
verified live, not in CI (no test DB). `_regrade_polymarket_under_signflip`
decides in Python which legs it turns (#16296), so it is driven here, twice.
"""

from contextlib import asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace

import pytest

import app.tasks.backfill_winners as bw
from app.tasks.polymarket import _is_tradeable_opening
from app.tasks.precompute_calibration import _compute_horizon_mce


class TestTradeableOpeningGuard:
    """Item 1/2b: openings must be real, non-degenerate, tradeable prices."""

    def test_settled_one_is_not_an_opening(self):
        assert _is_tradeable_opening(1.0, has_trading=True) is False

    def test_settled_zero_is_not_an_opening(self):
        assert _is_tradeable_opening(0.0, has_trading=True) is False

    def test_real_midrange_price_is_an_opening(self):
        assert _is_tradeable_opening(0.62, has_trading=True) is True

    def test_no_trading_is_not_an_opening(self):
        assert _is_tradeable_opening(0.62, has_trading=False) is False

    def test_none_price_is_not_an_opening(self):
        assert _is_tradeable_opening(None, has_trading=True) is False

    def test_both_sides_of_a_binary_cannot_open_at_one(self):
        # The impossible both-1.0 binary can only exist if 1.0 is a valid
        # opening. It is not — so at most one side (never both) can be 1.0, and
        # even that is rejected. over + under openings can never both be 1.0.
        over_prob, under_prob = 1.0, 0.0  # a settled market
        over_open = _is_tradeable_opening(over_prob, True)
        under_open = _is_tradeable_opening(under_prob, True)
        assert not (over_open and under_open)


class TestNWeightedMCE:
    """Item 3: n-weighted MCE kills the tail-bucket artifact."""

    def test_empty_returns_none(self):
        assert _compute_horizon_mce([]) is None

    def test_zero_n_buckets_return_none(self):
        assert _compute_horizon_mce([{"n": 0, "winners": 0, "sum_prob": 0.0}]) is None

    def test_perfectly_calibrated_is_zero(self):
        # bucket predicts 0.6 on avg (sum_prob/n), wins 6/10 → 0 error
        buckets = [{"n": 10, "winners": 6, "sum_prob": 6.0}]
        assert _compute_horizon_mce(buckets) == 0.0

    def test_tail_artifact_weighted_vs_unweighted(self):
        # The r108 signature: a large well-calibrated bulk bucket + a tiny wildly
        # off tail bucket. Equal-weighting lets the tail dominate; n-weighting
        # reflects the bulk that users actually see.
        buckets = [
            # bulk: n=1000, predicts 0.50, wins 500 → 0.0 error
            {"n": 1000, "winners": 500, "sum_prob": 500.0},
            # tail: n=2, predicts 0.50, wins 0 → 0.50 error
            {"n": 2, "winners": 0, "sum_prob": 1.0},
        ]
        unweighted = _compute_horizon_mce(buckets, weighted=False)
        weighted = _compute_horizon_mce(buckets, weighted=True)
        # unweighted: (0.0 + 0.50) / 2 = 25pp — dominated by the n=2 tail
        assert unweighted == 25.0
        # weighted: (0*1000 + 0.50*2) / 1002 ≈ 0.1pp — reflects the bulk
        assert weighted < 1.0
        assert weighted < unweighted

    def test_default_is_weighted(self):
        buckets = [
            {"n": 1000, "winners": 500, "sum_prob": 500.0},
            {"n": 2, "winners": 0, "sum_prob": 1.0},
        ]
        assert _compute_horizon_mce(buckets) == _compute_horizon_mce(
            buckets, weighted=True
        )

    def test_weighted_equals_unweighted_when_buckets_equal_size(self):
        # With uniform bucket sizes the two aggregations coincide.
        buckets = [
            {"n": 100, "winners": 60, "sum_prob": 50.0},  # 0.10 error
            {"n": 100, "winners": 40, "sum_prob": 50.0},  # 0.10 error
        ]
        assert _compute_horizon_mce(buckets, weighted=True) == _compute_horizon_mce(
            buckets, weighted=False
        )


class _Legs:
    """`futures_outcomes`, reduced to what the sign-flip repair reads and writes."""

    def __init__(self, *legs):
        self.rows = {
            i: SimpleNamespace(
                id=i, market_id=market, name=name, cp=Decimal(cp), opening=Decimal(cp)
            )
            for i, (market, name, cp) in enumerate(legs, start=1)
        }

    def values(self):
        return [str(r.cp) for r in self.rows.values()]

    def openings(self):
        return [str(r.opening) for r in self.rows.values()]

    async def execute(self, stmt, params=None):
        if "UPDATE futures_outcomes" not in str(stmt):
            # A copy per row, as a driver hands back: a later write must not
            # change what the rule already read.
            rows = [SimpleNamespace(**vars(r)) for r in self.rows.values()]
            return SimpleNamespace(all=lambda: rows)
        row = self.rows[params["id"]]
        if row.cp != params["cp"]:
            return SimpleNamespace(rowcount=0)
        row.cp, row.opening = 1 - row.cp, 1 - row.opening
        return SimpleNamespace(rowcount=1)

    async def commit(self):
        pass


async def _run_signflip(monkeypatch, legs):
    @asynccontextmanager
    async def _session():
        yield legs

    monkeypatch.setattr(bw, "get_task_session", _session)
    stats = await bw._regrade_polymarket_under_signflip()
    assert stats["errors"] == []
    return stats["cp_flipped"]


TWO_LINES = [
    (7, "Over 2.5", "0.70"), (7, "Under 2.5", "0.30"),
    (7, "Over 3.5", "0.30"), (7, "Under 3.5", "0.70"),
]


@pytest.mark.asyncio
class TestUnderSignflipComparesOneLine:
    """#16296: an Under is compared with its own Over, never with another line's."""

    async def test_two_lines_at_70_30_and_30_70_do_not_change(self, monkeypatch):
        legs = _Legs(*TWO_LINES)
        before = legs.values()
        assert await _run_signflip(monkeypatch, legs) == 0
        assert legs.values() == before
        assert await _run_signflip(monkeypatch, legs) == 0
        assert legs.values() == before

    async def test_an_under_on_its_own_overs_value_is_turned_once(self, monkeypatch):
        legs = _Legs((7, "Over 2.5", "0.70"), (7, "Under 2.5", "0.70"))
        assert await _run_signflip(monkeypatch, legs) == 1
        assert legs.values() == legs.openings() == ["0.70", "0.30"]
        assert await _run_signflip(monkeypatch, legs) == 0
        assert legs.values() == ["0.70", "0.30"]

    async def test_a_market_the_old_rule_left_wrong_is_put_right(self, monkeypatch):
        legs = _Legs(
            (7, "Over 2.5", "0.70"), (7, "Under 2.5", "0.70"),
            (7, "Over 3.5", "0.30"), (7, "Under 3.5", "0.30"),
        )
        assert await _run_signflip(monkeypatch, legs) == 2
        assert legs.values() == ["0.70", "0.30", "0.30", "0.70"]
        assert await _run_signflip(monkeypatch, legs) == 0

    async def test_near_even_is_turned_at_most_once(self, monkeypatch):
        """0.50 against 0.515 used to swing between 0.515 and 0.485 for ever."""
        for over, under in (("0.50", "0.515"), ("0.505", "0.52"), ("0.49", "0.48")):
            legs = _Legs((7, "Over 2.5", over), (7, "Under 2.5", under))
            await _run_signflip(monkeypatch, legs)
            settled = legs.values()
            assert await _run_signflip(monkeypatch, legs) == 0, (over, under)
            assert legs.values() == settled

    async def test_a_line_without_exactly_one_of_each_is_left_alone(self, monkeypatch):
        legs = _Legs(
            (7, "Over 2.5", "0.70"), (7, "Over 2.5", "0.70"), (7, "Under 2.5", "0.70"),
            (8, "Over 1.5", "0.60"), (8, "Under 1.5", "0.60"), (8, "Under 1.5", "0.60"),
            (9, "Under 4.5", "0.60"),
        )
        before = legs.values()
        assert await _run_signflip(monkeypatch, legs) == 0
        assert legs.values() == before

    async def test_yes_and_no_still_pair_and_never_with_over(self, monkeypatch):
        legs = _Legs(
            (7, "Yes", "0.80"), (7, "No", "0.80"),
            (8, "Over", "0.80"), (8, "No", "0.80"),
        )
        assert await _run_signflip(monkeypatch, legs) == 1
        assert legs.values() == ["0.80", "0.20", "0.80", "0.80"]

    def test_the_line_is_every_number_and_the_word_is_whole(self):
        line = bw._under_over_line
        assert line("Under 2.5") == ("under", "2.5")
        assert line("over 2.5 goals") == ("over", "2.5")
        assert line("Over 1H 110.5")[1] != line("Under 1H 112.5")[1]
        assert line("Over") == ("over", "")
        assert line("Underdogs FC 2.5") is None and line(None) is None

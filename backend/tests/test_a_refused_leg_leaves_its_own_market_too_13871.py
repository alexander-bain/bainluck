"""#13871: a number the live book rules out leaves the leg's own page, not only the group's.

A yes-or-no market read 99% for weeks while the venue quoted it far lower. The poll
reached it every pass, refused the wide book, and withdrew the old number from the
group's copy only.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest

from app.tasks import polymarket
from app.tasks.polymarket import _withdraw_refused_member_prices
from tests.test_polymarket_refused_leg_withdrawn_9399 import CAT4, CAT5, _nolo, _Result

OWN_MARKET = {CAT5: 501, CAT4: 502}


class _Stored:
    """Each leg's own market, with the Yes and No numbers it holds."""

    def __init__(self, yes: float, no: float, graded: tuple = ()):
        self.graded = graded
        self.rows = [
            (market_id * 10 + n, market_id, f"{condition}_{side}", price)
            for condition, market_id in OWN_MARKET.items()
            for n, (side, price) in enumerate((("yes", yes), ("no", no)))
        ]
        self.withdrawn = {}

    async def execute(self, statement, params=None):
        compiled = statement.compile()
        sql, bound = str(compiled), compiled.params
        if sql.startswith("SELECT futures_outcomes.external_id"):
            names = set(bound["external_id_1"])
            return SimpleNamespace(scalars=lambda: names & set(self.graded))
        if sql.startswith("SELECT futures_markets.id"):
            assert (bound["source_1"], bound["status_1"]) == ("polymarket", "open")
            assert "futures_markets.event_id IS NULL" in sql
            return _Result(
                (market_id, condition)
                for condition, market_id in OWN_MARKET.items()
                if condition in bound["external_id_1"]
            )
        if sql.startswith("SELECT"):
            return _Result(
                (row_id, name, price)
                for row_id, market_id, name, price in self.rows
                if market_id == bound["market_id_1"] and name in bound["external_id_1"]
            )
        self.withdrawn[bound["id_1"]] = bound["current_probability"]
        return _Result(rowcount=1)


async def test_both_sides_of_the_legs_own_market_lose_the_ruled_out_number():
    """The venue quotes the leg 0.09 to 0.32, so No is 0.68 to 0.91."""
    stored = _Stored(yes=0.99, no=0.01)
    assert await _withdraw_refused_member_prices(stored, _nolo()) == 2
    # Only the refused leg's own market. The leg priced this pass is left alone.
    assert stored.withdrawn == {5010: None, 5011: None}


async def test_a_number_inside_the_live_book_stays():
    stored = _Stored(yes=0.20, no=0.80)
    assert await _withdraw_refused_member_prices(stored, _nolo()) == 0
    assert stored.withdrawn == {}


@pytest.mark.parametrize("copy", [CAT5, f"{CAT5}_yes", f"{CAT5}_no"])
async def test_a_leg_graded_on_any_copy_keeps_its_number(copy):
    """The grade can sit on the group's copy alone, or on one of the two rows."""
    stored = _Stored(yes=0.99, no=0.01, graded=(copy,))
    assert await _withdraw_refused_member_prices(stored, _nolo()) == 0
    assert stored.withdrawn == {}


async def test_a_lone_market_has_no_second_copy_to_ask_about():
    stored = _Stored(yes=0.99, no=0.01)
    event = _nolo()
    event.markets = event.markets[:1]
    assert await _withdraw_refused_member_prices(stored, event) == 0


def test_the_poll_asks_outside_a_game_and_before_it_ranks_the_legs():
    src = inspect.getsource(polymarket._process_event_batch)
    asked = src.index("_withdraw_refused_member_prices(session, event)")
    assert "if not _group_matchup_title:" in src[asked - 120 : asked]
    assert asked < src.index("rerank_market_field_stmt(")

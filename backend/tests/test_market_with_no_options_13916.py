"""#13916: a market with no options is not offered, and its own page says so.

"Artist with the most monthly Spotify listeners at the end of Dec 2026?" was
served open with an empty option list: a page title with nothing under it.
"""

from __future__ import annotations

import inspect
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.routes import futures as routes
from app.tasks import kalshi as kalshi_mod
from app.tasks.kalshi import _event_offers_nothing
from tests.test_futures_page_and_chart_withheld_parity_14017 import (
    _Result,
    _market,
    _outcome,
)

SAID = "No options are available for this market."


def _legs(*statuses):
    return [SimpleNamespace(status=s) for s in statuses]


def _served(outcomes, description=None):
    market = _market(outcomes, name="Loudest band in June")
    market.description = description
    return routes._format_market_detail(market)


class TestThePageSaysSo:
    def test_a_market_with_no_options_serves_the_sentence(self):
        detail = _served([])
        assert detail["outcomes"] == []
        assert detail["description"] == SAID

    def test_a_market_with_options_serves_no_sentence(self):
        """Even when no option has a number: those rows are on the page."""
        row = _outcome(
            1,
            "Band One",
            None,
            yes_bid=None,
            yes_ask=None,
            last_updated=datetime(2020, 6, 1, tzinfo=timezone.utc),
        )
        assert _served([row])["description"] is None

    def test_words_the_venue_wrote_are_kept(self):
        words = "Decided by the June sound check."
        assert _served([], description=words)["description"] == words


class _Capture:
    """Records each statement and answers it with no rows."""

    def __init__(self):
        self.sql = []

    async def execute(self, statement, *_args, **_kwargs):
        self.sql.append(str(statement))
        return _Result(rows=())


_ASKS_FOR_AN_OPTION = "EXISTS (SELECT * \nFROM futures_outcomes"


@pytest.mark.asyncio
class TestTheListsDoNotOfferIt:
    @pytest.mark.parametrize("status", ["open", "resolved", "all"])
    async def test_the_plain_list(self, status):
        db = _Capture()
        await routes.list_futures_markets(sport=None, status=status, source=None, db=db)
        assert _ASKS_FOR_AN_OPTION in db.sql[0]

    @pytest.mark.parametrize("sort", ["biggest", "soonest"])
    async def test_the_category_browser(self, sort):
        db = _Capture()
        await routes.browse_futures(category="economics", sort=sort, db=db)
        assert _ASKS_FOR_AN_OPTION in db.sql[0]

    async def test_the_category_tile_counts_what_its_list_can_show(self):
        db = _Capture()
        await routes._build_futures_categories(db)
        assert _ASKS_FOR_AN_OPTION in db.sql[0]


class TestThePollDoesNotMakeOne:
    def test_an_event_whose_every_leg_is_withheld_offers_nothing(self):
        assert _event_offers_nothing(_legs("inactive", "inactive"))
        assert _event_offers_nothing(_legs("INACTIVE "))

    @pytest.mark.parametrize(
        "statuses", [("active", "inactive"), ("finalized",), ("closed", "inactive")]
    )
    def test_one_other_leg_is_an_offer_or_a_result(self, statuses):
        assert not _event_offers_nothing(_legs(*statuses))

    def test_an_event_we_could_not_read_is_not_called_empty(self):
        assert not _event_offers_nothing([])
        assert not _event_offers_nothing(None)

    def test_the_poll_asks_before_it_writes_the_market(self):
        source = inspect.getsource(kalshi_mod._poll_kalshi_markets)
        asked = source.index("_event_offers_nothing(event.markets)")
        kept = source.index('update_set.pop("status")')
        written = source.index("pg_insert(FuturesMarket)")
        assert asked < kept < written


@pytest.mark.asyncio
async def test_the_housekeeping_statement_names_a_withdrawal_and_no_result(monkeypatch):
    from tests.test_resolved_write_winner_proof_p086a import _Recorder, _clock_session
    from app.tasks import futures as futures_mod

    rec = _Recorder()
    _clock_session(monkeypatch, rec)
    now = datetime(2020, 3, 10, 12, tzinfo=timezone.utc)
    stats = await futures_mod._mark_resolved_impl(now=now)

    assert stats["marked_withdrawn_no_options"] == 3, stats
    sql, binds = rec.statements[-1]
    values = [v for v in binds.values()]
    assert "withdrawn" in values and "kalshi" in values
    assert datetime(2020, 3, 3, 12, tzinfo=timezone.utc) in values
    assert "settled_at" not in sql.split("WHERE")[0]
    assert "NOT (EXISTS (SELECT * \nFROM futures_outcomes" in sql

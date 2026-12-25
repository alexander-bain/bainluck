"""#11334: an award whose ceremony is still ahead is not served as settled.

A best makeup market read "This market has been settled" with "Result unavailable"
on every row, months before the ceremony: the venue had closed that one listing and
the poll stored it as resolved. The nightly sweep now withdraws such a listing, and
its page says the ceremony has not been held.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.routes import futures
from app.tasks import kalshi_resolution_sweep as sweep
from app.utils import majors_calendar
from app.utils.event_awards import ceremony_still_ahead
from tests.test_futures_page_and_chart_withheld_parity_14017 import _market, _outcome
from tests.test_long_closed_kalshi_markets_are_withdrawn_12512 import (
    _Session,
    _statuses,
    _table,
)

NOW = datetime(2020, 12, 20, 4, 0, tzinfo=timezone.utc)
RETRACTED = "ungradeable_result"


@pytest.fixture
def calendar(monkeypatch):
    """One ceremony, held on the day a test names."""

    def held_on(day: date) -> None:
        monkeypatch.setattr(
            majors_calendar,
            "calendar_entry_by_concept_key",
            lambda: {"event:awards:oscars-2021": {"start": day}},
        )

    held_on(NOW.date() + timedelta(days=80))
    return held_on


def _award(ticker="KXOSCARVIS-21"):
    return SimpleNamespace(external_id=ticker, resolution_date=NOW)


class TestTheCalendarSaysWhetherItHasBeenHeld:
    def test_ahead_until_the_day_itself(self, calendar):
        assert ceremony_still_ahead(_award(), NOW) == "The Oscars 2021"
        calendar(NOW.date())
        assert ceremony_still_ahead(_award(), NOW) is None

    @pytest.mark.parametrize(
        "ticker", ["KXOSCARVIS-20", "KXEMMYDRAMA-21", "KXFEDCHAIR-21", None]
    )
    def test_no_calendar_entry_no_claim(self, calendar, ticker):
        assert ceremony_still_ahead(_award(ticker), NOW) is None

    def test_the_real_calendar_is_keyed_the_way_this_reads_it(self):
        keys = majors_calendar.calendar_entry_by_concept_key()
        assert any(str(key).startswith("event:awards:oscars-20") for key in keys)


async def test_only_an_undecided_award_before_its_ceremony_is_withdrawn(calendar):
    settled = {"status": "resolved", "resolution_source": RETRACTED}
    engine = _table(
        KXOSCARVIS_21=settled,
        KXOSCARMAH_21={**settled, "resolution_source": None},
        KXOSCARPIC_21={**settled, "is_winner": True},
        KXOSCARDIR_21={**settled, "resolution_source": "api_settlement"},
        KXOSCARVIS_20=settled,
        KXFEDCHAIR_21=settled,
        KXOSCARSONG_21={"status": "open"},
    )

    withdrawn = await sweep.withdraw_unheld_awards(lambda: _Session(engine), now=NOW)

    # KXOSCARMAH-21 settled just now: a blank leg is waiting for the winner job.
    assert withdrawn == ["KXOSCARVIS-21"]
    after = _statuses(engine)
    assert {t for t, status in after.items() if status == "withdrawn"} == set(withdrawn)
    assert after["KXOSCARSONG-21"] == "open"


async def test_one_night_withdraws_no_more_than_its_cap(calendar, monkeypatch):
    monkeypatch.setattr(sweep, "FORGOTTEN_BATCH_LIMIT", 1)
    settled = {"status": "resolved", "resolution_source": RETRACTED}
    engine = _table(KXOSCARVIS_21=settled, KXOSCARMAH_21=settled)

    nights = [
        await sweep.withdraw_unheld_awards(lambda: _Session(engine), now=NOW)
        for _night in range(3)
    ]

    assert [len(night) for night in nights] == [1, 1, 0]
    assert nights[0] != nights[1]


def test_the_page_says_the_ceremony_has_not_been_held(monkeypatch):
    monkeypatch.setattr(
        majors_calendar,
        "calendar_entry_by_concept_key",
        lambda: {"event:awards:oscars-2021": {"start": date.max}},
    )

    def page(ticker):
        leg = _outcome(
            1, "River Stone", 0.4, yes_bid=None, yes_ask=None, last_updated=NOW
        )
        leg.is_winner, leg.resolution_source = False, RETRACTED
        market = _market([leg], source="kalshi", name="Best makeup?")
        market.status, market.external_id, market.event_id = "withdrawn", ticker, None
        market.hook_description = "One film leads by a nose."
        return futures._format_market_detail(market)

    award = page("KXOSCARVIS-21")
    assert award["status"] == "withdrawn"
    assert award["hook_description"] == "The Oscars 2021 have not been held yet."
    assert page("KXFEDCHAIR-21")["hook_description"] is None

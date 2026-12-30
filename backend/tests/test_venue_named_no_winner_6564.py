"""When the venue names no winner, say why, and never store a loss for it.

#6564: a voided match, a dispute, an unstated result and a leftover price were
one count and one "no answer", so a void stayed blank and was read again for
ever. #11953: a one-leg market the venue voided, or has not settled, was stored
as a loss the venue never gave.

The SELECT and both UPDATEs run on a real Postgres in
`tests/integration/test_price_crowned_pm_winner_venue_regrade_9394_pg.py`
(`TestTheVenueNamedNoWinner`). Here: the rule itself, and which answer may write.
"""

import json
from types import SimpleNamespace

import pytest

import app.tasks.backfill_winners as bw
from app.utils.polymarket_settlement_scan import (
    venue_no_result_reason,
    venue_terminal_leg_result,
)
from app.utils.resolution_authority import is_calibration_truth_eligible
from app.utils.settlement_display import settlement_display


def _leg(closed=True, state="resolved", payouts=("0.5", "0.5")):
    return {
        "conditionId": "0xotters",
        "closed": closed,
        "umaResolutionStatus": state,
        "outcomePrices": json.dumps(list(payouts)),
    }


@pytest.mark.parametrize(
    "leg, reason",
    [
        (_leg(), "void"),
        (_leg(payouts=("1", "0")), None),
        (_leg(payouts=("0", "1")), None),
        (_leg(state="disputed"), "disputed"),
        (_leg(state="proposed"), "disputed"),
        (_leg(state=None), "not_stated"),
        (_leg(payouts=("0.006", "0.994")), "price_only"),
        (_leg(payouts=("0.5", "0.4")), "price_only"),
        (_leg(closed=False, state=None), "open"),
        # Anything short of an explicit statement is unreadable, never a void
        # and never "still open".
        (_leg(closed=False), "unreadable"),
        (_leg(closed=None), "unreadable"),
        (_leg(closed="false"), "unreadable"),
        (_leg(payouts=()), "unreadable"),
        (_leg(payouts=("nan", "0.5")), "unreadable"),
        (None, "unreadable"),
    ],
)
def test_the_reason_is_the_venues_own(leg, reason):
    assert venue_no_result_reason(leg) == reason
    assert (venue_terminal_leg_result(leg) is not None) == (reason is None)


class _Session:
    """Records what the rule asks to be written; every statement matches a row."""

    def __init__(self):
        self.writes = []

    async def execute(self, stmt, params):
        kind = "retract" if "sib.market_id" in str(stmt) else "mark"
        self.writes.append((kind, params["mark"], tuple(params["cids"])))
        return SimpleNamespace(rowcount=1)


def _stats(**kw):
    return {"no_result_reasons": {}, "voids_marked": 0, "grades_retracted": 0, **kw}


async def _record(leg, *, lone_loss, stats=None):
    session, stats = _Session(), stats or _stats()
    row = SimpleNamespace(id=7, lone_loss=lone_loss)
    await bw._record_no_winner(session, row, leg, "0xotters", stats)
    return session.writes, stats


LEG_IDS = ("0xotters", "0xotters_side1", "0xotters_yes", "0xotters_no")


@pytest.mark.asyncio
async def test_a_void_marks_the_leg_and_takes_back_a_lone_loss():
    writes, stats = await _record(_leg(), lone_loss=True)
    assert writes == [
        ("mark", "ungradeable_result", LEG_IDS),
        ("retract", "ungradeable_result", LEG_IDS),
    ]
    assert stats["voids_marked"] == stats["grades_retracted"] == 1


@pytest.mark.asyncio
async def test_a_leg_still_open_goes_back_to_no_grade_so_it_is_asked_again():
    writes, stats = await _record(_leg(closed=False, state=None), lone_loss=True)
    assert writes == [("retract", None, LEG_IDS)]
    assert stats["voids_marked"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "leg",
    [
        _leg(state="disputed"),
        _leg(state=None),
        _leg(payouts=("0.006", "0.994")),
        _leg(closed=None),
        _leg(payouts=()),
        None,
        _leg(payouts=("0", "1")),
    ],
)
async def test_no_other_answer_writes_anything(leg):
    writes, stats = await _record(leg, lone_loss=True)
    assert writes == []
    assert stats["voids_marked"] == stats["grades_retracted"] == 0


@pytest.mark.asyncio
async def test_a_healthy_market_is_never_sent_the_retraction():
    """The control: without the one-leg loss flag only a void can write."""
    assert (await _record(_leg(closed=False, state=None), lone_loss=False))[0] == []
    writes, _ = await _record(_leg(), lone_loss=False)
    assert [kind for kind, *_ in writes] == ["mark"]


@pytest.mark.asyncio
async def test_each_kind_of_write_has_its_own_limit():
    full = _stats(voids_marked=bw._VOID_MARK_CAP)
    assert [w[0] for w in (await _record(_leg(), lone_loss=True, stats=full))[0]] == [
        "retract"
    ]
    full = _stats(grades_retracted=bw._LOSS_RETRACT_CAP)
    assert [w[0] for w in (await _record(_leg(), lone_loss=True, stats=full))[0]] == [
        "mark"
    ]


def test_the_mark_is_out_of_the_accuracy_page_and_reads_as_unknown():
    assert not is_calibration_truth_eligible(bw.RETRACTION_SOURCE)
    for source in (bw.RETRACTION_SOURCE, None):
        shown = settlement_display(
            is_winner=None, resolution_source=source, stored_probability=0.5
        )
        assert shown["verdict"] == "unknown"


def test_the_reasons_reach_the_receipt_an_admin_can_read():
    receipt = bw._poly_api_run_receipt(
        _stats(no_result_reasons={"void": 4, "disputed": 1}, voids_marked=4), 0
    )
    assert receipt["no_result_reasons"] == {"void": 4, "disputed": 1}
    assert receipt["voids_marked"] == 4 and receipt["grades_retracted"] == 0

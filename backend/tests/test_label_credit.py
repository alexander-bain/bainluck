"""Generated values only. No configured currency amounts, multipliers or rates."""

from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from hashlib import sha256

import pytest

from app.utils.label_credit import earnings, label_value
from tests.test_cu_label_terms import _values

_DAY = date(2024, 5, 7)
_PAID_AT = datetime(2024, 5, 8, 1, tzinfo=timezone.utc).isoformat()


def generated_cents(seed):
    return int.from_bytes(sha256(seed.encode()).digest()[:2], "big")


@pytest.mark.parametrize("seed", ["lower", "upper", "between"])
def test_base_is_scaled_by_the_resolved_fact_multiplier_and_only_confirmed_catches_add_a_bonus(
    seed,
):
    terms = {k: Fraction(v) for k, v in _values(seed).items() if k != "daily_cap"}
    low, high = terms["minimum_multiplier"], terms["maximum_multiplier"]
    factor = {"lower": low, "upper": high, "between": (low + high) / 2}[seed]
    plain = label_value(**terms, factual_multiplier=factor, confirmed=False)
    assert plain == terms["rate"] * factor
    assert (
        label_value(**terms, factual_multiplier=factor, confirmed=True)
        == plain + terms["catch_bonus"]
    )
    for invalid in (
        None,
        False,
        float(factor),
        low - (high - low),
        high + (high - low),
    ):
        with pytest.raises(ValueError):
            label_value(**terms, factual_multiplier=invalid, confirmed=True)
    with pytest.raises(ValueError):
        label_value(**terms, factual_multiplier=factor, confirmed=None)


def _entry(days, kind):
    return dict(
        day=(_DAY - timedelta(days=days)).isoformat(),
        kind=kind,
        cents=generated_cents(f"{kind}-{days}"),
        useful=not days,
    )


def _report(rows, **overrides):
    args = dict(today=_DAY, paid_cents=0, last_paid_at=None)
    return earnings(rows, **{**args, **overrides})


def test_posted_entries_roll_up_by_pacific_day_and_week_across_payments():
    today, monday, sunday = (
        _entry(0, "Search"),
        _entry(1, "Search"),
        _entry(2, "Visual"),
    )
    rows = [sunday, monday, today]
    full = _report(rows)
    assert full["today"]["cents"] == today["cents"]
    assert full["week"]["cents"] == monday["cents"] + today["cents"]
    assert full["all_time"]["cents"] == sum(r["cents"] for r in rows)
    assert full["unpaid"] == full["all_time"] == full["since_payment"]
    assert full["by_kind"][0]["useful"] == 1
    assert full["by_kind"][0]["amount"] == full["week"]
    after = _report(rows, paid_cents=sunday["cents"], last_paid_at=_PAID_AT)
    assert after["unpaid"] == after["since_payment"] == full["week"]
    assert after["all_time"] == full["all_time"]
    assert after["last_paid_at"] == _PAID_AT


def test_settlement_rejects_missing_or_future_times_and_overpayment():
    entry = _entry(0, "Search")
    posted = entry["cents"]
    for bad in (
        dict(paid_cents=posted),
        dict(last_paid_at=_PAID_AT),
        dict(last_paid_at=_PAID_AT, paid_cents=posted + posted),
        dict(paid_cents=posted, last_paid_at=_PAID_AT.split("+")[0]),
        dict(paid_cents=posted, last_paid_at=_PAID_AT, today=_DAY - timedelta(days=1)),
        dict(paid_cents=True),
        dict(paid_cents=-posted),
    ):
        with pytest.raises(ValueError):
            _report([entry], **bad)


def test_malformed_entries_never_authorize_a_balance():
    entry = _entry(0, "Search")
    for bad in (
        dict(day=(_DAY + timedelta(days=1)).isoformat()),
        dict(day="missing"),
        dict(kind=""),
        dict(useful=None),
        dict(cents=-entry["cents"]),
        dict(cents=True),
        dict(cents=float(entry["cents"])),
        dict(extra=True),
    ):
        with pytest.raises(ValueError):
            _report([dict(entry, **bad)])

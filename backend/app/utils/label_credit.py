"""Exact, read-only math for a single labeling account. The caller owns deduplication."""

from collections import Counter
from datetime import date, datetime
from fractions import Fraction
from typing import Any
from zoneinfo import ZoneInfo

_PT = ZoneInfo("America/Los_Angeles")


def label_value(
    *,
    rate: Fraction,
    minimum_multiplier: Fraction,
    maximum_multiplier: Fraction,
    factual_multiplier: Fraction,
    catch_bonus: Fraction,
    confirmed: bool,
) -> Fraction:
    """Exact value before daily limits. Only accept an adjudicated check and catch.

    The caller must resolve the factual window and multiplier, catch eligibility,
    cap and rounding policy before posting anything to the ledger. A missing
    decision is never interpreted as a negative decision.
    """
    quantities = (
        rate,
        minimum_multiplier,
        maximum_multiplier,
        factual_multiplier,
        catch_bonus,
    )
    if not all(isinstance(value, Fraction) and value >= 0 for value in quantities):
        raise ValueError("Incomplete terms")
    if not minimum_multiplier <= factual_multiplier <= maximum_multiplier:
        raise ValueError("Multiplier outside owner range")
    if type(confirmed) is not bool:
        raise ValueError("Catch undecided")
    subtotal = rate * factual_multiplier
    return subtotal + catch_bonus if confirmed else subtotal


def _integer(value: int) -> None:
    if type(value) is not int or value < 0:
        raise ValueError("Invalid ledger quantity")


def earnings(
    rows: list[dict[str, Any]],
    *,
    paid_cents: int,
    last_paid_at: str | None,
    today: date,
) -> dict[str, Any]:
    """Read only posted entries. An edit to draft settings cannot reprice them."""
    _integer(paid_cents)
    if type(today) is not date or not isinstance(rows, list):
        raise ValueError("Invalid ledger")
    if (last_paid_at is None) != (paid_cents == 0):
        raise ValueError("Missing or inconsistent settlement")
    if last_paid_at is not None:
        if not isinstance(last_paid_at, str):
            raise ValueError("Invalid payment time")
        paid_at = datetime.fromisoformat(last_paid_at)
        if paid_at.utcoffset() is None or paid_at.astimezone(_PT).date() > today:
            raise ValueError("Unknown or future payment time")

    daily = weekly = total = 0
    start = today.toordinal() - today.weekday()
    counts: Counter[str] = Counter()
    useful: Counter[str] = Counter()
    cents: Counter[str] = Counter()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"day", "kind", "cents", "useful"}:
            raise ValueError("Invalid credited answer")
        if not isinstance(row["day"], str):
            raise ValueError("Invalid credit day")
        day = date.fromisoformat(row["day"])
        if day.isoformat() != row["day"] or day > today:
            raise ValueError("Noncanonical or future credit day")
        kind, value = row["kind"], row["cents"]
        if not isinstance(kind, str) or not kind or kind != kind.strip():
            raise ValueError("Invalid kind")
        _integer(value)
        if type(row["useful"]) is not bool:
            raise ValueError("Missing usefulness assessment")
        total += value
        if day == today:
            daily += value
        if day.toordinal() >= start:
            weekly += value
        counts[kind] += 1
        useful[kind] += int(row["useful"])
        cents[kind] += value

    if paid_cents > total:
        raise ValueError("Settlement exceeds earned credit")

    def amount(value: int) -> dict[str, int]:
        return {"cents": value}

    due = amount(total - paid_cents)
    return {
        "today": amount(daily),
        "week": amount(weekly),
        "all_time": amount(total),
        "since_payment": dict(due),
        "unpaid": due,
        "last_paid_at": last_paid_at,
        "by_kind": [
            {
                "kind": kind,
                "count": counts[kind],
                "useful": useful[kind],
                "amount": amount(cents[kind]),
            }
            for kind in sorted(counts)
        ],
    }

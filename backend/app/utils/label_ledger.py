"""Exact, prospective inbox earnings. Only a closed Pacific day can be settled."""

from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date, datetime, timedelta
from fractions import Fraction
from zoneinfo import ZoneInfo

from app.utils.durable_state import checksum_payload

PT = ZoneInfo("America/Los_Angeles")
KINDS = {
    "triage": "Review a card",
    "compare": "Compare cards",
    "claim": "Check a claim",
    "discover": "Discover cards",
    "group": "Collections",
    "played": "Played cards",
    "lookup": "Search results",
    "search": "Compare searches",
    "words": "Search wording",
    "visual": "Charts",
    "identity": "Subject matches",
}
BY_KIND = {
    "keep_fix_drop": "triage",
    "compare_pair": "compare",
    "claim_truth": "claim",
    "grouping_judge": "group",
    "discover_single": "discover",
}


def _money(value: Fraction) -> dict[str, int]:
    # Wire display only. This rounded projection is never an input to another
    # calculation. A payment consumes a whole interval at its exact value.
    return {"cents": int(value * 100 + Fraction(1, 2))}


def _accuracy(checks, terms):
    # Historical schedules are read without going through today's form.
    # Without a usable sample and two ordered points, leave the rate alone.
    window = int(terms["recent_checks"])
    minimum = int(terms["minimum_checks"])
    recent = checks[-window:] if window > 0 else []
    low, high = Fraction(terms["zero_percent"]), Fraction(terms["full_percent"])
    applies = bool(recent) and 0 < minimum <= len(checks) and low < high
    facts = dict(
        checks_correct=sum(recent), checks_total=len(recent), accuracy_applies=applies
    )
    if not applies:
        return Fraction(1), facts
    score = Fraction(100 * sum(recent), len(recent))
    factor = (score - low) / (high - low)
    return min(Fraction(1), max(Fraction(), factor)), facts


def _cap(plan):
    value = plan["daily_cap"]
    return None if value is None else Fraction(value)


def _days(book):
    # Rows append in save order. JSON objects do not preserve that order on
    # all stores. Keep an array so the most recent checks are reproducible.
    schedules = book.get("schedules", {})
    checks = []
    days = defaultdict(list)
    for row in book.get("work", []):
        days[row["day"]].append(row)
    for _, rows in sorted(days.items()):
        checks.extend(r["check"] for r in rows if r["check"] is not None)
        spent = Fraction()
        rates = {}
        for row in rows:
            key = row["plan"]
            terms = schedules[key]
            if key not in rates:
                rates[key] = _accuracy(checks, terms)
            factor, _ = rates[key]
            amount = Fraction(terms["rates"][row["kind"]]) * factor
            cap = _cap(terms)
            if row["over"]:
                amount = Fraction()
            elif cap is not None:
                amount = min(amount, max(Fraction(), cap - spent))
            spent += amount
            yield row, amount, spent, checks


def applicable(plan: dict | None, day: date) -> bool:
    return bool(plan and day.isoformat() >= plan["start_day"])


def _posting_day(book: dict, day: date) -> date:
    """A slower server must not reopen yesterday after another has advanced."""
    if book.get("work"):
        day = max(day, date.fromisoformat(book["work"][-1]["day"]))
    if book.get("payments"):
        closed = book["payments"][-1].get("closed_day")
        if closed:
            day = max(day, date.fromisoformat(closed) + timedelta(days=1))
    return day


def record(
    book: dict,
    *,
    identity: str,
    kind: str,
    correct: bool | None,
    now: datetime,
    plan: dict | None,
    elapsed_ms: int | None,
    catch: dict | None = None,
) -> bool:
    day = _posting_day(book, now.astimezone(PT).date())
    if not applicable(plan, day):
        return False
    if any(r["id"] == identity for r in book.get("work", ())):
        return False
    if kind not in KINDS or (correct is not None and type(correct) is not bool):
        raise ValueError("Unknown review")
    if catch and catch["answer"] not in ("fix", "drop"):
        raise ValueError("Unsupported correction")
    stamp = checksum_payload(plan)
    previous = book.get("work", [])
    cap = _cap(plan)
    over = False
    if cap is not None:
        spent = Fraction()
        for prior, _, subtotal, _ in _days(book):
            if prior["day"] == day.isoformat():
                spent = subtotal
        # A subsequent check cannot make a card that was marked unpaid earn.
        over = spent >= cap or any(
            r["day"] == day.isoformat()
            and r["over"]
            and _cap(book["schedules"][r["plan"]]) == cap
            for r in previous
        )
    book.setdefault("schedules", {}).setdefault(stamp, deepcopy(plan))
    book.setdefault("work", []).append(
        dict(
            id=identity,
            kind=kind,
            day=day.isoformat(),
            plan=stamp,
            check=correct,
            over=over,
            elapsed_ms=elapsed_ms,
            catch=catch,
        )
    )
    return True


def catch_receipt(uid: int, row: dict) -> str:
    return checksum_payload(["catch", uid, row["id"], row["day"], row["plan"]])


def confirm(book: dict, uid: int, receipt: str, now: datetime) -> bool:
    for row in book.get("work", ()):
        if row["catch"] and catch_receipt(uid, row) == receipt:
            if row.get("confirmed"):
                return False
            row["confirmed"] = _posting_day(book, now.astimezone(PT).date()).isoformat()
            return True
    raise ValueError("Unknown catch")


def summary(
    book: dict,
    uid: int,
    label: str,
    today: date,
    can_record: bool,
    *,
    current: dict | None = None,
) -> dict:
    """Use the answers and rules in force at the time. Never reprice a prior day."""
    today = _posting_day(book, today)
    last = book["payments"][-1] if book["payments"] else {}
    through = last.get("closed_day", "")
    start = today - timedelta(days=today.weekday())
    # Preserve any posted balances created before this ledger existed.
    legacy = book["credits"]
    if any("cents" not in entry for entry in legacy):
        raise ValueError("Unsupported credit history")
    earned = sum(c["cents"] for c in legacy)
    paid = last.get("through_cents", 0)
    base = Fraction(earned - paid, 100)
    if base < 0:
        raise ValueError("Invalid earlier payment")
    by_day, by_kind, counts, timed, millis = (Counter() for _ in range(5))
    due = ready = base
    pending = counted = over = 0
    checks = []
    spent = Fraction()
    recent_plan = None
    waiting = []
    useful = Counter()
    verified = {x["id"] for x in book.get("effects", ()) if x["stage"] == "verified"}
    for c in legacy:
        amount = Fraction(c["cents"], 100)
        by_day[c["day"]] += amount
        by_kind[c["kind"]] += amount
        counts[c["kind"]] += 1
        useful[c["kind"]] += int(c["id"] in verified)
    for row, amount, subtotal, checks in _days(book):
        day = row["day"]
        term = book["schedules"][row["plan"]]
        recent_plan = term
        if day == today.isoformat():
            spent = subtotal
        kind = KINDS[row["kind"]]
        counts[kind] += 1
        useful[kind] += int(row["id"] in verified)
        if row["elapsed_ms"]:
            timed[kind] += amount
            millis[kind] += row["elapsed_ms"]
        entries = [(day, amount)]
        if row.get("confirmed"):
            entries.append((row["confirmed"], Fraction(term["catch_bonus"])))
        elif row["catch"]:
            pending += 1
            if can_record:
                waiting.append(
                    dict(
                        receipt=catch_receipt(uid, row),
                        kind=kind,
                        day=day,
                        **row["catch"],
                    )
                )
        if day > through:
            counted += int(not row["over"])
            over += int(row["over"])
        for when, value in entries:
            by_kind[kind] += value
            by_day[when] += value
            if when > through:
                due += value
                if when < today.isoformat():
                    ready += value
    plan = current if applicable(current, today) else recent_plan
    if plan is None:
        raise ValueError("No active schedule")
    _, accuracy = _accuracy(checks, plan)
    cap = _cap(plan)
    capped = cap is not None and (
        spent >= cap
        or any(
            r["day"] == today.isoformat()
            and r["over"]
            and _cap(book["schedules"][r["plan"]]) == cap
            for r in book.get("work", [])
        )
    )
    ready_amount = _money(ready)
    previous = last.get("recorded_cents", paid)
    details = dict(
        since_payment=_money(due),
        ready=ready_amount,
        counted=counted,
        pending_catches=pending,
        unpaid_answers=over,
        **accuracy,
        limit_reached=applicable(current or plan, today) and capped,
        provisional=today.isoformat() in by_day,
    )
    result = dict(
        earning_detail=details,
        earnings=dict(
            today=_money(by_day[today.isoformat()]),
            week=_money(
                sum(
                    v
                    for day, v in by_day.items()
                    if start.isoformat() <= day <= today.isoformat()
                )
            ),
            all_time=_money(Fraction(previous, 100) + due),
            since_payment=_money(due),
            unpaid=_money(due),
            last_paid_at=last.get("at"),
            by_kind=[
                dict(kind=k, count=counts[k], useful=useful[k], amount=_money(v))
                for k, v in sorted(by_kind.items())
            ],
        ),
        settlement_id=None,
    )
    if can_record:
        result.update(
            catches=waiting,
            hourly=[
                dict(
                    kind=k,
                    per_hour=(
                        _money(timed[k] * 3_600_000 / millis[k]) if millis[k] else None
                    ),
                )
                for k in sorted(counts)
            ],
        )
        if ready_amount["cents"]:
            result["settlement_id"] = checksum_payload(
                ["closed", uid, label, today.isoformat(), str(ready), last, earned]
            )
    return result


def settle(
    book: dict,
    uid: int,
    label: str,
    token: str,
    owner: int,
    now: datetime,
    *,
    current: dict | None = None,
) -> bool:
    if owner <= 0 or owner == uid or not token:
        raise ValueError("Invalid payment")
    if any(row["receipt"] == token for row in book["payments"]):
        return False
    day = _posting_day(book, now.astimezone(PT).date())
    state = summary(book, uid, label, day, True, current=current)
    if state["settlement_id"] != token:
        raise ValueError("Refresh before confirming")
    last = book["payments"][-1] if book["payments"] else {}
    amount = state["earning_detail"]["ready"]
    book["payments"].append(
        dict(
            at=now.isoformat(),
            receipt=token,
            amount=amount,
            recorded_by="owner",
            closed_day=(day - timedelta(days=1)).isoformat(),
            recorded_cents=last.get("recorded_cents", last.get("through_cents", 0))
            + amount["cents"],
            through_cents=sum(r["cents"] for r in book["credits"]),
        )
    )
    return True

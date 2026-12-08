"""Decision 621. Dated fills and the quote-history signal that asks for them."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256

from app.utils.generic_market_history import (
    TRADE_EXECUTION_TIER,
    VenuePoint,
    validate_payload,
)

SWING_WINDOW = timedelta(hours=48)
TRADE_DISPLAY_MAX_AGE = timedelta(hours=48)
SWING_SIZE = Decimal("0.20")
SWING_COUNT = 3
MIN_EXECUTED_VALUE = Decimal("1")
TRADE_OUTCOMES = "dated_trade_outcomes"
EXECUTIONS = "executions"


@dataclass(frozen=True)
class DatedTrade:
    key: str
    at: datetime
    probability: Decimal
    executed_value: Decimal

    def as_row(self) -> list[str]:
        return [
            self.key,
            self.at.isoformat(),
            str(self.probability),
            str(self.executed_value),
        ]


def _decimal(value) -> Decimal | None:
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    return result if result.is_finite() else None


def _time(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return result if result.tzinfo is not None else None


def _epoch_time(value) -> datetime | None:
    stamp = _decimal(value)
    if stamp is None:
        return None
    try:
        return datetime.fromtimestamp(float(stamp), tz=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def _trade(key: str, at, price, size, *, invert: bool) -> DatedTrade | None:
    value, quantity = _decimal(price), _decimal(size)
    if (
        at is None
        or value is None
        or quantity is None
        or not 0 < value < 1
        or quantity <= 0
    ):
        return None
    probability = 1 - value if invert else value
    return DatedTrade(
        sha256(key.encode()).hexdigest(), at, probability, value * quantity
    )


def polymarket_trades(
    rows: Sequence[dict], condition: str, token: str, peer: str | None
) -> list[DatedTrade]:
    """Only the exact condition and tokens proved by the venue are admitted."""
    trades = []
    for row in rows:
        if not isinstance(row, Mapping) or row.get("condition_id") != condition:
            continue
        asset = str(row.get("token_id") or "")
        if not asset or asset not in (token, peer):
            continue
        transaction = row.get("transaction_hash")
        if not isinstance(transaction, str) or not transaction:
            continue
        stamp = row.get("timestamp")
        at = _epoch_time(stamp) or _time(stamp)
        price, size = row.get("price"), row.get("size")
        key = f"pm:{transaction}:{asset}:{at}:{price}:{size}"
        trade = _trade(key, at, price, size, invert=asset == peer)
        if trade is not None:
            trades.append(trade)
    return trades


def kalshi_trades(rows: Sequence[dict], ticker: str) -> list[DatedTrade]:
    """Normalize the price paid on the taker's side to the Yes scale."""
    trades = []
    for row in rows:
        if not isinstance(row, Mapping) or row.get("ticker") != ticker:
            continue
        trade_id = row.get("trade_id")
        side = row.get("taker_side")
        if not isinstance(trade_id, str) or not trade_id or side not in ("yes", "no"):
            continue
        trade = _trade(
            f"kx:{ticker}:{trade_id}",
            _time(row.get("created_time")),
            row.get(f"{side}_price_dollars"),
            row.get("count_fp", row.get("count")),
            invert=side == "no",
        )
        if trade is not None:
            trades.append(trade)
    return trades


def retained_trades(rows, *, now: datetime) -> list[DatedTrade]:
    """Decode only stored execution evidence. A bad entry cannot erase its peers."""
    if not isinstance(rows, list):
        return []
    trades = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 4 or not isinstance(row[0], str):
            continue
        key, at_raw, probability_raw, value_raw = row
        at, probability, value = (
            _time(at_raw),
            _decimal(probability_raw),
            _decimal(value_raw),
        )
        if (
            at is not None
            and at <= now
            and probability is not None
            and 0 < probability < 1
        ):
            if value is not None and value > 0:
                trades.append(DatedTrade(key, at, probability, value))
    return trades


def merge_executions(
    previous: Sequence[DatedTrade], fetched: Sequence[DatedTrade], *, now: datetime
) -> list[DatedTrade]:
    by_key = {trade.key: trade for trade in (*previous, *fetched) if trade.at <= now}
    return sorted(by_key.values(), key=lambda trade: (trade.at, trade.key))


def supported_trade_points(trades: Sequence[DatedTrade]) -> list[VenuePoint]:
    """Only supported trades enter the probability chart.

    A venue's clock can place several fills at the same second. Keep all of
    them in the tape. For the chart's one point at that instant, use the
    largest fill, and leave a tie at different prices unresolved.
    """
    at_time: dict[datetime, list[DatedTrade]] = defaultdict(list)
    for trade in trades:
        if trade.executed_value >= MIN_EXECUTED_VALUE:
            at_time[trade.at].append(trade)

    points = []
    for at, fills in sorted(at_time.items()):
        largest = max(fill.executed_value for fill in fills)
        prices = {fill.probability for fill in fills if fill.executed_value == largest}
        if len(prices) == 1:
            points.append(
                VenuePoint(at, float(prices.pop()), tier=TRADE_EXECUTION_TIER)
            )
    return points


def marked_trade_outcome_ids(market) -> set[int]:
    """Bind the selection to the current instrument."""
    metadata = getattr(market, "market_metadata", None)
    raw = metadata.get(TRADE_OUTCOMES) if isinstance(metadata, dict) else None
    if not isinstance(raw, dict):
        return set()
    return {
        outcome.id
        for outcome in getattr(market, "outcomes", ())
        if outcome.external_id and raw.get(str(outcome.id)) == outcome.external_id
    }


def bound_trade_tapes(payload, market, outcomes, *, now: datetime) -> dict:
    """Read saved fills only through the history bank's contract checks."""
    _, refusals = validate_payload(payload, market, outcomes)
    if any(row["scope"] == "payload" for row in refusals):
        return {}
    refused = {row.get("outcome_id") for row in refusals}
    tapes = {}
    for outcome in outcomes:
        entry = payload["outcomes"].get(str(outcome.id))
        if (
            outcome.id not in refused
            and isinstance(entry, dict)
            and EXECUTIONS in entry
        ):
            tapes[outcome.id] = (
                entry["contract"],
                retained_trades(entry[EXECUTIONS], now=now),
            )
    return tapes


def volatile_outcomes(
    rows: Sequence, *, venue: str, since: datetime, through: datetime
) -> set[int]:
    """An outcome qualifies from three 20-point changes in its venue series."""
    previous: dict[int, Decimal] = {}
    jumps: dict[int, int] = defaultdict(int)
    window = [
        row
        for row in rows
        if row.bookmaker == venue
        and (at := getattr(row, "captured_at", None)) is not None
        and since <= at <= through
    ]
    for row in sorted(window, key=lambda record: record.captured_at):
        value = _decimal(row.probability)
        if value is None or not 0 <= value <= 1:
            continue
        oid = row.outcome_id
        before = previous.get(oid)
        if before is not None and abs(value - before) >= SWING_SIZE:
            jumps[oid] += 1
        previous[oid] = value
    return {oid for oid, count in jumps.items() if count >= SWING_COUNT}

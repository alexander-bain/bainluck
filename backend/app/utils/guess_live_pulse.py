"""Today's Calls Live Pulse: what happened to the Daily's cards since the edition was made (#15273).

Pure rules, with no database and no clock of its own. ``build_live_pulse`` compares each card's
percent in the frozen edition with the same answer now, and picks at most three worth a look:

1. settled since the edition was frozen,
2. moved by two points or more,
3. closing, or starting, in the next 48 hours.

Where the numbers come from:

- *Then* is the percent stored with the edition, the one that the card printed.
- *Now* is what the market's own page serves (``load_site_market_details``, the reader that also
  froze the card). So both are shares of a whole field by the same rule (#14071), and what the page
  holds back, such as a Kalshi answer that nobody bids on (418-A), is held back here.
- *A result* is read from the stored grade, as "Your calls moved & settled" reads it. An open price
  near the end prints ``>99%``, never ``100%``.

A card about which nothing certain can be said is left out. Nothing here knows who is asking.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

from app.utils.graded_card import rendered_percent
from app.utils.guess_calls_recap import (
    MAX_OPEN_QUOTE_AGE_S,
    SETTLED_STATUSES,
    WITHHELD_STATUSES,
    _finite_prob,
    _strict_int,
    _to_utc,
)
from app.utils.guess_daily import _detail_is_open, _norm_outcome_name
from app.utils.kit_container_page_builder import _pct_display
from app.utils.market_display_name import clean_market_display_name
from app.utils.resolution_authority import CALIBRATION_TRUTH_ELIGIBLE_SOURCES
from app.utils.settlement_display import (
    VERDICT_LOST,
    VERDICT_WON,
    settlement_display,
    voided_market_display,
)

MAX_ITEMS = 3
MIN_SWING_PP = 2
CLOSING_WINDOW = timedelta(hours=48)

SETTLED = "settled"
MOVED = "moved"
CLOSING_SOON = "closing_soon"
_ORDER = {SETTLED: 0, MOVED: 1, CLOSING_SOON: 2}


def frozen_answers(source_snapshot: Any) -> list[dict[str, Any]]:
    """The answers that the edition's cards print, in card order, each with its frozen percent."""
    if not isinstance(source_snapshot, Sequence) or isinstance(
        source_snapshot, (str, bytes)
    ):
        return []
    answers = []
    for row in source_snapshot:
        if not isinstance(row, Mapping) or row.get("_writer_meta"):
            continue
        market_id, percent = _strict_int(row.get("market_id")), _strict_int(
            row.get("percent")
        )
        card_id = str(row.get("card_id") or "")
        if not card_id or market_id is None or market_id <= 0:
            continue
        # A card is only ever made from a whole percent between 1 and 99.
        if percent is None or not 1 <= percent <= 99:
            continue
        answers.append(
            {
                "card_id": card_id,
                "market_id": market_id,
                "outcome_id": _strict_int(row.get("outcome_id")),
                "outcome_name": str(row.get("outcome_name") or ""),
                "percent": percent,
            }
        )
    return answers


def _same_answer(
    rows: Iterable[Any], answer: Mapping[str, Any]
) -> Mapping[str, Any] | None:
    """The row of the frozen answer: by its number, else by a name that only one row has."""
    rows = [row for row in rows if isinstance(row, Mapping)]
    if answer["outcome_id"]:
        for row in rows:
            if row.get("id") == answer["outcome_id"]:
                return row
    wanted = _norm_outcome_name(answer["outcome_name"])
    named = [
        row for row in rows if wanted and _norm_outcome_name(row.get("name")) == wanted
    ]
    return named[0] if len(named) == 1 else None


def _status(market: Mapping[str, Any]) -> str:
    return str(market.get("status") or "").strip().lower()


def is_settled(market: Mapping[str, Any]) -> bool:
    """True when the stored market is over, so that its page has no live price to compare."""
    return _status(market) in SETTLED_STATUSES or market.get("settled_at") is not None


def _has_won(market: Mapping[str, Any], answer: Mapping[str, Any]) -> bool:
    """A venue can name the winner before our row says that the market is over.

    Only a win: every open answer is stored as "not the winner" until somebody grades it.
    """
    row = _same_answer(market.get("outcomes") or (), answer)
    return row is not None and row.get("is_winner") is True


def _result(
    market: Mapping[str, Any], answer: Mapping[str, Any], frozen_at: datetime
) -> bool | None:
    """Whether the frozen answer won, or None when that is not certain or is older news."""
    settled_at = _to_utc(market.get("settled_at"))
    if settled_at is not None and settled_at <= frozen_at:
        return None
    rows = market.get("outcomes") or ()
    row = _same_answer(rows, answer)
    if row is None or type(row.get("is_winner")) is not bool:
        return None
    if row.get("resolution_source") not in CALIBRATION_TRUTH_ELIGIBLE_SOURCES:
        return None
    graded = [
        SimpleNamespace(resolution_source=other.get("resolution_source"))
        for other in rows
    ]
    if voided_market_display(SimpleNamespace(**market), graded) is not None:
        return None
    verdict = settlement_display(
        is_winner=row["is_winner"],
        resolution_source=row["resolution_source"],
        stored_probability=row.get("current_probability"),
    )["verdict"]
    return {VERDICT_WON: True, VERDICT_LOST: False}.get(verdict)


def _live_percent(
    page: Mapping[str, Any], answer: Mapping[str, Any], now: datetime
) -> tuple[int, str] | None:
    """The answer's percent on its market's page now, as a number and as printed."""
    if not _detail_is_open(page, now):
        return None
    row = _same_answer(page.get("outcomes") or (), answer)
    if row is None or row.get("is_winner") is True or row.get("is_out"):
        return None
    mark = row.get("source_mark")
    if row.get("kalshi_no_bid") or (
        isinstance(mark, Mapping) and mark.get("state") in {"unsupported", SETTLED}
    ):
        return None
    chance = _finite_prob(row.get("probability"))
    if chance is None or not 0 < chance < 1:
        return None
    read_at = _to_utc(row.get("last_updated"))
    if (
        read_at is None
        or not 0 <= (now - read_at).total_seconds() <= MAX_OPEN_QUOTE_AGE_S
    ):
        return None
    percent = row.get("rendered_percent")
    if percent is None:
        percent = rendered_percent(chance)
    if _strict_int(percent) is None or not 0 <= percent <= 100:
        return None
    return percent, _pct_display(chance, percent)


def _next_deadline(
    market: Mapping[str, Any], page: Mapping[str, Any], now: datetime
) -> datetime | None:
    """The first thing still ahead: the start of the market's game, or the market's close."""
    ahead = [
        at
        for at in (
            _to_utc(market.get("event_starts_at")),
            _to_utc(page.get("resolution_date")),
        )
        if at is not None and at > now
    ]
    return min(ahead, default=None)


def _href(market_id: int, market: Mapping[str, Any], page: Mapping[str, Any]) -> str:
    event_id = _strict_int(market.get("event_id"))
    if event_id:
        return f"/events/{event_id}"
    return f"/futures/{_strict_int(page.get('canonical_market_id')) or market_id}"


def _follow_up(
    answer: Mapping[str, Any],
    market: Mapping[str, Any],
    page: Mapping[str, Any],
    *,
    frozen_at: datetime,
    now: datetime,
) -> dict[str, Any] | None:
    closes_at = None
    status_now = _status(market)
    if status_now in WITHHELD_STATUSES:
        return None
    if is_settled(market) or _has_won(market, answer):
        won = _result(market, answer, frozen_at)
        if won is None:
            return None
        status, percent, display = SETTLED, 100 if won else 0, "100%" if won else "0%"
    else:
        live = _live_percent(page, answer, now)
        if live is None or status_now != "open":
            return None
        percent, display = live
        closes_at = _next_deadline(market, page, now)
        if abs(percent - answer["percent"]) >= MIN_SWING_PP:
            status = MOVED
        elif closes_at is not None and closes_at - now <= CLOSING_WINDOW:
            status = CLOSING_SOON
        else:
            return None
    title = str(
        page.get("name") or clean_market_display_name(market.get("name")) or ""
    ).strip()
    if not title:
        return None
    return {
        "card_id": answer["card_id"],
        "market_id": answer["market_id"],
        "outcome_name": answer["outcome_name"],
        "title": title,
        "status": status,
        "frozen_percent": answer["percent"],
        "frozen_display": f"{answer['percent']}%",
        "now_percent": percent,
        "now_display": display,
        "delta_pp": percent - answer["percent"],
        "closes_at": closes_at.isoformat() if closes_at is not None else None,
        "href": _href(answer["market_id"], market, page),
    }


def _rank(item: Mapping[str, Any]) -> tuple[int, int, str]:
    """Results first, then the largest move, then the soonest deadline. A tie keeps card order."""
    swing = 0 if item["status"] == CLOSING_SOON else -abs(item["delta_pp"])
    return (_ORDER[item["status"]], swing, item["closes_at"] or "9")


def build_live_pulse(
    answers: Sequence[Mapping[str, Any]],
    markets: Mapping[int, Mapping[str, Any]],
    pages: Mapping[int, Mapping[str, Any]],
    *,
    frozen_at: datetime,
    now: datetime,
) -> list[dict[str, Any]]:
    """At most three follow-ups, no more than one for a card, a market or a page.

    ``answers`` is from ``frozen_answers``. ``markets`` has the stored rows and ``pages`` what the
    market pages serve, both by market number. A market that is missing is left out.
    """
    frozen_utc, now_utc = _to_utc(frozen_at), _to_utc(now)
    if frozen_utc is None or now_utc is None:
        return []
    found = []
    for answer in answers:
        market = markets.get(answer["market_id"])
        if market is None:
            continue
        page = pages.get(answer["market_id"]) or {}
        item = _follow_up(answer, market, page, frozen_at=frozen_utc, now=now_utc)
        if item is not None:
            found.append(item)
    chosen: list[dict[str, Any]] = []
    for item in sorted(found, key=_rank):
        if any(
            item[key] == other[key] for other in chosen for key in ("card_id", "href")
        ):
            continue
        chosen.append(item)
        if len(chosen) == MAX_ITEMS:
            break
    return chosen

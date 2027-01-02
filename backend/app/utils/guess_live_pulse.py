"""Today's Calls Live Pulse: what happened to the Daily's cards since the edition was made (#15273).

Pure rules, with no database and no clock of its own. ``find_follow_ups`` compares each card's
percent in the frozen edition with the same answer now, and ranks the ones worth a look.
``build_live_pulse`` is its first three:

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

The one live call for tonight has its rules here too. ``tonight_games`` picks the games that a
player can call, and ``call_state`` says how one of them stands. Both read what the Sports tab and
the game's own page serve, so a game never has a second number here.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

from app.utils.draw_priced_winner import sport_prices_a_draw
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
from app.utils.settled_hero import SETTLED_HERO_SOURCE
from app.utils.settlement_display import (
    VERDICT_LOST,
    VERDICT_WON,
    settlement_display,
    voided_market_display,
)
from app.utils.sport_keys import sport_display_name

MAX_ITEMS = 3
MIN_SWING_PP = 2
CLOSING_WINDOW = timedelta(hours=48)

SETTLED = "settled"
MOVED = "moved"
CLOSING_SOON = "closing_soon"
_ORDER = {SETTLED: 0, MOVED: 1, CLOSING_SOON: 2}

MAX_GAMES = 12
#: A game needs time for the tap, and its result belongs to the next day.
SOONEST_START = timedelta(minutes=10)
LATEST_START = timedelta(hours=36)
#: The word for a chance that the site itself gives now. Opening lines, results and chances that
#: are held back have another word or none.
LIVE_CHANCE = "blend"
SCHEDULED = "scheduled"
LIVE = "live"
UNKNOWN = "unknown"
_WINNERS = frozenset({"home", "away", "draw"})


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


def find_follow_ups(
    answers: Sequence[Mapping[str, Any]],
    markets: Mapping[int, Mapping[str, Any]],
    pages: Mapping[int, Mapping[str, Any]],
    *,
    frozen_at: datetime,
    now: datetime,
) -> list[dict[str, Any]]:
    """Every follow-up, best first, no more than one for a card, a market or a page.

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
    return chosen


def build_live_pulse(
    answers: Sequence[Mapping[str, Any]],
    markets: Mapping[int, Mapping[str, Any]],
    pages: Mapping[int, Mapping[str, Any]],
    *,
    frozen_at: datetime,
    now: datetime,
) -> list[dict[str, Any]]:
    """The first three of ``find_follow_ups``."""
    found = find_follow_ups(answers, markets, pages, frozen_at=frozen_at, now=now)
    return found[:MAX_ITEMS]


def with_card_numbers(
    found: Iterable[Mapping[str, Any]], pack: Any
) -> list[dict[str, Any]]:
    """The follow-ups with each card's place in the published pack, from 1.

    A player's answers are kept by place. A card that the pack no longer has is left out.
    """
    cards = pack.get("cards") if isinstance(pack, Mapping) else None
    places: dict[str, int] = {}
    for place, card in enumerate(cards if isinstance(cards, list) else (), start=1):
        if isinstance(card, Mapping) and card.get("id"):
            places.setdefault(str(card["id"]), place)
    return [
        {**item, "card_number": places[item["card_id"]]}
        for item in found
        if item["card_id"] in places
    ]


def _side(data: Mapping[str, Any], side: str) -> dict[str, Any] | None:
    """One team with its chance as the Sports tab prints it, or None when either is missing."""
    name = str(data.get(f"{side}_team") or "").strip()
    printed = data.get("current_odds")
    percent = (
        _strict_int(printed.get(f"{side}_rendered_percent"))
        if isinstance(printed, Mapping)
        else None
    )
    chance = _finite_prob(
        data.get("hero_probability" if side == "home" else "hero_probability_away")
    )
    if (
        not name
        or percent is None
        or not 0 <= percent <= 100
        or chance is None
        or not 0 < chance < 1
    ):
        return None
    return {
        "name": name,
        "percent": percent,
        "display": _pct_display(chance, percent),
    }


def _tonight_game(data: Mapping[str, Any], now: datetime) -> dict[str, Any] | None:
    event_id = _strict_int(data.get("id"))
    starts_at = _to_utc(data.get("commence_time"))
    if not event_id or starts_at is None:
        return None
    if data.get("status") != SCHEDULED or data.get("start_is_tbd") is not False:
        return None
    if not SOONEST_START <= starts_at - now <= LATEST_START:
        return None
    if data.get("hero_probability_source") != LIVE_CHANCE:
        return None
    # A call has two buttons, so a sport with a third result has no fair one.
    if sport_prices_a_draw(data.get("sport")):
        return None
    home, away = _side(data, "home"), _side(data, "away")
    if home is None or away is None:
        return None
    return {
        "event_id": event_id,
        "sport": data.get("sport"),
        "sport_name": sport_display_name(data.get("sport"), data.get("sport_name")),
        "starts_at": starts_at.isoformat(),
        "home": home,
        "away": away,
        "href": f"/events/{event_id}",
    }


def tonight_games(
    days: Iterable[Iterable[Mapping[str, Any]]], now: datetime
) -> list[dict[str, Any]]:
    """At most twelve games that a player can call now.

    ``days`` has the Sports tab's cards for each day, biggest game first. That order is kept, so
    the first day's games come first.
    """
    games: dict[int, dict[str, Any]] = {}
    for items in days:
        for item in items:
            data = item.get("data") if isinstance(item, Mapping) else None
            if not isinstance(data, Mapping) or item.get("type") != "event":
                continue
            game = _tonight_game(data, now)
            if game is not None:
                games.setdefault(game["event_id"], game)
    return list(games.values())[:MAX_GAMES]


def _call_status(
    data: Mapping[str, Any], starts_at: datetime | None, now: datetime
) -> tuple[str, str | None]:
    """The word for how the game stands, and who won."""
    result = data.get("hero_settled_result")
    if (
        data.get("hero_probability_source") == SETTLED_HERO_SOURCE
        and result in _WINNERS
    ):
        return SETTLED, result
    # The venue closed its market, and the site has no result of its own to name.
    if data.get("venue_settled") is True:
        return UNKNOWN, None
    if data.get("status") == LIVE:
        return LIVE, None
    if data.get("status") == SCHEDULED and starts_at is not None and starts_at > now:
        return SCHEDULED, None
    return UNKNOWN, None


def call_state(
    event_id: int, item: Mapping[str, Any] | None, now: datetime
) -> dict[str, Any]:
    """How one game stands for the people who called it.

    ``item`` is the game's card as ``/api/feed/price-cards`` builds it. A winner is named only when
    the site itself names one. Everything that is not certain is ``unknown``, never a loss.
    """
    data = item.get("data") if isinstance(item, Mapping) else None
    data = data if isinstance(data, Mapping) else {}
    starts_at = _to_utc(data.get("commence_time"))
    status, winner = _call_status(data, starts_at, now)
    has_chance = (
        status in (LIVE, SCHEDULED)
        and data.get("hero_probability_source") == LIVE_CHANCE
    )
    sides: dict[str, dict[str, Any] | None] = {}
    for side in ("home", "away"):
        name = str(data.get(f"{side}_team") or "").strip()
        no_chance = {"name": name, "percent": None, "display": None} if name else None
        sides[side] = (_side(data, side) if has_chance else None) or no_chance
    hour_is_known = starts_at is not None and not data.get("start_is_tbd")
    return {
        "event_id": event_id,
        "status": status,
        "starts_at": starts_at.isoformat() if hour_is_known else None,
        **sides,
        "winner": winner,
        "href": f"/events/{event_id}",
        "checked_at": now.isoformat(),
    }

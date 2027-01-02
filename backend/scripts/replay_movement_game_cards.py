"""Replay Diverging Twins and Biggest Riser over a recorded history. Offline and read-only.

For each Pacific midnight in the file it builds the cards a Daily edition of that day could
deal, and then proves each one again from the file as it stood nine hours later, because a day
may first be opened long after midnight. The cards of a day that the recording does not reach
that far into are counted as ``recording_ends_first``. For each refresh it builds the cards a
Rodeo bank could hold, reads the banked ones again and retires those that no longer hold. At no
instant does it look at a price, a listing or a result from after that instant.

It reads one ``movement-history/v1`` file (see ``scripts/movement_history.py``). It uses no
database, no network and no model, and nothing it makes reaches a game.

    cd backend
    python -m scripts.replay_movement_game_cards HISTORY.json
    python -m scripts.replay_movement_game_cards --synthetic --last 2 --show 3
    python -m scripts.replay_movement_game_cards HISTORY.json --out PRIVATE_FOLDER/cards.json

It prints counts. Cards are printed only with ``--show``, and written only with ``--out``: to a
new file that its owner alone can read, outside every git checkout.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from app.utils.guess_daily import PT_TZ
from app.utils.guess_movement_card_kinds import (
    STEADY_SPAN,
    card_faults,
    daily_clock,
    movement_cards,
    refresh_card,
    rodeo_clock,
)
from scripts.movement_history import (
    BadHistory,
    History,
    InsideARepository,
    as_of,
    load,
    parse,
    practice,
    private_place,
    write_private,
)

#: A day freezes on its first read. The replay opens it this long after midnight.
OPENED_AFTER = timedelta(hours=9)
REFRESH_HOURS = 6


@dataclass
class Daily:
    midnights: int = 0
    cards: list[dict[str, Any]] = field(default_factory=list)
    refusals: Counter[str] = field(default_factory=Counter)
    opened_later: Counter[str] = field(default_factory=Counter)


@dataclass
class Rodeo:
    refreshes: int = 0
    #: Each card as it joined the bank. One that comes back after it was retired is a new card.
    cards: list[dict[str, Any]] = field(default_factory=list)
    refusals: Counter[str] = field(default_factory=Counter)
    refreshed: Counter[str] = field(default_factory=Counter)
    #: The bank after the last refresh, by card id.
    standing: dict[str, dict[str, Any]] = field(default_factory=dict)


# --- when -----------------------------------------------------------------------------------


def midnights(history: History, last: int | None = None) -> list[date]:
    """Every Pacific day whose own midnight and week-old baseline are both in the recording."""
    first = history.first_reading()
    day, days = history.exported_at.astimezone(PT_TZ).date(), []
    while (
        daily_clock(day, history.exported_at).baseline(7) - STEADY_SPAN
    ).timestamp() >= first:
        days.append(day)
        day -= timedelta(days=1)
    days.reverse()
    return days[-last:] if last else days


def refreshes(
    history: History, *, hours: int = REFRESH_HOURS, last_days: int | None = None
) -> list[datetime]:
    """Evenly spaced refreshes, counted back from the end of the recording."""
    first = history.first_reading()
    at, times = history.exported_at, []
    while (rodeo_clock(at).baseline(7) - STEADY_SPAN).timestamp() >= first:
        if last_days is not None and history.exported_at - at > timedelta(
            days=last_days
        ):
            break
        times.append(at)
        at -= timedelta(hours=hours)
    return times[::-1]


# --- the two games ----------------------------------------------------------------------------


def daily(history: History, days: Sequence[date]) -> Daily:
    """The cards of each midnight, each proved again from the file as it stood when the day was opened."""
    found = Daily()
    for day in days:
        clock = daily_clock(day, history.exported_at)
        run = movement_cards(as_of(history, clock.as_of), clock)
        found.midnights += 1
        found.cards += run.cards
        found.refusals += run.refusals
        if (later := clock.as_of + OPENED_AFTER) > history.exported_at:
            found.opened_later["recording_ends_first"] += len(run.cards)
            continue
        opened = as_of(history, later)
        gone = {state.market.id for state in opened if state.market.status != "open"}
        for card in run.cards:
            if gone & {option["market_id"] for option in card["evidence"]["options"]}:
                found.opened_later["settled_since"] += 1
                continue
            faults = card_faults(card, opened, clock)
            found.opened_later[faults[0] if faults else "still_true"] += 1
    return found


def _seats(card: dict[str, Any]) -> set[tuple[str, int, int]]:
    return {
        (card["kind"], card["window_days"], option["outcome_id"])
        for option in card["evidence"]["options"]
    }


def rodeo(history: History, times: Sequence[datetime]) -> Rodeo:
    """A bank that is read again at every refresh and topped up with what is new."""
    found = Rodeo()
    for at in times:
        clock = rodeo_clock(at)
        states = as_of(history, at)
        found.refreshes += 1
        for card_id, card in list(found.standing.items()):
            kept, reason = refresh_card(card, states, clock)
            if kept is None:
                found.refreshed[str(reason)] += 1
                del found.standing[card_id]
            else:
                found.refreshed["kept"] += 1
                found.standing[card_id] = kept
        taken = {seat for card in found.standing.values() for seat in _seats(card)}
        run = movement_cards(states, clock)
        found.refusals += run.refusals
        for card in run.cards:
            if not _seats(card) & taken:
                taken |= _seats(card)
                found.cards.append(card)
                found.standing[card["card_id"]] = card
    return found


# --- what it says --------------------------------------------------------------------------------


def _by_kind(cards: Sequence[dict[str, Any]]) -> dict[str, int]:
    return dict(
        sorted(Counter(f"{c['kind']} {c['window_days']}d" for c in cards).items())
    )


def _largest_first(counts: Counter[str]) -> dict[str, int]:
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def summary(history: History, by_day: Daily, by_refresh: Rodeo) -> dict[str, Any]:
    """Counts only: no name, title or number that a card shows."""
    outcomes = [o for m in history.markets for o in m.outcomes]
    return {
        "origin": history.origin,
        "markets": len(history.markets),
        "outcomes": len(outcomes),
        "readings": sum(len(rows) for o in outcomes for rows in o.readings.values()),
        "daily": {
            "midnights": by_day.midnights,
            "midnights_with_a_card": len({c["as_of"] for c in by_day.cards}),
            "cards": _by_kind(by_day.cards),
            "pairings": dict(Counter(c["pairing"] for c in by_day.cards)),
            "opened_later": _largest_first(by_day.opened_later),
            "refusals": _largest_first(by_day.refusals),
        },
        "rodeo": {
            "refreshes": by_refresh.refreshes,
            "cards": _by_kind(by_refresh.cards),
            "refreshed": _largest_first(by_refresh.refreshed),
            "standing_at_the_end": len(by_refresh.standing),
            "refusals": _largest_first(by_refresh.refusals),
        },
    }


def in_words(card: dict[str, Any]) -> str:
    """One card as a player meets it, and below the line what the reveal adds."""
    front, reveal = card["front"], card["reveal"]
    lines = [front["context"], front["prompt"]]
    for option in front["options"]:
        lines.append(
            f"  {option['label']}"
            + (f" \u00b7 {option['line']}" if option["line"] else "")
        )
    lines += [front["stamp"], "  ---", reveal["headline"], reveal["detail"]]
    lines += [f"  {row['label']}: {row['text']}" for row in reveal["rows"]]
    return "\n".join(line for line in lines if line)


def latest_of_each(cards: Sequence[dict[str, Any]], count: int) -> list[dict[str, Any]]:
    """The last ``count`` cards of every kind and window, the kinds in turn."""
    groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for card in reversed(cards):
        groups.setdefault((card["kind"], card["window_days"]), []).append(card)
    return [
        groups[key][n]
        for n in range(count)
        for key in sorted(groups)
        if n < len(groups[key])
    ]


def _how_many(text: str) -> int:
    number = int(text)
    if not 1 <= number <= 1_000:
        raise argparse.ArgumentTypeError("must be from 1 to 1000")
    return number


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("history", nargs="?", help="a movement-history/v1 file")
    source.add_argument(
        "--synthetic", action="store_true", help="replay the built-in practice history"
    )
    parser.add_argument(
        "--last",
        type=_how_many,
        help="only the last N midnights and days of refreshes",
    )
    parser.add_argument("--refresh-hours", type=_how_many, default=REFRESH_HOURS)
    parser.add_argument(
        "--show", type=int, default=0, help="print N Daily cards of each kind in words"
    )
    parser.add_argument("--out", help="write every card to this new private file")
    args = parser.parse_args(argv)
    try:
        if args.out is not None:
            private_place(args.out)  # a slip is told now, and not after an hour of work
        history = (
            parse(json.dumps(practice())) if args.synthetic else load(args.history)
        )
        days = midnights(history, args.last)
        if not days:
            raise BadHistory("less_than_a_week")
        by_day = daily(history, days)
        by_refresh = rodeo(
            history, refreshes(history, hours=args.refresh_hours, last_days=args.last)
        )
        # A disk that is full now does not take the counts of an hour's work with it.
        print(json.dumps(summary(history, by_day, by_refresh), indent=2))
        if args.out is not None:
            cards = {
                "origin": history.origin,
                "daily": by_day.cards,
                "rodeo": by_refresh.cards,
            }
            write_private(
                args.out, json.dumps(cards, ensure_ascii=False, indent=1).encode()
            )
    except BadHistory as error:
        short = str(error) == "less_than_a_week"
        print(json.dumps({"error": str(error) if short else "invalid_history"}))
        return 2
    except InsideARepository:
        print(json.dumps({"error": "inside_a_repository"}))
        return 2
    except FileExistsError:
        print(json.dumps({"error": "file_exists"}))
        return 2
    except OSError:
        print(json.dumps({"error": "cannot_be_written"}))
        return 2
    for card in latest_of_each(by_day.cards, args.show):
        print(f"\n{in_words(card)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

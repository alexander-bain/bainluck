"""Kit v1 looks for the grouped cards a Discover page is holding (#13551).

Behind the owner's preview switch (``?kit=1``) the page sends the grouped cards
it has, and this module answers each one with a validated Kit v1 card or with
the reason it keeps today's card. Pure: no database, Redis, network or model.

WHY THE PAGE SENDS ITS OWN CARDS. A kit card built from a second read of the
feed can carry another chance for the same outcome. Here it cannot:

* the members are the members of the sent card, so no collection is read;
* an outcome today's card prints takes the printed percent (a round-up row, an
  award entry). Rounding the raw price again moved four chances by a point on
  the first real page this was tried on;
* a percent on the finished kit card that the sent card does not hold refuses
  the kit card.

TWO THINGS NO LOOK MAY GET WRONG, whichever answers it draws:

* an answer with its result is not a chance. The card is built without such
  answers, and once more with them put back as if they were open. When the two
  differ, a result belonged on the card, and today's card stays;
* "1 in 100" needs a true 1%. Each drawn row is looked up in its own market,
  because a row can carry its rounded percent as its raw chance. A card without
  rows of its own draws its parent market's answers: each is looked up by name,
  and every copy of it on the card has to say the same.

``kit_v1_set_builder`` picks the look and ``kit_v1_spec`` validates it. Both are
called as they are; what they cannot know about the page is settled here, before
(:meth:`_PageCard.builder_inputs`) and after (:func:`_finish`).
"""

from __future__ import annotations

import copy
import logging
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import datetime
from functools import lru_cache
from typing import Any, NamedTuple

from app.utils.container_machinery import (
    _default_art_resolver,
    _lookup_market_member_pct,
)
from app.utils.futures_unsupported_price import row_carries_a_verdict
from app.utils.graded_card import rendered_percent
from app.utils.kit_v1_set_builder import build_kit_card_for_real_set
from app.utils.kit_v1_spec import validate_kit_v1_card

logger = logging.getLogger(__name__)

__all__ = [
    "discover_art_resolver",
    "kit_card_for_discover_item",
    "kit_cards_for_discover",
    "page_percent",
]

_FINISHED = frozenset(
    "resolved closed settled finalized final completed cancelled canceled voided".split()
)
_RESULT_KEYS = (
    "winner",
    "settled_winner",
    "winning_outcome",
    "result",
    "settled",
    "settled_at",
    "settled_out",
    "is_winner",
    "is_resolved",
    "resolved",
    "completed_at",
)
#: Event fields the builder must not see: heavy ones it never draws, and the raw
#: chance, which it would round by itself. A game's printed pair is given instead.
_UNUSED_EVENT_KEYS = frozenset(
    {
        "bookmaker_odds",
        "ei",
        "espn",
        "hero_probability",
        "hero_probability_away",
        "highlight",
        "metadata",
        "pulse",
    }
)
_UNUSED_ROW_KEYS = frozenset({"away_prob", "away_short", "home_prob", "home_short"})
_ASKS = re.compile(
    r"^(will|when|who|whom|whose|what|which|where|why|how|is|are|was|were|do|does|did|can|could|has|have)\b",
    re.IGNORECASE,
)
_DATED = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b.*\d|^(before|by|in)\s+\d{4}$",
    re.IGNORECASE,
)
_VENUE = re.compile(r"\b(kalshi|polymarket)\b", re.IGNORECASE)
_JOINING_WORDS = frozenset("a an the in of for to at and or by on with from".split())
_PERCENT = re.compile(r"(?<![\d.])(\d{1,3})%")
_ONE_IN_N = re.compile(r"\b1 in \d")
_CREST_CODE = re.compile(
    r"/teamlogos/(?:nba|nfl|nhl|mlb|wnba)/\d+/(?:scoreboard/)?([a-z]{2,4})\.png"
)
#: The strings of a mark (and of the card around it) a reader sees.
_TEXT_KEYS = frozenset(
    {
        "text",
        "secondary_text",
        "display",
        "center_label",
        "top_label",
        "bottom_label",
        "pct_label",
        "badge_text",
        "label",
        "alt",
    }
)
_CARD_TEXT = ("common_headline", "stat_caption", "footnote", "disclosure")


class _KeepsToday(Exception):
    """This card keeps today's look. The message is the reason."""


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _whole(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        return None
    return value


def page_percent(row: Mapping[str, Any], prefix: str = "") -> int | None:
    """The whole percent the website prints for a row (``formatGroupedProbability``)."""
    for key in ("unfloored_percent", "rendered_percent"):
        served = _whole(row.get(prefix + key))
        if served is not None:
            return served
    probability = _number(row.get(prefix + "probability"))
    return None if probability is None else rendered_percent(probability)


def _member_percent(outcome: Mapping[str, Any], own_page: Any) -> int | None:
    """An outcome's percent as served, else as its market's own page prints it, else rounded."""
    if all(
        _whole(outcome.get(k)) is None
        for k in ("unfloored_percent", "rendered_percent")
    ):
        name = str(outcome.get("name") or "")
        printed = _lookup_market_member_pct(own_page, outcome.get("id"), name)
        if _whole(printed) is not None:
            return printed
    return page_percent(outcome)


def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "").replace("’", "'")).strip().casefold()


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _answers_about(card: Mapping[str, Any], name: str) -> list[dict[str, Any]]:
    """What a market says about ``name``: its own answer, or the Yes of a market that asks it."""
    outcomes = _dicts(card.get("top_outcomes"))
    if {_norm(o.get("name")) for o in outcomes} <= {"yes", "no"}:
        named = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", _norm(card.get("name")))
        return [o for o in outcomes if named and _norm(o.get("name")) == "yes"]
    return [o for o in outcomes if _norm(o.get("name")) == name]


def _is_over(row: Mapping[str, Any]) -> bool:
    """True for a market or game that has ended, or a row that shows a result."""
    if str(row.get("status") or "").strip().lower() in _FINISHED:
        return True
    deadline = row.get("deadline_member")
    settlement = deadline.get("settlement") if isinstance(deadline, dict) else None
    if isinstance(settlement, dict) and any(
        settlement.get(key) for key in ("is_settled", "is_trading_closed", "result")
    ):
        return True
    return any(row.get(key) for key in _RESULT_KEYS)


def _is_decided(outcome: Mapping[str, Any]) -> bool:
    """An outcome with a result, or priced at exactly 0 or 1, is not a chance any more.

    One date of a market can be settled No and keep its last price while the market and
    its other dates stay open. Then only the source of the result says so.
    """
    return (
        _is_over(outcome)
        or row_carries_a_verdict(outcome.get("resolution_source"))
        or _number(outcome.get("probability")) in (0.0, 1.0)
    )


def _keys(holder: Mapping[str, Any]) -> set[str]:
    """What makes two markets, or two answers of one market, copies: the id or the name."""
    name = _norm(holder.get("name"))
    known = {"id": holder.get("id"), "name": name or None}
    return {f"{key}:{value}" for key, value in known.items() if value is not None}


def _as_if_open(holder: Mapping[str, Any]) -> dict[str, Any]:
    """A market, an answer or a step of a ladder with nothing left that says it has ended."""
    said = {
        *_RESULT_KEYS,
        "is_settled",
        "status",
        "deadline_member",
        "resolution_source",
    }
    return {k: v for k, v in holder.items() if k not in said}


def _has_won(outcome: Mapping[str, Any]) -> bool:
    won = outcome.get("is_winner") or outcome.get("winner")
    return bool(won) or _number(outcome.get("probability")) == 1.0


def _has_ended(card: Mapping[str, Any]) -> bool:
    """A member with its result, also when only an outcome says so.

    A market can keep ``status: open`` after it settles. A yes-or-no market has
    ended once either side has; a market with one answer, once an outcome won.
    """
    if _is_over(card):
        return True
    outcomes = _dicts(card.get("top_outcomes"))
    if outcomes and {_norm(o.get("name")) for o in outcomes} <= {"yes", "no"}:
        return any(_is_decided(o) for o in outcomes)
    # A market that does not say whether several can win is read as one answer.
    return card.get("mutually_exclusive") is not False and any(map(_has_won, outcomes))


class _Chance(NamedTuple):
    """A chance as the page holds it: the raw number, and the percent printed for it.

    The set builder decides on the raw number (a "1 in N" needs a true 1%) and
    prints the percent, so one never stands in for the other.
    """

    raw: Any
    percent: int

    def on(self, holder: Mapping[str, Any]) -> dict[str, Any]:
        printed = {"rendered_percent": self.percent, "unfloored_percent": self.percent}
        return {**holder, "probability": self.raw, **printed}


class _PrintedRow(NamedTuple):
    market: Any
    outcome: Any
    name: str
    raw: Any
    percent: int | None

    @classmethod
    def read(cls, row: Mapping[str, Any]) -> _PrintedRow:
        return cls(
            market=row.get("market_id"),
            outcome=row.get("outcome_id"),
            name=_norm(row.get("name") or row.get("label")),
            raw=row.get("probability"),
            percent=page_percent(row),
        )


def _source_keys(card: Mapping[str, Any]) -> set[str]:
    """Where a member's price comes from. Empty when the page does not say."""
    listed = card.get("sources")
    if isinstance(listed, list) and listed:
        return {str(s) for s in listed}
    mark = card.get("source_mark")
    if isinstance(mark, dict):
        keys = {str(s["key"]) for s in _dicts(mark.get("sources")) if s.get("key")}
        if keys:
            return keys
    return {part for part in str(card.get("source") or "").split("+") if part}


def _initials_code(name: str) -> str:
    """The code ``kit_v1_set_builder`` makes up for a team it has no short code for."""
    parts = name.split()
    if not parts:
        return ""
    if len(parts[-1]) <= 4:
        return parts[-1].upper()
    return "".join(part[0] for part in parts[:3]).upper()


class _PageCard:
    """One grouped Discover card, read the way the page prints it.

    ``as_if_open`` puts every answer with a result back as a plain chance. Such a
    card is never drawn: it only shows whether a look would have printed one.
    """

    def __init__(self, item: Any, *, as_if_open: bool = False) -> None:
        data = item.get("data") if isinstance(item, dict) else None
        if not isinstance(data, dict) or item.get("type") != "bundle":
            raise _KeepsToday("Not a grouped card")
        self.item: dict[str, Any] = item
        self.data: dict[str, Any] = data
        self.roundup: dict[str, Any] = data.get("roundup") or {}
        self.machinery: dict[str, Any] = self.roundup.get("machinery_card") or {}
        self.paired: dict[str, Any] = self.roundup.get("paired_metric_set") or {}
        self.members = [
            (str(m.get("type")), m["data"])
            for m in _dicts(data.get("items"))
            if isinstance(m.get("data"), dict) and m["data"].get("id") is not None
        ]
        if not self.members:
            raise _KeepsToday("The card holds no members")
        self.as_if_open = as_if_open
        #: Members with a result. One such copy of a market speaks for every copy.
        self.ended = {
            (kind, key) for kind, c in self.members if _has_ended(c) for key in _keys(c)
        }
        #: Answers with a result, the same way: ``(market, answer)``.
        self.decided = {
            (market, answer)
            for kind, c in self.members
            if kind != "event"
            for o in _dicts(c.get("top_outcomes"))
            if _is_decided(o)
            for market in _keys(c)
            for answer in _keys(o)
        }
        #: True once something with a result was kept from the set builder.
        self.left_out = False
        #: Rows today's card prints, whichever of its two contracts carries them.
        self.rows = _dicts(self.machinery.get("rows")) + _dicts(
            self.roundup.get("rows")
        )
        self.same_deadline = _norm(self.roundup.get("kicker")) == "same deadline"
        #: The rows of a "same deadline" card in today's words. From a title like
        #: "Will the team reach the top?" the set builder can make "The team reach the top".
        self.words = {
            row.get("market_id"): str(row.get("label") or "").strip()
            for row in (self.rows if self.same_deadline else [])
        }
        self.codes: dict[str, str] = {}
        self.percents: set[int] = set()
        #: Each open answer the set builder was given, with its chance as the page prints it.
        self.given: list[tuple[dict[str, Any], _Chance]] = []
        self.sources: set[str] = set()
        self.sources_known = True

    # -- numbers -----------------------------------------------------------

    def _refuse_shown_results(self) -> None:
        """A result belongs on today's card: the kit has no mark for one."""
        paired = self.paired
        if (
            any(_is_decided(row) for row in self.rows)
            or paired.get("stage_1_settled")
            or paired.get("stage_2_settled")
            or paired.get("stage_2_winner_subject")
            or any(
                e.get("stage_1_settled_state") for e in _dicts(paired.get("entries"))
            )
        ):
            raise _KeepsToday("A row on this card already has its result")
        shown = {("event", r.get("event_id")) for r in self.rows}
        shown |= {("futures", r.get("market_id")) for r in self.rows}
        for kind, card in self.members:
            on_the_card = not self.rows or (kind, card["id"]) in shown
            if on_the_card and self._is_ended(kind, card):
                raise _KeepsToday("A member of this card already has its result")
        # Asked before a decided outcome is taken out of its member, below.
        if any(self._shows_a_result(row) for row in self._printed_rows()):
            raise _KeepsToday("A row on this card already has its result")
        if not self.rows and any(
            _has_won(o) for _k, c in self.members for o in _dicts(c.get("top_outcomes"))
        ):
            raise _KeepsToday("A member of this card already has its result")

    def _is_ended(self, kind: str, card: Mapping[str, Any]) -> bool:
        return any((kind, key) in self.ended for key in _keys(card))

    def _printed_rows(self) -> Iterator[_PrintedRow]:
        """Every market row today's card prints, an award's two stages included."""
        for entry in _dicts(self.paired.get("entries")):
            for stage in ("stage_1", "stage_2"):
                served = self.paired.get(f"{stage}_market") or {}
                yield _PrintedRow(
                    market=entry.get(f"{stage}_market_id") or served.get("id"),
                    outcome=entry.get(f"{stage}_outcome_id"),
                    name=_norm(entry.get(f"{stage}_outcome") or entry.get("subject")),
                    raw=entry.get(f"{stage}_probability"),
                    percent=page_percent(entry, prefix=f"{stage}_"),
                )
        yield from map(_PrintedRow.read, self.rows)

    def _printed_chances(self) -> dict[tuple[Any, str], _Chance]:
        """``(market, outcome) -> chance`` for every outcome today's card prints."""
        printed: dict[tuple[Any, str], _Chance] = {}
        for row in self._printed_rows():
            if row.market is None or row.percent is None:
                continue
            keys = [f"id:{row.outcome}"]
            if row.outcome is None:
                keys = [f"name:{row.name}", "leader"]
            for key in keys:
                printed.setdefault((row.market, key), _Chance(row.raw, row.percent))
        return printed

    def is_a_true_1_percent(self, row: _PrintedRow) -> bool:
        """Is this row's chance 1% or more before rounding, and does its market say so too?

        A row can carry its rounded percent as its raw chance (a history row does), so the
        price of its answer is read in every copy of its market.
        """
        source = [
            o.get("probability") for same, _all in self._sources(row) for o in same
        ]
        prices = [_number(price) for price in [row.raw, *source]]
        return bool(source) and all(p is not None and 0.01 <= p < 1 for p in prices)

    def holds_these_odds(self, name: str, percent: int | None) -> bool:
        """Does an open answer of this name stand at this percent, 1% or more before rounding?

        For a card without rows of its own, whose look draws its parent market's answers.
        A yes-or-no market about the same name, or a second copy of the parent, has to
        agree: with two numbers for one thing on the page, neither is drawn as odds.
        """
        wanted = _norm(name)
        same = [
            outcome
            for kind, card in self.members
            if kind != "event" and wanted
            for outcome in _answers_about(card, wanted)
        ]

        def agrees(outcome: Mapping[str, Any]) -> bool:
            # An answer with its result, or in an ended market, was never given.
            chance = next((c for given, c in self.given if given is outcome), None)
            prices = [
                _number(outcome.get("probability")),
                chance and _number(chance.raw),
            ]
            return (
                chance is not None
                and chance.percent == percent
                and all(p is not None and 0.01 <= p < 1 for p in prices)
            )

        # A yes-or-no market alone is not the answer the look drew.
        return any(_norm(o.get("name")) == wanted for o in same) and all(
            map(agrees, same)
        )

    def _shows_a_result(self, row: _PrintedRow) -> bool:
        """Has the very outcome this row prints its result, in any copy of its market?

        Another outcome of the field may have won: that leaves this row alone,
        unless the row does not say which outcome it prints.
        """
        return any(
            any(map(_is_decided, same)) or (not same and any(map(_has_won, outcomes)))
            for same, outcomes in self._sources(row)
        )

    def _sources(
        self, row: _PrintedRow
    ) -> Iterator[tuple[list[dict[str, Any]], list[dict[str, Any]]]]:
        """``(the answer this row prints, every answer)`` in each copy of its market."""
        for kind, card in self.members:
            if kind == "event" or card["id"] != row.market:
                continue
            outcomes = _dicts(card.get("top_outcomes"))
            same = [
                o
                for o in outcomes
                if row.outcome is not None and str(o.get("id")) == str(row.outcome)
            ] or [
                o
                for o in outcomes
                if (name := _norm(o.get("name")))
                and (row.name == name or row.name.endswith((f" · {name}", f": {name}")))
            ]
            yield same, outcomes

    def _event_percents(self, card: Mapping[str, Any]) -> tuple[int, int] | None:
        """``(home, away)`` as today's card prints this game, or None when it does not."""
        for row in self.rows:
            if row.get("event_id") != card["id"]:
                continue
            home, away = _whole(row.get("home_pct")), _whole(row.get("away_pct"))
            if home is not None and away is not None:
                return home, away
            pct = page_percent(row)
            facing = _norm(row.get("opponent_label"))
            named = _norm(str(row.get("label") or "").rsplit(": ", 1)[-1])
            if pct is None:
                return None
            if facing.startswith("vs ") or named == _norm(card.get("home_team")):
                return pct, 100 - pct
            if facing.startswith("at ") or named == _norm(card.get("away_team")):
                return 100 - pct, pct
        return None

    # -- what the builder is given -------------------------------------------

    def _market_input(
        self, card: dict[str, Any], printed: Mapping[tuple[Any, str], _Chance]
    ) -> dict[str, Any] | None:
        outcomes, rungs = self._open_answers(card)
        if not outcomes:
            return None
        names = {_norm(o.get("name")) for o in outcomes}
        priced = [
            (_member_percent(o, card.get("member_page_numbers")), o) for o in outcomes
        ]
        if names <= {"yes", "no"}:
            # The row says the thing happens, so its chance is the Yes side.
            priced.sort(key=lambda po: _norm(po[1].get("name")) != "yes")
        else:
            priced.sort(key=lambda po: -(po[0] if po[0] is not None else -1))
        rows = []
        for idx, (pct, outcome) in enumerate(priced):
            chance = None if pct is None else _Chance(outcome.get("probability"), pct)
            for key in (
                f"id:{outcome.get('id')}",
                f"name:{_norm(outcome.get('name'))}",
                "leader" if idx == 0 else "",
            ):
                chance = printed.get((card["id"], key), chance) if key else chance
            if chance is None:
                continue
            self.percents.add(chance.percent)
            self.given.append((outcome, chance))
            rows.append(chance.on(outcome))
        if not rows:
            return None
        out = {**card, "top_outcomes": rows}
        name = self.words.get(card["id"]) or str(card.get("name") or "").strip()
        if card["id"] in self.words or not _ASKS.match(name):
            name = name.rstrip("? ")
        out["name"] = name
        if isinstance(card.get("discover_card"), dict):
            points = []
            for rung in rungs:
                pct = page_percent(rung)
                if pct is None:
                    continue
                self.percents.add(pct)
                points.append(_Chance(rung.get("probability"), pct).on(rung))
            out["discover_card"] = {**card["discover_card"], "threshold_points": points}
        return out

    def _open_answers(
        self, card: Mapping[str, Any]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """``(answers, steps of its ladder)`` without the ones that have a result."""
        answers = _dicts(card.get("top_outcomes"))
        ladder = card.get("discover_card")
        rungs = (
            _dicts(ladder.get("threshold_points")) if isinstance(ladder, dict) else []
        )
        if self.as_if_open:
            return [self._put_back(o) for o in answers], [
                self._put_back(r) for r in rungs
            ]
        still_open = [
            o
            for o in answers
            if not any((m, a) in self.decided for m in _keys(card) for a in _keys(o))
        ]
        # A step does not say which answer it is: with a result among them, none is sure.
        sure = [] if len(still_open) < len(answers) else rungs
        steps = [r for r in sure if not _is_decided(r)]
        if len(still_open) < len(answers) or len(steps) < len(rungs):
            self.left_out = True
        return still_open, steps

    @staticmethod
    def _put_back(answer: Mapping[str, Any]) -> dict[str, Any]:
        """An answer as if it were open. One without a price gets one, so a look can print it."""
        if not _is_decided(answer):
            return dict(answer)
        percent = page_percent(answer)
        if percent is None:
            percent = 100 if _has_won(answer) else 0
        percent = min(99, max(1, percent))
        return _Chance(percent / 100, percent).on(_as_if_open(answer))

    def _event_input(self, card: dict[str, Any]) -> dict[str, Any] | None:
        percents = self._event_percents(card)
        if percents is None:
            return None
        self._read_codes(card)
        self.percents.update(percents)
        out = {k: v for k, v in card.items() if k not in _UNUSED_EVENT_KEYS}
        return {**out, "home_pct": percents[0], "away_pct": percents[1]}

    def _read_codes(self, card: Mapping[str, Any]) -> None:
        """Each team's real short code: its record's, else the one on its crest."""
        for side in ("home", "away"):
            name = str(card.get(f"{side}_team") or "")
            team = card.get(f"{side}_team_data") or {}
            art = card.get(f"{side}_art") or {}
            code = str(team.get("abbreviation") or "")
            for url in (art.get("url"), team.get("logo_small"), team.get("logo_large")):
                crest = _CREST_CODE.search(str(url or ""))
                code = code or (crest.group(1).upper() if crest else "")
            if name and 2 <= len(code) <= 4:
                self.codes.setdefault(name, code.upper())

    def _row_input(self, row: dict[str, Any]) -> dict[str, Any]:
        if row.get("home_team") and row.get("away_team"):
            home, away = _whole(row.get("home_pct")), _whole(row.get("away_pct"))
            if home is None or away is None or home + away != 100:
                raise _KeepsToday(
                    "The two chances of a game on this card do not add to 100%"
                )
            self._read_codes(row)
            self.percents.update((home, away))
            return {k: v for k, v in row.items() if k not in _UNUSED_ROW_KEYS}
        printed = _PrintedRow.read(row)
        if printed.percent is None:
            return row
        self.percents.add(printed.percent)
        return _Chance(printed.raw, printed.percent).on(row)

    def builder_inputs(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """``(bundle, collection)`` for the set builder, holding only the page's numbers.

        The collection is the card's own members, in the page's order. The set
        builder reads some looks only from a collection, and the card already
        carries every member of its set.
        """
        if not self.as_if_open:
            self._refuse_shown_results()
        printed = self._printed_chances()
        items: list[dict[str, Any]] = []
        section: list[dict[str, Any]] = []
        for kind, card in self.members:
            is_game = kind == "event"
            if self._is_ended(kind, card):
                # A finished game that today's card does not print has no chance to put back.
                if is_game or not self.as_if_open:
                    self.left_out = self.left_out or not is_game
                    continue
                card = _as_if_open(card)
            ready = (
                self._event_input(card)
                if is_game
                else self._market_input(card, printed)
            )
            if ready is None:
                continue
            keys = _source_keys(card)
            self.sources |= keys
            self.sources_known = self.sources_known and bool(keys)
            items.append({"type": kind, "data": ready})
            section.append(
                {
                    "type": "event" if is_game else "market",
                    "id": card["id"],
                    "card": ready,
                }
            )

        data = {**self.data, "items": items}
        machinery = dict(self.machinery)
        if machinery:
            machinery["rows"] = [
                self._row_input(r) for r in _dicts(machinery.get("rows"))
            ]
        for holder, key in (
            (data, "shared_question"),
            (machinery, "title"),
            (machinery, "subtitle"),
        ):
            holder[key] = self._sentence(holder.get(key))
        if self.roundup:
            data["roundup"] = {**self.roundup, "machinery_card": machinery or None}
        ref = self.data.get("collection_ref") or {}
        collection = {
            "container": {
                "id": ref.get("id"),
                "slug": ref.get("slug"),
                "name": ref.get("name") or self.data.get("title"),
            },
            "subtitle": (
                "The chance that each one happens." if self.same_deadline else None
            ),
            "sections": [{"members": section}],
        }
        bundle = {
            **self.item,
            "headline": self._sentence(self.item.get("headline")),
            "data": data,
        }
        return bundle, collection

    @staticmethod
    def _sentence(text: Any) -> str | None:
        """A served sentence with a percent in it was written for an older price."""
        return None if not text or _PERCENT.search(str(text)) else str(text)


# -- after the build ---------------------------------------------------------


def _marks(node: Any) -> Iterator[dict[str, Any]]:
    """Every mark and labelled object of a card body, except the axis it is drawn on."""
    if isinstance(node, list):
        for child in node:
            yield from _marks(child)
    elif isinstance(node, dict):
        yield node
        for key, child in node.items():
            if key not in ("scale", "highlight_band", "route", "provenance"):
                yield from _marks(child)


def _texts(node: Any) -> list[str]:
    return [
        mark[key]
        for mark in _marks(node)
        for key in _TEXT_KEYS
        if isinstance(mark.get(key), str) and mark[key]
    ]


def _name_and_percent(item: Mapping[str, Any]) -> tuple[str, int | None]:
    """The name and the one percent a row of a card body prints."""
    marks = _dicts(item.get("marks"))
    name = next((str(m.get("text") or "") for m in marks if m["mark"] == "word"), "")
    percents = _percents(_texts(marks))
    return name, percents.pop() if len(percents) == 1 else None


def _open_print(text: str) -> str:
    """An open chance never prints 0% or 100% (#14703)."""
    text = re.sub(r"(?<![\d.<>])0%", "<1%", text)
    return re.sub(r"(?<![\d.<>])100%", ">99%", text)


def _percents(texts: Iterable[str]) -> set[int]:
    found: set[int] = set()
    for text in texts:
        # "25% or less (3): ..." names the edge of a band, not a chance.
        chances = re.sub(r"^\d+% or (?:less|more)\b", "", text)
        chances = chances.replace("<1%", "0%").replace(">99%", "100%")
        found |= {int(n) for n in _PERCENT.findall(chances)}
    return found


def _use_real_codes(card: dict[str, Any], codes: Mapping[str, str]) -> None:
    """Swap a made-up team code ("CC") for the team's own ("CLE"), or refuse the card."""

    def real(name: str, shown: str, crest: Any = None) -> str:
        if shown != _initials_code(name):
            return shown
        on_crest = _CREST_CODE.search(str(crest or ""))
        code = codes.get(name) or (on_crest.group(1).upper() if on_crest else "")
        if not code:
            raise _KeepsToday(f"No short name is known for {name}")
        return code

    body = card["body"]
    for item in _dicts(body.get("items")):
        marks = _dicts(item.get("marks"))
        crests = [
            m
            for m in marks
            if m.get("mark") == "picture" and m.get("subject_kind") == "team"
        ]
        words = [
            m
            for m in marks
            if m.get("mark") == "word"
            and re.fullmatch(r"(?:(?:vs|at) )?[A-Z]{1,4}", m["text"])
        ]
        bars = [seg for m in marks for seg in _dicts(m.get("segments"))]
        for idx, (crest, word) in enumerate(zip(crests, words)):
            facing, _, shown = word["text"].rpartition(" ")
            code = real(str(crest.get("alt")), shown, crest.get("url"))
            word["text"] = f"{facing} {code}".strip()
            if idx < len(bars):
                bars[idx]["label"] = code
    for dot in _dicts(body.get("marks")):
        picture = dot.get("picture")
        if dot.get("mark") != "dot" or not isinstance(picture, dict):
            continue
        shown = str(picture.get("alt") or "")
        code = real(
            str(dot.get("label") or "").split(":", 1)[0], shown, picture.get("url")
        )
        if code != shown:
            picture["alt"] = code
            card["stat_caption"] = re.sub(
                rf"\b{re.escape(shown)}(?= \()", code, str(card["stat_caption"])
            )


def _is_cut(label: str, titles: Iterable[str]) -> bool:
    """True when a heading is the first part of a longer title ("Best Actress in a")."""
    for title in titles:
        rest = title[len(label) :]
        if title.startswith(label) and rest:
            broken = rest[0].isalnum() or label.split()[-1].casefold() in _JOINING_WORDS
            if broken or len(label) >= 15:
                return True
    return False


def _refuse_untrue(card: dict[str, Any], page: _PageCard, now: datetime) -> None:
    """What the validator cannot see: whether the card is true of this page."""
    body = card["body"]
    texts = _texts(body)
    around = [str(card.get(k) or "") for k in _CARD_TEXT]
    if any(_VENUE.search(t) for t in texts + around):
        raise _KeepsToday("A venue's name is on the card")
    # Case matters: "NO" is New Orleans, "No" is an answer.
    if any(re.search(r"(?:^|: )(?:Yes|No|yes|no)$", t) for t in texts):
        raise _KeepsToday("A row names Yes or No instead of who or what")

    held, drawn = set(page.percents), _percents(texts)
    if (
        card["layout"] == "calendar"
    ):  # 367: A, a day is one rung minus the rung before it
        held |= {abs(a - b) for a in held | {100} for b in held | {0}}
    if drawn - held:
        raise _KeepsToday("A percent on the kit card is not one this page holds")
    if _percents(around) - drawn:
        raise _KeepsToday("The sentence quotes a percent the card does not draw")

    titles = [
        str(c.get("name") or "").rsplit(":", 1)[-1].strip() for _k, c in page.members
    ]
    for column in (
        _dicts(body.get("columns")) if body.get("show_column_headers") else []
    ):
        label = str(column.get("label") or "").strip()
        if not label or re.fullmatch(r"Race \d+", label) or _is_cut(label, titles):
            raise _KeepsToday("A column heading is cut off")
    kinds = {
        str(m.get("subject_kind"))
        for row in _dicts(body.get("rows"))
        for m in _dicts(row.get("leading"))
        if m.get("mark") == "picture" and m.get("url")
    }
    if body.get("leading_label") == "Film" and "person" in kinds:
        raise _KeepsToday("The rows are people under a heading that says Film")

    variant = card.get("variant")
    if variant == "dated_tiles" and any(
        c.get("mutually_exclusive") is True
        and sum(
            bool(_DATED.search(str(o.get("name"))))
            for o in _dicts(c.get("top_outcomes"))
        )
        >= 2
        for _k, c in page.members
    ):
        raise _KeepsToday("One set of dates is one answer each, not a deadline ladder")
    if variant == "countdown":
        for _kind, member in page.members:
            open_rows = [
                o for o in _dicts(member.get("top_outcomes")) if not _is_decided(o)
            ]
            if len(open_rows) > 1 and {_norm(o.get("name")) for o in open_rows} != {
                "yes",
                "no",
            }:
                raise _KeepsToday("A countdown row has several answers and names none")
    if any(_ONE_IN_N.search(text) for text in texts + around):
        items = _dicts(body.get("items"))
        rows = _dicts(page.machinery.get("rows"))
        proven = (
            [page.is_a_true_1_percent(_PrintedRow.read(r)) for r in rows[: len(items)]]
            if rows
            else [page.holds_these_odds(*_name_and_percent(item)) for item in items]
        )
        if not items or len(proven) < len(items) or not all(proven):
            raise _KeepsToday(
                'A "1 in N" needs an open answer of 1% or more, the same in every copy'
            )
    for mark in _marks(body):
        deadline = mark.get("deadline_iso")
        if isinstance(deadline, str) and datetime.fromisoformat(deadline) <= now:
            raise _KeepsToday("The deadline on this card has passed")


def _drawn(built: Mapping[str, Any]) -> list[Any]:
    """What a reader would see of a built card."""
    card = built.get("kit_card") or {}
    return [built.get("fits"), card.get("body"), *(card.get(k) for k in _CARD_TEXT)]


def _finish(spec: Mapping[str, Any], page: _PageCard, now: datetime) -> dict[str, Any]:
    card = copy.deepcopy(dict(spec))
    title = str(page.data.get("title") or "").strip()
    if title.endswith("?") and title.rstrip("? ") == card.get("common_headline"):
        card["common_headline"] = title
    if page.sources:
        count = len(page.sources)
        card["source_mark"] = {
            "label": "1 source" if count == 1 else f"{count} sources",
            "count": count,
        }
    _use_real_codes(card, page.codes)
    asked = {words.rstrip("? "): words for words in page.words.values()}
    for mark in _marks(card["body"]):
        for key in _TEXT_KEYS:
            if isinstance(mark.get(key), str):
                mark[key] = _open_print(asked.get(mark[key], mark[key]))
    for key in _CARD_TEXT:
        if isinstance(card.get(key), str):
            card[key] = _open_print(card[key])
    _refuse_untrue(card, page, now)
    for probe in (card, {**card, "variant": "a_look_nobody_knows"}):
        ok, errors = validate_kit_v1_card(probe)
        if not ok:
            raise _KeepsToday("Validator: " + "; ".join(errors))
    return card


@lru_cache(maxsize=1)
def discover_art_resolver() -> Any:
    """The verified pictures today's grouped cards use. Read from disk once."""
    return _default_art_resolver()


def _today(reason: str) -> dict[str, Any]:
    return {
        "fits": False,
        "layout": None,
        "variant": None,
        "reason": reason,
        "kit_card": None,
    }


def kit_card_for_discover_item(
    item: Any, *, now: datetime, resolver: Any
) -> dict[str, Any]:
    """One grouped Discover card -> its kit card, or the reason it keeps today's."""

    def build(page: _PageCard) -> dict[str, Any]:
        bundle, collection = page.builder_inputs()
        return build_kit_card_for_real_set(
            bundle, collection, now=now, resolver=resolver
        )

    try:
        page = _PageCard(item)
        built = build(page)
        if not built.get("fits"):
            raise _KeepsToday(
                str(built.get("refusal_reason") or "No kit look fits this set")
            )
        if page.left_out and _drawn(built) != _drawn(
            build(_PageCard(item, as_if_open=True))
        ):
            raise _KeepsToday("An answer on this card already has its result")
        card = _finish(built["kit_card"], page, now)
    except _KeepsToday as kept:
        return _today(str(kept))
    return {
        "fits": True,
        "layout": card["layout"],
        "variant": card.get("variant"),
        "reason": None,
        "source_count_known": page.sources_known,
        "kit_card": card,
    }


def kit_cards_for_discover(
    cards: Sequence[Mapping[str, Any]], *, now: datetime, resolver: Any
) -> dict[str, dict[str, Any]]:
    """``{key: answer}`` for a page of cards. One bad card never costs the others."""
    answers: dict[str, dict[str, Any]] = {}
    for sent in cards:
        try:
            answer = kit_card_for_discover_item(
                sent.get("item"), now=now, resolver=resolver
            )
        except Exception:
            logger.exception("kit preview: a Discover card could not be built")
            answer = _today("The kit card could not be built")
        answers[str(sent.get("key"))] = answer
    return answers

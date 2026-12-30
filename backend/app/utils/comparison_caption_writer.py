"""Two sentences that say why a collection's top sits above its bottom (#13551).

PILLAR: DISCOVER, TRUTH · SHIP: a reader opens a collection and gets one honest reason
for its order.

BACKGROUND ONLY. ``scripts/write_comparison_captions.py`` runs this offline and nothing
else may. ``tests/test_comparison_caption_13551.py`` fails if a route can reach it.

A caption needs a reason, and a reason is something we hold:

- one winner: only one member can win, and the leaders hold most of the chance;
- dates: one thing by several dates. A later date takes in every earlier one;
- marks: one number at several marks. Whatever clears a high mark clears the lower ones;
- records: every leader has won a bigger share of its games than every member below.

With none of these there is no caption. We do not hold why a film is loved, why two
people may marry or why it may snow, so there we say nothing.

No model is called. These sentences are all that the facts can prove, so a model could
only repeat them or add something we do not know. Words from a person, or one day from a
model, go through ``check_draft`` first.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from itertools import pairwise
from typing import Any

from app.utils.candidate_editorial_copy import EDITORIAL_JARGON_RE
from app.utils.comparison_caption import (
    COMPARISON_KIND,
    Row,
    live_rows,
    why_hidden,
)
from app.utils.grouping_captions import sanitize_grouping_caption
from app.utils.ladder_monotonicity import (
    INC,
    cumulative_ladder_is_dated,
    cumulative_outcome_ladder,
)

#: Points between the leaders and the rest before their order needs a reason.
MIN_GAP = 10
#: Records say little before this many games.
MIN_GAMES = 10
#: Every leader's share of games won is this far above every other member's. One night
#: cannot turn it round.
MIN_RECORD_GAP = 0.1
#: A record older than this is not used to write a caption.
MAX_RECORD_AGE = timedelta(days=2)
#: More names than this on one side is a list, not a sentence.
MAX_NAMED = 2


class Reason(str, Enum):
    ONE_WINNER = "one_winner"
    DATES = "dates"
    HIGH_MARKS = "marks_to_clear"
    LOW_MARKS = "marks_to_stay_under"
    RECORDS = "records"


#: Reasons that follow from the rules alone. A record goes with the order but does not
#: prove it, so a record never earns a "because".
LOGICAL = frozenset(
    {Reason.ONE_WINNER, Reason.DATES, Reason.HIGH_MARKS, Reason.LOW_MARKS}
)
#: These speak about every member, so a new one makes them unproven.
WHOLE_LIST = frozenset({Reason.DATES, Reason.HIGH_MARKS, Reason.LOW_MARKS})


class NoCaption(str, Enum):
    TOO_FEW = "fewer than two members still have a chance"
    NO_REASON = "we hold no reason for this order"
    NO_GAP = "the members are too close together"
    TIE = "the top or the bottom is a tie"
    NOBODY_LEADS = "no one or two members clearly hold most of the chance"
    OUT_OF_ORDER = "the chances do not follow the dates or marks"
    NO_RECORD = "a member has no record"
    TWO_LEAGUES = "the records come from different leagues"
    FEW_GAMES = "too few games played"
    OLD_RECORDS = "the records are old"
    RECORDS_DISAGREE = "the records do not match the order"
    NO_NAME = "a member's label is not a name we can write in a sentence"
    TOO_LONG = "the names make the caption too long"
    HOUSE_RULES = "a name holds a word that captions may not use"


@dataclass(frozen=True)
class Share:
    """Words for how much of the chance the leaders hold."""

    over: int  # hidden as soon as they hold no more than this
    write_from: int  # written from here, so a small move does not make it blink
    held: str
    left: str


#: The strongest words first.
SHARES = (
    Share(90, 93, "nearly all", "very little"),
    Share(50, 55, "more than half", "less than half"),
)


@dataclass(frozen=True)
class Record:
    """A team's games so far, from the stored standings."""

    won: int
    played: int
    as_of: datetime
    league: str

    @property
    def share(self) -> float:
        return self.won / self.played


@dataclass(frozen=True)
class Facts:
    """What the background job found for these rows. Nothing here is a guess."""

    #: The points that all outcomes of the market add up to, when the market is proved
    #: to have one winner and every row comes from it. ``None`` when it is not proved.
    one_winner_total: float | None = None
    #: By row id.
    records: Mapping[str, Record] = field(default_factory=dict)


@dataclass(frozen=True)
class Sheet:
    """The fact sheet: the reason we can prove, and whom the words may name for it."""

    reason: Reason
    members: tuple[Row, ...]  # best first
    leaders: tuple[Row, ...]
    last: tuple[Row, ...]  # empty when the words name nobody at the bottom
    facts_as_of: datetime | None = None
    share: Share | None = None  # what the leaders hold, when only one can win


# ── The fact sheet ──────────────────────────────────────────────────────────


def _on_top(members: Sequence[Row], limit: int) -> tuple[Row, ...]:
    """The first one or two, when each stands clear of the next."""
    for count in range(min(limit, len(members) - 1), 0, -1):
        if all(a.shown > b.shown for a, b in pairwise(members[: count + 1])):
            return tuple(members[:count])
    return ()


def _at_bottom(members: Sequence[Row], limit: int) -> tuple[Row, ...]:
    """The last one or two, when the member above stands clear of them."""
    for count in range(min(limit, len(members) - 1), 0, -1):
        if members[-count - 1].shown > members[-count].shown:
            return tuple(members[-count:])
    return ()


#: Labels that are not the name of anybody or anything.
_NOT_A_NAME = frozenset(
    {"yes", "no", "over", "under", "other", "others", "field", "the field", "tie"}
    | {"draw", "none", "neither", "any other", "someone else", "no one", "nobody"}
)


def _can_be_named(row: Row) -> bool:
    return bool(
        row.name
        and len(row.name) <= 40
        and row.name.casefold() not in _NOT_A_NAME
        and not re.search(r"[\d?:·|()]|\.$", row.name)
    )


def _ladder(title: str, members: tuple[Row, ...]) -> Sheet | NoCaption | None:
    named = [{"name": row.name, "row": row} for row in members]
    found = cumulative_outcome_ladder(named, dates=True, question=title)
    if found is None:
        return None
    rungs, direction = found
    dated = cumulative_ladder_is_dated(named, question=title)
    if dated and direction != INC:
        return None  # "after" a date. We have no words for that yet.
    easiest_first = sorted(rungs, key=lambda rung: rung[0], reverse=direction == INC)
    order = tuple(entry["row"] for _mark, entry in easiest_first)
    if any(a.shown < b.shown for a, b in pairwise(order)):
        return NoCaption.OUT_OF_ORDER
    leaders, last = _on_top(order, 1), _at_bottom(order, 1)
    if not leaders or not last:
        return NoCaption.TIE
    if leaders[0].shown - last[0].shown < MIN_GAP:
        return NoCaption.NO_GAP
    if dated:
        reason = Reason.DATES
    else:
        reason = Reason.LOW_MARKS if direction == INC else Reason.HIGH_MARKS
    return Sheet(reason, order, leaders, last)


def _records(
    members: tuple[Row, ...], records: Mapping[str, Record], now: datetime
) -> Sheet | NoCaption | None:
    if not records:
        return None
    if any(row.id not in records for row in members):
        return NoCaption.NO_RECORD
    held = {row.id: records[row.id] for row in members}
    if len({record.league for record in held.values()}) != 1:
        return NoCaption.TWO_LEAGUES
    if min(record.played for record in held.values()) < MIN_GAMES:
        return NoCaption.FEW_GAMES
    as_of = min(record.as_of for record in held.values())
    if not timedelta(0) <= now - as_of <= MAX_RECORD_AGE:
        return NoCaption.OLD_RECORDS

    drops = [a.shown - b.shown for a, b in pairwise(members)]
    cut = drops.index(max(drops)) + 1
    if max(drops) < MIN_GAP:
        return NoCaption.NO_GAP
    front, back = members[:cut], members[cut:]
    # Every member counts, not only the ones we name. One that breaks the pattern
    # means that the records do not explain this order.
    worst_leader = min(held[row.id].share for row in front)
    best_follower = max(held[row.id].share for row in back)
    if worst_leader - best_follower < MIN_RECORD_GAP:
        return NoCaption.RECORDS_DISAGREE
    leaders = _on_top(members, min(MAX_NAMED, len(front)))
    last = _at_bottom(members, min(MAX_NAMED, len(back)))
    if not leaders or not last:
        return NoCaption.TIE
    if not all(map(_can_be_named, (*leaders, *last))):
        return NoCaption.NO_NAME
    return Sheet(Reason.RECORDS, members, leaders, last, as_of)


def _one_winner(
    members: tuple[Row, ...], total: float | None
) -> Sheet | NoCaption | None:
    if total is None:
        return None
    if not _on_top(members, 1):
        return NoCaption.TIE
    for count in range(1, MAX_NAMED + 1):
        front, others = members[:count], members[count:]
        held = sum(row.shown for row in front)
        rest = max(sum(row.shown for row in others), total - held)
        share = next(
            (
                share
                for share in SHARES
                if held >= share.write_from and rest < 100 - share.over
            ),
            None,
        )
        if len(others) >= 2 and share:
            break
    else:
        return NoCaption.NOBODY_LEADS
    if len(_on_top(members, count)) != count:
        return NoCaption.TIE
    if front[-1].shown - others[0].shown < MIN_GAP:
        return NoCaption.NO_GAP
    if not all(map(_can_be_named, front)):
        return NoCaption.NO_NAME
    return Sheet(Reason.ONE_WINNER, members, front, (), share=share)


def build_sheet(
    title: str, rows: Iterable[Any], facts: Facts, *, now: datetime
) -> Sheet | NoCaption:
    """The one reason that we can prove for this order, or why there is none."""
    members = live_rows(rows)
    if len(members) < 2:
        return NoCaption.TOO_FEW
    tried = (
        _ladder(title, members),
        _records(members, facts.records, now),
        _one_winner(members, facts.one_winner_total),
    )
    for answer in tried:
        if isinstance(answer, Sheet):
            return answer
    return next((answer for answer in tried if answer), NoCaption.NO_REASON)


def facts_held(rows: Iterable[Any], facts: Facts) -> list[str]:
    """All that we hold about these members, for the person who reads the report."""
    lines = ["Only one can win"] if facts.one_winner_total is not None else []
    for row in live_rows(rows):
        record = facts.records.get(row.id)
        games = (
            f", won {record.won} of {record.played} games as of {record.as_of:%Y-%m-%d}"
            if record
            else ""
        )
        lines.append(f"{row.name}: {row.shown}%{games}")
    return lines


# ── The words ───────────────────────────────────────────────────────────────


def _both(names: Iterable[str]) -> str:
    return " and ".join(names)


def say(sheet: Sheet) -> str:
    """The plain caption. Every clause here is a phrase that ``check_draft`` can prove."""
    leaders = _both(row.name for row in sheet.leaders)
    last = _both(row.name for row in sheet.last)
    if sheet.reason is Reason.ONE_WINNER:
        assert sheet.share is not None
        return (
            f"Only one of these can win, and {sheet.share.held} of the chance sits with "
            f"{leaders}. That leaves {sheet.share.left} for all the others put together."
        )
    return {
        Reason.DATES: (
            "Anything that happens by an early date has also happened by a later one. "
            "That is why the latest date is on top and the earliest is at the bottom."
        ),
        Reason.HIGH_MARKS: (
            "A result that clears a high mark clears every lower one too. "
            "That is why the lowest mark is on top and the highest is at the bottom."
        ),
        Reason.LOW_MARKS: (
            "A result that stays under a low mark stays under every higher one too. "
            "That is why the highest mark is on top and the lowest is at the bottom."
        ),
        Reason.RECORDS: (
            f"{leaders} won a bigger share of their games so far than {last}. "
            "Their places here match their records."
        ),
    }[sheet.reason]


# ── The check on a draft ────────────────────────────────────────────────────


class Problem(str, Enum):
    NOT_TWO_SENTENCES = "not two sentences"
    TOO_LONG = "too long"
    NUMBER = "a number: the rows show the numbers"
    BETTING = "a betting word or format"
    BANNED_WORD = "a word we do not use"
    CAUSE = "a cause we do not hold"
    NAME = "a name that is not on the fact sheet"
    FACT = "something that the fact sheet does not say"
    NOTHING_PROVED = "a sentence that says nothing we can prove"


_BETTING_RE = re.compile(
    r"\b(?:odds|bet(?:s|ting|tors?)?|wagers?|favou?rites?|underdogs?|money\s?line|"
    r"parlays?|payouts?|spreads?|locks?|implied|pric(?:e|es|ed|ing))\b"
    r"|(?<!\w)[+-]\d{3,4}(?!\w)",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(
    r"\d|\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|dozens?|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundreds?|thousands?|"
    r"millions?|billions?|percent|twice|double|triple|thirds?|quarters?)\b",
    re.IGNORECASE,
)
_CAUSE_RE = re.compile(
    r"\b(?:because|since|so|why|due|thanks|after|following|therefore|hence|thus|"
    r"led|caused?|driven|owing|reasons?|behind)\b",
    re.IGNORECASE,
)
#: Joins that a logical reason may carry, as long as they join two proven phrases.
_JOIN_RE = re.compile(r"\b(?:that is why|which is why|because|so)\b", re.IGNORECASE)
_SMALL_WORDS = frozenset({"and", "but", "here"})
_NAME_TOKEN_RE = re.compile(r"\[\[\d+\]\]")
#: Words, commas and full stops. A dash, a bracket or a picture has no place here.
_PLAIN_RE = re.compile(r"[\w\s,.]*")
_WORD_RE = re.compile(r"\[\[\d+\]\]|[^\W_]+(?:['’.-][^\W_]+)*")


def _proven(sheet: Sheet, token: Mapping[str, str]) -> re.Pattern[str]:
    """Every phrase that this sheet proves, with each name where it has to stand."""
    leaders = re.escape(_both(token[row.id] for row in sheet.leaders))
    last = re.escape(_both(token[row.id] for row in sheet.last))
    held, left = (sheet.share.held, sheet.share.left) if sheet.share else ("", "")
    phrases = {
        Reason.ONE_WINNER: (
            r"only one (?:of (?:these|them) )?can win",
            rf"{held} of the chance (?:sits|is) with {leaders}",
            rf"that leaves {left} for (?:all )?the others(?: put together)?",
        ),
        Reason.DATES: (
            r"anything that happens by an early date has also happened by a later one",
            r"the latest date is on top",
            r"the earliest (?:date )?is at the bottom",
        ),
        Reason.HIGH_MARKS: (
            r"a result that clears a high mark clears every lower one too",
            r"the lowest mark is on top",
            r"the highest (?:mark )?is at the bottom",
        ),
        Reason.LOW_MARKS: (
            r"a result that stays under a low mark stays under every higher one too",
            r"the highest mark is on top",
            r"the lowest (?:mark )?is at the bottom",
        ),
        Reason.RECORDS: (
            rf"{leaders} won a bigger share of their games(?: so far)? than {last}",
            rf"{last} won a smaller share of their games(?: so far)? than {leaders}",
            r"their places here match their records",
        ),
    }[sheet.reason]
    return re.compile("|".join(f"(?:{phrase})" for phrase in phrases), re.IGNORECASE)


def _house_problem(text: str) -> Problem | None:
    """What the caption reader refuses for every collection, in this module's words."""
    dropped = sanitize_grouping_caption({"commentary": text, "figures": []}, members=())
    reason = dropped["dropped_reason"]
    if reason in (None, "empty_commentary"):
        return None
    if reason == "commentary_too_long":
        return Problem.TOO_LONG
    if "number" in reason:
        return Problem.NUMBER
    return Problem.BETTING if reason == "betting_advice" else Problem.BANNED_WORD


def check_draft(draft: str, sheet: Sheet) -> tuple[Problem, ...]:
    """Everything wrong with a drafted caption. Empty when the sheet proves all of it.

    The phrases that the sheet proves are taken out first, names and all. What is left
    may only be small joining words. So a new fact, a swapped name, a made-up cause or a
    claim turned round has nowhere to hide: it is simply left over.
    """
    text = " ".join(str(draft or "").split())
    token = {row.id: f"[[{place}]]" for place, row in enumerate(sheet.members)}
    masked = text
    for row in sorted(sheet.members, key=lambda row: -len(row.name)):
        if row.name:
            masked = re.sub(
                rf"(?<!\w){re.escape(row.name)}(?!\w)", token[row.id], masked
            )
    problems: list[Problem] = []
    house = _house_problem(text)
    if house:
        problems.append(house)
    sentences = [part for part in re.split(r"(?<=[.!?])\s+", masked) if part]
    if len(sentences) != 2 or any(not part.endswith(".") for part in sentences):
        problems.append(Problem.NOT_TWO_SENTENCES)
    proven = _proven(sheet, token)
    for sentence in sentences:
        left, proved = proven.subn(" ", sentence)
        if not proved:
            problems.append(Problem.NOTHING_PROVED)
        says_why = _CAUSE_RE.search(left)
        if sheet.reason in LOGICAL and proved:
            left = _JOIN_RE.sub(" ", left)
        bare = _NAME_TOKEN_RE.sub(" ", left)
        for found, problem in (
            (_BETTING_RE, Problem.BETTING),
            (EDITORIAL_JARGON_RE, Problem.BANNED_WORD),
            (_NUMBER_RE, Problem.NUMBER),
        ):
            if found.search(bare):
                problems.append(problem)
        if not _PLAIN_RE.fullmatch(bare) or "[[" in text:
            problems.append(Problem.FACT)
        words = [
            word
            for word in _WORD_RE.findall(left)
            if word.casefold() not in _SMALL_WORDS
        ]
        if words and says_why:
            problems.append(Problem.CAUSE)
        for place, word in enumerate(words):
            # A capital inside a sentence is a name that nobody on the sheet has. A name
            # from the sheet that is left over stands where the sheet does not put it.
            known = _NAME_TOKEN_RE.fullmatch(word)
            stranger = place and not known and word[:1].isupper()
            problems.append(Problem.NAME if stranger else Problem.FACT)
    return tuple(problem for problem in Problem if problem in problems)


# ── The stored caption ──────────────────────────────────────────────────────


def stamp(sheet: Sheet, text: str, *, written_at: datetime) -> dict[str, Any]:
    """The caption as a collection stores it, with the order it was written for."""
    return {
        "kind": COMPARISON_KIND,
        "commentary": text,
        "reason": sheet.reason.value,
        "leaders": [row.id for row in sheet.leaders],
        "last": [row.id for row in sheet.last],
        "only": (
            [row.id for row in sheet.members] if sheet.reason in WHOLE_LIST else None
        ),
        "holds_over": sheet.share.over if sheet.share else None,
        "facts_as_of": sheet.facts_as_of.isoformat() if sheet.facts_as_of else None,
        "written_at": written_at.isoformat(),
    }


def write_caption(
    title: str,
    rows: Iterable[Any],
    facts: Facts,
    *,
    now: datetime,
    draft: str | None = None,
) -> dict[str, Any]:
    """One collection's caption, or the reason that it has none.

    A ``draft`` replaces the plain words only when ``check_draft`` finds nothing wrong.
    """
    rows = list(rows)
    answer: dict[str, Any] = {"caption": None, "facts": facts_held(rows, facts)}
    sheet = build_sheet(title, rows, facts, now=now)
    if isinstance(sheet, NoCaption):
        return {**answer, "why_not": sheet.value}
    problems = check_draft(draft, sheet) if draft else ()
    if draft:
        answer["draft_problems"] = [problem.value for problem in problems]
    text = draft if draft and not problems else say(sheet)
    own = check_draft(text, sheet)
    if own:
        too_long = Problem.TOO_LONG in own
        reason = NoCaption.TOO_LONG if too_long else NoCaption.HOUSE_RULES
        return {**answer, "why_not": reason.value}
    caption = stamp(sheet, text, written_at=now)
    hidden = why_hidden(caption, rows, now=now)
    if hidden:
        return {**answer, "why_not": hidden.value}
    return {**answer, "caption": caption, "why_not": None}

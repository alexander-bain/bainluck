"""Private inbox proposals. All sources compete for judgments, never player slots.

The group has a common idea. Each claim retains its own proposition and window.
Comparing probabilities is not a prediction of which event happens first.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import chain
from statistics import median
from typing import Iterable, Iterator, Mapping, Sequence

from app.utils.daily_label_set import is_placeholder_card_text

SOURCES = (
    "daily",
    "code",
    "surprise",
    "milestone",
    "unexpected",
    "decisions",
    "culture",
    "comparisons",
    "random",
)
LINE = re.compile(
    r"\b(?:point spread|moneyline|over/under|total points|receiving yards|strikeouts?|handicap|first quarter|puck line|passing yards)\b",
    re.I,
)
RECORD = re.compile(
    r"\b(?:first (?:ever|time|person|woman|man|team)|break (?:a |the )?(?:[\w-]+ ){0,3}record|all.time|milestone|unbeaten|longest|youngest|oldest|consecutive|surpass|streak)\b",
    re.I,
)
# A breakthrough need not contain the word "record". Require a concrete
# achievement, not an ordinary game total, product launch or audience size.
_ACHIEVEMENT = re.compile(
    r"\b(?:"
    r"(?:conjecture|theorem) (?:be )?(solved|proved|proven)"
    r"|(solve|prove) (?:[\w'’-]+ ){1,6}(?:conjecture|theorem)"
    r"|first (?:human|clinical|cancer|vaccine|drug) trial (begins?|starts?)"
    r"|(debut) in the top (?:[1-9]|10|20) (?:of|on|in) (?:[\w'-]+ ){0,5}(?:chart|leaderboard)s?"
    r"|(reach|hit|cross|pass) (?:[1-9]\d{0,2}(?:,\d{3}){2,3}|[1-9]\d* (?:million|billion)) "
    r"(?:view|subscriber|follower|stream|listener|download|user)s"
    r")\b",
    re.I,
)
_AMBIGUOUS = re.compile(
    r"\b(?:or|not|never|without|fail(?:s|ed)?|avoid|cannot|unable|could|to|that|if|whether"
    r"|announce[sd]?|predict(?:s|ed)?|report(?:s|ed)?|says?|said|plans?|goals?)\b|n['’]t\b",
    re.I,
)
# Only admit a direct predicate. The words before it must name the subject,
# and only a time window may follow. Unknown constructions can still reach
# the inbox through other finders. This is deliberately not a general parser.
_CLAUSE_WORDS = frozenset(
    "will would shall should can could may might must do does did am is are was were "
    "be been being has have had ought need dare before after when while until unless "
    "who what why where how nobody no".split()
)
_SUBJECT_WORD = re.compile(
    r"[A-Z][\w'’.-]*|\(?\d+(?:\.\d+)*\+?\)?"
    r"|(?:a|an|the|next|new|first|of|and|anyone|someone|any|model|computer|"
    r"team|troupe|station|artist|band|song|album|record|label|channel|company|"
    r"lab|researchers?|scientists?|mathematicians?|group|app|trailer|single|her|his|their)(?:['’]s)?"
)
_WINDOW = re.compile(
    r"today|tomorrow|(?:this|next) (?:week|month|year|spring|summer|fall|winter)"
    r"|(?:by|before|in|on|during) (?:(?:the )?end of )?(?:"
    r"\d{4}(?:-\d\d-\d\d)?"
    r"|(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"(?: \d{1,2}(?:st|nd|rd|th)?,?)?(?: \d{4})?"
    r"|(?:this|next) (?:week|month|year)|year[- ]end)",
    re.I,
)


# For a proof, identify the entire object between the verb and the problem
# type. In passive wording that same name must be the entire subject.
_PROBLEM = re.compile(r"\b(?:conjecture|theorem)\b", re.I)
_NAME_PART = re.compile(r"[A-Z][\w'’]*(?:-[A-Z][\w'’]*)*")
# Quantifiers with negative or downward meaning are ambiguous in a
# solver position, even when a headline uses title case.
_NEGATIVE_SUBJECT = re.compile(
    r"\b(?:no|none|nobody|nothing|neither|nor|never|nowhere|zero|nil|nary|naught|nought"
    r"|few(?:er|est)?|little|less|least|hardly|barely|scarcely|rarely|seldom)\b",
    re.I,
)
# A role alone is already a complete subject. Do not let the free-form
# two-word name alternative swallow the next word in that case.
_ACTOR = re.compile(
    r"ai|anyone|someone|teams?|labs?|models?|groups?|computers?|scientists?|researchers?|mathematicians?",
    re.I,
)
_MODIFIED_ACTION = re.compile(
    r"\b(?:incomplete(?:ly)?|unfinished|(?:part|half)-?way|somewhat|fractionally|"
    r"partial(?:ly)?|partly|almost|near(?:ly)?|half|mostly|virtually|approximately|"
    r"roughly|essentially|potentially|possibly|maybe|reportedly|purportedly|allegedly|"
    r"supposedly|seemingly|apparently|ostensibly|hypothetically|probably|likely)\b",
    re.I,
)
_SOLVER = re.compile(
    r"(?:(?:a|an|the|any) )?(?:"
    r"anyone|someone|(?:team|group) of (?:scientists|researchers|mathematicians)|"
    r"(?:[A-Z][\w'’.-]* ){0,2}(?:team|lab|model|group|computer|scientists?|researchers?|mathematicians?)|"
    r"[A-Z][\w'’.-]*(?: [A-Z][\w'’.-]*)?)"
)
_QUALIFIER = _CLAUSE_WORDS | frozenset(
    "a an the of for on in about toward towards from under with and by "
    "partial prior previous existing old earlier known published special "
    "simplified restricted weaker stronger related similar alternate modified "
    "case cases part version variant form proof evidence step lemma corollary "
    "result results extension claim assumption".split()
)


def _named_problem(words: list[str]) -> bool:
    if words and words[0].casefold() == "the":
        words = words[1:]
    return 1 <= len(words) <= 3 and all(
        _NAME_PART.fullmatch(word)
        and all(part.casefold() not in _QUALIFIER for part in word.split("-"))
        for word in words
    )


def _milestone(title: str) -> bool:
    text = " ".join(title.split()).rstrip("?.")
    match = _ACHIEVEMENT.search(text)
    # A record phrase cannot rescue an embedded or negated achievement.
    if not match:
        return not _PROBLEM.search(text) and bool(RECORD.search(title))
    # Each alternative captures only its verb. If that too is capitalized,
    # case cannot distinguish names from the words of an embedded sentence.
    verb = match.lastindex
    if verb is None or not match.group(verb).islower() or _AMBIGUOUS.search(text):
        return False
    tail = text[match.end() :].strip()
    tail = re.sub(r"^for the first time\b", "", tail, flags=re.I).strip()
    if tail and not _WINDOW.fullmatch(tail):
        return False
    subject = text[: match.start()].split()
    if subject and subject[0].lower() in {"will", "does", "did", "is", "was"}:
        subject = subject[1:]
    # A capitalized negative quantifier can otherwise pass as a proper
    # name. Match whole words so real names beginning with No still work.
    if _NEGATIVE_SUBJECT.search(" ".join(subject)):
        return False
    # Apply the predicate boundary to every achievement, including charts
    # and audience counts. A hyphen can introduce a different verb (re-,
    # half-), and a trailing modifier is not part of the subject's name.
    if match.start() and not text[match.start() - 1].isspace():
        return False
    if subject and _MODIFIED_ACTION.search(subject[-1]):
        return False
    if verb == 1 and not _named_problem(subject):
        return False
    if verb == 2:
        if not _named_problem(match.group().split()[1:-1]):
            return False
        # Require a single solver. A role followed by another actor could
        # be asking whether the first one observed the second at work.
        actor = (
            subject[1:]
            if subject and subject[0].casefold() in {"a", "an", "the", "any"}
            else subject
        )
        if not actor:
            return False
        # An initial role may only expand into a typed organization or
        # collective, never a second unconstrained capitalized name.
        collective = re.fullmatch(
            r"(?:team|group) of (?:scientists|researchers|mathematicians)",
            " ".join(actor),
            re.I,
        )
        if len(actor) > 1 and _ACTOR.fullmatch(actor[0]) and not collective:
            # This grammar validates the entire organization, including its
            # descriptor. Applying the generic proper-name check again would
            # reject the same descriptor when it is written in lowercase.
            return bool(
                re.fullmatch(
                    r"(?:(?:research|science|engineering|development) )?"
                    r"(?:team|lab|model|group|computer|scientists?|researchers?|mathematicians?)",
                    " ".join(actor[1:]),
                    re.I,
                )
            )
        if not _SOLVER.fullmatch(" ".join(subject)):
            return False
    if not subject:
        return match.group().lower().startswith("first ")
    # Refuse a second clause or hypothetical even in a mixed-case title. Apply
    # this to the subject only, so a deadline in May remains a valid date.
    return all(
        word.casefold() not in _CLAUSE_WORDS and _SUBJECT_WORD.fullmatch(word)
        for word in subject
    )


UNEXPECTED = re.compile(
    r"\b(?:return from retirement|retire|cameo|guest|host|perform|sing|appear on|reunite|run for|buy|launch|announc\w*|resign|marry|engaged|join|fight)\b",
    re.I,
)
CONSEQUENCE = re.compile(
    r"\b(?:veto|resign|approve[sd]?|ratify|ban(?:ned)?|court|ruling|sanction\w*|treaty|peace|ceasefire|sign(?:ed)? into law|interest rates?|election|acquire|go public|step down|repeal|strike down)\b",
    re.I,
)
CULTURE = re.compile(
    r"\b(?:oscar\w*|award\w*|album|sequel|movie|series finale|festival|box office|premiere|trailer|delay\w*|engaged|casting|concert|grammy\w*|charts?|streaming|song|tour|perform\w*)\b",
    re.I,
)
ENGAGEMENT = re.compile(
    r"\b.{1,80}\band\b.{1,80}\b(?:get |become |be )?engaged\b", re.I
)
DELAY = re.compile(
    r"\b(?:delayed|postponed|push(?:ed)? back|release date (?:change|move))\b", re.I
)
MATH = re.compile(
    r"\b(?:conjecture|hypothesis|theorem|math(?:ematical)? problem)\b", re.I
)
AI = re.compile(
    r"\b(?:AI|artificial intelligence|language model|machine learning|automated prover)\b",
    re.I,
)


def digest(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


@dataclass(frozen=True)
class Candidate:
    key: str
    title: str
    topic: str
    subject: str
    chance: float | None
    observed: datetime
    deadline: datetime
    # An affirmative probability already resolved to one proposition by the caller.
    proposition: bool
    familiar: bool = False
    person: bool = False
    # A verified group supplied by the catalog proposer, independent of the deadline.
    family: str = ""
    rules: str = ""

    def eligible(self, now: datetime) -> bool:
        return bool(
            self.key
            and isinstance(self.title, str)
            and not is_placeholder_card_text(self.title)
            and self.subject
            and self.topic
            and not LINE.search(self.title)
            and "%" not in self.title
            and self.proposition
            and type(self.chance) in (float, int)
            and 0 < self.chance < 1
            and self.observed.tzinfo
            and self.deadline.tzinfo
            and now.tzinfo
            and self.observed <= now < self.deadline
            and now - self.observed <= timedelta(days=2)
        )


def theme(m: Candidate) -> str:
    """A high-precision seed for the local set miner, extensible by verified families."""
    if m.topic in {"entertainment", "movies", "film"} and DELAY.search(m.title):
        return "release_delays"
    if m.topic in {"entertainment", "culture", "people"} and ENGAGEMENT.search(m.title):
        return "engagements"
    if MATH.search(m.title) and re.search(
        r"\b(?:solv\w*|prov\w*|proof|resolv\w*)\b", m.title, re.I
    ):
        if AI.search(m.title) and not re.search(
            r"\b(?:without|excluding|no)\s+(?:an? )?AI\b", m.title, re.I
        ):
            return "ai_math"
        return "math"
    return m.family


@dataclass(frozen=True)
class Format:
    kind: str
    prompt: str
    members: tuple[str, ...]


def packages(rows: Sequence[Candidate], day: str, limit: int = 4) -> list[Format]:
    """Select several different ways to play the same material.

    Only call with eligible records. The roster is shuffled independently of chances.
    Include exact titles at rendering. Neither shared deadlines nor interchangeable
    resolutions are presumed. Never include the answer or a rank in the display.
    """
    if not 3 <= limit <= 10:
        raise ValueError("Group size must be 3 to 10")
    pools: dict[str, list[Candidate]] = defaultdict(list)
    for m in rows:
        name = theme(m)
        if name and m.proposition and m.chance is not None:
            pools[name].append(m)
    result = []
    for name, group in sorted(pools.items()):
        picked: dict[str, Candidate] = {}
        for m in sorted(group, key=lambda m: digest(day, name, m.key)):
            picked.setdefault(m.subject, m)
        pool = list(picked.values())
        if len(pool) < 3:
            continue
        # A display tie is not a playable "highest". Seek another lineup instead.
        pool.sort(key=lambda m: -float(m.chance))
        top = pool[0]
        options = [
            m
            for m in pool[1:]
            if round(100 * float(m.chance)) < round(100 * float(top.chance))
        ]
        if len(options) < 2:
            continue
        options.sort(key=lambda m: digest(day, "challenger", m.key))
        lineup = [top, *options[: limit - 1]]
        keys = tuple(
            sorted((m.key for m in lineup), key=lambda k: digest(day, "order", k))
        )
        result.append(
            Format(
                name, "Which of these has the highest chance under its own terms?", keys
            )
        )
    return result


def _cross_topic(rows: Sequence[Candidate]) -> Iterator[tuple[Candidate, Candidate]]:
    """Start with one recognizable anchor per pair. Preserve the seeded order."""
    buckets: dict[tuple[int, bool], OrderedDict[str, Candidate]] = defaultdict(
        OrderedDict
    )
    for row in rows:
        point = round(100 * float(row.chance))
        if 5 <= point <= 95:
            buckets[point, row.familiar][row.key] = row

    anchors = [
        (point, row)
        for (point, familiar), group in sorted(buckets.items())
        if familiar
        for row in group.values()
    ]
    seen = set()
    # Spend the recognizable subjects across different pairs before pairing
    # them together. Finish each gap across the entire catalog before widening.
    for familiar in (False, True):
        for gap in (1, 2, 3):
            for point, anchor in anchors:
                if anchor.key not in buckets[point, True]:
                    continue
                partner = None
                for row in chain(
                    buckets[point + gap, familiar].values(),
                    buckets[point - gap, familiar].values(),
                ):
                    if anchor.topic == row.topic or anchor.subject == row.subject:
                        continue
                    if row.subject not in seen:
                        partner = row
                        break
                    if partner is None:
                        partner = row
                if partner is None:
                    continue
                del buckets[point, True][anchor.key]
                del buckets[round(100 * float(partner.chance)), familiar][partner.key]
                seen.update((anchor.subject, partner.subject))
                yield anchor, partner


def competing(
    rows: Iterable[Candidate],
    now: datetime,
    daily: Sequence[str],
    code: Sequence[str],
    *,
    limit: int = 5000,
    previous: Iterable[str] = (),
) -> tuple[dict[str, list[str]], list[Format]]:
    """Use one fresh market universe for the six rules and both pre-existing lists."""
    if limit < 1:
        raise ValueError("limit")
    blocked = set(previous)
    items = {}
    for row in rows:
        if row.key in blocked or not row.eligible(now):
            continue
        if row.key in items:
            raise ValueError("Duplicate identity")
        items[row.key] = row
    day = now.date().isoformat()
    ranks: dict[str, dict[str, float]] = {name: {} for name in SOURCES}
    for name, keys in (("daily", daily), ("code", code)):
        for j, k in enumerate(keys):
            if k in items:
                ranks[name].setdefault(k, -float(j))
    prices: dict[str, list[float]] = defaultdict(list)
    for m in items.values():
        prices[m.topic].append(float(m.chance))
    mid = {t: median(v) for t, v in prices.items() if len(v) >= 8}
    shuffled = sorted(items.values(), key=lambda x: digest(day, x.key))
    for m in shuffled:
        p = float(m.chance)
        # A price far from the topic median is a candidate for human surprise,
        # not proof of it. Avoid routine near-certainties.
        if m.topic in mid and 0.05 < p < 0.95 and abs(p - mid[m.topic]) >= 0.25:
            ranks["surprise"][m.key] = abs(p - mid[m.topic])
        if 0.03 <= p < 0.40 and _milestone(m.title):
            ranks["milestone"][m.key] = 1 - abs(0.19 - p)
        if m.person and m.familiar and UNEXPECTED.search(m.title):
            ranks["unexpected"][m.key] = 1 - abs(0.3 - p)
        if CONSEQUENCE.search(m.title):
            ranks["decisions"][m.key] = min(p, 1 - p)
        if CULTURE.search(m.title) and m.topic in {
            "entertainment",
            "movies",
            "film",
            "music",
            "culture",
            "people",
            "arts",
        }:
            ranks["culture"][m.key] = int(m.familiar) + min(p, 1 - p)
        ranks["random"][m.key] = 0
    pairings = []
    for m, other in _cross_topic(shuffled):
        keys = tuple(sorted((m.key, other.key), key=lambda k: digest(day, "side", k)))
        pairings.append(Format("cross_topic", "Which is more likely?", keys))
        score = 1 - abs(float(other.chance) - float(m.chance))
        ranks["comparisons"][m.key] = ranks["comparisons"][other.key] = score
    sets = packages(list(items.values()), day)
    for group in sets:
        for k in group.members:
            ranks["comparisons"][k] = 2
    ordered = {}
    for src, scores in ranks.items():
        # Do not let one subject or a ladder occupy an entire queue.
        ordered[src] = []
        seen = set()
        for k in sorted(scores, key=lambda k: (-scores[k], digest(day, src, k))):
            if src != "random" and items[k].subject in seen:
                continue
            seen.add(items[k].subject)
            ordered[src].append(k)
            if len(ordered[src]) == limit:
                break
    return ordered, sets + pairings


def allocate(
    queues: Mapping[str, Sequence[str]],
    history: Mapping[str, tuple[int, int]],
    slots: int,
    day: str,
) -> list[tuple[str, str]]:
    """Smoothed Great rates, one floor per source, ten percent exploration.

    Returns a private attribution key. Only the shuffled market IDs go to the inbox.
    Sparse queues yield explicit short batches, never a silently lower random floor.
    """
    if (
        set(queues) != set(SOURCES)
        or not day
        or type(slots) is not int
        or slots < 10
        or set(history) - set(SOURCES)
    ):
        raise ValueError("Incomplete draw")
    weights = {}
    for name in SOURCES:
        good, n = history.get(name, (0, 0))
        if not (type(good) is int and type(n) is int and 0 <= good <= n):
            raise ValueError("Invalid history")
        weights[name] = (good + 1) / (n + 10)
    needed = math.ceil(slots / 10)
    choices = {s: tuple(dict.fromkeys(queues[s])) for s in SOURCES}
    if any(
        not isinstance(k, str) or not k.strip() for q in choices.values() for k in q
    ):
        raise ValueError("Invalid candidate")
    if len(choices["random"]) < needed:
        raise ValueError("Insufficient random inventory")
    taken: dict[str, str] = {}

    def place(source: str, trail: set[str]) -> bool:
        # An overlap must not steal the only viable item from another queue.
        # Reroute a previous assignment only when all free choices are exhausted.
        if source in trail:
            return False
        trail.add(source)
        for key in choices[source]:
            if key not in taken:
                taken[key] = source
                return True
        for key in choices[source]:
            if place(taken[key], trail):
                taken[key] = source
                return True
        return False

    for source in sorted(SOURCES[:-1], key=lambda v: (len(choices[v]), v)):
        if not place(source, set()):
            raise ValueError("No distinct proposal from " + source)
    for _ in range(needed):
        if not place("random", set()):
            raise ValueError("Cannot fill exploration slots")
    counts = Counter(taken.values())
    pending = {s: iter(q) for s, q in choices.items()}

    def add(s: str) -> bool:
        for k in pending[s]:
            if k not in taken:
                taken[k] = s
                counts[s] += 1
                return True
        return False

    while len(taken) < slots:
        priority = sorted(SOURCES[:-1], key=lambda s: ((counts[s] + 1) / weights[s], s))
        if not any(add(s) for s in priority):
            if not add("random"):
                raise ValueError("Not enough distinct candidates")
    return sorted(taken.items(), key=lambda pair: digest(day, "blind", pair[0]))

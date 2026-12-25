"""Your Probability Radar: every number on it, worked out from one person's own picks (#16662).

Nothing in this file reads a database or asks a model. It takes plain rows and gives
plain numbers, so each rule can be tested by itself, and so the words a model writes
later can be checked against the numbers they are about.

Four things are worked out:

* **Where you beat the crowd.** Topic by topic, how often a call was right, against
  the 50% a random guess gets. Only calls where a random guess really is right half
  the time are counted: a pick between two options, and which side of 50% a slider
  guess landed on. A guess of exactly 50 takes no side and counts as half. A card
  whose own number is exactly 50 has no right side and is left out.
* **Your probability bias.** On slider cards, how far the guess sat above or below
  the world's number, by how likely the thing was.
* **Your Taste Radar.** Of the cards a person was shown in pairs, the share they
  called fun, by topic.
* **What moved** since the edition before.

A number from few picks is still shown, with its count, but it is never called a
strength, a lean or a favorite until it has enough picks behind it.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from app.utils.friends_round import PAIRS_PER_ROUND
from app.utils.guess_served_cards import bank_card_number

#: What a random guess gets on the calls counted here.
LUCK_PERCENT = 50
#: Game picks that earn the next edition.
PICKS_PER_EDITION = 10
#: Below this many picks a topic's accuracy is a count, not a claim.
MIN_TOPIC_PICKS = 5
MIN_BUCKET_PICKS = 5
#: Below this many cards a topic's taste is a count, not a claim.
MIN_TASTE_CARDS = 4
#: A lean smaller than this many points is called close, not a lean.
LEAN_POINTS = 3
#: A topic has to move at least this far between editions to be called a move.
MOVE_POINTS = 3

#: The radar's topics, in the order they are listed when nothing else orders them.
TOPICS: tuple[tuple[str, str], ...] = (
    ("sports", "Sports"),
    ("screen", "Movies, TV and music"),
    ("tech", "Space and tech"),
    ("world", "World and money"),
    ("odd", "Odd stuff"),
)
TOPIC_LABELS: dict[str, str] = dict(TOPICS)

#: Every name a game stores for a topic, and every topic a market is filed under.
#: The four Rodeo topics keep the meaning ``guess_rodeo_rules`` gives them; a test
#: reads that map and fails when the two drift apart.
_TOPIC_KEYS: dict[str, str] = {
    "sports": "sports",
    "stars": "screen",
    "screen_and_music": "screen",
    "entertainment": "screen",
    "culture": "screen",
    "music": "screen",
    "film": "screen",
    "tv": "screen",
    "movies": "screen",
    "space_and_tech": "tech",
    "tech": "tech",
    "technology": "tech",
    "science": "tech",
    "space": "tech",
    "ai": "tech",
    "world_and_money": "world",
    "politics": "world",
    "geopolitics": "world",
    "economics": "world",
    "economy": "world",
    "business": "world",
    "finance": "world",
    "markets": "world",
    "world": "world",
    "weather": "world",
    "crypto": "world",
    "odd_stuff": "odd",
}

#: Slider cards whose guess and answer are both one chance from 0 to 100.
_SLIDER_KINDS = frozenset({"chance"})
#: Tap cards with exactly two options.
_TWO_WAY_KINDS = frozenset({"side", "versus"})

BUCKETS: tuple[tuple[str, str, str, int, int], ...] = (
    ("long_shots", "Long shots", "under 25%", 0, 24),
    ("underdogs", "Underdogs", "25% to 49%", 25, 49),
    ("likely", "Likely things", "50% to 74%", 50, 74),
    ("favorites", "Favorites", "75% and up", 75, 100),
)

#: Which cards of a pair a verdict calls fun.
_FUN: dict[str, tuple[int, int]] = {
    "a_better": (1, 0),
    "b_better": (0, 1),
    "both_great": (1, 1),
    "both_dull": (0, 0),
}


def topic_key(raw: Any) -> str:
    """The radar topic a stored topic name belongs to. An unknown name is odd stuff."""
    name = re.sub(r"[^a-z0-9]+", "_", str(raw or "").strip().lower()).strip("_")
    return _TOPIC_KEYS.get(name, "odd")


def market_topic_key(
    profile_topic: Any, category: Any, *, non_sport_categories: Iterable[str]
) -> str | None:
    """The radar topic of a market, from what is stored with it. None when unknown.

    The stored profile's topic decides when there is one. Without it the category
    does: a category that is not on the list of non-sport ones is a sport.
    """
    if str(profile_topic or "").strip():
        return topic_key(profile_topic)
    filed = str(category or "").strip().lower()
    if not filed:
        return None
    if filed in {str(name).lower() for name in non_sport_categories}:
        return topic_key(filed)
    return "sports"


def _whole(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return int(round(number))


def _percent(part_doubled: int, whole: int) -> int:
    """``part_doubled / 2`` out of ``whole`` as a whole percent, halves rounded up."""
    return (100 * part_doubled + whole) // (2 * whole)


def call_credit(answer: Mapping[str, Any]) -> int | None:
    """Twice the credit of one call: 2 right, 1 for a guess of exactly 50, 0 wrong.

    None when the row is not a call a random guess gets right half the time: a card
    with more than two options, a count, a slider nobody moved, or a card whose own
    number is exactly 50.
    """
    kind = str(answer.get("card_kind") or "").strip().lower()
    if kind in _TWO_WAY_KINDS:
        right = answer.get("is_correct")
        return None if right is None else (2 if right else 0)
    if kind not in _SLIDER_KINDS or answer.get("abs_error") is None:
        return None
    guess, actual = _whole(answer.get("guess_value")), _whole(answer.get("answer_value"))
    if guess is None or actual is None or not (0 <= guess <= 100 and 0 <= actual <= 100):
        return None
    if actual == LUCK_PERCENT:
        return None
    if guess == LUCK_PERCENT:
        return 1
    return 2 if (guess > LUCK_PERCENT) == (actual > LUCK_PERCENT) else 0


def _accuracy_row(picks: int, right_doubled: int) -> dict[str, Any]:
    percent = _percent(right_doubled, picks)
    return {
        "picks": picks,
        "percent": percent,
        "vs_luck": percent - LUCK_PERCENT,
        "enough": picks >= MIN_TOPIC_PICKS,
    }


def topic_accuracy(answers: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """How often calls were right, in all and by topic, against 50% luck."""
    counted: dict[str, list[int]] = {}
    for answer in answers:
        credit = call_credit(answer)
        if credit is None:
            continue
        row = counted.setdefault(topic_key(answer.get("topic")), [0, 0])
        row[0] += 1
        row[1] += credit
    topics = [
        {"key": key, "label": TOPIC_LABELS[key], **_accuracy_row(*counted[key])}
        for key, _label in TOPICS
        if key in counted
    ]
    # Topics with enough picks first, the sharpest of them on top. Stable, so equal
    # topics keep the listed order.
    topics.sort(key=lambda row: (not row["enough"], -row["percent"], -row["picks"]))
    picks = sum(row[0] for row in counted.values())
    overall = _accuracy_row(picks, sum(row[1] for row in counted.values())) if picks else None
    return {"overall": overall, "topics": topics}


def bucket_bias(answers: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """On slider cards, the average of guess minus the world's number, by bucket."""
    sums: dict[str, list[int]] = {}
    for answer in answers:
        if str(answer.get("card_kind") or "").strip().lower() not in _SLIDER_KINDS:
            continue
        if answer.get("abs_error") is None:
            continue
        guess, actual = _whole(answer.get("guess_value")), _whole(answer.get("answer_value"))
        if guess is None or actual is None or not (0 <= guess <= 100 and 0 <= actual <= 100):
            continue
        key = next(k for k, _l, _r, low, high in BUCKETS if low <= actual <= high)
        row = sums.setdefault(key, [0, 0])
        row[0] += 1
        row[1] += guess - actual
    buckets = []
    for key, label, span, _low, _high in BUCKETS:
        if key not in sums:
            continue
        picks, total = sums[key]
        # Whole points, halves away from zero.
        points = (2 * abs(total) + picks) // (2 * picks) * (1 if total >= 0 else -1)
        lean = "close"
        if points >= LEAN_POINTS:
            lean = "high"
        elif points <= -LEAN_POINTS:
            lean = "low"
        buckets.append(
            {
                "key": key,
                "label": label,
                "range": span,
                "picks": picks,
                "points": points,
                "lean": lean,
                "enough": picks >= MIN_BUCKET_PICKS,
            }
        )
    return buckets


def taste_radar(picks: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Of the cards shown in pairs, the share called fun, in all and by topic.

    Each pick carries its ``verdict`` and the topic of each card (``topic_a``,
    ``topic_b``), or None for a card whose topic is not known. Such a card still
    counts in the total.
    """
    by_topic: dict[str, list[int]] = {}
    cards = fun = pairs = 0
    for pick in picks:
        points = _FUN.get(str(pick.get("verdict") or ""))
        if points is None:
            continue
        pairs += 1
        for side, called_fun in zip(("topic_a", "topic_b"), points, strict=True):
            cards += 1
            fun += called_fun
            key = pick.get(side)
            if key in TOPIC_LABELS:
                row = by_topic.setdefault(str(key), [0, 0])
                row[0] += 1
                row[1] += called_fun
    topics = [
        {
            "key": key,
            "label": TOPIC_LABELS[key],
            "cards": by_topic[key][0],
            "fun": by_topic[key][1],
            "percent": _percent(2 * by_topic[key][1], by_topic[key][0]),
            "enough": by_topic[key][0] >= MIN_TASTE_CARDS,
        }
        for key, _label in TOPICS
        if key in by_topic
    ]
    topics.sort(key=lambda row: (not row["enough"], -row["percent"], -row["cards"]))
    return {
        "pairs": pairs,
        "cards": cards,
        "percent": _percent(2 * fun, cards) if cards else None,
        "topics": topics,
    }


# ── Editions: when one is earned, and how far along the next one is ─────────

COUNT_KEYS = ("game_rounds", "daily_rounds", "game_picks", "graded_pairs")


def clean_counts(counts: Mapping[str, Any] | None) -> dict[str, int]:
    return {key: max(0, _whole((counts or {}).get(key)) or 0) for key in COUNT_KEYS}


def progress(
    counts: Mapping[str, Any],
    last: Mapping[str, Any] | None,
    *,
    editions: int,
    can_grade: bool,
    daily_played_today: bool,
) -> dict[str, Any]:
    """How far the next edition is, and what earns it, in numbers and plain words.

    ``last`` is what the counts stood at when the newest edition was made, or None
    before the first. The first edition is earned by one finished game round, or one
    round of pairs. Each later one by six more pairs, ten more game picks, or one
    more Daily.
    """
    now, then = clean_counts(counts), clean_counts(last)
    number = max(0, int(editions)) + 1
    first = last is None or editions <= 0
    if first:
        pairs_done, picks_done = now["graded_pairs"], 0
        earned = now["game_rounds"] >= 1 or pairs_done >= PAIRS_PER_ROUND
    else:
        pairs_done = max(0, now["graded_pairs"] - then["graded_pairs"])
        picks_done = max(0, now["game_picks"] - then["game_picks"])
        earned = (
            pairs_done >= PAIRS_PER_ROUND
            or picks_done >= PICKS_PER_EDITION
            or now["daily_rounds"] > then["daily_rounds"]
        )
    pairs_left = max(0, PAIRS_PER_ROUND - pairs_done)
    picks_left = max(0, PICKS_PER_EDITION - picks_done)
    if earned:
        percent = 100
    else:
        shares = [_percent(2 * pairs_done, PAIRS_PER_ROUND) if can_grade else 0]
        if not first:
            shares.append(_percent(2 * picks_done, PICKS_PER_EDITION))
        # Never 100 while something is still to do.
        percent = min(99, max(shares))

    steps: list[dict[str, Any]] = []
    if not earned:
        if can_grade:
            steps.append(
                {
                    "kind": "grade",
                    "left": pairs_left,
                    "words": f"grade {pairs_left} more {_plural(pairs_left, 'pair')}",
                    "href": "/grade",
                }
            )
        if not daily_played_today:
            steps.append(
                {"kind": "daily", "left": 1, "words": "finish today's Daily", "href": "/guess"}
            )
        elif first:
            steps.append(
                {
                    "kind": "game",
                    "left": 1,
                    "words": "finish a Showdown or a Rodeo run",
                    "href": "/guess/rodeo",
                }
            )
        else:
            steps.append(
                {
                    "kind": "game",
                    "left": picks_left,
                    "words": (
                        f"make {picks_left} more game {_plural(picks_left, 'pick')} "
                        "in the Rodeo or a Showdown"
                    ),
                    "href": "/guess/rodeo",
                }
            )
    return {
        "edition": number,
        "earned": earned,
        "percent": percent,
        "pairs_done": min(pairs_done, PAIRS_PER_ROUND),
        "pairs_needed": PAIRS_PER_ROUND,
        "picks_done": min(picks_done, PICKS_PER_EDITION),
        "picks_needed": PICKS_PER_EDITION,
        "steps": steps,
        "line": progress_line(number, percent, earned, steps, first=first),
    }


def _plural(count: int, word: str) -> str:
    return word if count == 1 else f"{word}s"


def progress_line(
    number: int, percent: int, earned: bool, steps: Sequence[Mapping[str, Any]], *, first: bool
) -> str:
    """The one sentence under the bar. The same words on every page that shows it."""
    if earned:
        return f"Edition {number} is ready."
    ways = [str(step["words"]) for step in steps]
    todo = " or ".join(ways)
    todo = todo[:1].upper() + todo[1:]
    goal = "to unlock your scout report" if first else "to refresh your scout report"
    return f"Edition {number} is {percent}% unlocked. {todo} {goal}."


# ── One edition's summary, what moved since the last one, and its words ─────


def build_summary(
    answers: Sequence[Mapping[str, Any]],
    picks: Sequence[Mapping[str, Any]],
    counts: Mapping[str, Any],
) -> dict[str, Any]:
    """Every number of one edition. This, and nothing else, is what a model is shown."""
    return {
        "counts": clean_counts(counts),
        "accuracy": topic_accuracy(answers),
        "bias": bucket_bias(answers),
        "taste": taste_radar(picks),
    }


def edition_delta(
    before: Mapping[str, Any] | None, now: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """What moved since the edition before, for topics with enough picks in both."""
    if not before:
        return []
    moves: list[dict[str, Any]] = []
    for kind, section, unit in (("accuracy", "accuracy", "picks"), ("taste", "taste", "cards")):
        old = {
            row["key"]: row
            for row in (before.get(section) or {}).get("topics") or ()
            if row.get("enough")
        }
        for row in (now.get(section) or {}).get("topics") or ():
            was = old.get(row["key"])
            if not row.get("enough") or was is None:
                continue
            change = int(row["percent"]) - int(was["percent"])
            moves.append(
                {
                    "kind": kind,
                    "key": row["key"],
                    "label": row["label"],
                    "from": int(was["percent"]),
                    "to": int(row["percent"]),
                    "change": change,
                    "moved": abs(change) >= MOVE_POINTS,
                    unit: int(row[unit]),
                }
            )
    moves.sort(key=lambda move: (not move["moved"], -abs(move["change"])))
    return moves


def _signed(points: int) -> str:
    return f"+{points}" if points > 0 else f"{points}"


def headline_facts(summary: Mapping[str, Any]) -> dict[str, Any]:
    """The one row of each section worth saying out loud, or None for that section."""
    accuracy = [r for r in summary["accuracy"]["topics"] if r["enough"]]
    bias = [r for r in summary["bias"] if r["enough"] and r["lean"] != "close"]
    taste = [r for r in summary["taste"]["topics"] if r["enough"]]
    return {
        "sharpest": accuracy[0] if accuracy else None,
        "weakest": accuracy[-1] if len(accuracy) > 1 else None,
        "lean": max(bias, key=lambda r: abs(r["points"])) if bias else None,
        "favorite": taste[0] if taste else None,
        "least": taste[-1] if len(taste) > 1 else None,
    }


def delta_line(number: int, moves: Sequence[Mapping[str, Any]]) -> str | None:
    """"Since Edition 1: Sports moved +9 points." None when there is nothing to say."""
    accuracy = [m for m in moves if m["kind"] == "accuracy"]
    taste = [m for m in moves if m["kind"] == "taste"]
    said: list[str] = []
    for group, noun in ((accuracy, "accuracy"), (taste, "taste")):
        moved = [m for m in group if m["moved"]]
        if moved:
            top = moved[0]
            said.append(
                f"your {top['label']} {noun} moved {_signed(top['change'])} points "
                f"({top['from']}% to {top['to']}%)"
            )
        elif group:
            said.append(f"your {group[0]['label']} {noun} held at {group[0]['to']}%")
    if not said:
        return None
    return f"Since Edition {number - 1}: " + "; ".join(said) + "."


def fallback_scout_report(summary: Mapping[str, Any], *, number: int) -> str:
    """Two or three plain sentences from the numbers alone. Never empty.

    This is what a person reads when no model wrote the report, so it has to stand
    by itself.
    """
    facts = headline_facts(summary)
    said: list[str] = []
    sharpest, overall = facts["sharpest"], summary["accuracy"]["overall"]
    if sharpest is not None:
        said.append(
            f"Your sharpest topic is {sharpest['label']}: {sharpest['percent']}% of "
            f"{sharpest['picks']} calls right, {_signed(sharpest['vs_luck'])} points "
            "against pure luck."
        )
    elif overall is not None:
        said.append(
            f"So far you have called {overall['percent']}% of {overall['picks']} "
            f"{_plural(overall['picks'], 'pick')} right, where pure luck gets "
            f"{LUCK_PERCENT}%."
        )
    lean = facts["lean"]
    if lean is not None:
        side = "above" if lean["lean"] == "high" else "below"
        said.append(
            f"On {lean['label'].lower()} ({lean['range']}) you guess "
            f"{abs(lean['points'])} points {side} the world's number."
        )
    favorite = facts["favorite"]
    if favorite is not None:
        said.append(
            f"You are {favorite['percent']}% likely to call a {favorite['label']} "
            f"card fun, from {favorite['cards']} cards."
        )
    elif summary["taste"]["cards"]:
        said.append(
            f"You called {summary['taste']['percent']}% of "
            f"{summary['taste']['cards']} cards fun."
        )
    if not said:
        said.append(f"Edition {number} is open. It fills in as you play and grade.")
    if len(said) == 1:
        said.append("More picks will sharpen every number here.")
    return " ".join(said[:3])


# ── The words a model may add, and the check they must pass ─────────────────

SCOUT_MAX_CHARS = 400
#: What the model is asked to stay under, with room to spare before the cut above.
SCOUT_ASK_CHARS = 300
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_SENTENCE_END = re.compile(r"[.!?](?:\s|$)")
#: Words this product never uses about a chance.
_REFUSED_WORDS = re.compile(
    r"\b(bet|bets|betting|bettor|wager|wagers|gambl\w*|odds|payout|parlay|moneyline|"
    r"stake|stakes|sportsbook|bookie|profit|invest\w*)\b",
    re.I,
)


def summary_numbers(summary: Mapping[str, Any], *, number: int) -> set[str]:
    """Every number a report may contain: the ones on the card, and nothing else."""
    allowed = {str(number), str(number - 1), str(LUCK_PERCENT)}

    def walk(value: Any) -> None:
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, int):
            allowed.add(str(abs(value)))
        elif isinstance(value, str):
            allowed.update(_NUMBER.findall(value))
        elif isinstance(value, Mapping):
            for item in value.values():
                walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)

    walk(summary)
    return allowed


def scout_prompt(summary: Mapping[str, Any], *, number: int) -> list[dict[str, str]]:
    """The request to a model. It is shown the summary and nothing about the person."""
    facts = {
        "edition": number,
        "accuracy_vs_50_percent_luck": summary["accuracy"],
        "guess_minus_world_number_by_bucket": summary["bias"],
        "share_of_cards_called_fun": summary["taste"],
        "moved_since_last_edition": summary.get("delta") or [],
    }
    rules = (
        "You write the scout report on a person's Probability Radar inside Bain Luck, "
        "an app that shows what the world thinks will happen as one clear percentage. "
        "Write 2 or 3 short sentences to the person as 'you', under "
        f"{SCOUT_ASK_CHARS} characters in all. Warm, dry, plain words. "
        "Use ONLY the numbers in the JSON, exactly as written; never work out, round "
        "or invent a number. Only call a topic a strength, a lean or a favorite when "
        "its row says \"enough\": true. Say 'chance' or 'probability'. Never use "
        "betting words, never give advice, no lists, no emoji, no exclamation marks."
    )
    return [
        {"role": "system", "content": rules},
        {"role": "user", "content": json.dumps(facts, sort_keys=True)},
    ]


def clean_scout_text(text: Any, summary: Mapping[str, Any], *, number: int) -> str | None:
    """A model's report, or None when it breaks a rule and the plain one is used.

    Refused: nothing or too much, fewer than two or more than three sentences, a
    betting word, or any number that is not on the card.
    """
    cleaned = " ".join(str(text or "").split()).strip().strip('"').strip()
    if not cleaned or len(cleaned) > SCOUT_MAX_CHARS:
        return None
    if "\u2014" in cleaned or "!" in cleaned or _REFUSED_WORDS.search(cleaned):
        return None
    sentences = len(_SENTENCE_END.findall(cleaned))
    if not 2 <= sentences <= 3 or cleaned[-1] not in ".?":
        return None
    allowed = summary_numbers(summary, number=number)
    if any(found not in allowed for found in _NUMBER.findall(cleaned)):
        return None
    return cleaned


# ── Three live markets in a person's wheelhouse ─────────────────────────────

WHEELHOUSE = 3


def wheelhouse_topics(summary: Mapping[str, Any]) -> list[str]:
    """Topics to look in, best first: sharpest calls, then what they call fun."""
    order: list[str] = []
    rows = [r for r in summary["accuracy"]["topics"] if r["enough"]]
    rows += [r for r in summary["taste"]["topics"] if r["enough"]]
    rows += list(summary["accuracy"]["topics"]) + list(summary["taste"]["topics"])
    for row in rows:
        if row["key"] not in order:
            order.append(row["key"])
    return order


#: One thing a saved answer was about: ("card", n) for a Rodeo-bank card, whose
#: market has to be looked up, or ("market", n) for a market named outright.
PlayedRef = tuple[str, int]


def played_refs(answers: Iterable[Mapping[str, Any]]) -> list[PlayedRef]:
    """What these saved answers were about, newest first, each named once.

    A Rodeo or Showdown answer is saved under its card id ("srv-4501"). Until #16675
    the website also put that card number in the answer's market field, and rows
    saved then still hold it. A card number is a row of the card bank, NOT a market:
    the market is whatever that card points to, and the two numbers are unrelated.
    Reading it as a market would let a market the person has just played be offered
    back to them, and would hide an unrelated market that happens to share the
    number. Since #16675 the save writes the real market there, but a reader cannot
    tell an old row from a new one, so a bank card is always returned as a card and
    looked up; only an answer that is not a bank card names its market directly.
    """
    refs: list[PlayedRef] = []
    for answer in answers:
        card = bank_card_number(answer.get("card_id"))
        if card is not None:
            refs.append(("card", card))
            continue
        market = _whole(answer.get("market_id"))
        if market is not None and market > 0:
            refs.append(("market", market))
    return list(dict.fromkeys(refs))


def played_markets(
    refs: Iterable[PlayedRef], market_of_card: Mapping[int, int | None]
) -> list[int]:
    """The markets behind ``refs``, in the same order, each once.

    A card that is not in ``market_of_card`` (it was removed, or it is about a game
    and not a market) names no market. Its number is never used in a market's place.
    """
    markets: list[int] = []
    for kind, number in refs:
        market = market_of_card.get(number) if kind == "card" else number
        if market is not None:
            markets.append(int(market))
    return list(dict.fromkeys(markets))


def pick_wheelhouse(
    cards: Sequence[Mapping[str, Any]],
    topics: Sequence[str],
    *,
    seen: Iterable[int] = (),
    limit: int = WHEELHOUSE,
) -> list[dict[str, Any]]:
    """Up to ``limit`` cards for these topics, one topic after another.

    ``cards`` are live cards in the order the site would rank them, each with its
    ``market_id``, ``topic``, ``title``, ``answer`` and ``percent``. A market the
    person has already played is passed over.
    """
    if not topics:
        return []
    skipped = {int(market_id) for market_id in seen}
    by_topic: dict[str, list[Mapping[str, Any]]] = {key: [] for key in topics}
    for card in cards:
        if card.get("topic") in by_topic and int(card["market_id"]) not in skipped:
            by_topic[str(card["topic"])].append(card)
    chosen: list[dict[str, Any]] = []
    depth = 0
    while len(chosen) < limit and any(len(rows) > depth for rows in by_topic.values()):
        for key in topics:
            if len(chosen) < limit and len(by_topic[key]) > depth:
                card = by_topic[key][depth]
                chosen.append(
                    {
                        "market_id": int(card["market_id"]),
                        "title": str(card["title"]),
                        "answer": card.get("answer"),
                        "percent": int(card["percent"]),
                        "topic": key,
                        "topic_label": TOPIC_LABELS[key],
                        "href": f"/futures/{int(card['market_id'])}",
                    }
                )
        depth += 1
    return chosen

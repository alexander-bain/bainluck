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

The words are for somebody who has never seen the card. It leads with one sentence,
``takeaway``, and measures it against a coin flip. "Tied", "still", "best" and "most" are
said only when the numbers on the card bear them out; a small gap is called close.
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
#: A gap from a coin flip smaller than this is about even, not a lead.
AHEAD_POINTS = 3
#: At this share of cards called fun, or its mirror, somebody is easy or hard to please.
EASY_TO_PLEASE_PERCENT = 60

#: The radar's topics, in the order they are listed when nothing else orders them.
TOPICS: tuple[tuple[str, str], ...] = (
    ("sports", "Sports"),
    ("screen", "Movies, TV and music"),
    ("tech", "Space and tech"),
    ("world", "World and money"),
    ("odd", "Odd stuff"),
)
TOPIC_LABELS: dict[str, str] = dict(TOPICS)
#: The same topics inside a sentence: "You're best at movies, TV and music."
_SPOKEN_TOPICS: dict[str, str] = {
    "sports": "sports",
    "screen": "movies, TV and music",
    "tech": "space and tech",
    "world": "world news and money",
    "odd": "odd stuff",
}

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
        if not daily_played_today:
            play = {
                "kind": "daily",
                "left": 1,
                "button": "Play today's Daily",
                "href": "/guess",
            }
        else:
            play = {
                "kind": "game",
                "left": 1 if first else picks_left,
                "button": "Play the Rodeo",
                "href": "/guess/rodeo",
            }
        steps.append(play)
        if can_grade:
            grade = {
                "kind": "grade",
                "left": pairs_left,
                "button": (
                    f"Grade {pairs_left} {'more ' if pairs_done else ''}"
                    f"{_plural(pairs_left, 'pair')}"
                ),
                "href": "/grade",
            }
            # The one to do next is the way that is furthest along, so the bar, what is
            # left and the button are about the same thing. With neither ahead it is the
            # Daily, and the pairs once the Daily is played.
            pairs_share = _percent(2 * pairs_done, PAIRS_PER_ROUND)
            picks_share = 0 if first else _percent(2 * picks_done, PICKS_PER_EDITION)
            level = pairs_share == picks_share and daily_played_today
            steps.insert(0 if pairs_share > picks_share or level else 1, grade)
    return {
        "edition": number,
        "earned": earned,
        "percent": percent,
        "pairs_done": min(pairs_done, PAIRS_PER_ROUND),
        "pairs_needed": PAIRS_PER_ROUND,
        "picks_done": min(picks_done, PICKS_PER_EDITION),
        "picks_needed": PICKS_PER_EDITION,
        "steps": steps,
        "count": _to_go(steps, first=first, picks_left=picks_left),
        "line": progress_line(number, steps, first=first),
    }


def _plural(count: int, word: str) -> str:
    if count == 1:
        return word
    return f"{word}es" if word.endswith("s") else f"{word}s"


def _to_go(steps: Sequence[Mapping[str, Any]], *, first: bool, picks_left: int) -> str:
    """What is left on the bar, by the way that leads: "2 pairs to go"."""
    if not steps:
        return "Ready"
    if steps[0]["kind"] == "grade":
        left, word = int(steps[0]["left"]), "pair"
    else:
        left, word = (1, "game") if first else (picks_left, "guess")
    return f"{left} {_plural(left, word)} to go"


def progress_line(number: int, steps: Sequence[Mapping[str, Any]], *, first: bool) -> str:
    """The rule behind the bar, in plain words. The same on every page that shows it."""
    if not steps:
        return f"Edition {number} is ready. Open this page again to see it."
    pairs = steps[0]["kind"] == "grade"
    if first:
        todo = f"Grade {PAIRS_PER_ROUND} pairs" if pairs else "Finish one game"
        return f"{todo} to get it."
    if pairs:
        return f"You get fresh numbers every {PAIRS_PER_ROUND} pairs."
    enough = " Today's Daily is enough." if steps[0]["kind"] == "daily" else ""
    return f"You get fresh numbers every {PICKS_PER_EDITION} guesses.{enough}"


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
    """"Since Edition 1, you went from 39% to 48% right on sports." None with nothing to say."""
    said: list[str] = []
    for kind in ("accuracy", "taste"):
        # ``moves`` is sorted: what moved comes first, the biggest move on top.
        top = next((m for m in moves if m["kind"] == kind), None)
        if top is None:
            continue
        topic, was, now = _SPOKEN_TOPICS[top["key"]], top["from"], top["to"]
        if kind == "accuracy":
            moved = f"you went from {was}% to {now}% right on {topic}"
            close = f"you are about the same on {topic}: {was}% right then, {now}% now"
            same = f"you are still {now}% right on {topic}"
        else:
            moved = f"you went from liking {was}% of {topic} cards to {now}%"
            close = f"you like {topic} cards about as much as before: {was}% then, {now}% now"
            same = f"you still like {now}% of {topic} cards"
        said.append(moved if top["moved"] else same if was == now else close)
    if not said:
        return None
    return " ".join(
        [f"Since Edition {number - 1}, {said[0]}."]
        + [f"{more[:1].upper()}{more[1:]}." for more in said[1:]]
    )


def _bar(label: str, percent: int | None, word: str) -> dict[str, Any]:
    return {"label": label, "percent": percent, "word": word}


def takeaway(summary: Mapping[str, Any]) -> dict[str, Any]:
    """The first thing an edition says: one short sentence, and the bars that show it.

    Good news leads. A topic this person beats a coin flip on comes first, even when
    they trail it overall. Nothing is called good that is not ahead of a coin flip, or
    that has too few guesses behind it.
    """
    accuracy, taste = summary["accuracy"], summary["taste"]
    overall = accuracy["overall"]
    coin = _bar("A coin flip", LUCK_PERCENT, "right")
    proven = [row for row in accuracy["topics"] if row["enough"]]
    if proven and proven[0]["vs_luck"] >= AHEAD_POINTS:
        best = proven[0]
        how = "best" if len(proven) > 1 and best["percent"] > proven[1]["percent"] else "good"
        return {
            "title": f"You're {how} at {_SPOKEN_TOPICS[best['key']]}.",
            "bars": [_bar("You", best["percent"], "right"), coin],
            "basis": f"From {best['picks']} guesses on {_SPOKEN_TOPICS[best['key']]}.",
        }
    if overall is not None and overall["enough"]:
        if overall["vs_luck"] >= AHEAD_POINTS:
            title = "You're beating a coin flip."
        elif overall["vs_luck"] <= -AHEAD_POINTS:
            title = "A coin flip is ahead, for now."
        elif overall["vs_luck"]:
            title = "You're about even with a coin flip."
        else:
            title = "You and a coin flip are tied."
        # No topic is named: say why, when it is only for want of guesses.
        basis = f"From {overall['picks']} guesses."
        if not proven:
            basis += f" It takes {MIN_TOPIC_PICKS} on one topic to see what you're good at."
        return {
            "title": title,
            "bars": [_bar("You", overall["percent"], "right"), coin],
            "basis": basis,
        }
    liked = [row for row in taste["topics"] if row["enough"]]
    if (
        len(liked) > 1
        and liked[0]["percent"] > liked[1]["percent"]
        and liked[0]["percent"] - taste["percent"] >= AHEAD_POINTS
    ):
        top = liked[0]
        return {
            "title": f"You like {_SPOKEN_TOPICS[top['key']]} most.",
            "bars": [
                _bar(top["label"], top["percent"], "fun"),
                _bar("All your cards", taste["percent"], "fun"),
            ],
            "basis": f"From {taste['cards']} cards you judged.",
        }
    if taste["cards"] >= MIN_TASTE_CARDS:
        title = "You like about half of what you see."
        if taste["percent"] >= EASY_TO_PLEASE_PERCENT:
            title = "You're easy to please."
        elif taste["percent"] <= 100 - EASY_TO_PLEASE_PERCENT:
            title = "You're hard to please."
        return {
            "title": title,
            "bars": [_bar("Your cards", taste["percent"], "fun")],
            "basis": f"From {taste['cards']} cards you judged.",
        }
    picks = overall["picks"] if overall is not None else 0
    return {
        "title": "You're just getting started.",
        "bars": [_bar("You", overall["percent"] if overall else None, "right"), coin],
        "basis": f"From {picks} {_plural(picks, 'guess')} so far." if picks else "",
    }


def fallback_scout_report(summary: Mapping[str, Any], *, number: int) -> str:
    """Two or three plain sentences from the numbers alone. Never empty.

    It stands in when no model wrote a report, and a page opened before the takeaway led
    the card shows it alone, so it opens with the takeaway.
    """
    facts, lead = headline_facts(summary), takeaway(summary)
    said = [lead["title"]]
    you, overall = lead["bars"][0], summary["accuracy"]["overall"]
    if you["percent"] is None:
        said.append(f"Edition {number} fills in as you play.")
    elif you["word"] == "fun":
        said.append(f"You called {you['percent']}% of {_cards_named(you, facts)} fun.")
    elif overall is not None and not overall["enough"]:
        said.append(
            f"You got {you['percent']}% right so far, and a coin flip gets {LUCK_PERCENT}%."
        )
    else:
        said.append(f"You get {you['percent']}% right, and a coin flip gets {LUCK_PERCENT}%.")
    lean, favorite = facts["lean"], facts["favorite"]
    if lean is not None:
        side = "high" if lean["lean"] == "high" else "low"
        said.append(
            f"On {lean['label'].lower()} ({lean['range']}) you guess "
            f"{abs(lean['points'])} points too {side}."
        )
    elif favorite is not None and you["word"] != "fun":
        said.append(
            f"You called {favorite['percent']}% of {_SPOKEN_TOPICS[favorite['key']]} cards fun."
        )
    return " ".join(said)


def _cards_named(bar: Mapping[str, Any], facts: Mapping[str, Any]) -> str:
    favorite = facts["favorite"]
    if favorite is not None and favorite["label"] == bar["label"]:
        return f"{_SPOKEN_TOPICS[favorite['key']]} cards"
    return "your cards"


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
        "You write a short note for a person's Probability Radar inside Bain Luck, "
        "an app that shows what the world thinks will happen as one clear percentage. "
        "The note says what they are good at guessing. "
        "Write 2 or 3 short sentences to the person as 'you', under "
        f"{SCOUT_ASK_CHARS} characters in all. Warm, dry, plain words a "
        "twelve-year-old knows. Say how often they are right next to a coin flip, "
        f"which is right {LUCK_PERCENT}% of the time. "
        "Use ONLY the numbers in the JSON, exactly as written; never work out, round "
        "or invent a number. Only call a topic a strength, a lean or a favorite when "
        "its row says \"enough\": true. Only say 'still', 'tied' or 'the same' of two "
        "numbers that are equal. Say 'chance' or 'probability'. Never use "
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

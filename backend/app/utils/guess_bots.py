"""How the AI bots play the Daily: what they are shown, and what counts as a game (#15273).

A bot gets the words a player sees before answering, all fifteen cards at once, and no answer, no
percent behind an option and no tool to look anything up with. Its game counts only when all fifteen
answers are ones a player could have given. Its one-line reasons are shown to readers, so a line in
betting words, or with a link in it, is left out and the answer stands.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
import re
from typing import Any, Optional

from app.services.llm_models import ASTRA_MODEL, GEMINI_MODEL, STRONGEST_MODEL
from app.utils.guess_daily import is_valid_guess, max_guess, points_for

CARDS = 15
MAX_REASON_CHARS = 160

SNAPSHOT_PREFIX = "guess-bots:"
SCHEMA_VERSION = "1"


@dataclass(frozen=True)
class Bot:
    key: str
    name: str
    model: str
    #: The server setting that holds its key. Only the name is ever logged.
    key_env: str


#: In the order they play and are shown.
BOTS: tuple[Bot, ...] = (
    Bot("fable", "Fable", STRONGEST_MODEL, "ANTHROPIC_API_KEY_SCOUT"),
    Bot("astra", "Astra", ASTRA_MODEL, "OPENAI_API_KEY"),
    Bot("gemini", "Gemini", GEMINI_MODEL, "GEMINI_API_KEY"),
)

SYSTEM = (
    "You are one of the players in a daily guessing game. Each card is about something that has not "
    "happened yet, and a live public forecast puts a chance on it. You score by guessing what that "
    "forecast says today, not by saying what you hope for. You cannot look anything up: use what you "
    "already know.\n"
    "For each card also give the reason for your answer in one plain sentence of at most 15 words, "
    "the way you would say it to a friend. Never mention betting, odds, markets or bookmakers, and "
    "put no link in it.\n"
    "Answer every card. Return only JSON, in this shape:\n"
    '{"answers": [{"card": 1, "answer": 0, "why": "..."}]}'
)

_LINK_RE = re.compile(r"https?:|www\.|\S+@\S+", re.IGNORECASE)

#: Any word of betting, solicitation or not ("a safe bet" goes too): the game is not one, and a bot's
#: line is shown as it came. This adds to the reader-language check the card writer uses.
_BETTING_RE = re.compile(
    r"\b(?:bets?|bett(?:ing|ors?)|wager\w*|gambl\w*|odds|parlays?|punt(?:s|ers?|ing)?|book(?:ie|maker)s?|"
    r"sports?\s?books?|casinos?|lotter(?:y|ies)|jackpots?|payouts?|money\s?lines?|point spreads?|over/under|stak(?:e|es|ed|ing)|"
    r"(?:put|lay|risk|place)\s+(?:(?:your|some|my|real|the)\s+)*(?:money|cash|dollars?|bucks|\$))\b",
    re.IGNORECASE,
)


def snapshot_identity(day_iso: str) -> str:
    return f"{SNAPSHOT_PREFIX}{day_iso}"


def _asked(card: Mapping[str, Any]) -> str:
    """How a card is answered, in the numbers the game itself uses."""
    kind = card.get("kind")
    if kind == "side":
        return "Is the chance above or below 50%? Answer 1 for above, 0 for below."
    if kind == "four":
        choices = ", ".join(f"{i} = {n}%" for i, n in enumerate(card["options"]))
        return f"Which of these is the chance? {choices}"
    if kind in {"versus", "leader"}:
        choices = ", ".join(f"{i} = {opt['label']}" for i, opt in enumerate(card["options"]))
        return f"Which has the highest chance? {choices}"
    if kind == "chance":
        return "What is the chance? Answer a whole number from 0 to 100."
    raise ValueError(f"No bot question for card kind {kind!r}")


def pack_cards(pack: Any) -> Optional[list[Mapping[str, Any]]]:
    cards = pack.get("cards") if isinstance(pack, Mapping) else None
    if not isinstance(cards, list) or len(cards) != CARDS:
        return None
    return cards


def build_messages(cards: Sequence[Mapping[str, Any]], day_iso: str) -> list[dict[str, str]]:
    lines = [f"Today is {day_iso}. The {len(cards)} cards:"]
    for n, card in enumerate(cards, start=1):
        words = [str(card["prompt"])]
        if card.get("sub"):
            words.append(str(card["sub"]))
        given = card.get("given")
        if isinstance(given, Mapping) and given.get("text"):
            words.append(str(given["text"]))
        lines.append(f"{n}. {' / '.join(words)}\n   {_asked(card)}")
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "\n".join(lines)},
    ]


def cards_fingerprint(cards: Sequence[Mapping[str, Any]]) -> str:
    """The same for the same questions. A day whose cards change is played again."""
    seen = [[c.get("id"), c.get("kind"), c.get("prompt"), max_guess(c)] for c in cards]
    return hashlib.sha256(json.dumps(seen, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def clean_reason(raw: Any) -> str:
    from app.utils.guess_daily_writer import has_banned_reader_language

    line = " ".join(raw.split()) if isinstance(raw, str) else ""
    if len(line) > MAX_REASON_CHARS or _LINK_RE.search(line) or _BETTING_RE.search(line) or has_banned_reader_language(line):
        return ""
    return line


def read_game(cards: Sequence[Mapping[str, Any]], text: str) -> Optional[dict[str, list[Any]]]:
    """The fifteen answers and their reasons, or None unless every answer is one a player could give."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        rows = json.loads(text[start : end + 1])["answers"]
        by_card = {row["card"]: row for row in rows}
    except (ValueError, KeyError, TypeError):
        return None
    if len(rows) != len(cards) or set(by_card) != set(range(1, len(cards) + 1)):
        return None
    answers = [by_card[n].get("answer") for n in range(1, len(cards) + 1)]
    if not all(is_valid_guess(card, answer) for card, answer in zip(cards, answers)):
        return None
    reasons = [clean_reason(by_card[n].get("why")) for n in range(1, len(cards) + 1)]
    return {"answers": answers, "reasons": reasons}


def games_for(payload: Any, cards: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, list[Any]]]:
    """The stored games that were played on these very cards, by bot."""
    if not isinstance(payload, Mapping) or payload.get("cards") != cards_fingerprint(cards):
        return {}
    stored = payload.get("games")
    if not isinstance(stored, Mapping):
        return {}
    games: dict[str, dict[str, list[Any]]] = {}
    for bot in BOTS:
        game = stored.get(bot.key)
        answers = game.get("answers") if isinstance(game, Mapping) else None
        reasons = game.get("reasons") if isinstance(game, Mapping) else None
        if (
            isinstance(answers, list)
            and isinstance(reasons, list)
            and len(answers) == len(reasons) == len(cards)
            and all(is_valid_guess(card, answer) for card, answer in zip(cards, answers))
        ):
            games[bot.key] = {"answers": answers, "reasons": [str(r) for r in reasons]}
    return games


def best_score(payload: Any, pack: Any) -> Optional[int]:
    """The highest score a bot had on that day's cards, or None on a day none played."""
    cards = pack_cards(pack)
    if cards is None:
        return None
    return max(
        (
            sum(points_for(card, answer) for card, answer in zip(cards, game["answers"]))
            for game in games_for(payload, cards).values()
        ),
        default=None,
    )


def record_against(days: Iterable[tuple[int, Any, Any]]) -> Optional[dict[str, int]]:
    """On how many days a player beat every bot, from each day's score, stored bot games and pack.

    Only a higher score beats a bot, as in the results. A day without bots doesn't count.
    """
    beaten = [score > best for score, payload, pack in days if (best := best_score(payload, pack)) is not None]
    return {"beat_days": sum(beaten), "total_days": len(beaten)} if beaten else None


def _usd(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def asked_for(payload: Any, cards: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    """Who was asked to play these very cards, and what each may have cost. None of them is asked again."""
    if not isinstance(payload, Mapping) or payload.get("cards") != cards_fingerprint(cards):
        return {}
    asked = payload.get("asked")
    return {str(k): _usd(v) for k, v in asked.items()} if isinstance(asked, Mapping) else {}


def spent_in(payload: Any) -> float:
    """What the night may have cost so far, games on cards that were later changed included."""
    if not isinstance(payload, Mapping):
        return 0.0
    asked = payload.get("asked")
    return _usd(payload.get("earlier_usd")) + sum(_usd(v) for v in (asked.values() if isinstance(asked, Mapping) else ()))

"""Blind preference between two sets on their shared single-market cards."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from random import Random
from typing import Any

from app.utils.guess_card_quality import JudgeClient
from app.utils.guess_daily_writer import _referenced_market_ids

PROMPT_PATH = Path(__file__).with_name("guess_cards") / "head_to_head_prompt.txt"
VISIBLE_FIELDS = ("kind", "prompt", "short", "context", "sub")


@dataclass(frozen=True)
class HeadToHeadScore:
    wins: int
    losses: int
    ties: int
    unjudged_markets: tuple[int, ...]

    @property
    def percent(self) -> float | None:
        total = self.wins + self.losses + self.ties
        return 100 * (self.wins + self.ties / 2) / total if total else None


def _cards_by_market(
    cards: Iterable[Mapping[str, Any]],
) -> dict[int, dict[str, Any]]:
    indexed: dict[int, dict[str, Any]] = {}
    for card in cards:
        markets = set(_referenced_market_ids(card))
        if len(markets) != 1:
            continue
        (market,) = markets
        visible = {key: card[key] for key in VISIBLE_FIELDS if key in card}
        if card.get("options"):
            visible["options"] = [
                {key: option[key] for key in ("label", "short") if key in option}
                for option in card["options"]
            ]
        if market in indexed and indexed[market] != visible:
            raise ValueError(
                f"More than one distinct card for market {market} in a set"
            )
        indexed[market] = visible
    return indexed


def head_to_head(
    first: Iterable[Mapping[str, Any]],
    second: Iterable[Mapping[str, Any]],
    client: JudgeClient,
    *,
    rng: Random,
) -> HeadToHeadScore:
    """Judge each shared market once and report the first set's win rate."""
    a, b = _cards_by_market(first), _cards_by_market(second)
    shared = sorted(a.keys() & b.keys())
    if not shared:
        return HeadToHeadScore(0, 0, 0, ())
    prompt = PROMPT_PATH.read_text(encoding="utf-8")
    wins = losses = ties = 0
    unjudged = []
    for market in shared:
        first_letter = rng.choice(("A", "B"))
        left, right = (
            (a[market], b[market]) if first_letter == "A" else (b[market], a[market])
        )
        try:
            verdict = client.judge(prompt, {"A": left, "B": right})
        except Exception:
            unjudged.append(market)
            continue
        if not isinstance(verdict, Mapping) or verdict.get("winner") not in (
            "A",
            "B",
            "tie",
        ):
            unjudged.append(market)
        elif verdict["winner"] == "tie":
            ties += 1
        elif verdict["winner"] == first_letter:
            wins += 1
        else:
            losses += 1
    return HeadToHeadScore(wins, losses, ties, tuple(unjudged))

"""Synthetic, pre-pricing Easy replay. Run `python -m tests.test_daily_taste_slates`."""

from __future__ import annotations

import os
from collections import defaultdict
from random import Random
from types import ModuleType
from typing import Any
from unittest.mock import patch

from app.utils import guess_daily
from app.utils.behavioral_taste_signals import (
    GameCardRatingCounts,
    build_behavioral_taste_profile,
)

# Labels are fixed by construction, independent of the model. One claim is a
# side, two form a versus. All prompts, market references and votes are made up.
_SPORTS = (
    ("S1", "Will the Celtics defend their NBA championship?"),
    ("S2", "Will a teenager win the World Cup golden boot?"),
    ("S3", "Will the Yankees sweep their opening series?"),
    ("S4", "Will the Olympics end in a tie for most gold medals?"),
    ("S5", "LeBron wins MVP", "Steph Curry wins MVP"),
    ("S6", "Dodgers win the World Series", "Yankees win the World Series"),
)
_CULTURE = (
    ("C1", "Will an animated film win Best Picture at the Oscars?"),
    ("C2", "Will Taylor Swift release a surprise album?"),
    ("C3", "Will a comedy sweep the Emmys?"),
    ("C4", "Will a Marvel film break the opening weekend record?"),
    ("C5", "Disney wins Best Film", "Netflix wins Best Film"),
    ("C6", "Dune wins Best Sound", "Star Wars wins Best Sound"),
)
_TECH = (
    ("T1", "Will Apple launch a folding phone?"),
    ("T2", "Will Google bring back its smart glasses?"),
    ("T3", "Will SpaceX catch a returning rocket?"),
    ("T4", "Will Uber offer driverless rides in five cities?"),
    ("T5", "Amazon tops the brand index", "Tesla tops the brand index"),
    ("T6", "OpenAI unveils a phone first", "Microsoft unveils a phone first"),
    ("T7", "Meta leads headset sales", "Nvidia leads headset sales"),
    ("T8", "Anthropic tops the app chart", "TikTok tops the app chart"),
)
_CALLS = (
    ("E1", "Will Briarglen mention EPS on its earnings call?"),
    ("E2", "Will Keyfen mention GAAP on its earnings call?"),
    ("E3", "Will Sandmere mention NRR on its earnings call?"),
    ("E4", "Will Hillfirth mention APAC on its earnings call?"),
    ("E5", "Will Velrune mention CAC on its earnings call?"),
    ("E6", "Will Glenford mention EMEA on its earnings call?"),
    ("E7", "Brinfile mentions CAPEX first", "Brinfile mentions OPEX first"),
    ("E8", "Eastholt mentions GMV first", "Eastholt mentions ADR first"),
    ("E9", "Norlark mentions EBITDA first", "Norlark mentions ROIC first"),
    ("E10", "Faypark mentions ARR first", "Faypark mentions LTV first"),
)
_BENCH = (
    ("B1", "Will Miro Quill get 3 rebounds off the bench?"),
    ("B2", "Will Ned Hazel record 2 assists in the AHL?"),
    ("B3", "Will substitute Paz Moss score 4 points?"),
    ("B4", "Will Cal Bright steal 2 bases in Triple-A?"),
    ("B5", "Will backup Ren Foal make 9 saves?"),
    ("B6", "Will Finn Gale record 2 hits in the minor league?"),
    ("B7", "Lon Vale gets 3 assists first", "Gus Dew gets 3 assists first"),
    ("B8", "Rey Holt scores 6 points first", "Al Pike scores 6 points first"),
    ("B9", "Jade Elm gets 2 blocks first", "Ali Yard gets 2 blocks first"),
    ("B10", "Max Grove records 3 hits first", "Pat Moat records 3 hits first"),
)
_TOPICS = {"S": "Sports", "B": "Sports", "T": "Tech", "E": "Tech", "C": "Culture"}


def _template(index: int, code: str, *claims: str) -> dict[str, Any]:
    versus = len(claims) == 2
    card: dict[str, Any] = {
        "id": code,
        "kind": "versus" if versus else "side",
        "topic": _TOPICS[code[0]],
        "ours": versus,
        "prompt": guess_daily.VERSUS_REQUIRED_PROMPT if versus else claims[0],
    }
    if versus:
        # Two distinct outcomes of a single board, no cross-market pairs.
        card["options"] = [
            {"label": claim, "market_id": index, "outcome_name": claim}
            for claim in claims
        ]
    else:
        card["source"] = {"market_id": index, "outcome_name": "Yes"}
    return card


def _simulate(
    enabled: bool, daily: ModuleType = guess_daily, *, feedback: bool = True
) -> list[list[str]]:
    groups = defaultdict(list)
    profiles = {}
    counts = {
        "S1": GameCardRatingCounts(down=30, unknown_subject=30),
        "C1": GameCardRatingCounts(down=30, not_interesting=30),
    }
    rows = _SPORTS + _CULTURE + _TECH + _CALLS + _BENCH
    for i, (code, *claims) in enumerate(rows, 1):
        card = _template(i, code, *claims)
        fp = daily._template_fingerprint(card)
        groups[code[0], card["kind"]].append((fp, card))
        if code in counts:
            profiles[fp] = build_behavioral_taste_profile(
                fp, "daily", card_ratings=counts[code]
            )
    slates = []
    with patch.dict(os.environ, LIVE_TASTE_SCORING_ENABLED="1" if enabled else "0"):
        for n in range(1, 11):
            # Independent pools, same draws for every arm. Keep half of each
            # category and format so every day has 10 broad and 10 niche cards.
            rng = Random(n)
            available = [
                item
                for group in groups.values()
                for item in rng.sample(group, len(group) // 2)
            ]
            topic_counts = dict.fromkeys(_TOPICS.values(), 0)
            chosen = daily._pick_step_primaries(
                f"2024-01-{n:02d}",
                "easy",
                available,
                desired_kinds=daily._SYNTH_STEP_KINDS["easy"],
                recent_fps=set(),
                topic_counts=topic_counts,
                topics=tuple(topic_counts),
                **({"behavioral_profiles": profiles} if enabled and feedback else {}),
            )
            assert chosen
            assert (
                tuple(c["kind"] for _, c in chosen) == daily._SYNTH_STEP_KINDS["easy"]
            )
            assert not daily.selection_faults(daily.card_rules(c) for _, c in chosen)
            slates.append([c["id"] for _, c in chosen])
    return slates


def test_ten_paired_slates_surface_more_household_openers_and_easy_picks() -> None:
    before, after = _simulate(False), _simulate(True)
    assert after == _simulate(True)
    taste_only = _simulate(True, feedback=False)
    flagged_before = sum(c in {"S1", "C1"} for slate in taste_only for c in slate)
    flagged_after = sum(c in {"S1", "C1"} for slate in after for c in slate)
    assert 0 < flagged_after < flagged_before
    for limit in (1, 5):
        broad_before = sum(c[0] in "SCT" for slate in before for c in slate[:limit])
        broad_after = sum(c[0] in "SCT" for slate in after for c in slate[:limit])
        assert broad_after > broad_before


if __name__ == "__main__":
    print("| Slate | Off, Card 1 | Off, Easy | On, Card 1 | On, Easy |")
    print("|---|---|---|---|---|")
    for day, (old, new) in enumerate(zip(_simulate(False), _simulate(True)), 1):
        print(f"| {day} | {old[0]} | {' '.join(old)} | {new[0]} | {' '.join(new)} |")

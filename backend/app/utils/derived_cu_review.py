"""Stable identities and answer-free owner previews for derived cards (#16813)."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict, deque
from typing import Any

BATCH_PREFIX = "label-drafts-derived-cu-"
DUEL = "cross_world_duel"
REVIEW_KINDS = (
    "group_by_fact",
    DUEL,
    "everyone_but_favorite",
    "sum_of_named_outcomes",
    "one_of_two",
)


def _digest(value: Any) -> str:
    data = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(data.encode()).hexdigest()


def rodeo_draft_id(
    *, card_kind: str, market_id: int, formula: dict, prompt: str, sub: str
) -> str:
    """Bind a review to the exact card. A changing live quote is not its identity."""
    if (
        card_kind not in REVIEW_KINDS
        or card_kind == DUEL
        or type(market_id) is not int
        or market_id < 1
        or not isinstance(formula, dict)
        or not formula
        or not isinstance(prompt, str)
        or not prompt.strip()
        or not isinstance(sub, str)
    ):
        raise ValueError("invalid_derived_card")
    return "cu-rodeo:" + _digest([card_kind, market_id, formula, prompt, sub])


def _draft(candidate: dict, *, synthetic: bool) -> dict:
    kind = candidate["card_kind"]
    if kind == DUEL:
        sides = [candidate["side_a"], candidate["side_b"]]
        card = {
            "source": "guess",
            "category": "Shared fact duel",
            "prompt_text": "Which is more likely?",
            "sub_text": candidate["hook"],
            "preview_rows": [{"label": side["prompt"]} for side in sides],
            "layout": "binary",
        }
        evidence = [
            [side["market_id"], side["outcome_id"], side["seed_id"], side["citation"]]
            for side in sides
        ]
        key = "cu-duel:" + _digest(
            [card, candidate["fact_key"], candidate["fact_value"], evidence]
        )
    else:
        key = rodeo_draft_id(
            card_kind=kind,
            market_id=candidate["market_id"],
            formula=candidate["formula"],
            prompt=candidate["prompt"],
            sub=candidate["sub"],
        )
        card = {
            "source": "guess",
            "category": "Rodeo",
            "prompt_text": candidate["prompt"],
            "sub_text": candidate["sub"],
        }
    if synthetic:
        # An exercise can never share a release key with a real card.
        key = "practice:" + key
        card["date_line"] = "Practice · simulated markets"
    return {"draft_id": key, "card": card}


def review_batch(
    candidates: list[dict], *, max_derived_per_run: int, synthetic: bool
) -> dict:
    """Take turns by kind. Use each market at most once, including both duel sides."""
    if type(max_derived_per_run) is not int or not 1 <= max_derived_per_run <= 500:
        raise ValueError("invalid_review_limit")
    queues = defaultdict(deque)
    for candidate in candidates:
        queues[candidate["card_kind"]].append(candidate)
    drafts = []
    seen_copy, used_markets = set(), set()
    while len(drafts) < max_derived_per_run:
        before = len(drafts)
        for kind in REVIEW_KINDS:
            while queues[kind]:
                candidate = queues[kind].popleft()
                markets = (
                    {candidate["side_a"]["market_id"], candidate["side_b"]["market_id"]}
                    if kind == DUEL
                    else {candidate["market_id"]}
                )
                if markets & used_markets:
                    continue
                draft = _draft(candidate, synthetic=synthetic)
                copy = _digest(draft["card"])
                if copy in seen_copy:
                    continue
                drafts.append(draft)
                seen_copy.add(copy)
                used_markets.update(markets)
                break
            if len(drafts) == max_derived_per_run:
                break
        if before == len(drafts):
            break
    if not drafts:
        raise ValueError("no_eligible_review_cards")
    return {"batch_id": BATCH_PREFIX + _digest(drafts)[:24], "drafts": drafts}

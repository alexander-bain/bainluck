"""Stable identities and answer-free owner previews for derived cards (#16813)."""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict, deque
from collections.abc import Mapping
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


#: The most of one batch a single event series may fill (as in the staged-wave audit).
MAX_SERIES_SHARE = 0.15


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


def _candidate_markets(candidate: dict) -> set[int]:
    if candidate["card_kind"] == DUEL:
        return {candidate["side_a"]["market_id"], candidate["side_b"]["market_id"]}
    return {candidate["market_id"]}


def _select(
    candidates: list[dict],
    limit: int,
    *,
    synthetic: bool,
    series_by_market: Mapping[int, str] | None,
    series_cap: int,
) -> list[dict]:
    queues = defaultdict(deque)
    for candidate in candidates:
        queues[candidate["card_kind"]].append(candidate)
    drafts = []
    seen_copy, used_markets = set(), set()
    series_used: Counter[str] = Counter()
    while len(drafts) < limit:
        before = len(drafts)
        for kind in REVIEW_KINDS:
            while queues[kind]:
                candidate = queues[kind].popleft()
                markets = _candidate_markets(candidate)
                if markets & used_markets:
                    continue
                # Both sides of a duel count, once each series.
                series = {series_by_market[m] for m in markets} if series_by_market else set()
                if any(series_used[name] >= series_cap for name in series):
                    continue
                draft = _draft(candidate, synthetic=synthetic)
                copy = _digest(draft["card"])
                if copy in seen_copy:
                    continue
                drafts.append(draft)
                seen_copy.add(copy)
                used_markets.update(markets)
                series_used.update(series)
                break
            if len(drafts) == limit:
                break
        if before == len(drafts):
            break
    return drafts


def review_batch(
    candidates: list[dict],
    *,
    max_derived_per_run: int,
    synthetic: bool,
    series_by_market: Mapping[int, str] | None = None,
) -> dict:
    """Take turns by kind. Use each market at most once, including both duel sides.

    With ``series_by_market`` no event series fills more than ``MAX_SERIES_SHARE`` of
    the batch as it is actually delivered. The share is of the finished batch, not of
    the limit asked for, so a thin day gives a small batch rather than one full of
    whichever contest had the most markets. A market with no series named is refused.
    """
    if type(max_derived_per_run) is not int or not 1 <= max_derived_per_run <= 500:
        raise ValueError("invalid_review_limit")
    if series_by_market is not None and any(
        not series_by_market.get(m) for c in candidates for m in _candidate_markets(c)
    ):
        raise ValueError("missing_series")
    limit = max_derived_per_run
    while True:
        cap = max(1, int(limit * MAX_SERIES_SHARE + 1e-9)) if series_by_market else limit
        drafts = _select(
            candidates,
            limit,
            synthetic=synthetic,
            series_by_market=series_by_market,
            series_cap=cap,
        )
        # A short batch earns a lower cap. One card per series is always within budget.
        if not series_by_market or cap == 1 or len(drafts) >= limit:
            break
        limit = len(drafts)
    if not drafts:
        raise ValueError("no_eligible_review_cards")
    return {"batch_id": BATCH_PREFIX + _digest(drafts)[:24], "drafts": drafts}

"""Offline practice only. Every field, event and quote is simulated (#16813)."""

from __future__ import annotations

from dataclasses import dataclass

from app.utils import derived_cu_review as review
from app.utils.guess_rodeo_card_kinds import compute_sum_of_named
from scripts.january_cu_fixtures import Contest
from scripts.stage_january_derived_cu import _group
from scripts.wave_three_duels import duels

from scripts import stage_derived_cu_candidates as staging

STAMP = "Practice · Wave 3 · simulated"

# Only catalog evidence determines the group. Every contestant is named
# alphabetically on the preview, without revealing membership or prices.
GROUPS = (
    (Contest("sports", "tennis backhand target contest", (6005, 6009, 6004)), (26, 32, 42)),
    (Contest("culture", "audience vote for best opening scene", (1035, 1045, 1008)), (22, 24, 54)),
    (Contest("sports", "basketball bank shot contest", (3003, 3012, 3008)), (38, 30, 32)),
    (Contest("culture", "prize for best villain voice", (1009, 1015, 1038)), (18, 31, 51)),
    (Contest("sports", "night golf putting contest", (4017, 4011, 4024)), (24, 37, 39)),
    (Contest("culture", "silent comedy challenge", (1022, 1041, 1019)), (16, 26, 58)),
)


@dataclass(frozen=True)
class CountField:
    world: str
    title: str
    prompt: str
    context: str
    quotes: tuple[int, int, int, int]
    at_least_two: bool


# Disjoint count bands, never cumulative thresholds. The two sides of the
# boundary are 0 or 1 versus 2 or more. Each field resolves exactly once.
COUNTS = (
    CountField(
        "economics", "Spring rate decisions",
        "The central bank cuts rates more than once this spring",
        "Count each meeting from March through May that ends with a cut.",
        (24, 33, 28, 15), True,
    ),
    CountField(
        "tech", "Lunar lander rehearsal",
        "The lander needs at most one restart before touchdown",
        "The simulator counts engine restarts from the start of descent.",
        (17, 35, 30, 18), False,
    ),
    CountField(
        "geography", "Seattle airport fog",
        "Fog rolls in on at least two mornings during the Seattle air show",
        "Use the sunrise reports from Seattle airport over the seven days of the show.",
        (31, 35, 24, 10), True,
    ),
    CountField(
        "economics", "Saturday produce market",
        "At most one kind of fruit gets more expensive at the farmers market",
        "Compare the cost of apples, pears and peaches on the first two Saturdays in May.",
        (26, 38, 22, 14), False,
    ),
    CountField(
        "tech", "Autonomous delivery trial",
        "The delivery robot needs help at more than one crossing",
        "A human taking the controls counts once at each crossing.",
        (11, 26, 35, 28), True,
    ),
    CountField(
        "geography", "Alpine rail journey",
        "The train crosses fewer than two national borders before lunch",
        "Count border crossings from departure until noon in Zurich.",
        (21, 25, 31, 23), False,
    ),
    CountField(
        "economics", "Harbor auction",
        "At least two fishing boats go unsold at the harbor auction",
        "The auctioneer offers four boats separately and closes the sale at noon.",
        (12, 32, 39, 17), True,
    ),
    CountField(
        "tech", "Observatory sky survey",
        "The telescope spots at most one new comet during the survey",
        "A second observatory must confirm each discovery before the survey ends.",
        (23, 34, 25, 18), False,
    ),
    CountField(
        "geography", "Lisbon rooftop weather station",
        "Lisbon records rain on at least two nights during the jazz festival",
        "Count nights when the rooftop gauge collects rain between sunset and sunrise.",
        (19, 30, 33, 18), True,
    ),
)


def _count_card(slot: int, spec: CountField) -> dict:
    mid = 9_290_000 + slot
    if sum(spec.quotes) != 100 or any(p <= 0 for p in spec.quotes):
        raise ValueError("incomplete_count_field")
    bands = ("None", "One", "Two", "Three or more")
    market = {
        "id": mid, "name": spec.title, "domain": spec.world,
        "status": "open", "mutually_exclusive": True,
        "outcomes": [
            {"id": mid * 10 + i, "name": name, "probability": p / 100}
            for i, (name, p) in enumerate(zip(bands, spec.quotes, strict=True))
        ],
    }
    field, _ = staging._field(market, {}, practice=True)
    rows = field["outcomes"]
    ids = [row["id"] for row in (rows[2:] if spec.at_least_two else rows[:2])]
    answer = compute_sum_of_named(field, ids)
    prices = [answer, *(row["rendered_percent"] for row in rows)]
    if not staging._copy_ok(spec.prompt, spec.context, prices, spec.title):
        raise ValueError("unsafe_count_copy")
    return {
        "market_id": mid, "card_kind": "sum_of_named_outcomes",
        "formula": {"outcome_ids": ids}, "answer_rp": answer,
        "prompt": spec.prompt, "sub": spec.context, "worlds": (spec.world,),
        "competitions": (spec.title,),
    }


def wave_three(catalog: dict) -> tuple[dict, list[dict]]:
    entities = {e["seed_id"]: e for e in catalog.values()}
    groups = [
        dict(_group(5000 + i, race, quotes, entities, catalog), competitions=(race.title,))
        for i, (race, quotes) in enumerate(GROUPS)
    ]
    counts = [_count_card(i, spec) for i, spec in enumerate(COUNTS)]
    candidates = [*groups, *counts, *duels(catalog)]
    batch = review.review_batch(candidates, max_derived_per_run=30, synthetic=True)
    by_id = {review._draft(c, synthetic=True)["draft_id"]: c for c in candidates}
    if len(batch["drafts"]) != 30:
        raise ValueError("incomplete_wave_three")
    chosen = [by_id[row["draft_id"]] for row in batch["drafts"]]
    for row in batch["drafts"]:
        row["card"]["date_line"] = STAMP
    batch["batch_id"] = review.BATCH_PREFIX + "wave3-" + review._digest(batch["drafts"])[:24]
    return batch, chosen

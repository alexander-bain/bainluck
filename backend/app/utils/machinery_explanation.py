"""Verify the cached #16555 explanation of a complete machinery spotlight.

The visual can be sorted differently from the market. Bind both orders, every
quote and the actual market-page allocation. Never infer a missing observation.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from app.utils.collection_explanation_cache import (
    discover_collection_explanations_enabled,
    explanation_repeats_card_numbers,
)
from app.utils.graded_card import rendered_percent
from app.utils.source_mark import single_source_observation

_TARGET = re.compile(
    r"(?:(at least|over|above|>=|>)\s*(\d{1,9})|(\d{1,9})\+)( [a-z]+)?", re.I
)
_LADDER = "Reaching a tougher target also clears every easier one. "
VERIFIED_COPY = {
    "first": _LADDER + "Only the easiest target looks more likely than not.",
    "last": _LADDER + "The odds favor reaching every target except the toughest one.",
    "contenders": "More than one contender can succeed, so their chances can overlap. "
    "Both favorites look more likely than not, while the outsider faces long odds.",
}


def _shape(names: list[str], shown: list[int]) -> str | None:
    if any(a <= b for a, b in zip(shown, shown[1:])) or 50 in shown:
        return None
    targets = [_TARGET.fullmatch(name) for name in names]
    if all(targets):
        units = {(m[1], m[4]) for m in targets}
        values = [int(m[2] or m[3]) for m in targets]
        if len(units) != 1 or values != sorted(set(values)):
            return None
        if shown[0] > 50 > shown[1]:
            return "first"
        if shown[-2] > 50 > shown[-1]:
            return "last"
    elif len(names) == 3 and shown[1] > 50 and shown[-1] <= 20:
        # Mixed thresholds, range buckets and bare yes/no contracts aren't contenders.
        if all(
            re.fullmatch(r"[^\W\d_][^\d%<>+]*", name)
            and name.casefold() not in {"yes", "no", "other", "none"}
            for name in names
        ):
            return "contenders"
    return None


def spotlight_shape(rows: list[dict]) -> str | None:
    """Consider the same price ordering as the spotlight before it clips the tail."""
    ranked = sorted(rows, key=lambda r: -r["probability"])
    return _shape([r["name"] for r in ranked], [r["unfloored_percent"] for r in ranked])


def _open(row: dict) -> bool:
    return (
        row.get("status", "open") in ("active", "open")
        and not any(
            row.get(k)
            for k in (
                "settled",
                "is_settled",
                "is_winner",
                "resolution_source",
                "is_out",
                "field_price_coverage_incomplete",
                "kalshi_no_bid",
                "unpriced_outcomes",
                "price_withheld",
                "withheld_reason",
                "settled_winner",
                "secondary_probability",
                "blended_sources",
            )
        )
        and "settled_out" not in row
    )


def _positive(value: Any) -> bool:
    return type(value) is int and 0 < value < 2**53


def _leg(row: dict, outcome: dict, market: dict, now: datetime) -> dict | None:
    mid, oid = market["id"], row["outcome_id"]
    p = outcome["probability"]
    if not (
        _positive(oid)
        and _open(row)
        and _open(outcome)
        and row.get("market_id", mid) == outcome.get("market_id", mid) == mid
        and outcome.get("outcome_id", oid) == oid
        and row["name"] == outcome["name"]
        and row["name"].strip()
        and type(p) in (float, int)
        and 0 < p < 1
        and row["probability"] == p
    ):
        return None
    mark = outcome["source_mark"]
    stamp = single_source_observation(mark)
    if (
        not stamp
        or stamp != outcome["observed_at"]
        or stamp != row["observed_at"]
        or row["source_mark"] != mark
        or mark["sources"][0]["key"] != market["source"]
        or mark["sources"][0]["observed_at"] != stamp
        or mark["sources"][0]["probability"] != p
        or mark.get("market_id", mid) != mid
        or mark.get("outcome_id", oid) != oid
        or not timedelta() <= now - datetime.fromisoformat(stamp) < timedelta(hours=6)
    ):
        return None
    # Older consumers clamp integer endpoints to 1/99. Web uses the explicitly
    # unfloored allocation for the <1% / >99% markers.
    shown = rendered_percent(p)
    legacy = max(1, min(99, shown))
    page = market["member_page_numbers"]["by_outcome_id"]
    page_percent = page.get(str(oid), page.get(oid))
    if type(page_percent) is not int or page_percent not in (shown, legacy):
        return None
    for side in (outcome, row):
        allocated = side["rendered_percent"]
        if (
            type(allocated) is not int
            or allocated not in (shown, legacy)
            or type(side.get("unfloored_percent", allocated)) is not int
            or side.get("unfloored_percent", allocated) != shown
        ):
            return None
    return {
        "id": oid,
        "name": row["name"],
        "probability": p,
        "shown": shown,
        "observed_at": stamp,
        "source": mark["sources"][0]["key"],
    }


def _binding(
    slug: str, rows: list, market: dict, *, scale: bool, now: datetime
) -> dict | None:
    mid = market["id"]
    outcomes = market["top_outcomes"]
    if not (
        slug
        and _positive(mid)
        and market["status"] in ("active", "open")
        and market["mutually_exclusive"] is False
        and _open(market)
        and 3 <= len(rows) <= 4
        and len(rows) == len(outcomes)
        and market["outcome_count"] == len(rows)
    ):
        return None
    by_id = {o["id"]: o for o in outcomes if _positive(o["id"])}
    if len(by_id) != len(rows):
        return None
    legs = [_leg(r, by_id[r["outcome_id"]], market, now) for r in rows]
    if not all(legs) or len({leg["id"] for leg in legs}) != len(rows):
        return None
    names = [leg["name"] for leg in legs]
    if len({name.casefold() for name in names}) != len(names):
        return None
    shape = _shape(names, [leg["shown"] for leg in legs])
    if not shape or scale is not (shape != "contenders"):
        return None
    return {
        "slug": slug,
        "market_id": mid,
        "shape": shape,
        "legs": legs,
        "market_order": list(by_id),
    }


def feed_binding(feed: dict, now: datetime) -> dict | None:
    data = feed["data"]
    contract = data["roundup"]
    card = contract["machinery_card"]
    (item,) = data["items"]
    market = item["data"]
    rows = card["rows"]
    if (
        item["type"] != "futures"
        or card["form_id"] != "contender_spotlight"
        or card["section_count"] != 1
        or card.get("look", "bars") != "bars"
        or not _open(card)
        or data["item_count"] != 1
        or data["collection_ref"]["slug"] != card["slug"]
        or len(rows) != len(contract["rows"])
    ):
        return None
    for r, bar in zip(rows, contract["rows"]):
        if (
            r["market_id"] != market["id"]
            or not _open(bar)
            or bar["label"] != r["name"]
            or any(
                bar.get(k) != r.get(k)
                for k in (
                    "market_id",
                    "outcome_id",
                    "probability",
                    "rendered_percent",
                    "unfloored_percent",
                )
            )
        ):
            return None
    return _binding(card["slug"], rows, market, scale=card["scale_ordered"], now=now)


def _hub_binding(hub: dict, now: datetime) -> dict | None:
    (section,) = hub["sections"]
    (member,) = section["members"]
    block = section["visual_block"]
    (visual,) = block["items"]
    if (
        block["form_id"] != "contender_spotlight"
        or member["type"] != "market"
        or member["id"] != member["card"]["id"]
        or member["id"] != visual["market_id"]
        or hub["member_count"] != 1
        or hub["container"]["slug"] != hub["slug"]
        or section["count"] != 1
        or hub.get("withheld_count")
        or not _open(visual)
    ):
        return None
    return _binding(
        hub["slug"],
        visual["outcomes"],
        member["card"],
        scale=visual["scale_ordered"],
        now=now,
    )


def check_explanation(
    payload: dict, stored: dict | None, *, now: datetime, hub: bool
) -> None:
    """Validate on composition and again on warm reads. Only mutate response copies."""
    try:
        target = payload if hub else payload["data"]["roundup"]["machinery_card"]
        cached = target.pop("machinery_explanation", None)
        saved = cached if stored is None else stored
        if not saved or not discover_collection_explanations_enabled():
            return
        proof = _hub_binding(payload, now) if hub else feed_binding(payload, now)
        if (
            proof
            and saved["kind"] == "comparison"
            and saved["machinery"] == proof
            and saved["commentary"] == VERIFIED_COPY[proof["shape"]]
            and not explanation_repeats_card_numbers(saved["commentary"])
        ):
            target["machinery_explanation"] = {
                "kind": "comparison",
                "machinery": proof,
                "commentary": saved["commentary"],
            }
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return

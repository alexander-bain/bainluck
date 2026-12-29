"""Offline, aggregate-only checks on every bound rung, including vetoed groups.

The builder alone decides admission. These counts can overlap: a stale quote
can also lack a probability, and an entire group can fail before pricing.
No timestamps, prices, entity names or group membership are substituted.
"""

from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal

from app.utils.discover_comparison_inputs import instant
from app.utils.discover_cu_machinery import (
    MAX_AGE,
    Rejected,
    _bind,
    _book,
    _group_vetoes,
    _number,
)
from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY


def _age_band(age):
    if age < timedelta(days=1):
        return "12_to_24h"
    if age < timedelta(days=3):
        return "24_to_72h"
    if age < timedelta(days=7):
        return "72_to_168h"
    return "168h_or_more"


def _books(entries, now):
    primary = Counter()
    age_bands = Counter()
    defects = Counter()
    ages = []
    stale_legs = 0
    missing_probability_legs = 0
    for market, _, _ in entries:
        try:
            _book(market, now)
            primary["ok"] += 1
        except Rejected as exc:
            primary[str(exc)] += 1

        # _book stops at the first failure. Count each additional defect once
        # per market, retaining the oldest stale leg for the age distribution.
        issues = set()
        oldest = None
        for leg in market.get("outcomes") or ():
            if not isinstance(leg, dict):
                continue
            stamp = instant(leg.get("last_updated"))
            if stamp is None:
                issues.add("missing_timestamp")
            elif stamp > now:
                issues.add("future_timestamp")
            elif now - stamp >= MAX_AGE:
                stale_legs += 1
                oldest = min(oldest or stamp, stamp)
            if leg.get("current_probability") is None:
                missing_probability_legs += 1
                issues.add("missing_probability")
            if leg.get("current_yes_bid") is None or leg.get("current_yes_ask") is None:
                issues.add("missing_side")
                continue
            try:
                bid = _number(leg["current_yes_bid"])
                ask = _number(leg["current_yes_ask"])
                if not 0 < bid <= ask < 1:
                    issues.add("bad_book")
                if ask - bid > Decimal("0.10"):
                    issues.add("wide_spread")
                if (
                    leg.get("current_probability") is not None
                    and not bid <= _number(leg["current_probability"]) <= ask
                ):
                    issues.add("price_outside_book")
            except Rejected:
                issues.add("malformed_price")
        if oldest is not None:
            age_bands[_age_band(now - oldest)] += 1
            ages.append((now - oldest).total_seconds() / 3600)
            if issues:
                defects["stale_with_other_gap"] += 1
        defects.update(issues)
    return {
        "primary_book_results": primary,
        "stale_markets": sum(age_bands.values()),
        "stale_outcomes": stale_legs,
        "missing_probability_outcomes": missing_probability_legs,
        "stale_hours_range": [round(min(ages), 2), round(max(ages), 2)] if ages else [],
        "oldest_stale_outcome_per_market": age_bands,
        "other_gaps_by_market": defects,
    }


def _matrix(key, entries, entities, now):
    _, _, _, _, measure, unit, comparison, _, _, group, _ = key
    levels = {level for _, level, _ in entries}
    podium = comparison == "eq"
    required = levels | {1, 2} if podium else levels
    cells = Counter((eid, level) for _, level, ids in entries for eid in ids)
    subjects = {eid for eid, _ in cells}
    missing = len(subjects) * len(required) - len(cells)
    if podium:
        shape = "podium"
    elif comparison:
        shape = "ladder" if len(levels) > 1 else "threshold"
    else:
        shape = "field"
    row = {
        "shape": shape,
        "measure": measure,
        "unit": unit,
        "markets": len(entries),
        "entities": len(subjects),
        "levels": len(levels),
        "missing_cells": missing,
        "repeated_cells": sum(n - 1 for n in cells.values()),
        **_books(entries, now),
    }
    if not group:
        row["without_literal_subject"] = sum(
            entities[eid]["canonical_name"] not in market["name"]
            for market, _, (eid,) in entries
        )
    return row


def audit_groups(markets, entities, now, reserved, report):
    """Inspect sibling coverage without dropping rejected or reserved parents."""
    groups = defaultdict(list)
    rejected = []
    fields = Counter()
    reserved = set(map(str, reserved))
    for market in markets:
        if str(market["id"]) in reserved:
            rejected.append(market)
            continue
        if market["market_type"] == "field":
            profile = market["market_metadata"].get(DISCOVER_LLM_METADATA_KEY) or {}
            frame = profile.get("frame") or {}
            fields["unreserved"] += 1
            fields["with_frame"] += int(bool(frame))
            fields["ranking"] += int(frame.get("measure") == "ranking")
            fields["rank_eq"] += int(
                frame.get("measure") == "ranking" and frame.get("comparator") == "eq"
            )
        try:
            key, level, subjects = _bind(market, entities)
        except Rejected:
            rejected.append(market)
        else:
            groups[key].append((market, level, subjects))

    if len(groups) != report.candidates or report.market_rejections.get(
        "invalid_identity"
    ):
        raise ValueError(
            "Cannot reconcile diagnostic groups with the comparison builder"
        )
    vetoes = _group_vetoes(groups, rejected, entities)
    matrices = []
    for key, entries in sorted(groups.items()):
        row = _matrix(key, entries, entities, now)
        if key in vetoes:
            row["sibling_veto"] = vetoes[key]
        matrices.append(row)
    return {"field_funnel": fields, "groups": matrices}

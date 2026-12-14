"""Pure selector for the four chance-based Search intents (#15578, 775: A)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

from app.utils.cu_junk_flags import cu_junk_flags
from app.utils.discover_llm_view import get_discover_llm_view
from app.utils.explicit_search import NumberSearchIntent
from app.utils.browse_ranking import is_browse_intraday_up_or_down
from app.utils.futures_liveness import BOOK_REFUSED_KEY, VENUE_SETTLED_KEY
from app.utils.market_shape import classify_market_semantics
from app.utils.outcome_display import (
    display_field_is_complete,
    is_over_field_sum_cap,
    is_placeholder_outcome_name,
    is_unbacked_leg,
    is_venue_floor_price,
    normalize_display_probs,
)

NUMBER_SEARCH_POOL_LIMIT = 400
NUMBER_SEARCH_RESULT_LIMIT = 10
NUMBER_SEARCH_MAX_QUOTE_AGE = timedelta(hours=48)
CLOSE_RACES_MAX_GAP_PCT = 5
BIG_LEADS_MIN_GAP_PCT = 30
LONG_SHOTS_MAX_PCT = 10
AROUND_CHANCE_RADIUS_PCT = 3

_EXCLUDED_JUNK_FLAGS = frozenset(
    {"ladder", "dated_bucket", "spread", "betting_line", "total", "totals", "line"}
)

_LINE_OR_SPREAD_RE = re.compile(
    r"(?:\b(?:point\s+spread|run\s+line|puck\s+line|moneyline|over/under|o/u|"
    r"total\s+(?:points|goals|runs|yards|rebounds|assists|strikeouts))\b|"
    r"\s[+-][0-9]+(?:\.5)?(?:\s|$))",
    re.IGNORECASE,
)
_SIBLING_LADDER_NAME_RE = re.compile(
    r"(?:\b(?:above|below|over|under|at\s+least|at\s+most|more\s+than|less\s+than|"
    r"greater\s+than|fewer\s+than|between|"
    r"(?:by|before|on)\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|"
    r"june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?))\b|"
    r"[<>≥≤]|\b\d+(?:[.,]\d+)?(?:k|m|b|\s+bps)\b|\b\d+(?:[.,]\d+)?(?:\+|%))",
    re.IGNORECASE,
)
_LADDER_TOKEN_RE = re.compile(
    r"(?:\b(?:above|below|over|under|at\s+least|at\s+most|more\s+than|less\s+than|"
    r"greater\s+than|fewer\s+than|between|before|by|on)\b|"
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b|"
    r"[<>≥≤]|[$€£]?\b\d+(?:[.,]\d+)?(?:k|m|b|\s*bps|\+|%)?)",
    re.IGNORECASE,
)


_HEAD_TO_HEAD_RE = re.compile(r"\s+vs\.?\s+", re.IGNORECASE)
_NESTED_OUTCOME_RE = re.compile(
    r"^(?:(?:before|by)\s+(?:.*\d|(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|"
    r"may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|q[1-4])\b)|"
    r"(?:at\s+least|at\s+most|more\s+than|less\s+than|greater\s+than|fewer\s+than|"
    r"above|below|over|under)\s+[$€£]?\d|[<>≥≤])|"
    r"(?:\bor\s+(?:more|fewer|less|higher|lower|above|below)|\+)$",
    re.IGNORECASE,
)


def _has_nested_threshold_outcomes(outcome_names: Iterable[str | None]) -> bool:
    hits = sum(
        1 for n in outcome_names if n and _NESTED_OUTCOME_RE.search(str(n).strip())
    )
    return hits >= 2


def _ladder_name_skeleton(name: str) -> str:
    return " ".join(_LADDER_TOKEN_RE.sub(" ", name.casefold()).split())

_CATEGORY_ALIASES = {
    "sport": "sports",
    "sports": "sports",
    "politic": "politics",
    "politics": "politics",
    "econ": "economics",
    "economic": "economics",
    "economics": "economics",
    "tech": "tech",
    "technology": "tech",
    "weather": "weather",
    "entertainment": "entertainment",
    "culture": "culture",
    "geopolitics": "geopolitics",
    "crypto": "crypto",
    "business": "business",
    "other": "other",
}


@dataclass(frozen=True)
class NumberSearchMatch:
    market: Any
    kind: str
    sort_key: tuple[Any, ...]
    gap_pct: int | None = None
    chance_pct: int | None = None


def _utc_dt(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _norm_choice(name: str | None) -> str:
    return " ".join((name or "").casefold().split())


def _market_category_matches(market: Any, requested_category: str | None) -> bool:
    if not requested_category:
        return True
    norm_req = _CATEGORY_ALIASES.get(
        " ".join(requested_category.casefold().split()),
        " ".join(requested_category.casefold().split()),
    )
    cat = (getattr(market, "llm_sport_category", None) or "").casefold().strip()
    if cat == norm_req:
        return True
    tags = getattr(market, "category_tags", None) or []
    if isinstance(tags, Iterable) and not isinstance(tags, (str, bytes)):
        for tag in tags:
            if isinstance(tag, str) and tag.casefold().strip() == norm_req:
                return True
    return False


def _outcome_untraded_at_open(outcome: Any) -> bool:
    """True when an outcome still sits at its opening price with no recorded move."""
    if getattr(outcome, "price_changed_at", None) is not None:
        return False
    opening = getattr(outcome, "opening_probability", None)
    current = getattr(outcome, "current_probability", None)
    if opening is None or current is None:
        return False
    return abs(float(current) - float(opening)) <= 1e-6


def _is_excluded_market(
    market: Any,
    outcomes: list[Any],
    now: datetime,
    *,
    sibling_ladder_groups: set[str] | None = None,
) -> bool:
    if getattr(market, "status", None) != "open":
        return True
    if getattr(market, "event_id", None) is not None:
        return True
    if getattr(market, "winner_outcome", None):
        return True
    res_dt = _utc_dt(getattr(market, "resolution_date", None))
    if res_dt is not None and res_dt <= now:
        return True

    meta = getattr(market, "market_metadata", None)
    if isinstance(meta, Mapping):
        if meta.get("protected") or meta.get("withheld") or meta.get("alias_of") or meta.get("superseded_by"):
            return True
        if meta.get(VENUE_SETTLED_KEY) is not None or meta.get(BOOK_REFUSED_KEY) is not None:
            return True
        if str(meta.get("group_type") or "").casefold() in _EXCLUDED_JUNK_FLAGS:
            return True

    gid = getattr(market, "group_id", None)
    if gid and sibling_ladder_groups and str(gid) in sibling_ladder_groups:
        return True

    name = getattr(market, "name", None) or ""
    if is_browse_intraday_up_or_down(name):
        return True
    if _LINE_OR_SPREAD_RE.search(name) or _HEAD_TO_HEAD_RE.search(name):
        return True

    outcome_names = [getattr(o, "name", None) for o in outcomes]
    if _has_nested_threshold_outcomes(outcome_names):
        return True
    view = get_discover_llm_view(meta if isinstance(meta, dict) else None, outcome_names=outcome_names)
    flags = view.get("junk_flags") if isinstance(view, Mapping) else cu_junk_flags(outcome_names, None)
    if any(str(f).strip().casefold() in _EXCLUDED_JUNK_FLAGS for f in (flags or ())):
        return True

    return False


def _detect_sibling_ladder_groups(markets: Iterable[Any]) -> set[str]:
    """Identify group_ids whose sibling markets form a threshold/dated ladder."""
    by_group: dict[str, list[Any]] = {}
    for market in markets:
        gid = getattr(market, "group_id", None)
        if gid:
            by_group.setdefault(str(gid), []).append(market)
    ladder_groups: set[str] = set()
    for gid, members in by_group.items():
        if len(members) <= 1:
            continue
        # Multiple binary or threshold markets sharing one group_id on a single subject
        # indicate sibling rungs unless cleared by multi-candidate board metadata.
        for m in members:
            outcomes = getattr(m, "outcomes", None) or []
            names = [getattr(o, "name", None) for o in outcomes]
            flags = cu_junk_flags(names, None)
            if any(f in _EXCLUDED_JUNK_FLAGS for f in flags):
                ladder_groups.add(gid)
                break
        else:
            if all(len(getattr(m, "outcomes", None) or []) <= 2 for m in members):
                if not str(gid).startswith("polymarket:"):
                    ladder_groups.add(gid)
                else:
                    names_list = [str(getattr(m, "name", "") or "") for m in members]
                    if any(_SIBLING_LADDER_NAME_RE.search(n) for n in names_list):
                        skeletons = {_ladder_name_skeleton(n) for n in names_list}
                        if len(skeletons) < len(names_list):
                            ladder_groups.add(gid)
    return ladder_groups


def _surviving_fresh_legs(
    outcomes: Iterable[Any],
    *,
    withheld_ids: set[int],
    now: datetime,
) -> list[Any] | None:
    """Return all real legs if EVERY required leg has a fresh, non-withheld quote."""
    real: list[Any] = []
    for o in outcomes:
        name = getattr(o, "name", None)
        if is_placeholder_outcome_name(name):
            continue
        if is_unbacked_leg(getattr(o, "external_id", None)):
            return None
        oid = getattr(o, "id", None)
        if oid is not None and oid in withheld_ids:
            return None
        prob = getattr(o, "current_probability", None)
        if prob is None:
            return None
        try:
            prob_f = float(prob)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(prob_f) or prob_f < 0.0 or prob_f > 1.0:
            return None
        obs_at = _utc_dt(getattr(o, "last_updated", None))
        if obs_at is None or obs_at > now:
            return None
        if (now - obs_at) > NUMBER_SEARCH_MAX_QUOTE_AGE:
            return None
        real.append(o)
    return real


def _inc(counts_out: dict[str, int] | None, key: str) -> None:
    if counts_out is not None:
        counts_out[key] = counts_out.get(key, 0) + 1


def _evaluate_market(
    market: Any,
    intent: NumberSearchIntent,
    *,
    withheld_ids: set[int],
    now: datetime,
    sibling_ladder_groups: set[str],
    counts_out: dict[str, int] | None = None,
) -> NumberSearchMatch | None:
    if not _market_category_matches(market, intent.category):
        return None
    _inc(counts_out, "1_category_match")

    all_outcomes = list(getattr(market, "outcomes", None) or ())
    if _is_excluded_market(
        market,
        all_outcomes,
        now,
        sibling_ladder_groups=sibling_ladder_groups,
    ):
        return None
    _inc(counts_out, "2_not_excluded")

    legs = _surviving_fresh_legs(all_outcomes, withheld_ids=withheld_ids, now=now)
    if not legs:
        return None
    _inc(counts_out, "3_fresh_legs")

    leg_dicts = [
        {"id": getattr(o, "id", idx), "name": getattr(o, "name", ""), "probability": float(o.current_probability)}
        for idx, o in enumerate(legs)
    ]
    meta = getattr(market, "market_metadata", None)
    meta_dict = meta if isinstance(meta, Mapping) else {}
    semantics = classify_market_semantics(
        outcome_names=[d["name"] for d in leg_dicts],
        external_id=getattr(market, "external_id", None),
        event_id=getattr(market, "event_id", None),
        group_id=getattr(market, "group_id", None),
        source=getattr(market, "source", None),
        source_kind=meta_dict.get("source_kind"),
        expected_winners=meta_dict.get("expected_winners"),
        mutually_exclusive=meta_dict.get("mutually_exclusive"),
        conditional=bool(meta_dict.get("conditional", False)),
        parent_condition_id=meta_dict.get("parent_condition_id"),
        group_type=meta_dict.get("group_type"),
    )

    if intent.kind in ("close_races", "big_leads"):
        if len(leg_dicts) < 2:
            return None
        if semantics.get("outcome_relation") != "competitors":
            return None
        exp_w = semantics.get("expected_winners")
        if exp_w is not None and exp_w != 1:
            return None
        _inc(counts_out, "4_shape_relation")
        if not display_field_is_complete(market, all_outcomes, withheld_ids=withheld_ids):
            return None
        if is_over_field_sum_cap(leg_dicts, mutually_exclusive=True):
            return None

        normalize_display_probs(leg_dicts, mutually_exclusive=True, allocate_whole=True)
        pcts = [
            int(d["rendered_percent"])
            if "rendered_percent" in d
            else int(round(float(d["probability"]) * 100))
            for d in leg_dicts
        ]
        if sum(pcts) > 100:
            return None
        ranked = sorted(
            zip(leg_dicts, pcts),
            key=lambda pair: (-pair[1], -float(pair[0]["probability"]), _norm_choice(pair[0]["name"])),
        )
        top_name = _norm_choice(ranked[0][0]["name"])
        second_name = _norm_choice(ranked[1][0]["name"])
        if not top_name or top_name == second_name:
            return None
        _inc(counts_out, "5_field_or_yesno_valid")
        p1 = ranked[0][1]
        p2 = ranked[1][1]
        gap = p1 - p2
        if intent.kind == "close_races":
            if all(_outcome_untraded_at_open(o) for o in legs):
                return None
            if not (0 <= gap <= CLOSE_RACES_MAX_GAP_PCT):
                return None
            _inc(counts_out, "6_threshold_match")
            return NumberSearchMatch(
                market=market,
                kind=intent.kind,
                sort_key=(gap, -p1, int(market.id)),
                gap_pct=gap,
            )
        if gap < BIG_LEADS_MIN_GAP_PCT:
            return None
        _inc(counts_out, "6_threshold_match")
        return NumberSearchMatch(
            market=market,
            kind=intent.kind,
            sort_key=(-gap, -p1, int(market.id)),
            gap_pct=gap,
        )

    # Around a chance / Long shots: complementary Yes/No market only.
    if len(leg_dicts) != 2 or semantics.get("outcome_relation") != "complements":
        return None
    by_name = {_norm_choice(d["name"]): (d, o) for d, o in zip(leg_dicts, legs)}
    if "yes" not in by_name or "no" not in by_name:
        return None
    _inc(counts_out, "4_shape_relation")

    yes_dict, yes_orm = by_name["yes"]
    no_dict, _no_orm = by_name["no"]
    pair = [yes_dict, no_dict]
    normalize_display_probs(pair, mutually_exclusive=True, allocate_whole=True)
    yes_pct = (
        int(yes_dict["rendered_percent"])
        if "rendered_percent" in yes_dict
        else int(round(float(yes_dict["probability"]) * 100))
    )

    if intent.kind == "around_chance":
        _inc(counts_out, "5_field_or_yesno_valid")
        assert intent.target_pct is not None
        dist = abs(yes_pct - intent.target_pct)
        if dist > AROUND_CHANCE_RADIUS_PCT:
            return None
        _inc(counts_out, "6_threshold_match")
        return NumberSearchMatch(
            market=market,
            kind=intent.kind,
            sort_key=(dist, int(market.id)),
            chance_pct=yes_pct,
        )

    # Long shots: <= 10%, backed open quote, never 1-cent floor placeholder / settled zero.
    raw_yes = float(yes_orm.current_probability)
    if raw_yes <= 0.0 or is_venue_floor_price(raw_yes):
        return None
    _inc(counts_out, "5_field_or_yesno_valid")
    if yes_pct <= 0 or yes_pct > LONG_SHOTS_MAX_PCT:
        return None
    _inc(counts_out, "6_threshold_match")
    return NumberSearchMatch(
        market=market,
        kind=intent.kind,
        sort_key=(yes_pct, int(market.id)),
        chance_pct=yes_pct,
    )


def select_number_search_markets(
    markets: Iterable[Any],
    intent: NumberSearchIntent,
    *,
    withheld_by_market: Mapping[int, set[int]] | None = None,
    now: datetime | None = None,
    limit: int = NUMBER_SEARCH_RESULT_LIMIT,
    counts_out: dict[str, int] | None = None,
) -> list[NumberSearchMatch]:
    """Select and rank up to `limit` qualifying markets for a number search."""
    now_utc = _utc_dt(now) or datetime.now(timezone.utc)
    market_list = list(markets)
    sibling_ladder_groups = _detect_sibling_ladder_groups(market_list)
    withheld_map = withheld_by_market or {}
    if counts_out is not None:
        counts_out.update(
            {
                "0_pool": len(market_list),
                "1_category_match": 0,
                "2_not_excluded": 0,
                "3_fresh_legs": 0,
                "4_shape_relation": 0,
                "5_field_or_yesno_valid": 0,
                "6_threshold_match": 0,
            }
        )

    matches: list[NumberSearchMatch] = []
    for market in market_list:
        mid = int(getattr(market, "id", 0))
        match = _evaluate_market(
            market,
            intent,
            withheld_ids=withheld_map.get(mid, set()),
            now=now_utc,
            sibling_ladder_groups=sibling_ladder_groups,
            counts_out=counts_out,
        )
        if match is not None:
            matches.append(match)

    matches.sort(key=lambda m: m.sort_key)
    selected: list[NumberSearchMatch] = []
    seen_groups: set[str] = set()
    for match in matches:
        gid = getattr(match.market, "group_id", None)
        gid_key = str(gid).strip() if gid else ""
        if gid_key:
            if gid_key in seen_groups:
                continue
            seen_groups.add(gid_key)
        selected.append(match)
        if len(selected) >= limit:
            break
    return selected

"""Finished-game one-step player-prop ladder thinning (#14022, Ruling 487: A).

On finished games only (live and upcoming payloads are untouched), a
one-step player-prop ladder keeps:

1. The two steps bracketing the actual result (e.g. for 141: ``141+`` and
   ``142+``; one boundary step if the result falls below the lowest step or at
   or above the highest step).
2. Every tenth step (round numbers: ``threshold % 10 == 0``), EXCEPT when a
   non-protected sibling market for the same ``(player, stat, side)`` already
   lists its own round-number / milestone ladder — in which case those sibling
   steps stay as they are and the one-step ladder keeps only the bracket steps.

Runs inside ``_build_game_markets`` assembly BEFORE building/grading individual
outcomes so dropped steps are never constructed or graded.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import defaultdict
from decimal import Decimal
from typing import Any, Callable, Iterable, Mapping, Optional, Pattern, Sequence

MIN_ONE_STEP_RUNGS = 15
_MIN_ONE_STEP_RATIO = 0.8


def _opt_str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _opt_real_str(value: Any) -> Optional[str]:
    return value if isinstance(value, str) else None


def _opt_num(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return None
    return value if isinstance(value, (int, float, Decimal)) else None

_NON_OTHER_MARKET_TYPES = frozenset(
    {
        "game_total",
        "half_total",
        "quarter_total",
        "team_total",
        "player_prop",
        "spread",
        "half_spread",
        "quarter_spread",
        "half_winner",
        "quarter_winner",
        "h2h",
        "3ball",
    }
)


def is_one_step_ladder(thresholds: Sequence[int]) -> bool:
    """Return True when sorted distinct integer thresholds form a 1-step ladder."""
    if len(thresholds) < MIN_ONE_STEP_RUNGS:
        return False
    diffs = [thresholds[i + 1] - thresholds[i] for i in range(len(thresholds) - 1)]
    if not diffs:
        return False
    one_step_edges = sum(1 for d in diffs if d == 1)
    return (one_step_edges / len(diffs)) >= _MIN_ONE_STEP_RATIO


def _integer_threshold(raw: Optional[float]) -> Optional[int]:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or not val.is_integer():
        return None
    return int(round(val))


def _bracket_from_actual(
    sorted_ints: Sequence[int],
    actual: float,
) -> set[int]:
    """Return the 1 or 2 integer thresholds bracketing ``actual``."""
    idx = bisect_right(sorted_ints, actual)
    kept: set[int] = set()
    if idx > 0:
        kept.add(sorted_ints[idx - 1])
    if idx < len(sorted_ints):
        kept.add(sorted_ints[idx])
    return kept


def _bracket_from_venue_settlement(
    sorted_ints: Sequence[int],
    outcomes_by_thr: Mapping[int, Sequence[Any]],
    *,
    side: str,
    authority_tier: Callable[[Optional[str]], int],
    min_tier: int,
) -> Optional[set[int]]:
    """Derive exact bracket thresholds from monotone venue settlement verdicts.

    Returns ``None`` if settlement evidence is incomplete, contradictory, or
    non-monotone so the caller can fail open safely.
    """
    verdict_by_idx: dict[int, bool] = {}
    for idx, thr in enumerate(sorted_ints):
        verdicts: set[bool] = set()
        for o in outcomes_by_thr.get(thr, ()):
            won = getattr(o, "is_winner", None)
            if won is not True and won is not False:
                continue
            if authority_tier(_opt_real_str(getattr(o, "resolution_source", None))) < min_tier:
                continue
            over_won = (not won) if side == "under" else won
            verdicts.add(over_won)
        if len(verdicts) > 1:
            return None
        if len(verdicts) == 1:
            verdict_by_idx[idx] = next(iter(verdicts))

    if not verdict_by_idx:
        return None

    settled_indices = sorted(verdict_by_idx)
    if settled_indices != list(range(len(sorted_ints))):
        # Wait to collapse unless the transition boundary itself is adjacent
        # and settled on both sides (or strictly monotone at an edge).
        true_indices = [i for i in settled_indices if verdict_by_idx[i] is True]
        false_indices = [i for i in settled_indices if verdict_by_idx[i] is False]
        if true_indices and false_indices:
            max_true = max(true_indices)
            min_false = min(false_indices)
            if min_false != max_true + 1:
                return None
            return {sorted_ints[max_true], sorted_ints[min_false]}
        if (
            len(settled_indices) == len(sorted_ints)
            or (true_indices and sorted_ints[-1] in {sorted_ints[i] for i in true_indices})
            or (false_indices and sorted_ints[0] in {sorted_ints[i] for i in false_indices})
        ):
            return {sorted_ints[-1]} if true_indices else {sorted_ints[0]}
        return None

    states = [verdict_by_idx[i] for i in range(len(sorted_ints))]
    seen_false = False
    last_true_idx: Optional[int] = None
    first_false_idx: Optional[int] = None
    for idx, over_won in enumerate(states):
        if over_won:
            if seen_false:
                return None
            last_true_idx = idx
        else:
            if not seen_false:
                first_false_idx = idx
            seen_false = True

    if last_true_idx is None:
        return {sorted_ints[0]}
    if first_false_idx is None:
        return {sorted_ints[-1]}
    return {sorted_ints[last_true_idx], sorted_ints[first_false_idx]}


def thin_finished_one_step_prop_outcomes(
    markets: Iterable[Any],
    outcomes_by_market: Mapping[int, Sequence[Any]],
    *,
    classify_market: Callable[..., str],
    is_team_stat_market: Callable[[str], bool],
    is_team_stat_line: Callable[[str, Optional[str]], bool],
    player_prop_re: Pattern[str],
    player_outcome_re: Pattern[str],
    is_scoring_race_market: Callable[[str], bool],
    is_kalshi_game_winner_series: Callable[[Optional[str]], bool],
    is_extra_innings_market: Callable[[str], bool],
    leg_names_its_own_subject: Callable[[Optional[str]], bool],
    placeholder_team_re: Pattern[str],
    extract_threshold: Callable[[str], Optional[float]],
    prop_player_and_stat: Callable[[Optional[str], Optional[str]], tuple[str, str]],
    prop_side: Callable[[Optional[str]], str],
    resolve_actual: Callable[[Any, Any], Optional[float]],
    authority_tier: Callable[[Optional[str]], int],
    is_protected_market: Callable[[Any], bool],
    is_empty_book_midpoint: Callable[[Any, Any, Any], bool],
    leg_price_refuted_by_its_book: Callable[[Any, Any], bool],
    has_no_real_price: Callable[[Sequence[Any]], bool],
) -> dict[int, list[Any]]:
    """Thin finished-game one-step player-prop ladders before building/grading.

    Preserves original ``outcomes_by_market`` keys and ordering for every other
    market and non-ladder outcome.
    """
    result: dict[int, list[Any]] = {
        mid: list(outs) for mid, outs in outcomes_by_market.items()
    }
    market_by_id = {m.id: m for m in markets}

    # Per-(market.id, player, stat, side) threshold buckets:
    # (oid) -> integer threshold, plus reverse map (thr -> outcomes).
    group_thr_by_oid: dict[tuple[int, str, str, str], dict[int, int]] = defaultdict(dict)
    group_outs_by_thr: dict[tuple[int, str, str, str], dict[int, list[Any]]] = defaultdict(
        lambda: defaultdict(list)
    )
    has_venue_round_ladder: set[tuple[str, str, str]] = set()

    for market in markets:
        m_name = _opt_str(getattr(market, "name", None))
        if placeholder_team_re.search(m_name):
            continue
        raw_outs = result.get(market.id, [])
        if not raw_outs:
            continue

        # Ignore markets with no real surviving price (mirroring loop gates).
        priced_outs = [
            o
            for o in raw_outs
            if not is_empty_book_midpoint(
                _opt_num(getattr(o, "current_probability", None)),
                _opt_num(getattr(o, "current_yes_bid", None)),
                _opt_num(getattr(o, "current_yes_ask", None)),
            )
            and not leg_price_refuted_by_its_book(market, o)
        ]
        if not priced_outs or has_no_real_price(
            [_opt_num(getattr(o, "current_probability", None)) for o in priced_outs]
        ):
            continue

        m_ext = _opt_real_str(getattr(market, "external_id", None))
        market_type = classify_market(m_name, external_id=m_ext)
        is_other_type = market_type not in _NON_OTHER_MARKET_TYPES
        if market_type not in ("player_prop", "team_total") and not is_other_type:
            continue

        market_threshold = (
            extract_threshold(m_name) if market_type == "player_prop" else None
        )
        m_prop_name_match = bool(
            is_other_type
            and player_prop_re.search(m_name)
            and not is_team_stat_market(m_name)
            and not is_scoring_race_market(m_name)
            and not is_kalshi_game_winner_series(m_ext)
            and not is_extra_innings_market(m_name)
        )

        for o in priced_outs:
            if _opt_num(getattr(o, "current_probability", None)) is None:
                continue
            o_name = _opt_str(getattr(o, "name", None))
            if not o_name or is_team_stat_line(m_name, o_name):
                continue

            if market_type == "team_total":
                if not leg_names_its_own_subject(o_name):
                    continue
                thr_raw = extract_threshold(o_name)
            elif market_type == "player_prop":
                thr_raw = extract_threshold(o_name)
                if thr_raw is None:
                    thr_raw = market_threshold
            else:
                # Both rescue paths inside `_build_game_markets`'s `else:` branch.
                if player_outcome_re.match(o_name):
                    thr_raw = extract_threshold(o_name)
                elif m_prop_name_match:
                    thr_raw = extract_threshold(o_name)
                else:
                    continue

            int_thr = _integer_threshold(thr_raw)
            if int_thr is None:
                continue
            player_key, stat_key = prop_player_and_stat(m_name, o_name)
            if not player_key:
                continue
            side = prop_side(o_name)
            gkey = (market.id, player_key, stat_key, side)
            group_thr_by_oid[gkey][o.id] = int_thr
            group_outs_by_thr[gkey][int_thr].append(o)

    one_step_groups: dict[tuple[int, str, str, str], list[int]] = {}
    for gkey, outs_by_thr in group_outs_by_thr.items():
        sorted_ints = sorted(outs_by_thr.keys())
        mid, player_key, stat_key, side = gkey
        if is_one_step_ladder(sorted_ints):
            one_step_groups[gkey] = sorted_ints
        elif len(sorted_ints) >= 2 and not is_protected_market(market_by_id[mid]):
            has_venue_round_ladder.add((player_key, stat_key, side))

    if not one_step_groups:
        return result

    drop_oids_by_market: dict[int, set[int]] = defaultdict(set)
    for gkey, sorted_ints in one_step_groups.items():
        mid, player_key, stat_key, side = gkey
        market = market_by_id[mid]
        outs_by_thr = group_outs_by_thr[gkey]
        sample_outcome = outs_by_thr[sorted_ints[0]][0]

        actual = resolve_actual(market, sample_outcome)
        bracket: Optional[set[int]] = None
        if (
            actual is not None
            and not isinstance(actual, bool)
            and math.isfinite(float(actual))
        ):
            actual_val = float(actual)
            bracket = _bracket_from_actual(sorted_ints, actual_val)
            # #6909 safety: if any kept bracket step carries classified venue
            # settlement contradicting the box score, intersect/union with the
            # venue settlement bracket if cleanly monotone (else fail open).
            contradicts = False
            for thr in bracket:
                expected_won = (actual_val < thr) if side == "under" else (actual_val >= thr)
                for o in outs_by_thr.get(thr, ()):
                    won = getattr(o, "is_winner", None)
                    if (
                        (won is True or won is False)
                        and authority_tier(_opt_real_str(getattr(o, "resolution_source", None))) >= 1
                        and won is not expected_won
                    ):
                        contradicts = True
                        break
                if contradicts:
                    break
            if contradicts:
                venue_bracket = _bracket_from_venue_settlement(
                    sorted_ints,
                    outs_by_thr,
                    side=side,
                    authority_tier=authority_tier,
                    min_tier=1,
                )
                if venue_bracket is None:
                    continue
                bracket = bracket | venue_bracket
        else:
            bracket = _bracket_from_venue_settlement(
                sorted_ints,
                outs_by_thr,
                side=side,
                authority_tier=authority_tier,
                min_tier=2,
            )

        if not bracket:
            # Fail open when result cannot be determined safely.
            continue

        keep_thresholds = set(bracket)
        if (player_key, stat_key, side) not in has_venue_round_ladder:
            keep_thresholds |= {t for t in sorted_ints if t % 10 == 0}

        for oid, thr in group_thr_by_oid[gkey].items():
            if thr not in keep_thresholds:
                drop_oids_by_market[mid].add(oid)

    for mid, drop_oids in drop_oids_by_market.items():
        if drop_oids:
            result[mid] = [o for o in result[mid] if o.id not in drop_oids]

    return result

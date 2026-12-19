"""#14671 Group 6 + inline calibration guard: scan full calibration & source copy surface with List-7 allow-list."""

from __future__ import annotations

import ast
import inspect
import re

from app.config.win_prob_sources import WIN_PROB_SOURCES
from app.routes import feed as feed_route
from app.routes.user import TeamFuturesScreenUnavailableError, TeamFuturesTimeoutError
from app.tasks import calibration_paired_publication as cpp
from app.tasks import precompute_calibration as pc
from app.utils import calibration_coverage_bridge as ccb

_PRICE_WORD_RE = re.compile(r"\bpric(?:e|es|ed)\b", re.IGNORECASE)
_BID_WORD_RE = re.compile(r"\b(?:un)?bid(?:s|ding)?\b", re.IGNORECASE)

# Explicit List-7 allow-list for the remaining occurrences of `price/prices/priced`
# in calibration & source copy (zero "not in list 7" entries remain).
_CORRECTION_ALLOWLIST: dict[tuple[str, str], tuple[int, str]] = {
    (
        "Prices nobody could have traded at",
        "title",
    ): (
        1,
        "list 7 'No ruling · Price of goods or contract trading' (backend/app/tasks/precompute_calibration.py:1295)",
    ),
    (
        "Prices nobody could have traded at",
        "description",
    ): (
        3,
        "list 7 'No ruling · Price of goods or contract trading' (backend/app/tasks/precompute_calibration.py:1297)",
    ),
    (
        "A price ladder is one forecast, not forty",
        "title",
    ): (
        1,
        "list 7 'No ruling · Price of goods or contract trading' (backend/app/tasks/precompute_calibration.py:1314)",
    ),
}

_RULE_TEXT_ALLOWLIST: dict[str, tuple[int, str]] = {
    "PLAYER_PROPS_PLACEHOLDER_RULE_TEXT": (
        1,
        "list 7 'No ruling · Price of goods or contract trading' ('1 minus a price the Over leg never traded')",
    ),
    "WEATHER_WIDE_SPREAD_RULE_TEXT": (
        1,
        "list 7 'No ruling · Price of goods or contract trading' ('no real price discovery at its midpoint')",
    ),
}

_WIN_PROB_SOURCES_ALLOWLIST: dict[tuple[str, str], tuple[int, str]] = {
    (
        "kalshi",
        "methodology",
    ): (
        1,
        "list 7 'No ruling · Price of goods or contract trading' ($0/$1 contract settlement price)",
    ),
    (
        "polymarket",
        "methodology",
    ): (
        3,
        "list 7 'No ruling · Price of goods or contract trading' ($0.00-$1.00 CLOB contract trading prices)",
    ),
}


def _extract_payload_subdict_str(func, outer_key: str, inner_key: str) -> str:
    tree = ast.parse(inspect.getsource(func))
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            outer_pairs = {
                k.value: v
                for k, v in zip(node.keys, node.values)
                if isinstance(k, ast.Constant) and isinstance(k.value, str)
            }
            sub = outer_pairs.get(outer_key)
            if isinstance(sub, ast.Dict):
                sub_pairs = {
                    k.value: v
                    for k, v in zip(sub.keys, sub.values)
                    if isinstance(k, ast.Constant) and isinstance(k.value, str)
                }
                val = sub_pairs.get(inner_key)
                if isinstance(val, ast.Constant) and isinstance(val.value, str):
                    return val.value
    raise AssertionError(f"Could not extract {outer_key}.{inner_key} string literal")


def test_win_prob_sources_price_wording_matches_list7_allowlist():
    """All WIN_PROB_SOURCES display/prose strings keep price words only for List-7 contract trading."""
    seen: dict[tuple[str, str], int] = {}
    for source_key, entry in WIN_PROB_SOURCES.items():
        for field in ("display_name", "description", "methodology", "attribution_name"):
            val = entry.get(field)
            if isinstance(val, str):
                hits = _PRICE_WORD_RE.findall(val)
                if hits:
                    seen[(source_key, field)] = len(hits)

    assert set(seen) == set(_WIN_PROB_SOURCES_ALLOWLIST), (
        f"WIN_PROB_SOURCES price mismatch: "
        f"extra={set(seen) - set(_WIN_PROB_SOURCES_ALLOWLIST)}, "
        f"missing={set(_WIN_PROB_SOURCES_ALLOWLIST) - set(seen)}"
    )
    for key, count in seen.items():
        expected, reason = _WIN_PROB_SOURCES_ALLOWLIST[key]
        assert reason
        assert count == expected, f"{key} count {count} != {expected}"


def test_all_calibration_corrections_and_rule_texts_are_covered_by_price_guard():
    seen_corrections: dict[tuple[str, str], int] = {}
    for row in pc.CALIBRATION_CORRECTIONS:
        title = row["title"]
        for field in ("title", "description"):
            hits = _PRICE_WORD_RE.findall(row[field])
            if hits:
                seen_corrections[(title, field)] = len(hits)

    seen_rules: dict[str, int] = {}
    rule_names = [
        name
        for name in sorted(dir(pc))
        if name.endswith("_RULE_TEXT") and isinstance(getattr(pc, name), str)
    ]
    assert rule_names, "expected *_RULE_TEXT constants in precompute_calibration"
    for name in rule_names:
        hits = _PRICE_WORD_RE.findall(getattr(pc, name))
        if hits:
            seen_rules[name] = len(hits)

    assert set(seen_corrections) == set(_CORRECTION_ALLOWLIST), (
        f"unexpected or stale correction price uses: "
        f"extra={set(seen_corrections) - set(_CORRECTION_ALLOWLIST)}, "
        f"missing={set(_CORRECTION_ALLOWLIST) - set(seen_corrections)}"
    )
    for key, count in seen_corrections.items():
        expected, reason = _CORRECTION_ALLOWLIST[key]
        assert reason
        assert count == expected, f"{key} count {count} != {expected}"

    assert set(seen_rules) == set(_RULE_TEXT_ALLOWLIST), (
        f"unexpected or stale *_RULE_TEXT price uses: "
        f"extra={set(seen_rules) - set(_RULE_TEXT_ALLOWLIST)}, "
        f"missing={set(_RULE_TEXT_ALLOWLIST) - set(seen_rules)}"
    )
    for name, count in seen_rules.items():
        expected, reason = _RULE_TEXT_ALLOWLIST[name]
        assert reason
        assert count == expected, f"{name} count {count} != {expected}"

    total = (
        sum(seen_corrections.values())
        + sum(seen_rules.values())
        + sum(_WIN_PROB_SOURCES_ALLOWLIST[k][0] for k in _WIN_PROB_SOURCES_ALLOWLIST)
    )
    assert total == 11


def test_inline_calibration_payload_and_census_rules_have_no_price_copy():
    """Inline filter, coverage bridge, reachability tier, and paired-accuracy copy omit 'price'."""
    inline_strings = {
        "writer_bar_filter.relation_to_liquidity_filter": _extract_payload_subdict_str(
            pc.compute_calibration_payload,
            "writer_bar_filter",
            "relation_to_liquidity_filter",
        ),
        "exclusion_symmetry.note": _extract_payload_subdict_str(
            pc.compute_calibration_payload,
            "exclusion_symmetry",
            "note",
        ),
        "heuristic_filter.rule": _extract_payload_subdict_str(
            pc.compute_calibration_payload,
            "heuristic_filter",
            "rule",
        ),
        "truth_evidence.rule": pc._build_truth_evidence(
            None,
            mex_normalized_markets=0,
            mex_published_markets=0,
            published_outcomes=0,
            published_questions=0,
        )["rule"],
        "coverage_unit_rule": ccb.COVERAGE_UNIT_RULE,
        "observation_unit_rule": ccb.OBSERVATION_UNIT_RULE,
        "resolved_unit_rule": ccb.RESOLVED_UNIT_RULE,
    }
    for source_key, meta in pc.SOURCE_LIQUIDITY_EXCLUSIONS.items():
        for field, val in meta.items():
            if isinstance(val, str):
                inline_strings[f"SOURCE_LIQUIDITY_EXCLUSIONS.{source_key}.{field}"] = val
    for key, rule in ccb.BRIDGE_RUNGS:
        inline_strings[f"BRIDGE_RUNGS.{key}"] = rule
    for key, rule in ccb.REACHABILITY_TIERS:
        inline_strings[f"REACHABILITY_TIERS.{key}"] = rule
    for key, val in cpp._policy().items():
        if isinstance(val, str):
            inline_strings[f"paired_accuracy.policy.{key}"] = val

    for name, text in inline_strings.items():
        assert not _PRICE_WORD_RE.search(text), f"{name} kept price copy: {text!r}"


def test_shared_teams_error_feed_edition_and_cleaned_titles_have_no_price_or_tracker_copy():
    """Checker #14805 copy guard: shared-teams error, feed edition doc, and titles stay clean."""
    edition_doc = inspect.signature(feed_route.get_feed).parameters["edition"].default.description
    texts = {
        "TeamFuturesScreenUnavailableError.detail": TeamFuturesScreenUnavailableError().detail,
        "TeamFuturesTimeoutError.detail": TeamFuturesTimeoutError().detail,
        "get_feed.edition.description": edition_doc,
    }
    for name, text in texts.items():
        assert text
        assert not _PRICE_WORD_RE.search(text), f"{name} kept price copy: {text!r}"
        assert not _BID_WORD_RE.search(text), f"{name} kept bid/unbid copy: {text!r}"
        assert not re.search(r"(?:Queue\s*#|T4-B2|#5102)", text), (
            f"{name} leaked tracker reference: {text!r}"
        )

    for row in pc.CALIBRATION_CORRECTIONS:
        assert not _BID_WORD_RE.search(row["title"]), (
            f"CALIBRATION_CORRECTIONS title kept bid/unbid copy: {row['title']!r}"
        )
        assert not re.search(r"(?:Queue\s*#|#\d+)", row["title"]), (
            f"CALIBRATION_CORRECTIONS title leaked tracker reference: {row['title']!r}"
        )
"""Guard #14671 Group 9/9 + inline calibration guard: scan server copy surfaces for exchange venue names."""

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
from app.utils.calibration_source_labels import CALIBRATION_SOURCE_LABELS
from app.utils.registered_futures_pairs import REGISTERED_FUTURES_PAIRS

_VENUE_RE = re.compile(r"\b(?:kalshi|polymarket)\b", re.IGNORECASE)

# Titles preserved as lookup keys for the website's title override map (cleaned in #14805).
_ALLOWED_TITLE_KEYS: dict[str, tuple[int, str]] = {}

# Untouched module-level *_RULE_TEXT constants not in List 7.
_RULE_TEXT_ALLOWLIST: dict[str, tuple[int, str]] = {
    "DRAW_AUTHORITY_RULE_TEXT": (2, "not in list 7"),
    "ESPORTS_MULTI_BUNDLE_RULE_TEXT": (1, "not in list 7"),
    "KALSHI_PROP_THRESHOLD_RULE_TEXT": (1, "not in list 7"),
    "PLAYER_PROPS_PLACEHOLDER_RULE_TEXT": (1, "not in list 7"),
    "WEATHER_WIDE_SPREAD_RULE_TEXT": (1, "not in list 7"),
}

# Comparative asymmetry disclosures that explicitly contrast both named sources.
_LIQUIDITY_EXCLUSIONS_ALLOWLIST: dict[tuple[str, str], tuple[int, str]] = {
    ("polymarket", "asymmetry_note"): (
        2,
        "compares two named sources side by side, so each must be named",
    ),
}
_EXCLUSION_SYMMETRY_NOTE_EXPECTED: tuple[int, str] = (
    2,
    "compares two named sources side by side, so each must be named",
)
_INLINE_BRIDGE_ALLOWLIST: dict[str, tuple[int, str]] = {
    "BRIDGE_RUNGS.phantom_liquidity": (
        2,
        "compares two named sources side by side, so each must be named",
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


def test_win_prob_sources_prose_has_no_venue_names():
    """All WIN_PROB_SOURCES prose descriptions and methodologies stay venue-neutral; credits stay."""
    assert WIN_PROB_SOURCES["kalshi"]["display_name"] == "Kalshi"
    assert WIN_PROB_SOURCES["kalshi"]["attribution_name"] == "Kalshi"
    assert WIN_PROB_SOURCES["polymarket"]["display_name"] == "Polymarket"
    assert WIN_PROB_SOURCES["polymarket"]["attribution_name"] == "Polymarket"

    for key, entry in WIN_PROB_SOURCES.items():
        for field in ("description", "methodology"):
            text = entry.get(field)
            if isinstance(text, str):
                assert not _VENUE_RE.search(text), f"{key}.{field} kept venue copy: {text!r}"


def test_calibration_source_labels_keep_allowed_credits():
    """Source badge labels remain explicit attribution labels."""
    assert CALIBRATION_SOURCE_LABELS["kalshi"] == "Kalshi"
    assert CALIBRATION_SOURCE_LABELS["polymarket"] == "Polymarket"


def test_registered_futures_settlement_notes_have_no_venue_names():
    """Every RegisteredFuturesPair.settlement_note stays venue-neutral."""
    assert REGISTERED_FUTURES_PAIRS
    for pair in REGISTERED_FUTURES_PAIRS:
        assert not _VENUE_RE.search(pair.settlement_note), (
            f"{pair.title!r} settlement_note kept venue copy: {pair.settlement_note!r}"
        )


def test_calibration_corrections_venue_guard_with_title_allowlist():
    """All calibration correction descriptions omit venue names; title overrides match allow-list."""
    seen_titles: dict[str, int] = {}
    for row in pc.CALIBRATION_CORRECTIONS:
        desc = row["description"]
        assert not _VENUE_RE.search(desc), (
            f"CALIBRATION_CORRECTIONS[{row['title']!r}].description kept venue copy: {desc!r}"
        )
        title_hits = _VENUE_RE.findall(row["title"])
        if title_hits:
            seen_titles[row["title"]] = len(title_hits)

    assert set(seen_titles) == set(_ALLOWED_TITLE_KEYS), (
        f"title mismatch: extra={set(seen_titles) - set(_ALLOWED_TITLE_KEYS)}, "
        f"missing={set(_ALLOWED_TITLE_KEYS) - set(seen_titles)}"
    )
    for title, count in seen_titles.items():
        expected, reason = _ALLOWED_TITLE_KEYS[title]
        assert reason
        assert count == expected, f"{title!r}: count {count} != {expected}"


def test_all_calibration_rule_texts_venue_guard_with_allowlist():
    """Every module-level *_RULE_TEXT in precompute_calibration respects the venue allow-list."""
    seen_rules: dict[str, int] = {}
    rule_names = [
        name
        for name in sorted(dir(pc))
        if name.endswith("_RULE_TEXT") and isinstance(getattr(pc, name), str)
    ]
    assert rule_names, "expected *_RULE_TEXT constants in precompute_calibration"
    for name in rule_names:
        hits = _VENUE_RE.findall(getattr(pc, name))
        if hits:
            seen_rules[name] = len(hits)

    assert set(seen_rules) == set(_RULE_TEXT_ALLOWLIST), (
        f"*_RULE_TEXT mismatch: extra={set(seen_rules) - set(_RULE_TEXT_ALLOWLIST)}, "
        f"missing={set(_RULE_TEXT_ALLOWLIST) - set(seen_rules)}"
    )
    for name, count in seen_rules.items():
        expected, reason = _RULE_TEXT_ALLOWLIST[name]
        assert reason
        assert count == expected, f"{name}: count {count} != {expected}"


def test_comparative_asymmetry_notes_and_inline_calibration_venue_allowlist():
    """Only explicit side-by-side comparisons in exclusion/bridge/inline copy name venues."""
    seen_exclusions: dict[tuple[str, str], int] = {}
    for source_key, meta in pc.SOURCE_LIQUIDITY_EXCLUSIONS.items():
        for field, val in meta.items():
            if isinstance(val, str):
                hits = _VENUE_RE.findall(val)
                if hits:
                    seen_exclusions[(source_key, field)] = len(hits)

    assert set(seen_exclusions) == set(_LIQUIDITY_EXCLUSIONS_ALLOWLIST), (
        f"SOURCE_LIQUIDITY_EXCLUSIONS mismatch: "
        f"extra={set(seen_exclusions) - set(_LIQUIDITY_EXCLUSIONS_ALLOWLIST)}, "
        f"missing={set(_LIQUIDITY_EXCLUSIONS_ALLOWLIST) - set(seen_exclusions)}"
    )
    for key, count in seen_exclusions.items():
        expected, reason = _LIQUIDITY_EXCLUSIONS_ALLOWLIST[key]
        assert reason
        assert count == expected, f"{key}: count {count} != {expected}"

    symmetry_note = _extract_payload_subdict_str(
        pc.compute_calibration_payload,
        "exclusion_symmetry",
        "note",
    )
    expected_sym, reason_sym = _EXCLUSION_SYMMETRY_NOTE_EXPECTED
    assert reason_sym
    sym_hits = _VENUE_RE.findall(symmetry_note)
    assert len(sym_hits) == expected_sym, f"exclusion_symmetry.note hits={len(sym_hits)}"

    inline_strings = {
        "writer_bar_filter.relation_to_liquidity_filter": _extract_payload_subdict_str(
            pc.compute_calibration_payload,
            "writer_bar_filter",
            "relation_to_liquidity_filter",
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
    for key, rule in ccb.BRIDGE_RUNGS:
        inline_strings[f"BRIDGE_RUNGS.{key}"] = rule
    for key, rule in ccb.REACHABILITY_TIERS:
        inline_strings[f"REACHABILITY_TIERS.{key}"] = rule
    for key, val in cpp._policy().items():
        if isinstance(val, str):
            inline_strings[f"paired_accuracy.policy.{key}"] = val

    seen_inline: dict[str, int] = {}
    for name, text in inline_strings.items():
        hits = _VENUE_RE.findall(text)
        if hits:
            seen_inline[name] = len(hits)

    assert set(seen_inline) == set(_INLINE_BRIDGE_ALLOWLIST), (
        f"inline calibration venue mismatch: "
        f"extra={set(seen_inline) - set(_INLINE_BRIDGE_ALLOWLIST)}, "
        f"missing={set(_INLINE_BRIDGE_ALLOWLIST) - set(seen_inline)}"
    )
    for name, count in seen_inline.items():
        expected, reason = _INLINE_BRIDGE_ALLOWLIST[name]
        assert reason
        assert count == expected, f"{name}: count {count} != {expected}"


def test_shared_teams_error_and_feed_edition_doc_have_no_venue_names():
    """Checker #14805 copy guard: shared-teams errors and feed edition docs stay venue-neutral."""
    edition_doc = inspect.signature(feed_route.get_feed).parameters["edition"].default.description
    texts = {
        "TeamFuturesScreenUnavailableError.detail": TeamFuturesScreenUnavailableError().detail,
        "TeamFuturesTimeoutError.detail": TeamFuturesTimeoutError().detail,
        "get_feed.edition.description": edition_doc,
    }
    for name, text in texts.items():
        assert text
        assert not _VENUE_RE.search(text), f"{name} kept venue copy: {text!r}"
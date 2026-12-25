"""Zero-latency product bridge turning pre-scored markets and combos into cards & bundles.

All functions in this module are pure, deterministic, and perform zero network or
LLM calls so they are safe on request paths and in offline/cloud batch jobs.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import replace
from enum import Enum
from functools import lru_cache
from typing import Any, Final, Iterable, Iterator, Mapping, Sequence

from app.utils.capture_census import NO_VOLUME_SOURCES
from app.utils.card_surfaces import (
    GAME_CARD_TYPE,
    Decision,
    Surface,
    decide,
    one_claim_at_two_marks,
)
from app.utils.card_surfaces import Reason as SurfaceReason
from app.utils.daily_label_set import is_placeholder_card_text
from app.utils.graded_card import (
    is_complement_pair,
    rendered_card_percents,
    rendered_percent,
)
from app.utils.live_taste_model import (
    is_live_taste_scoring_enabled,
    reciprocal_mention_details,
    score_pair_taste,
    score_standalone_taste,
)

logger = logging.getLogger(__name__)

PLAYABLE_CARD_MODES: frozenset[str] = frozenset(
    {"game_hidden_odds", "game_with_reveal", "discover"}
)

ALLOWED_COMBINATION_GENERATORS: frozenset[str] = frozenset(
    {
        "G1_parallel_family",
        "G2_persona_crossroads",
        "G5b_longshot_yardstick",
        "G6_llm_scout",
        "G1_same_entity_fate",
        "G2_same_city_state_bridge",
        "G3_shared_numeric_timeline",
        "G4_cross_arena_marquee",
        "G5_david_vs_goliath_foil",
    }
)

SLEEPER_CATEGORIES: frozenset[str] = frozenset(
    {
        "science_weird_religion",
        "entertainment_celebrity",
        "odd",
        "culture",
    }
)

_MAX_PREVIEW_ROWS = 12
_MAX_PROMPT_LEN = 500
_MAX_CATEGORY_LEN = 60
_MAX_DATE_LINE_LEN = 80
_MAX_LABEL_LEN = 240
_MAX_DISPLAY_VALUE_LEN = 18
_MAX_FOOTER_LEN = 600
_DRAFT_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,119}$")

_INTERNAL_STUDY_MARKERS: tuple[str, ...] = (
    "blind research",
    "wave ",
    "combinations · ",
    "grade the pairing",
    "dull =",
    "keep =",
)

_CATEGORY_DISPLAY_MAP: dict[str, str] = {
    "science_weird_religion": "Culture",
    "entertainment_celebrity": "Culture",
    "entertainment": "Culture",
    "celebrity": "Culture",
    "pop_culture": "Culture",
    "pop culture": "Culture",
    "odd": "Culture",
    "weird": "Culture",
    "culture": "Culture",
    "awards": "Culture",
    "movies": "Culture",
    "music": "Culture",
    "sports": "Sports",
    "sport": "Sports",
    "tech": "Tech & AI",
    "technology": "Tech & AI",
    "ai": "Tech & AI",
    "tech_ai": "Tech & AI",
    "tech & ai": "Tech & AI",
    "politics": "Politics",
    "geopolitics": "Politics",
    "elections": "Politics",
    "economics": "Economics",
    "economy": "Economics",
    "finance": "Economics",
    "markets": "Economics",
    "weather": "Weather",
    "climate": "Weather",
    "science": "Science",
    "business": "Business",
}

# Longest/most specific verbose award clauses first so replacements never overlap badly.
_AWARD_PHRASE_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\bfor\s+Outstanding\s+Performance\s+by\s+a\s+Male\s+Actor\s+in\s+a\s+Leading\s+Role\b",
            re.IGNORECASE,
        ),
        "Lead Actor",
    ),
    (
        re.compile(
            r"\bfor\s+Outstanding\s+Performance\s+by\s+a\s+Female\s+Actor\s+in\s+a\s+Leading\s+Role\b",
            re.IGNORECASE,
        ),
        "Lead Actress",
    ),
    (
        re.compile(
            r"\bfor\s+Outstanding\s+Performance\s+by\s+a\s+Male\s+Actor\s+in\s+a\s+Supporting\s+Role\b",
            re.IGNORECASE,
        ),
        "Supporting Actor",
    ),
    (
        re.compile(
            r"\bfor\s+Outstanding\s+Performance\s+by\s+a\s+Female\s+Actor\s+in\s+a\s+Supporting\s+Role\b",
            re.IGNORECASE,
        ),
        "Supporting Actress",
    ),
    (
        re.compile(
            r"\bfor\s+Outstanding\s+Performance\s+by\s+a\s+Cast\s+in\s+a\s+Motion\s+Picture\b",
            re.IGNORECASE,
        ),
        "Best Cast",
    ),
    (
        re.compile(
            r"\bfor\s+Outstanding\s+Performance\s+by\s+an\s+Ensemble\s+in\s+a\s+Drama\s+Series\b",
            re.IGNORECASE,
        ),
        "Drama Ensemble",
    ),
    (
        re.compile(
            r"\bfor\s+Outstanding\s+Performance\s+by\s+an\s+Ensemble\s+in\s+a\s+Comedy\s+Series\b",
            re.IGNORECASE,
        ),
        "Comedy Ensemble",
    ),
    (
        re.compile(
            r"\bfor\s+Outstanding\s+Performance\s+by\s+a\s+Male\s+Actor\s+in\s+a\s+Drama\s+Series\b",
            re.IGNORECASE,
        ),
        "Drama Actor",
    ),
    (
        re.compile(
            r"\bfor\s+Outstanding\s+Performance\s+by\s+a\s+Female\s+Actor\s+in\s+a\s+Drama\s+Series\b",
            re.IGNORECASE,
        ),
        "Drama Actress",
    ),
    (
        re.compile(
            r"\bfor\s+Outstanding\s+Performance\s+by\s+a\s+Male\s+Actor\s+in\s+a\s+Comedy\s+Series\b",
            re.IGNORECASE,
        ),
        "Comedy Actor",
    ),
    (
        re.compile(
            r"\bfor\s+Outstanding\s+Performance\s+by\s+a\s+Female\s+Actor\s+in\s+a\s+Comedy\s+Series\b",
            re.IGNORECASE,
        ),
        "Comedy Actress",
    ),
    (
        re.compile(
            r"\bfor\s+Outstanding\s+Performance\s+by\s+a\s+Male\s+Actor\s+in\s+a\s+Television\s+Movie\s+or\s+Limited\s+Series\b",
            re.IGNORECASE,
        ),
        "Limited Series Actor",
    ),
    (
        re.compile(
            r"\bfor\s+Outstanding\s+Performance\s+by\s+a\s+Female\s+Actor\s+in\s+a\s+Television\s+Movie\s+or\s+Limited\s+Series\b",
            re.IGNORECASE,
        ),
        "Limited Series Actress",
    ),
    (
        re.compile(
            r"\bBest\s+Motion\s+Picture\s*[-–—]\s*Animated\b",
            re.IGNORECASE,
        ),
        "Animated Feature",
    ),
    (
        re.compile(
            r"\bBest\s+Score\s+Soundtrack\s+For\s+Visual\s+Media\b",
            re.IGNORECASE,
        ),
        "Best Score Soundtrack for Visual Media",
    ),
)

_NESTED_BOILERPLATE_RE = re.compile(
    r"\(\s*(?:includes?\s+film\s+(?:and|&)\s+(?:television|tv)|"
    r"film\s+(?:and|&)\s+(?:television|tv)|"
    r"if\s+applicable|or\s+equivalent|where\s+applicable)\s*\)",
    re.IGNORECASE,
)

_VERBOSE_AWARD_HINT_RE = re.compile(
    r"\b(?:winner|award|grammy|oscar|emmy|tony|golden\s+globe|outstanding\s+performance|"
    r"soundtrack|motion\s+picture|includes?\s+film|television)\b",
    re.IGNORECASE,
)

_WINNER_COLON_RE = re.compile(r"\bWinner\s*:\s*", re.IGNORECASE)
_AWARD_COMMA_JOIN_RE = re.compile(
    r"\s+(?=(?:Lead|Supporting)\s+(?:Actor|Actress)\b|Best\s+Cast\b|"
    r"(?:Drama|Comedy|Limited\s+Series)\s+(?:Ensemble|Actor|Actress)\b)"
)
_FRANCHISE_PREFIX_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9\s'&.-]{1,28}):\s+(.+)$")
_COMPACT_SECOND_PASS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\s+for\s+Visual\s+Media\b", re.IGNORECASE), ""),
    (re.compile(r"\bOriginal\s+Motion\s+Picture\s+", re.IGNORECASE), ""),
    (re.compile(r"\bMotion\s+Picture\b", re.IGNORECASE), "Film"),
    (re.compile(r"\bTelevision\b", re.IGNORECASE), "TV"),
)
_YES_NO_SET: frozenset[str] = frozenset({"yes", "no"})


def _collapse_ws(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _strip_unmatched_parens(text: str) -> str:
    """Drop only unmatched parentheses while preserving balanced pairs."""
    chars = list(text)
    keep = [True] * len(chars)
    stack: list[int] = []
    for idx, ch in enumerate(chars):
        if ch == "(":
            stack.append(idx)
        elif ch == ")":
            if stack:
                stack.pop()
            else:
                keep[idx] = False
    for idx in stack:
        keep[idx] = False
    return _collapse_ws("".join(ch for idx, ch in enumerate(chars) if keep[idx]))


def _split_top_level_parens(text: str) -> tuple[str, list[str], bool]:
    """Split text into outside-paren subject and list of balanced top-level paren bodies."""
    subject_parts: list[str] = []
    groups: list[str] = []
    current: list[str] = []
    depth = 0
    unbalanced = False

    for ch in text:
        if ch == "(":
            if depth == 0:
                current = []
            else:
                current.append(ch)
            depth += 1
        elif ch == ")":
            if depth == 0:
                unbalanced = True
                continue
            depth -= 1
            if depth == 0:
                body = _collapse_ws("".join(current))
                if body:
                    groups.append(body)
                current = []
            else:
                current.append(ch)
        else:
            if depth == 0:
                subject_parts.append(ch)
            else:
                current.append(ch)

    if depth > 0:
        unbalanced = True
        leftover = _collapse_ws("".join(current))
        if leftover:
            groups.append(leftover)

    subject = _collapse_ws("".join(subject_parts))
    return subject, groups, unbalanced


def _truncate_word_boundary(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    if max_len <= 1:
        return text[:max_len]
    budget = max_len - 1
    clipped = text[:budget].rstrip()
    if " " in clipped:
        word_cut = clipped.rsplit(" ", 1)[0].rstrip(" ,;:-—–")
        if word_cut:
            clipped = word_cut
    clipped = _strip_unmatched_parens(clipped)
    if len(clipped) > budget:
        clipped = clipped[:budget].rstrip()
    return f"{clipped}…"


def _clean_award_qualifier(raw_qual: str) -> str:
    cleaned = _collapse_ws(raw_qual)
    # Strip verbose nested eligibility/inclusion parentheticals first.
    cleaned = _NESTED_BOILERPLATE_RE.sub("", cleaned)
    # Flatten any remaining nested balanced parentheses cleanly.
    cleaned = cleaned.replace("(", " ").replace(")", " ")
    cleaned = _collapse_ws(cleaned)
    for pattern, repl in _AWARD_PHRASE_REPLACEMENTS:
        cleaned = pattern.sub(repl, cleaned)
    cleaned = _WINNER_COLON_RE.sub(", ", cleaned)
    cleaned = re.sub(r"\s+,\s*", ", ", cleaned)
    cleaned = _AWARD_COMMA_JOIN_RE.sub(", ", cleaned)
    cleaned = re.sub(r",\s*,+", ", ", cleaned)
    cleaned = re.sub(r"\s*,\s*$", "", cleaned)
    cleaned = re.sub(r"^\s*,\s*", "", cleaned)
    return _collapse_ws(cleaned)


def clean_reader_option_label(raw_title: str, *, max_len: int = 90) -> str:
    """Deterministically shorten verbose exchange option titles for readers.

    Handles nested parentheses, collapses verbose award descriptions, strips
    franchise prefixes only when needed to fit ``max_len``, and guarantees zero
    unmatched parentheses in the returned string.
    """
    limit = max(1, int(max_len))
    normalized = _collapse_ws(raw_title)
    if not normalized:
        return ""

    subject, groups, unbalanced = _split_top_level_parens(normalized)
    if not groups:
        cleaned = _strip_unmatched_parens(normalized)
        return _truncate_word_boundary(cleaned, limit) if len(cleaned) > limit else cleaned

    has_nested = any("(" in g or ")" in g for g in groups)
    is_verbose = (
        unbalanced
        or has_nested
        or len(normalized) > limit
        or any(
            len(g) > 18 or bool(_VERBOSE_AWARD_HINT_RE.search(g))
            for g in groups
        )
    )
    if not is_verbose:
        return normalized

    cleaned_groups = [c for g in groups if (c := _clean_award_qualifier(g))]
    if not cleaned_groups:
        result = _strip_unmatched_parens(subject or normalized)
        return _truncate_word_boundary(result, limit) if len(result) > limit else result

    qual = ", ".join(cleaned_groups)
    subj = _strip_unmatched_parens(subject)
    combined = f"{subj} — {qual}" if subj else qual

    if len(combined) > limit:
        compact_qual = qual
        for pattern, repl in _COMPACT_SECOND_PASS:
            compact_qual = _collapse_ws(pattern.sub(repl, compact_qual))
        combined = f"{subj} — {compact_qual}" if subj else compact_qual
        qual = compact_qual

    if len(combined) > limit and subj:
        prefix_match = _FRANCHISE_PREFIX_RE.match(subj)
        if prefix_match:
            short_subj = prefix_match.group(2).strip()
            candidate = f"{short_subj} — {qual}"
            if len(candidate) < len(combined):
                combined = candidate

    combined = _strip_unmatched_parens(combined)
    if len(combined) > limit:
        combined = _truncate_word_boundary(combined, limit)
    return combined


def _contains_internal_study_marker(text: str | None) -> str | None:
    if not text:
        return None
    low = text.lower()
    for marker in _INTERNAL_STUDY_MARKERS:
        if marker in low:
            return marker
    return None


def _assert_no_internal_study_labels(draft: Mapping[str, Any]) -> None:
    card = draft.get("card")
    if not isinstance(card, Mapping):
        return
    texts: list[tuple[str, str | None]] = [
        ("prompt_text", card.get("prompt_text")),
        ("sub_text", card.get("sub_text")),
        ("category", card.get("category")),
        ("date_line", card.get("date_line")),
        ("footer_note", card.get("footer_note")),
    ]
    for idx, row in enumerate(card.get("preview_rows") or ()):
        if isinstance(row, Mapping):
            texts.append((f"preview_rows[{idx}].label", row.get("label")))
            texts.append((f"preview_rows[{idx}].display_value", row.get("display_value")))
    for field_name, val in texts:
        marker = _contains_internal_study_marker(val)
        if marker is not None:
            raise ValueError(
                f"Internal study label {marker!r} is forbidden in {field_name}"
            )


def _normalize_category(raw: Any, *, daily_prefix: bool) -> str:
    text = _collapse_ws(raw)
    if text.lower().startswith("daily · "):
        base_raw = text[8:].strip()
    else:
        base_raw = text
    mapped = _CATEGORY_DISPLAY_MAP.get(base_raw.lower())
    if mapped is None:
        if base_raw and _contains_internal_study_marker(base_raw) is None and not is_placeholder_card_text(base_raw):
            mapped = base_raw.replace("_", " ").strip().title()
        else:
            mapped = "Culture"
    result = f"Daily · {mapped}" if daily_prefix else mapped
    return result[:_MAX_CATEGORY_LEN].strip()


_HIDDEN_ODDS_LEAK_RE = re.compile(
    r"\d|percent|pct|[%％﹪]",
    re.IGNORECASE,
)
_INTEGRAL_FLOAT_STR_RE = re.compile(r"^[-+]?\d+\.0+$")


def _extract_raw_probability(raw: Mapping[str, Any]) -> float | None:
    for prob_key in ("probability", "prob", "current_probability", "price"):
        if prob_key in raw and raw[prob_key] is not None:
            val = raw[prob_key]
            if isinstance(val, bool):
                raise ValueError(f"Boolean is not a valid {prob_key}")
            fval = float(val)
            if not math.isfinite(fval):
                raise ValueError(f"Non-finite {prob_key} value")
            if fval > 1.0:
                fval = fval / 100.0
            if not 0.0 <= fval <= 1.0:
                raise ValueError(f"Probability out of range: {fval}")
            return fval
    return None


def _parse_percent_int(raw: Mapping[str, Any]) -> int | None:
    if "percent" in raw and raw["percent"] is not None:
        val = raw["percent"]
        if isinstance(val, bool):
            raise ValueError("Boolean is not a valid percent")
        if isinstance(val, (int, float)):
            if not math.isfinite(float(val)):
                raise ValueError("Non-finite percent value")
            pct = int(rendered_percent(float(val) / 100.0) or 0)
        else:
            pct = int(rendered_percent(float(str(val).strip().rstrip("%")) / 100.0) or 0)
        if not 0 <= pct <= 100:
            raise ValueError(f"Percent out of range 0..100: {pct}")
        return pct

    fval = _extract_raw_probability(raw)
    if fval is not None:
        rendered = rendered_percent(fval)
        if rendered is None or not 0 <= rendered <= 100:
            raise ValueError(f"Probability out of range: {fval}")
        return int(rendered)
    return None


def _parse_probability_float(raw: Mapping[str, Any]) -> float | None:
    fval = _extract_raw_probability(raw)
    if fval is not None:
        return round(fval, 4)
    if "percent" in raw and raw["percent"] is not None:
        pct = _parse_percent_int(raw)
        if pct is not None:
            return round(pct / 100.0, 4)
    return None


def _sanitize_draft_id(raw: Any) -> str:
    candidate = _collapse_ws(raw)
    if not candidate:
        raise ValueError("Missing draft_id")
    candidate = re.sub(r"[^a-zA-Z0-9_.:-]+", "-", candidate).strip("-_.:")
    if not candidate or not candidate[0].isalnum():
        candidate = f"draft-{candidate}" if candidate else ""
    candidate = candidate[:120]
    if not _DRAFT_ID_RE.match(candidate):
        raise ValueError(f"Invalid draft_id: {raw!r}")
    return candidate


def _extract_raw_options(item: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw_list: Any = None
    for key in ("preview_rows", "options", "outcomes"):
        val = item.get(key)
        if val is not None:
            raw_list = val
            break
    if raw_list is None:
        raise ValueError("Card requires between 2 and 12 options")
    if not isinstance(raw_list, Sequence) or isinstance(raw_list, (str, bytes)):
        raise ValueError("Options must be a sequence of mappings")
    out: list[Mapping[str, Any]] = []
    for entry in raw_list:
        if not isinstance(entry, Mapping):
            raise ValueError(
                f"Each option must be a mapping, got {type(entry).__name__}"
            )
        out.append(entry)
    if len(out) > _MAX_PREVIEW_ROWS:
        raise ValueError(
            f"Too many options ({len(out)}); maximum allowed is {_MAX_PREVIEW_ROWS}"
        )
    if len(out) < 2:
        raise ValueError(f"Card requires at least 2 options, got {len(out)}")
    return out


def _derive_date_line(item: Mapping[str, Any], labels: Sequence[str]) -> str:
    for key in ("date_line", "resolution_date_label", "date_label", "date"):
        raw = _collapse_ws(item.get(key))
        if (
            raw
            and not is_placeholder_card_text(raw)
            and _contains_internal_study_marker(raw) is None
        ):
            return _truncate_word_boundary(raw, _MAX_DATE_LINE_LEN)
    if len(labels) == 2:
        if {lbl.lower() for lbl in labels} == _YES_NO_SET:
            return "Yes or no"
        return "Head-to-head"
    if len(labels) >= 3:
        return f"Pick 1 of {len(labels)}"
    return "Open market"


def _build_preview_rows(
    raw_options: Sequence[Mapping[str, Any]],
    *,
    mode: str,
) -> list[dict[str, Any]]:
    if len(raw_options) > _MAX_PREVIEW_ROWS:
        raise ValueError(
            f"Too many options ({len(raw_options)}); maximum allowed is {_MAX_PREVIEW_ROWS}"
        )

    parsed: list[tuple[str, str, Mapping[str, Any]]] = []
    for opt in raw_options:
        raw_label = _collapse_ws(
            opt.get("label")
            or opt.get("title")
            or opt.get("name")
            or opt.get("outcome_name")
        )
        if not raw_label or is_placeholder_card_text(raw_label):
            raise ValueError(f"Placeholder or empty option label: {raw_label!r}")
        cleaned_label = clean_reader_option_label(raw_label, max_len=90)
        if not cleaned_label or is_placeholder_card_text(cleaned_label):
            raise ValueError(f"Cleaned option label is empty/placeholder: {raw_label!r}")
        parsed.append((raw_label, cleaned_label, opt))

    # Disambiguate colliding cleaned labels ONLY when their source metadata genuinely differs.
    counts: dict[str, int] = {}
    for _, cleaned, _ in parsed:
        counts[cleaned] = counts.get(cleaned, 0) + 1

    final_labels: list[str] = []
    seen_labels: set[str] = set()
    for idx, (raw_label, cleaned, opt) in enumerate(parsed):
        label = cleaned
        if counts[cleaned] > 1:
            same_cleaned = [p for p in parsed if p[1] == cleaned]
            distinct_raws = {p[0].lower() for p in same_cleaned}
            disamb = _collapse_ws(
                opt.get("disambiguator")
                or opt.get("subtitle")
                or opt.get("category")
                or opt.get("market_id")
            )
            if disamb:
                label = _truncate_word_boundary(f"{cleaned} ({disamb})", _MAX_LABEL_LEN)
            elif len(distinct_raws) > 1:
                label = _truncate_word_boundary(raw_label, _MAX_LABEL_LEN)
            if label in seen_labels:
                raise ValueError(f"Duplicate preview row label: {label!r}")
        elif label in seen_labels:
            raise ValueError(f"Duplicate preview row label: {label!r}")
        seen_labels.add(label)
        final_labels.append(label)

    complement_percents: dict[int, int] = {}
    if (
        mode != "game_hidden_odds"
        and len(parsed) == 2
        and {lbl.lower() for lbl in final_labels} == _YES_NO_SET
        and all("percent" not in opt or opt["percent"] is None for _, _, opt in parsed)
    ):
        raw_probs = [_extract_raw_probability(opt) for _, _, opt in parsed]
        if (
            raw_probs[0] is not None
            and raw_probs[1] is not None
            and is_complement_pair(raw_probs)
        ):
            order = [0, 1] if raw_probs[0] >= raw_probs[1] else [1, 0]
            pair_pcts = rendered_card_percents(
                [raw_probs[order[0]], raw_probs[order[1]]]
            )
            if (
                len(pair_pcts) == 2
                and pair_pcts[0] is not None
                and pair_pcts[1] is not None
            ):
                complement_percents[order[0]] = int(pair_pcts[0])
                complement_percents[order[1]] = int(pair_pcts[1])

    rows: list[dict[str, Any]] = []
    for idx, (label, (_, _, opt)) in enumerate(zip(final_labels, parsed, strict=True)):
        if mode == "game_hidden_odds":
            raw_dv = opt.get("display_value")
            if not isinstance(raw_dv, str) or not raw_dv.strip():
                dv = "Hidden"
            else:
                candidate = raw_dv.strip()
                if _HIDDEN_ODDS_LEAK_RE.search(candidate):
                    dv = "Hidden"
                elif len(candidate) > _MAX_DISPLAY_VALUE_LEN:
                    raise ValueError(f"display_value exceeds {_MAX_DISPLAY_VALUE_LEN} chars")
                else:
                    dv = candidate
            rows.append({"label": label, "percent": None, "display_value": dv})
        else:
            if idx in complement_percents:
                rows.append(
                    {
                        "label": label,
                        "percent": complement_percents[idx],
                        "display_value": None,
                    }
                )
                continue
            pct = _parse_percent_int(opt)
            if pct is not None:
                rows.append({"label": label, "percent": int(pct), "display_value": None})
            else:
                raw_dv = _collapse_ws(opt.get("display_value"))
                if not raw_dv:
                    raise ValueError(
                        f"Option {label!r} is missing both probability and display_value"
                    )
                if len(raw_dv) > _MAX_DISPLAY_VALUE_LEN:
                    raise ValueError(
                        f"display_value exceeds {_MAX_DISPLAY_VALUE_LEN} chars: {raw_dv!r}"
                    )
                rows.append({"label": label, "percent": None, "display_value": raw_dv})
    return rows


def _is_binary_yes_no_rows(rows: Sequence[Mapping[str, Any]]) -> bool:
    if len(rows) != 2:
        return False
    labels = {str(row.get("label") or "").strip().lower() for row in rows}
    if labels != _YES_NO_SET:
        return False
    first, second = rows[0], rows[1]
    return (
        first.get("percent") is not None,
        first.get("display_value") is not None,
    ) == (
        second.get("percent") is not None,
        second.get("display_value") is not None,
    )


def compile_playable_card_draft(
    item: Mapping[str, Any],
    *,
    mode: str = "game_hidden_odds",
    legacy_v1: bool = False,
) -> dict[str, Any]:
    """Convert a pre-scored market/card mapping into a strict ``private-drafts/v1`` draft.

    When ``mode == "discover"`` and ``legacy_v1`` is ``False`` (default), emits
    ``source="discover"`` and ``layout="binary"`` / ``"rows"`` matching #16307's
    extended ``Card`` schema. Pass ``legacy_v1=True`` only when targeting the
    pre-#16307 ``Card`` schema without ``layout`` or ``source``.
    """
    if mode not in PLAYABLE_CARD_MODES:
        raise ValueError(
            f"Unsupported mode {mode!r}; expected one of {sorted(PLAYABLE_CARD_MODES)}"
        )

    raw_prompt = _collapse_ws(
        item.get("prompt_text") or item.get("prompt") or item.get("question") or item.get("title")
    )
    if is_placeholder_card_text(raw_prompt):
        raise ValueError(f"Placeholder or empty prompt_text: {raw_prompt!r}")
    prompt_text = _truncate_word_boundary(raw_prompt, _MAX_PROMPT_LEN)

    raw_id = (
        item.get("draft_id")
        or item.get("item_key")
        or (f"market-{item['market_id']}" if item.get("market_id") is not None else "")
        or item.get("id")
    )
    draft_id = _sanitize_draft_id(raw_id)

    raw_options = _extract_raw_options(item)
    preview_rows = _build_preview_rows(raw_options, mode=mode)

    daily_prefix = mode in ("game_hidden_odds", "game_with_reveal")
    raw_category = (
        item.get("category")
        or item.get("topic")
        or item.get("bucket")
        or item.get("research_bucket")
        or item.get("domain")
    )
    category = _normalize_category(raw_category, daily_prefix=daily_prefix)
    date_line = _derive_date_line(item, [row["label"] for row in preview_rows])

    footer_note: str | None = None
    if mode == "game_with_reveal":
        raw_reveal = _collapse_ws(
            item.get("reveal_text")
            or item.get("reveal_note")
            or item.get("context")
            or item.get("why_now")
        )
        if raw_reveal and _contains_internal_study_marker(raw_reveal) is None and not is_placeholder_card_text(raw_reveal):
            cleaned_reveal = re.sub(r"^at\s+the\s+reveal\s*:\s*", "", raw_reveal, flags=re.IGNORECASE).strip()
            footer_note = _truncate_word_boundary(
                f"At the reveal: {cleaned_reveal}", _MAX_FOOTER_LEN
            )
        else:
            scored_rows = [
                (r["label"], r["percent"])
                for r in preview_rows
                if isinstance(r.get("percent"), int)
            ]
            if scored_rows:
                top_label, top_pct = max(scored_rows, key=lambda pair: pair[1])
                footer_note = _truncate_word_boundary(
                    f"At the reveal: {top_label} leads at {top_pct}%.",
                    _MAX_FOOTER_LEN,
                )
            else:
                footer_note = "At the reveal: Compare your pick with the live market."

    card: dict[str, Any] = {
        "prompt_text": prompt_text,
        "sub_text": "",
        "category": category,
        "date_line": date_line,
        "preview_rows": preview_rows,
        "footer_note": footer_note,
    }
    if mode == "discover" and not legacy_v1:
        card["source"] = "discover"
        card["layout"] = "binary" if _is_binary_yes_no_rows(preview_rows) else "rows"

    draft: dict[str, Any] = {
        "draft_id": draft_id,
        "card": card,
    }
    _assert_no_internal_study_labels(draft)
    return draft


def _deterministic_combo_why_now(
    source_generator: str,
    members: Sequence[Mapping[str, Any]],
) -> str:
    pcts = [int(rendered_percent(float(m["probability"])) or 0) for m in members]
    lo, hi = min(pcts), max(pcts)
    count = len(members)
    if source_generator == "G1_parallel_family":
        return f"{count} parallel outcomes side by side ({lo}% to {hi}%)."
    if source_generator == "G1_same_entity_fate":
        return f"Two angles on the same subject ({lo}% vs {hi}%)."
    if source_generator == "G2_persona_crossroads":
        return f"Competing paths in one spotlight ({lo}% to {hi}%)."
    if source_generator == "G2_same_city_state_bridge":
        return f"Two storylines in the same place ({lo}% vs {hi}%)."
    if source_generator == "G3_shared_numeric_timeline":
        return f"Linked milestone odds on one timeline ({lo}% to {hi}%)."
    if source_generator == "G4_cross_arena_marquee":
        return f"Cross-arena marquee pairing ({lo}% vs {hi}%)."
    if source_generator in ("G5b_longshot_yardstick", "G5_david_vs_goliath_foil"):
        return f"Benchmarking a longshot against the field ({lo}% vs {hi}%)."
    return f"{count} connected storylines tracked together ({lo}% to {hi}%)."


def _normalize_member_identity(raw_val: Any, *, field_name: str) -> str | None:
    if raw_val is None:
        return None
    if isinstance(raw_val, bool):
        raise ValueError(f"Boolean is not a valid {field_name}")
    if isinstance(raw_val, float):
        if not math.isfinite(raw_val):
            raise ValueError(f"Non-finite float is not a valid {field_name}")
        if raw_val.is_integer():
            return str(int(raw_val))
        return str(raw_val)
    if isinstance(raw_val, int):
        return str(raw_val)
    text = _collapse_ws(raw_val)
    if not text:
        raise ValueError(f"Empty {field_name} on bundle member")
    if _INTEGRAL_FLOAT_STR_RE.match(text):
        int_part = text.split(".", 1)[0]
        return str(int(int_part))
    return text


class GameOnlyCard(ValueError):
    """A verified combination that only the games may show (#16373)."""

    def __init__(self, decision: Decision) -> None:
        self.decision = decision
        super().__init__(
            f"Discover refuses this card ({decision.reason.value}): "
            f"{decision.maker or 'unnamed'} is for the games only"
        )


def compile_discover_combination_bundle(combo: Mapping[str, Any]) -> dict[str, Any]:
    """Compile a verified combination for Discover, or raise ``GameOnlyCard``.

    The door into Discover for every combination generator. ``card_surfaces`` holds
    the rule. The games use ``compile_combination_card``, which refuses nothing.
    """
    card, decision = _compile_combination(combo)
    if not decision.on_discover:
        raise GameOnlyCard(decision)
    return card


def compile_combination_card(combo: Mapping[str, Any]) -> dict[str, Any]:
    """Compile a verified combination for the games and stamp who may show it.

    A card that Discover may not show keeps every field and has its own ``type``, so
    nothing that draws a Discover ``bundle`` can draw it.
    """
    return _compile_combination(combo)[0]


def _stated_bridge(combo: Mapping[str, Any]) -> tuple[str | None, str]:
    """The bridge a caller names, as a kind or as ``{"kind": ..., "name": ...}``."""
    raw = combo.get("bridge")
    if isinstance(raw, Mapping):
        return _collapse_ws(raw.get("kind")) or None, _collapse_ws(raw.get("name"))
    return _collapse_ws(raw) or None, _collapse_ws(combo.get("bridge_name"))


def _compile_combination(combo: Mapping[str, Any]) -> tuple[dict[str, Any], Decision]:
    verified = combo.get("tier2_verified")
    if type(verified) is not bool or verified is not True:
        raise ValueError(
            "Refusing to compile unverified combination (tier2_verified must be bool True)"
        )

    source_generator = _collapse_ws(combo.get("source_generator") or combo.get("generator"))
    if source_generator not in ALLOWED_COMBINATION_GENERATORS:
        raise ValueError(
            f"Unsupported source_generator {source_generator!r}; expected one of "
            f"{sorted(ALLOWED_COMBINATION_GENERATORS)}"
        )

    raw_headline = _collapse_ws(combo.get("headline") or combo.get("title"))
    if is_placeholder_card_text(raw_headline):
        raise ValueError(f"Placeholder or empty bundle headline: {raw_headline!r}")
    if _contains_internal_study_marker(raw_headline) is not None:
        raise ValueError(f"Internal study label forbidden in headline: {raw_headline!r}")

    raw_story_key = _collapse_ws(combo.get("story_key"))
    if not raw_story_key:
        raise ValueError("Missing story_key for combination bundle")
    story_key = raw_story_key if raw_story_key.startswith("story:") else f"story:{raw_story_key}"

    raw_members = combo.get("members") or combo.get("items") or combo.get("markets")
    if not raw_members or not isinstance(raw_members, Sequence) or isinstance(raw_members, (str, bytes)):
        raise ValueError("Combination bundle requires at least 2 unique members")
    if len(raw_members) > _MAX_PREVIEW_ROWS:
        raise ValueError(
            f"Too many combination members ({len(raw_members)}); maximum allowed is {_MAX_PREVIEW_ROWS}"
        )

    parsed_members: list[dict[str, Any]] = []
    seen_market_ids: set[str] = set()
    seen_atom_ids: set[str] = set()
    for entry in raw_members:
        if not isinstance(entry, Mapping):
            raise ValueError("Each combination bundle member must be a mapping")
        market_id_key = _normalize_member_identity(entry.get("market_id"), field_name="market_id")
        atom_id_key = _normalize_member_identity(entry.get("atom_id"), field_name="atom_id")
        if market_id_key is None and atom_id_key is None:
            raise ValueError("Bundle member requires a non-empty market_id or atom_id")
        if market_id_key is not None:
            if market_id_key in seen_market_ids:
                raise ValueError(f"Duplicate bundle member market_id: {market_id_key!r}")
            seen_market_ids.add(market_id_key)
        if atom_id_key is not None:
            if atom_id_key in seen_atom_ids:
                raise ValueError(f"Duplicate bundle member atom_id: {atom_id_key!r}")
            seen_atom_ids.add(atom_id_key)

        raw_label = _collapse_ws(
            entry.get("label")
            or entry.get("title")
            or entry.get("name")
            or entry.get("prompt_text")
        )
        if not raw_label or is_placeholder_card_text(raw_label):
            raise ValueError(f"Placeholder or empty bundle member label: {raw_label!r}")
        label = clean_reader_option_label(raw_label, max_len=90)
        if not label or is_placeholder_card_text(label):
            raise ValueError(f"Cleaned bundle member label is empty: {raw_label!r}")
        marker = _contains_internal_study_marker(label)
        if marker is not None:
            raise ValueError(f"Internal study label {marker!r} forbidden in bundle member")
        prob = _parse_probability_float(entry)
        if prob is None:
            raise ValueError(f"Bundle member {label!r} is missing probability")

        parsed_members.append(
            {
                "label": label,
                "raw_label": raw_label,
                "disambiguator": _collapse_ws(
                    entry.get("disambiguator")
                    or entry.get("subtitle")
                    or entry.get("category")
                ),
                "probability": prob,
                "market_id": entry.get("market_id"),
                "atom_id": entry.get("atom_id"),
            }
        )

    label_counts: dict[str, int] = {}
    for pm in parsed_members:
        key = pm["label"].lower()
        label_counts[key] = label_counts.get(key, 0) + 1

    members: list[dict[str, Any]] = []
    seen_labels: set[str] = set()
    for pm in parsed_members:
        label = pm["label"]
        if label_counts[label.lower()] > 1:
            disamb = pm["disambiguator"]
            if not disamb:
                raise ValueError(f"Duplicate bundle member label: {label!r}")
            label = _truncate_word_boundary(f"{label} ({disamb})", _MAX_LABEL_LEN)
            marker = _contains_internal_study_marker(label)
            if marker is not None:
                raise ValueError(f"Internal study label {marker!r} forbidden in bundle member")
        dedupe_key = label.lower()
        if dedupe_key in seen_labels:
            raise ValueError(f"Duplicate bundle member label: {label!r}")
        seen_labels.add(dedupe_key)
        member: dict[str, Any] = {
            "label": label,
            "probability": pm["probability"],
        }
        if pm["market_id"] is not None:
            member["market_id"] = pm["market_id"]
        if pm["atom_id"] is not None:
            member["atom_id"] = pm["atom_id"]
        members.append(member)

    if len(members) < 2 or len(members) != len(raw_members):
        raise ValueError("Combination bundle requires at least 2 unique members")

    category = _normalize_category(
        combo.get("category") or combo.get("topic") or combo.get("domain"),
        daily_prefix=False,
    )

    bridge, bridge_name = _stated_bridge(combo)
    decision = decide(
        source_generator,
        len(members),
        bridge=bridge,
        bridge_name=bridge_name,
        form=_collapse_ws(combo.get("form")) or None,
        fates_differ=(
            not one_claim_at_two_marks(
                parsed_members[0]["raw_label"], parsed_members[1]["raw_label"]
            )
            if len(members) == 2
            else None
        ),
    )
    if combo.get("surface") == Surface.GAME_ONLY.value and decision.on_discover:
        # An earlier maker already kept this card for the games. That stands.
        decision = replace(
            decision, surface=Surface.GAME_ONLY, reason=SurfaceReason.STAMPED
        )

    raw_why_now = _collapse_ws(combo.get("why_now"))
    if (
        raw_why_now
        and not is_placeholder_card_text(raw_why_now)
        and _contains_internal_study_marker(raw_why_now) is None
    ):
        why_now = raw_why_now
    else:
        # A pair that Discover takes for its city is not introduced as an arena pair.
        by_true_bridge = (
            decision.on_discover and source_generator == "G4_cross_arena_marquee"
        )
        why_now = _deterministic_combo_why_now(
            "" if by_true_bridge else source_generator, members
        )

    bundle_id = f"combo:{source_generator}:{story_key}"
    card = {
        "type": "bundle" if decision.on_discover else GAME_CARD_TYPE,
        **decision.stamp(),
        "story_key": story_key,
        "headline": raw_headline,
        "category": category,
        "members": members,
        "why_now": why_now,
        "source_generator": source_generator,
        "data": {
            "id": bundle_id,
            "title": raw_headline,
            "kind": "combination",
            "story_key": story_key,
            "shared_question": raw_headline,
            "item_count": len(members),
            "items": members,
        },
    }
    return card, decision


def _candidate_category_key(candidate: Mapping[str, Any]) -> str:
    for key in ("category", "bucket", "research_bucket", "topic", "domain"):
        val = _collapse_ws(candidate.get(key)).lower()
        if val:
            return val
    return ""


def _candidate_e1_score(candidate: Mapping[str, Any]) -> float | None:
    raw = candidate.get("e1_score")
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        score = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(score):
        return None
    return score


def _candidate_story_key(candidate: Mapping[str, Any]) -> str:
    sk = _collapse_ws(candidate.get("story_key"))
    if sk:
        return sk
    for fallback_key in ("market_id", "item_key", "draft_id", "id"):
        val = candidate.get(fallback_key)
        if val is not None and str(val).strip():
            return f"market:{str(val).strip()}"
    return ""


def select_odd_and_culture_sleepers(
    candidates: Sequence[Mapping[str, Any]],
    *,
    deficit: int,
    used_story_keys: set[str],
    min_e1_score: float = 0.30,
) -> list[dict[str, Any]]:
    """Select up to ``deficit`` pre-scored odd/culture sleepers with 1-per-story diversity."""
    budget = int(deficit)
    if budget <= 0 or not candidates:
        return []

    eligible: list[tuple[float, str, str, str, Mapping[str, Any]]] = []
    for candidate in candidates:
        if candidate.get("book_valid") is not True:
            continue
        if candidate.get("taste_valid") is not True:
            continue
        cat_key = _candidate_category_key(candidate)
        if cat_key not in SLEEPER_CATEGORIES:
            continue
        score = _candidate_e1_score(candidate)
        if score is None or score < float(min_e1_score):
            continue
        story_key = _candidate_story_key(candidate)
        if not story_key or story_key in used_story_keys:
            continue
        tie_id = _collapse_ws(
            candidate.get("market_id")
            or candidate.get("item_key")
            or candidate.get("draft_id")
            or candidate.get("id")
        )
        tie_title = _collapse_ws(
            candidate.get("title") or candidate.get("prompt_text") or candidate.get("headline")
        )
        eligible.append((score, story_key, tie_id, tie_title, candidate))

    eligible.sort(key=lambda row: (-row[0], row[1], row[2], row[3]))

    chosen: list[dict[str, Any]] = []
    taken_stories: set[str] = set()
    for _, story_key, _, _, candidate in eligible:
        if story_key in taken_stories:
            continue
        taken_stories.add(story_key)
        chosen.append(dict(candidate))
        if len(chosen) >= budget:
            break
    return chosen


# ── Bridge 2: Discover junk filter, non-fresh salience & relational pair bundles ─

_SPORTS_CAT_TOKENS: frozenset[str] = frozenset(
    {
        "sports",
        "sport",
        "nba",
        "nfl",
        "mlb",
        "nhl",
        "wnba",
        "ncaab",
        "ncaaf",
        "soccer",
        "epl",
        "ucl",
        "mls",
        "tennis",
        "atp",
        "wta",
        "golf",
        "pga",
        "ufc",
        "mma",
        "boxing",
        "f1",
        "nascar",
        "cricket",
        "rugby",
        "esports",
    }
)

_MATCHUP_VS_RE = re.compile(r"\b(?:vs\.?|versus)\b", re.IGNORECASE)
_MATCHUP_BARE_RE = re.compile(
    r"^\s*[A-Za-z0-9][A-Za-z0-9 .'-]{1,40}\s+vs\.?\s+[A-Za-z0-9][A-Za-z0-9 .'-]{1,40}\s*$",
    re.IGNORECASE,
)
_MATCHUP_SUBMARKET_RE = re.compile(
    r"\b(?:spread|moneyline|handicap|map\s+\d+|set\s+\d+|game\s+\d+|"
    r"1st\s+half|first\s+half|2nd\s+half|quarter|inning|over\s*/?\s*under|o/u)\b",
    re.IGNORECASE,
)
_PLAYER_PROP_RE = re.compile(
    r"\b(?:o/u|over\s*/?\s*under)\b|"
    r"\b\d+(?:\.\d+)?\+?\s*(?:points|pts|rebounds|reb|assists|ast|yards|yds|"
    r"touchdowns|tds|strikeouts|hits|goals|saves|shots|blocks|steals|"
    r"three[- ]pointers|threes|3[- ]pointers|home\s+runs|"
    r"(?:rushing|passing|receiving)\s+(?:yards|yds|touchdowns|tds))\b",
    re.IGNORECASE,
)
_PLAYER_PROP_OU_RE = re.compile(r"\b(?:o/u|over\s*/?\s*under)\b", re.IGNORECASE)
_SEASON_FIELD_RE = re.compile(r"\bseason\b", re.IGNORECASE)
_OUTCOME_OVER_RE = re.compile(r"^\s*over\s+\d", re.IGNORECASE)
_OUTCOME_UNDER_RE = re.compile(r"^\s*under\s+\d", re.IGNORECASE)
_CRYPTO_TICKER_RE = re.compile(
    r"\b(?:btc|bitcoin|eth|ethereum|sol|solana|xrp|doge|dogecoin|ada|cardano|"
    r"avax|matic|ltc|bnb|shib|pepe|bonk|wif|sui|link|uni)\b",
    re.IGNORECASE,
)
_ASSET_MICROSTRIKE_RE = re.compile(
    r"\b(?:up\s+or\s+down|intraday|15[- ]min|5[- ]min|hourly|"
    r"close\s+(?:above|below)|finish\s+(?:above|below)|settle\s+(?:above|below)|"
    r"(?:above|below|hit|reach)\s+\$\s*[\d,]+(?:\.\d+)?)\b",
    re.IGNORECASE,
)
_EQUITY_COMMODITY_RE = re.compile(
    r"\b(?:wti|brent|crude|oil|gold|silver|copper|natgas|natural\s+gas|"
    r"s&p\s*500|nasdaq|spy|qqq|nvda|tsla|aapl|msft|amzn|googl|pltr|mstr|coin)\b",
    re.IGNORECASE,
)
_PRICE_DOLLAR_RE = re.compile(r"\$\s*[\d,]+(?:\.\d+)?")
_WHEN_WILL_RE = re.compile(r"^\s*when\s+will\b", re.IGNORECASE)
_BEFORE_DATE_RE = re.compile(
    r"\bbefore\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|"
    r"jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}\b",
    re.IGNORECASE,
)
_DATE_LADDER_OUTCOME_RE = re.compile(
    r"\b(?:by|before)\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|"
    r"jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?|q[1-4]|20\d{2})\b",
    re.IGNORECASE,
)
_LOCAL_RACE_RE = re.compile(
    r"\b(?:city\s+council|school\s+board|county\s+commissioner|county\s+magistrate|"
    r"water\s+board|borough|parish|oblast|prefecture|ward\s+\d+|district\s+\d+|"
    r"alderman|sheriff|state\s+(?:senate|house|rep|representative|assembly)|"
    r"township|selectman|coroner|register\s+of\s+deeds|municipal\s+election|"
    r"local\s+election|provincial\s+council|regional\s+governor|"
    r"governor\s+of\s+[a-z]+\s+(?:province|oblast|prefecture|municipality))\b",
    re.IGNORECASE,
)
_LOCAL_MAYOR_RE = re.compile(
    r"\bmayor\s+of\s+(?!new\s+york\b|nyc\b|los\s+angeles\b|chicago\b|london\b|"
    r"paris\b|tokyo\b|san\s+francisco\b|boston\b|miami\b|seattle\b|austin\b|"
    r"washington\b)[a-z]",
    re.IGNORECASE,
)
_DISTRICT_CODE_RE = re.compile(r"\b[A-Z]{2}-\d{1,2}\b")

# Foreign national elections (#16380).
#
# A title is first put in one standard form, then read by one set of rules, so
# "France's presidential race" and "the presidential race in France" cannot get
# different answers. In that form every country is "@", "the" is dropped, and the
# country comes before the election or the office: "@ presidential race".
#
# A country name is never enough by itself. "Georgia" is left out of the list
# because US presidential markets name the state. Its parliamentary elections are
# still caught, since no US state has a parliament.
_FOREIGN_COUNTRY = (
    # The word in front matters when the country comes last: "President of South
    # Korea". A US state cannot match, because a country has to follow it.
    r"(?:(?:north(?:ern)?|south(?:ern)?|d\.?\s?r\.?|"
    r"(?:democratic\s+)?republic\s+of(?:\s+the)?)\s+)?"
    r"(?:afghan(?:istan)?|albanian?|algerian?|andorran?|angolan?|"
    r"antigua(?:\s+and\s+barbuda)?|argentin(?:a|e|ian)|armenian?|australian?|"
    r"austrian?|azerbaijani?|bahamas|bahamian|bahraini?|bangladeshi?|"
    r"barbad(?:os|ian)|belarus(?:ian)?|belgi(?:um|an)|belize(?:an)?|benin(?:ese)?|"
    r"bhutan(?:ese)?|bolivian?|bosnian?(?:\s+and\s+herzegovina)?|botswana|"
    r"brazil(?:ian)?|brit(?:ain|ish)|brunei|bulgarian?|burkina\s+faso|burundi(?:an)?|"
    r"cabo\s+verde|cape\s+verde(?:an)?|cambodian?|cameroon(?:ian)?|canad(?:a|ian)|"
    r"central\s+african(?:\s+republic)?|chad(?:ian)?|chile(?:an)?|chin(?:a|ese)|"
    r"colombian?|comor(?:os|ian)|congo(?:lese)?|costa\s+rican?|c[oô]te\s+d['’]ivoire|"
    r"ivory\s+coast|ivorian|croat(?:ia|ian)|cuban?|cypr(?:us|iot)|czech\s+republic|"
    r"czech(?:ia)?|danish|denmark|djibouti(?:an)?|dominican?(?:\s+republic)?|"
    r"dutch|ecuador(?:ian|ean)?|egypt(?:ian)?|el\s+salvador|salvadoran|"
    r"(?<!new\s)england|english|equatorial\s+guinea|eritrean?|estonian?|eswatini|"
    r"ethiopian?|european\s+union|fiji(?:an)?|finland|finnish|france|french|"
    r"gabon(?:ese)?|gambian?|georgian|germany?|german|ghana(?:ian)?|greece|greek|"
    r"grenad(?:a|ian)|guatemalan?|guinea(?:[-\s]bissau|n)?|guyan(?:a|ese)|haiti(?:an)?|"
    r"hondura(?:s|n)|hong\s+kong|hungar(?:y|ian)|iceland(?:ic)?|indian?|"
    r"indonesian?|iran(?:ian)?|iraqi?|ireland|irish|israeli?|ital(?:y|ian)|"
    r"jamaican?|japan(?:ese)?|jordan(?:ian)?|kazakh(?:stan)?|kenyan?|kiribati|"
    r"korean?|kosov(?:o|ar|an)|kuwaiti?|kyrgyz(?:stan)?|lao(?:s|tian)|latvian?|"
    r"leban(?:on|ese)|lesotho|liberian?|libyan?|liechtenstein|lithuanian?|"
    r"luxembourg|maca[ou]|madagascar|malawi(?:an)?|malaysian?|maldiv(?:es|ian)|"
    r"mali(?:an)?|malt(?:a|ese)|marshall\s+islands|mauritanian?|mauriti(?:us|an)|"
    r"(?<!new\s)mexic(?:o|an)|micronesian?|moldovan?|monaco|mongolian?|"
    r"montenegr(?:o|in)|morocc(?:o|an)|mozambi(?:que|can)|myanmar|burmese|"
    r"namibian?|nauru|nepal(?:ese|i)?|netherlands|new\s+zealand|nicaraguan?|"
    r"niger(?:ien)?|nigerian?|macedonian?|norw(?:ay|egian)|omani?|pakistani?|palau|"
    r"palestin(?:e|ian)|panama(?:nian)?|papua\s+new\s+guinea|paraguay(?:an)?|"
    r"peru(?:vian)?|philippines?|filipino|pol(?:and|ish)|portug(?:al|uese)|qatari?|"
    r"romanian?|russian?|rwandan?|saint\s+(?:kitts\s+and\s+nevis|lucia|"
    r"vincent\s+and\s+the\s+grenadines)|(?<!american\s)samoan?|san\s+marino|"
    r"sao\s+tome\s+and\s+principe|saudi(?:\s+arabian?)?|scot(?:land|tish)|"
    r"senegal(?:ese)?|serbian?|seychelles|sierra\s+leone|singapore(?:an)?|"
    r"slovak(?:ia|ian)?|sloven(?:ia|e|ian)|solomon\s+islands|somali(?:a|land)?|"
    r"south\s+african?|spain|spanish|sri\s+lankan?|sudan(?:ese)?|surinam(?:e|ese)|"
    r"swed(?:en|ish)|swiss|switzerland|syrian?|taiwan(?:ese)?|tajik(?:istan)?|"
    r"tanzanian?|thai(?:land)?|timor[-\s]leste|togo(?:lese)?|tongan?|"
    r"trinidad\s+and\s+tobago|tunisian?|turk(?:ey|ish|menistan)|t[uü]rkiye|tuvalu|"
    r"ugandan?|ukrain(?:e|ian)|united\s+arab\s+emirates|uae|u\.?k\.?|"
    r"united\s+kingdom|uruguay(?:an)?|uzbek(?:istan)?|vanuatu|vatican(?:\s+city)?|"
    r"venezuelan?|vietnam(?:ese)?|wales|welsh|yemeni?|zambian?|zimbabwe(?:an)?)"
    r"(?:['’]s?)?"
)
_COUNTRY_RE = re.compile(rf"(?<!\w){_FOREIGN_COUNTRY}(?!\w)", re.IGNORECASE)
_FOREIGN_LEGISLATURE = (
    r"(?:parliament(?:ary)?|bundestag|bundesrat|knesset|lok\s+sabha|rajya\s+sabha|"
    r"riksdag|folketing|storting|sejm|d[aá]il|duma|senedd|holyrood|"
    r"house\s+of\s+commons|national\s+assembly)"
)
_FOREIGN_PARTY = (
    r"(?:labour|tory|tories|conservative\s+party|liberal\s+party|"
    r"liberal\s+democrats?|lib\s+dems?|reform\s+@|snp|plaid\s+cymru|ndp|"
    r"bloc\s+qu[eé]b[eé]cois|likud|ldp|cdu|csu|spd|afd|national\s+rally|fidesz|"
    r"fianna\s+f[aá]il|fine\s+gael|sinn\s+f[eé]in|bjp|kuomintang)"
    r"(?:\s+party)?(?:\s+of\s+@)?(?:['’]s)?"
)
# Words that may sit between a country and the election. Bounded on use.
_ELECTION_WORD = (
    r"(?:next|upcoming|20\d\d|federal|general|national|parliamentary|presidential|"
    r"legislative|snap|early|senate|assembly|lower\s+house|upper\s+house|leadership)"
)
# "Election" is enough beside a country. The other words need "presidential" or
# similar in front, because "race" and "primary" are also sport and US state words.
_CONTEST = r"(?:elections?|race|run-?off|primary|contest|vote)"
_CONTEST_KIND = r"(?:presidential|general|federal|legislative)"
# Jobs the United States does not have, and jobs that need a country beside them.
_FOREIGN_JOB = (
    r"(?:prime\s+minister|taoiseach|"
    rf"{_FOREIGN_PARTY}\s+leader|leader\s+of\s+(?:@\s+)?{_FOREIGN_PARTY})"
)
_SHARED_JOB = r"(?:pm|chancellor|premier(?!\s+(?:league|liha|liga)))"
_RACE_FOR_JOB = (
    r"(?:race|vote|contest)\s+for\s+(?:next\s+)?(?:president|presidency|prime\s+minister)"
)
# After "be": where the next leader is, not who it is. "Be at the final" is the
# same prediction as "attend the final". The same small words also open a date
# ("in 2027", "on January 1", "at the end of the year") or a description ("at
# least 50", "in their 40s", "on the left"), and those still ask who it will be.
_MONTH_NAME = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"(?![\w-])"
)
_BE_SOMEWHERE = (
    r"(?:at(?!\s+(?:least|most|end|start|beginning|close|time|year|midnight)\b)|"
    rf"in(?!\s+(?:\d|q[1-4]\b|{_MONTH_NAME}|"
    r"(?:(?:next|coming)\s+)?(?:\d+\s+)?(?:years?|months?|weeks?|days?)\b|"
    r"(?:his|her|their)\s|favou?r\b|office\b|power\b|opposition\b|"
    rf"(?:a\s+)?coalition\b|(?:@\s+)?{_FOREIGN_PARTY}\W*$))|"
    rf"on(?!\s+(?:(?:\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?)?{_MONTH_NAME}|"
    r"(?:election|inauguration)\s+(?:day|night)\b|new\s+year|ballot\b|"
    r"(?:(?:far|hard|cent(?:re|er))[\s-]+)?(?:left|right)\b))|"
    r"present|absent|there|inside|courtside|ringside|pitchside|"
    r"seen(?!\s+as\b)|spotted|photographed|pictured|"
    # "A guest at", "among the dignitaries at", "the host's guest at".
    r"(?:[\w.'’@-]+\s+){0,3}?"
    r"(?:guests?|spectators?|visitors?|dignitaries|speakers?\s+at))\b"
)
# Between the office and its verb: "to be", "will be", "won't be".
_AUXILIARY = r"(?:to|will(?:\s+not)?|would|won['’]t)"
_COUNTRY_LAST_RE = re.compile(
    rf"(?<!\w)((?:{_RACE_FOR_JOB}|(?:{_ELECTION_WORD}\s+){{0,4}}(?:election\s+)?"
    rf"(?:{_CONTEST}|president|presidency|prime\s+minister|government|{_SHARED_JOB}))"
    r"(?:\s+winner)?)\s+(?:in|of)\s+@(?!\w)",
    re.IGNORECASE,
)
_COUNTRY_MIDDLE_RE = re.compile(
    rf"(?<!\w)((?:{_ELECTION_WORD}\s+){{1,4}})@\s+"
    rf"(?=(?:{_ELECTION_WORD}\s+){{0,4}}"
    rf"(?:{_CONTEST}|president|presidency|prime\s+minister|government|{_SHARED_JOB})(?!\w))",
    re.IGNORECASE,
)


def _standard_election_form(title: str) -> str:
    text = _COUNTRY_RE.sub("@", title.replace("@", " "))
    text = _collapse_ws(re.sub(r"\bthe\b", " ", text, flags=re.IGNORECASE))
    return _COUNTRY_MIDDLE_RE.sub(r"@ \1", _COUNTRY_LAST_RE.sub(r"@ \1", text))


# What the title predicts, against who it mentions. A meeting, a deal or a
# response to a foreign vote is a world headline even when it names the winner:
# "Will the US recognize the Venezuelan election results?"
_FOREIGN_VOTE_DIPLOMACY_RE = re.compile(
    r"\b(?:recogni[sz]\w*|interfer\w*|meddl\w*|observers?|meet(?:s|ing|ings)?|"
    r"visit(?:s|ing)?|hosts?|invit\w*|summit|talks|(?:speak|talk)s?\s+(?:to|with)|"
    r"phones?|calls?\s+winner|congratulat\w*|"
    r"trade\s+(?:deal|agreement|pact|talks|war)|treaty|tariffs?|sanctions?)\b",
    re.IGNORECASE,
)
# A foreign election used as a date: "Will the euro rise before the French
# election?" The word before it stays, for "Prime Minister after the election".
_ELECTION_AS_DATE_RE = re.compile(
    r"\b(before|after|following|ahead\s+of|by|until|prior\s+to|during|week\s+of)\s+@\s+"
    rf"(?:{_RACE_FOR_JOB}|(?:{_ELECTION_WORD}\s+){{0,4}}(?:election\s+)?{_CONTEST})(?!\w)",
    re.IGNORECASE,
)
_FOREIGN_NATIONAL_ELECTION_RE = re.compile(
    r"(?<!\w)(?:"
    # A country's election, presidency or government.
    rf"@\s+(?:{_ELECTION_WORD}\s+){{0,5}}(?:president\s+)?elections?|"
    rf"@\s+(?:{_ELECTION_WORD}\s+){{0,3}}{_CONTEST_KIND}\s+{_CONTEST}|"
    rf"@\s+(?:{_ELECTION_WORD}\s+){{0,3}}presidential\s+"
    r"(?:winner|nominee|candidate|first|second)|"
    rf"@\s+(?:{_ELECTION_WORD}\s+){{0,3}}presidency|@\s+{_RACE_FOR_JOB}|"
    r"(?:^|(?<=:\s)|form\s+)@\s+next\s+government|"
    # Institutions the United States does not have.
    r"snap\s+(?:general\s+|federal\s+|parliamentary\s+)?elections?|"
    rf"{_FOREIGN_LEGISLATURE}\s+(?:general\s+)?(?:{_CONTEST}|seats?|majority|winner)|"
    r"(?:seats?|majority|control|largest\s+party)\s+(?:\w+\s+){0,4}(?:in|of)\s+"
    rf"(?:(?:next|new|@)\s+){{0,2}}{_FOREIGN_LEGISLATURE}|"
    rf"most\s+seats\s+in\s+@|seats?\s+will\s+{_FOREIGN_PARTY}|"
    # Who will hold the job. "Next" counts where the title asks who it will be,
    # not where it names a guest: "Will the next president of France visit?"
    r"(?:be|become|becomes|is|elected|named|appointed|party\s+of)\s+"
    rf"(?:(?:@\s+)?(?:20\d\d\s+)?next\s+{_FOREIGN_JOB}|"
    rf"@\s+(?:20\d\d\s+)?next\s+(?:president|{_SHARED_JOB}))|"
    # The office as the whole subject: "Next President of France?" With a verb
    # after it the next rule decides: "Next President of France to visit?"
    r"(?:^|(?<=:\s))"
    rf"(?:(?:@\s+)?(?:20\d\d\s+)?next\s+{_FOREIGN_JOB}|"
    rf"@\s+(?:20\d\d\s+)?next\s+(?:president|{_SHARED_JOB}))"
    rf"(?!\s+(?:{_AUXILIARY}|is)\s)|"
    # The same with the office first: "Will France's next president be a woman?"
    rf"(?:(?:@\s+)?next\s+{_FOREIGN_JOB}|@\s+next\s+(?:president|{_SHARED_JOB}))"
    rf"\s+(?:{_AUXILIARY}\s+)?"
    rf"(?:(?:be|is)(?!\s+{_BE_SOMEWHERE})|come\s+from|belong\s+to)|"
    r"(?:become|becomes|(?:re-?)?elected(?:\s+as)?|sworn\s+in\s+as|inaugurated(?:\s+as)?)\s+"
    rf"(?:(?:@\s+)?(?:next\s+)?{_FOREIGN_JOB}|@\s+(?:next\s+)?(?:president|{_SHARED_JOB}))|"
    # Keeping or losing the job. This leaves presidents out: "Putin out as
    # President of Russia?" is a world headline.
    r"(?:be|remain|cease\s+to\s+be|(?:out|resign|removed|ousted|replaced|replace|"
    r"succeed|step\s+down|leave\s+office)\s+(?:[\w.'’-]+\s+){0,4}?as)\s+"
    rf"(?:(?:@\s+)?{_FOREIGN_JOB}|@\s+{_SHARED_JOB})|"
    rf"(?:{_FOREIGN_JOB}|@\s+{_SHARED_JOB})\s+(?:after|following|winner|race|elections?)|"
    # Party leadership.
    rf"{_FOREIGN_PARTY}\s+leadership|lead\s+{_FOREIGN_PARTY}|"
    rf"conservative\s+leadership\s+{_CONTEST}|leadership\s+of\s+(?:@\s+)?{_FOREIGN_PARTY}|"
    r"@\s+(?:[\w'’]+\s+){0,2}party\s+(?:leadership|leader)"
    r")(?!\w)",
    re.IGNORECASE,
)
# Cheap first test, so most titles never reach the long patterns.
_ELECTION_HINT_RE = re.compile(
    r"elect|presiden|minister|taoiseach|chancellor|premier|\bpm\b|leader|seat|"
    r"majority|control|\bvote\b|\brace\b|\brun-?off\b|\bcontest\b|\bprimary\b|"
    r"largest\s+party|government|bundestag|knesset|parliament",
    re.IGNORECASE,
)


@lru_cache(maxsize=8192)
def _is_foreign_national_election(title: str) -> bool:
    """A non-US national election, head-of-government or party-leadership market."""
    if not _ELECTION_HINT_RE.search(title):
        return False
    text = _standard_election_form(title)
    if _FOREIGN_VOTE_DIPLOMACY_RE.search(text):
        return False
    return bool(
        _FOREIGN_NATIONAL_ELECTION_RE.search(_ELECTION_AS_DATE_RE.sub(r"\1", text))
    )


class _VolumeNotGiven(Enum):
    """Marks a call that says nothing about volume, unlike one that passes None."""

    NOT_GIVEN = "not_given"


_VOLUME_NOT_GIVEN: Final = _VolumeNotGiven.NOT_GIVEN

# Sportsbook and golf-model markets never carry a volume. A caller that does not
# say where a market came from cannot be refused for a missing volume when the
# market could be one of theirs: any sport, no usable category, or the US
# presidential race, which the sportsbook feed also lists.
_SPORTSBOOK_CATEGORIES: frozenset[str] = _SPORTS_CAT_TOKENS | {
    "",
    "other",
    "football",
    "basketball",
    "baseball",
    "hockey",
    "motorsports",
    "aussierules",
    "horse_racing",
    "olympics",
    "lacrosse",
    "chess",
    "poker",
    "darts",
}
_US_PRESIDENTIAL_WINNER_RE = re.compile(
    r"^\s*(?:20\d\d\s+)?(?:(?:u\.?s\.?|united\s+states)\s+)?"
    r"presidential\s+elections?\s+winner(?:\s+20\d\d)?\s*\??\s*$",
    re.IGNORECASE,
)


def _may_lack_volume(title: str, category: str, source: str) -> bool:
    if source:
        return source in NO_VOLUME_SOURCES
    return category in _SPORTSBOOK_CATEGORIES or bool(
        _US_PRESIDENTIAL_WINNER_RE.match(title)
    )


_SALIENT_CATEGORIES: frozenset[str] = frozenset(
    {
        "culture",
        "entertainment",
        "entertainment_celebrity",
        "science_weird_religion",
        "odd",
        "tech",
        "tech_ai",
        "tech & ai",
        "ai",
        "awards",
        "movies",
        "music",
        "sports",
    }
)

_HOUSEHOLD_TOPIC_RE = re.compile(
    r"\b(?:oscar(?:s)?|grammy(?:s)?|emmy(?:s)?|golden\s+globe(?:s)?|super\s+bowl|"
    r"world\s+cup|nba|nfl|mlb|nhl|masters|wimbledon|coachella|snl|netflix|"
    r"disney|star\s+wars|marvel|taylor\s+swift|beyonce|beyoncé|drake|apple|"
    r"openai|anthropic|google|spacex|tesla|nvidia|nasa|alien(?:s)?|ufo(?:s)?|"
    r"pope|time\s+person|nobel|chess|gta|avatar|james\s+bond|olympics)\b",
    re.IGNORECASE,
)

_BRIDGE_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "will",
        "who",
        "what",
        "which",
        "when",
        "where",
        "how",
        "does",
        "best",
        "next",
        "first",
        "last",
        "year",
        "new",
        "win",
        "wins",
        "winner",
        "award",
        "awards",
        "president",
        "presidential",
        "champion",
        "championship",
        "party",
        "house",
        "senate",
        "governor",
        "mayor",
        "yes",
        "no",
        "before",
        "after",
        "open",
        "world",
        "cup",
        "game",
        "season",
        "title",
        "movie",
        "film",
        "song",
        "album",
        "picture",
        "actor",
        "actress",
        "director",
        "united",
        "states",
        "american",
        "national",
        "international",
        "global",
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
    }
)

_PLACE_BRIDGE_TERMS: tuple[str, ...] = (
    "new york city",
    "new york",
    "nyc",
    "los angeles",
    "san francisco",
    "las vegas",
    "washington",
    "chicago",
    "boston",
    "miami",
    "seattle",
    "austin",
    "houston",
    "dallas",
    "atlanta",
    "denver",
    "phoenix",
    "philadelphia",
    "detroit",
    "london",
    "paris",
    "tokyo",
    "california",
    "texas",
    "florida",
    "ohio",
    "pennsylvania",
    "georgia",
    "michigan",
    "arizona",
    "nevada",
    "hollywood",
    "broadway",
    "wall street",
    "silicon valley",
    "white house",
    "capitol hill",
    "coachella",
    "wembley",
    "madison square garden",
    "sofi stadium",
)

#: A famous stage, and the other names titles use for it. Two markets that share only
#: a stage are strangers. "US Open" is left out: "Will the US open talks?" matches it.
_ARENA_NAMES: dict[str, tuple[str, ...]] = {
    "oscars": ("oscar", "academy awards", "academy award"),
    "grammys": ("grammy",),
    "emmys": ("emmy",),
    "golden globes": ("golden globe",),
    "tony awards": ("tony award", "tonys"),
    "super bowl": (),
    "world cup": ("fifa world cup",),
    "world series": (),
    "nba finals": (),
    "stanley cup": (),
    "olympics": ("olympic",),
    "champions league": (),
    "ryder cup": (),
    "march madness": (),
    "coachella": (),
    "eurovision": (),
    "met gala": (),
    "wimbledon": (),
    "australian open": (),
    "french open": (),
    "masters": (),
}


def is_discover_junk_v9(
    title: str,
    category: str = "",
    *,
    volume_24h: float | None | _VolumeNotGiven = _VOLUME_NOT_GIVEN,
    outcome_labels: Sequence[str] = (),
    source: str = "",
) -> bool:
    """Return True for low-value Discover market shapes (pure, zero-LLM).

    Leaving ``volume_24h`` out says nothing about volume, for callers that only
    have a title. Passing ``None`` says the market has no recorded volume, which
    is refused: both prediction-market importers store a true zero as NULL. Pass
    ``source`` when it is known, so markets that never carry a volume are spared.
    """
    title_s = _collapse_ws(title)
    if not title_s or is_placeholder_card_text(title_s):
        return True

    cat_low = _collapse_ws(category).lower()
    if volume_24h is None or isinstance(volume_24h, bool):
        if not _may_lack_volume(title_s, cat_low, _collapse_ws(source).lower()):
            return True
    elif not isinstance(volume_24h, _VolumeNotGiven):
        try:
            vol_f = float(volume_24h)
        except (TypeError, ValueError):
            return True
        if not math.isfinite(vol_f) or vol_f <= 0.0:
            return True

    is_sports_cat = any(tok in _SPORTS_CAT_TOKENS for tok in re.split(r"[\s_/:-]+", cat_low))

    # 1. Unlinked vs. game matchups.
    if _MATCHUP_BARE_RE.match(title_s):
        return True
    if _MATCHUP_VS_RE.search(title_s) and (
        is_sports_cat or _MATCHUP_SUBMARKET_RE.search(title_s)
    ):
        return True

    # 2. Player-prop O/U bags (spare season-wide multi-player field totals).
    if _PLAYER_PROP_OU_RE.search(title_s):
        return True
    named_contestant_outcomes = [
        lbl_s
        for lbl in outcome_labels
        if (lbl_s := _collapse_ws(str(lbl or "")))
        and lbl_s.lower() not in ("yes", "no")
        and not _OUTCOME_OVER_RE.search(lbl_s)
        and not _OUTCOME_UNDER_RE.search(lbl_s)
    ]
    is_multi_player_season_field = (
        bool(_SEASON_FIELD_RE.search(title_s))
        and len(named_contestant_outcomes) >= 2
    )
    if _PLAYER_PROP_RE.search(title_s) and not is_multi_player_season_field:
        return True
    if outcome_labels:
        has_over = any(_OUTCOME_OVER_RE.search(str(lbl or "")) for lbl in outcome_labels)
        has_under = any(_OUTCOME_UNDER_RE.search(str(lbl or "")) for lbl in outcome_labels)
        if has_over and has_under:
            return True

    # 3. Crypto / stock / commodity micro-strikes.
    if _CRYPTO_TICKER_RE.search(title_s) and (
        _PRICE_DOLLAR_RE.search(title_s)
        or _ASSET_MICROSTRIKE_RE.search(title_s)
        or re.search(r"\b(?:above|below|hit|reach|close|price)\b", title_s, re.IGNORECASE)
    ):
        return True
    if _ASSET_MICROSTRIKE_RE.search(title_s):
        return True
    if _EQUITY_COMMODITY_RE.search(title_s) and _PRICE_DOLLAR_RE.search(title_s):
        return True

    # 4. Cumulative "When will..." / "Before <date>" ladders.
    if _WHEN_WILL_RE.search(title_s) or _BEFORE_DATE_RE.search(title_s):
        return True
    if outcome_labels:
        date_rungs = sum(
            1 for lbl in outcome_labels if _DATE_LADDER_OUTCOME_RE.search(str(lbl or ""))
        )
        if date_rungs >= 2:
            return True

    # 5. Municipal / district / foreign-local races.
    if _LOCAL_RACE_RE.search(title_s) or _LOCAL_MAYOR_RE.search(title_s):
        return True
    if _DISTRICT_CODE_RE.search(title_s):
        return True

    # 6. Foreign national elections.
    return _is_foreign_national_election(title_s)


def compute_non_fresh_salience_boost(
    title: str,
    category: str = "",
    *,
    volume_24h: float | None | _VolumeNotGiven = _VOLUME_NOT_GIVEN,
    top_prob: float | None = None,
    is_fun_flagged: bool = False,
    outcome_labels: Sequence[str] = (),
    source: str = "",
) -> float:
    """Deterministic Discover salience lift bounded to ``[0.0, 18.0]``.

    Deliberately accepts zero freshness/age/created_at inputs so evergreen
    household stories with real decision tension can compete fairly.
    """
    if is_discover_junk_v9(
        title,
        category,
        volume_24h=volume_24h,
        outcome_labels=outcome_labels,
        source=source,
    ):
        return 0.0

    score = 0.0

    # Decision tension (0..6.0) peaking at 50/50 within [0.12, 0.88].
    if top_prob is not None and not isinstance(top_prob, bool):
        try:
            prob_f = float(top_prob)
        except (TypeError, ValueError):
            prob_f = float("nan")
        if math.isfinite(prob_f) and 0.12 <= prob_f <= 0.88:
            closeness = 1.0 - min(1.0, abs(prob_f - 0.50) / 0.38)
            score += 3.0 + (3.0 * closeness)

    # Household / broad-appeal domain boost (0..5.0).
    cat_low = _collapse_ws(category).lower().replace("-", "_")
    if cat_low in _SALIENT_CATEGORIES:
        score += 2.5
    if _HOUSEHOLD_TOPIC_RE.search(_collapse_ws(title)):
        score += 2.5

    # Positive volume boost (0..3.0).
    vol_for_taste: float | None = None
    if volume_24h is not None and not isinstance(volume_24h, (bool, _VolumeNotGiven)):
        try:
            vol_f = float(volume_24h)
        except (TypeError, ValueError):
            vol_f = 0.0
        if math.isfinite(vol_f) and vol_f > 0.0:
            vol_for_taste = vol_f
            score += min(3.0, math.log10(1.0 + vol_f) * 0.6)

    # Explicit fun-flagged lift (0..4.0).
    if is_fun_flagged is True:
        score += 4.0

    # Continuous learned taste modulation (soft downrank of obscure jargon / sub-craft
    # awards; soft lift for recognizable cultural/headline stories — zero hard bans).
    if is_live_taste_scoring_enabled():
        taste_prob = score_standalone_taste(
            title,
            category,
            top_prob=top_prob,
            volume_24h=vol_for_taste,
            outcome_labels=outcome_labels,
            include_lexical=False,
        )
        # Multiplier ranges smoothly from 0.25 (very low taste) to 1.25 (high taste),
        # preserving phrasing invariance and the [0.0, 18.0] contract.
        taste_multiplier = 0.25 + 1.00 * taste_prob
        score = score * taste_multiplier

    return round(min(18.0, max(0.0, score)), 4)


def _slugify_bridge_key(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return slug or "bridge"


def _extract_relational_entities(candidate: Mapping[str, Any], title: str) -> set[str]:
    explicit: set[str] = set()
    raw_entities = candidate.get("entities")
    if isinstance(raw_entities, Sequence) and not isinstance(raw_entities, (str, bytes)):
        for ent in raw_entities:
            clean = _collapse_ws(ent).lower()
            if clean and clean not in _BRIDGE_STOPWORDS and len(clean) >= 3:
                explicit.add(clean)
    single_ent = _collapse_ws(candidate.get("entity")).lower()
    if single_ent and single_ent not in _BRIDGE_STOPWORDS and len(single_ent) >= 3:
        explicit.add(single_ent)
    if explicit:
        return explicit

    found: set[str] = set()
    # Multi-word capitalized proper noun phrases first.
    for match in re.finditer(r"\b([A-Z][a-zA-Z0-9'&-]+(?:\s+[A-Z][a-zA-Z0-9'&-]+)+)\b", title):
        phrase = match.group(1).strip()
        words = [w.lower() for w in phrase.split() if w.lower() not in _BRIDGE_STOPWORDS]
        if words:
            norm = " ".join(words)
            if len(norm) >= 4:
                found.add(norm)
    # Single distinctive capitalized tokens not at sentence start or known acronyms.
    tokens = title.split()
    for idx, raw_tok in enumerate(tokens):
        tok = re.sub(r"^[^A-Za-z0-9]+|[^A-Za-z0-9]+$", "", raw_tok)
        if not tok or len(tok) < 3:
            continue
        low = tok.lower()
        if low in _BRIDGE_STOPWORDS:
            continue
        if (idx > 0 and tok[0].isupper()) or (tok.isupper() and len(tok) >= 3):
            found.add(low)
    return found


#: One city under several names. Two titles that use different ones still share it.
_PLACE_ALIASES: dict[str, str] = {"new york city": "new york", "nyc": "new york"}


def _extract_place_bridges(title: str) -> set[str]:
    low = title.lower()
    places: set[str] = set()
    for term in _PLACE_BRIDGE_TERMS:
        # Coachella is a festival first. A stage does not become a place by its name.
        if term in _ARENA_NAMES:
            continue
        if re.search(rf"\b{re.escape(term)}\b", low):
            places.add(_PLACE_ALIASES.get(term, term))
    return places


def _extract_arena_bridges(title: str) -> set[str]:
    low = title.lower()
    return {
        arena
        for arena, others in _ARENA_NAMES.items()
        if any(re.search(rf"\b{re.escape(name)}\b", low) for name in (arena, *others))
    }


#: What may stand beside a stage's name without making it a subject: an edition.
_EDITION_WORD_RE = re.compile(
    r"^(?:\d+(?:st|nd|rd|th)?|(?=[ivxlc])(?:x[cl]|l?x{0,3})(?:i[xv]|v?i{0,3}))$"
)
#: One country written several ways. It is never the subject two markets share.
_COUNTRY_TOKENS: frozenset[str] = frozenset({"u.s", "u.s.a", "usa"})


def _subjects_only(entities: set[str], places: set[str], arenas: set[str]) -> set[str]:
    """Drop the pieces of a stage or a place that look like a name.

    "Super Bowl LXI" is a stage and "Bowl" is a piece of it. Neither is a subject, so
    neither may turn a pair of strangers into "two fates of one subject". A longer
    name keeps its meaning: "Miami Heat" is a team and stays.
    """
    stage_words = {
        word
        for arena in arenas
        for name in (arena, *_ARENA_NAMES[arena])
        for word in name.split()
    }
    place_words = {word for term in places for word in term.split()} | {
        word
        for name, place in _PLACE_ALIASES.items()
        if place in places
        for word in name.split()
    }
    kept: set[str] = set()
    for entity in entities:
        words = set(entity.split())
        if entity in _COUNTRY_TOKENS or words <= place_words:
            continue
        if arenas and all(
            word in stage_words or _EDITION_WORD_RE.match(word) for word in words
        ):
            continue
        kept.add(entity)
    return kept


def _canonical_verified_pairs(
    verified_pairs: Mapping[tuple[str, str], bool] | None,
) -> dict[tuple[str, str], bool]:
    if not verified_pairs:
        return {}
    normalized: dict[tuple[str, str], bool] = {}
    for raw_key, raw_flag in verified_pairs.items():
        if not isinstance(raw_key, tuple) or len(raw_key) != 2:
            continue
        try:
            id_a = _normalize_member_identity(raw_key[0], field_name="pair_id")
            id_b = _normalize_member_identity(raw_key[1], field_name="pair_id")
        except ValueError:
            continue
        if id_a is None or id_b is None or id_a == id_b:
            continue
        canon_key = (id_a, id_b) if id_a <= id_b else (id_b, id_a)
        is_verified = type(raw_flag) is bool and raw_flag is True
        if canon_key in normalized:
            # Fail closed on conflicting duplicate keys (e.g. (1, 2) vs ("1", "2")).
            normalized[canon_key] = normalized[canon_key] and is_verified
        else:
            normalized[canon_key] = is_verified
    return normalized


def discover_relational_pair_bundles(
    candidates: Sequence[Mapping[str, Any]],
    *,
    verified_pairs: Mapping[tuple[str, str], bool] | None = None,
    max_bundles: int = 4,
    min_spread_pts: int = 8,
    max_spread_pts: int = 30,
    subject_aliases: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Pair open non-junk headline markets that share a subject or a place.

    Returns up to ``max_bundles`` disjoint verified bundles. Pairs are emitted ONLY
    when ``verified_pairs`` explicitly maps the canonically sorted member ID pair
    to literal ``bool`` ``True``.

    A pair that ``card_surfaces`` keeps for the games is left out before the picking
    starts, so it cannot take a market from a pair that Discover may show (#16373).
    ``relational_pair_cards`` gives the games every pair.
    """
    pairs = _rank_relational_pairs(
        candidates,
        verified_pairs=verified_pairs,
        min_spread_pts=min_spread_pts,
        max_spread_pts=max_spread_pts,
        subject_aliases=subject_aliases,
    )
    return _disjoint_pair_cards(
        (
            card
            for card in _compile_each(pairs)
            if card["surface"] == Surface.DISCOVER.value
        ),
        max_bundles,
    )


def relational_pair_cards(
    candidates: Sequence[Mapping[str, Any]],
    *,
    verified_pairs: Mapping[tuple[str, str], bool] | None = None,
    max_cards: int = 4,
    min_spread_pts: int = 8,
    max_spread_pts: int = 30,
    subject_aliases: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """The same pairs for the Daily and the Rodeo, with none held back.

    Every card says on its ``surface`` whether Discover may show it too.
    """
    pairs = _rank_relational_pairs(
        candidates,
        verified_pairs=verified_pairs,
        min_spread_pts=min_spread_pts,
        max_spread_pts=max_spread_pts,
        subject_aliases=subject_aliases,
    )
    return _disjoint_pair_cards(_compile_each(pairs), max_cards)


def _compile_each(payloads: Iterable[Mapping[str, Any]]) -> Iterator[dict[str, Any]]:
    """One pair that cannot be compiled must not cost the others (gotcha 42)."""
    for payload in payloads:
        try:
            yield compile_combination_card(payload)
        except ValueError:
            continue


def _disjoint_pair_cards(
    cards: Iterable[dict[str, Any]], budget: int
) -> list[dict[str, Any]]:
    """The best cards in order, with no market and no story used twice."""
    selected: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    used_stories: set[str] = set()
    for card in cards:
        if len(selected) >= int(budget):
            break
        ids = {
            str(
                _normalize_member_identity(member.get("market_id"), field_name="market_id")
                or _normalize_member_identity(member.get("atom_id"), field_name="atom_id")
            )
            for member in card["members"]
        }
        if card["story_key"] in used_stories or ids & used_ids:
            continue
        used_ids |= ids
        used_stories.add(card["story_key"])
        selected.append(card)
    return selected


def _rank_relational_pairs(
    candidates: Sequence[Mapping[str, Any]],
    *,
    verified_pairs: Mapping[tuple[str, str], bool] | None,
    min_spread_pts: int,
    max_spread_pts: int,
    subject_aliases: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Every verified pair with something in common, best first, ready to compile."""
    if len(candidates) < 2 or not verified_pairs:
        return []
    canon_verified = _canonical_verified_pairs(verified_pairs)
    if not canon_verified:
        return []

    eligible: list[dict[str, Any]] = []
    for entry in candidates:
        if not isinstance(entry, Mapping):
            continue
        status = _collapse_ws(entry.get("status")).lower()
        if status and status not in {"open", "active"}:
            continue
        raw_title = _collapse_ws(
            entry.get("title") or entry.get("label") or entry.get("prompt_text")
        )
        if not raw_title or is_placeholder_card_text(raw_title):
            continue
        raw_category = _collapse_ws(
            entry.get("category") or entry.get("topic") or entry.get("domain")
        )
        raw_vol = entry.get("volume_24h")
        vol_f: float | None = None
        if raw_vol is not None and not isinstance(raw_vol, bool):
            try:
                vol_f = float(raw_vol)
            except (TypeError, ValueError):
                continue
        raw_outcomes = entry.get("outcome_labels") or ()
        if is_discover_junk_v9(
            raw_title,
            raw_category,
            volume_24h=vol_f,
            outcome_labels=raw_outcomes if isinstance(raw_outcomes, Sequence) and not isinstance(raw_outcomes, (str, bytes)) else (),
            source=_collapse_ws(entry.get("source")),
        ):
            continue
        try:
            prob = _parse_probability_float(entry)
            market_id_key = _normalize_member_identity(
                entry.get("market_id"), field_name="market_id"
            )
            atom_id_key = _normalize_member_identity(
                entry.get("atom_id"), field_name="atom_id"
            )
        except ValueError:
            continue
        if prob is None or (market_id_key is None and atom_id_key is None):
            continue
        cleaned_label = clean_reader_option_label(raw_title, max_len=90)
        if (
            not cleaned_label
            or is_placeholder_card_text(cleaned_label)
            or _contains_internal_study_marker(cleaned_label) is not None
        ):
            continue
        group_id = _collapse_ws(entry.get("group_id"))
        pct_int = int(rendered_percent(prob) or 0)
        places = _extract_place_bridges(raw_title)
        arenas = _extract_arena_bridges(raw_title)
        raw_explicit: list[str] = []
        raw_ents_field = entry.get("entities")
        if isinstance(raw_ents_field, Sequence) and not isinstance(raw_ents_field, (str, bytes)):
            for ent in raw_ents_field:
                clean_ent = _collapse_ws(ent)
                if clean_ent:
                    raw_explicit.append(clean_ent)
        single_ent_field = _collapse_ws(entry.get("entity"))
        if single_ent_field:
            raw_explicit.append(single_ent_field)
        explicit_entities: tuple[str, ...] | None = tuple(raw_explicit) if raw_explicit else None
        entities = _subjects_only(
            _extract_relational_entities(entry, raw_title), places, arenas
        )
        eligible.append(
            {
                "raw": entry,
                "title": raw_title,
                "label": cleaned_label,
                "category": _normalize_category(raw_category, daily_prefix=False),
                "prob": prob,
                "pct": pct_int,
                "vol": vol_f or 0.0,
                "market_id_key": market_id_key,
                "atom_id_key": atom_id_key,
                "group_id": group_id,
                "entities": entities,
                "explicit_entities": explicit_entities,
                "places": places,
                "arenas": arenas,
                "canonical_id": market_id_key or atom_id_key or cleaned_label.lower(),
            }
        )

    if len(eligible) < 2:
        return []

    scored_pairs: list[tuple[tuple[float, str, str, str], dict[str, Any]]] = []
    target_spread = (float(min_spread_pts) + float(max_spread_pts)) / 2.0
    for i in range(len(eligible)):
        a = eligible[i]
        for j in range(i + 1, len(eligible)):
            b = eligible[j]
            if a["market_id_key"] is not None and a["market_id_key"] == b["market_id_key"]:
                continue
            if a["atom_id_key"] is not None and a["atom_id_key"] == b["atom_id_key"]:
                continue
            if a["group_id"] and a["group_id"] == b["group_id"]:
                continue
            if a["label"].lower() == b["label"].lower():
                continue
            spread = abs(a["pct"] - b["pct"])
            if not (int(min_spread_pts) <= spread <= int(max_spread_pts)):
                continue

            shared_entities = sorted(a["entities"] & b["entities"])
            shared_arenas = sorted(a["arenas"] & b["arenas"])
            shared_places = sorted(a["places"] & b["places"])
            recip_details = (
                reciprocal_mention_details(
                    a["title"],
                    b["title"],
                    left_entities=a["explicit_entities"],
                    right_entities=b["explicit_entities"],
                    subject_aliases=subject_aliases,
                )
                if is_live_taste_scoring_enabled()
                else None
            )

            # A true bridge first. A pair that shares a city and a stage is a pair
            # about the city, so Discover does not lose it to the stage (#16373).
            if recip_details is not None:
                (k1, k2), (s1, s2) = recip_details
                bridge = f"{s1} & {s2}"
                generator = "G1_same_entity_fate"
                # Use distinct prefix + '--' boundary delimiter (slugify emits single '_').
                story_key = (
                    f"story:reciprocal_{_slugify_bridge_key(k1)}--{_slugify_bridge_key(k2)}"
                )
                headline = f"{bridge}: who mentions whom?"
                base_priority = 3.2
            elif shared_entities:
                bridge = shared_entities[0]
                generator = "G1_same_entity_fate"
                story_key = f"story:entity_{_slugify_bridge_key(bridge)}"
                headline = f"{bridge.title()}: two linked storylines"
                base_priority = 3.0
            elif shared_places:
                bridge = shared_places[0]
                generator = "G2_same_city_state_bridge"
                story_key = f"story:place_{_slugify_bridge_key(bridge)}"
                headline = f"{bridge.title()}: two markets to watch"
                base_priority = 2.0
            elif shared_arenas and a["category"] != b["category"]:
                bridge = shared_arenas[0]
                generator = "G4_cross_arena_marquee"
                story_key = f"story:arena_{_slugify_bridge_key(bridge)}"
                headline = f"{bridge.title()} across two angles"
                base_priority = 2.5
            elif shared_arenas:
                bridge = shared_arenas[0]
                generator = "G4_cross_arena_marquee"
                story_key = f"story:arena_{_slugify_bridge_key(bridge)}"
                headline = f"{bridge.title()}: two markets to watch"
                base_priority = 1.5
            else:
                continue

            cross_cat_bonus = 0.5 if a["category"] != b["category"] else 0.0
            spread_score = 1.0 - min(
                1.0, abs(float(spread) - target_spread) / max(1.0, target_spread)
            )
            vol_score = min(1.0, math.log10(1.0 + a["vol"] + b["vol"]) / 6.0)
            taste_bonus = 0.0
            if is_live_taste_scoring_enabled():
                try:
                    pair_taste = score_pair_taste(
                        {
                            "title": a["title"],
                            "category": a["category"],
                            "probability": a["prob"],
                            "volume_24h": a["vol"],
                            "entities": a["explicit_entities"],
                        },
                        {
                            "title": b["title"],
                            "category": b["category"],
                            "probability": b["prob"],
                            "volume_24h": b["vol"],
                            "entities": b["explicit_entities"],
                        },
                        subject_aliases=subject_aliases,
                    )
                except Exception:
                    logger.warning(
                        "score_pair_taste failed for (%s, %s); falling back to neutral 0.5",
                        a["canonical_id"],
                        b["canonical_id"],
                        exc_info=True,
                    )
                    pair_taste = {"score": 0.5}
                taste_bonus = 2.0 * float(pair_taste["score"])
            pair_score = (
                base_priority
                + cross_cat_bonus
                + spread_score
                + vol_score
                + taste_bonus
            )

            id_pair = sorted([a["canonical_id"], b["canonical_id"]])
            canon_pair_key = (id_pair[0], id_pair[1])
            pair_flag = canon_verified.get(canon_pair_key)
            if type(pair_flag) is not bool or pair_flag is not True:
                continue
            rank_key = (-pair_score, story_key, id_pair[0], id_pair[1])

            member_a: dict[str, Any] = {"label": a["label"], "probability": a["prob"]}
            member_b: dict[str, Any] = {"label": b["label"], "probability": b["prob"]}
            if a["raw"].get("market_id") is not None:
                member_a["market_id"] = a["raw"]["market_id"]
            if a["raw"].get("atom_id") is not None:
                member_a["atom_id"] = a["raw"]["atom_id"]
            if b["raw"].get("market_id") is not None:
                member_b["market_id"] = b["raw"]["market_id"]
            if b["raw"].get("atom_id") is not None:
                member_b["atom_id"] = b["raw"]["atom_id"]

            combo_payload: dict[str, Any] = {
                "source_generator": generator,
                "bridge_name": bridge.title(),
                "story_key": story_key,
                "headline": headline,
                "category": a["category"],
                "tier2_verified": pair_flag,
                "members": [member_a, member_b],
            }
            scored_pairs.append((rank_key, combo_payload))

    scored_pairs.sort(key=lambda item: item[0])
    return [payload for _rank, payload in scored_pairs]

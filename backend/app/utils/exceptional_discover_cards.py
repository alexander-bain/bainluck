"""Zero-latency product bridge turning pre-scored markets and combos into cards & bundles.

All functions in this module are pure, deterministic, and perform zero network or
LLM calls so they are safe on request paths and in offline/cloud batch jobs.
"""

from __future__ import annotations

import math
import re
from typing import Any, Mapping, Sequence

from app.utils.daily_label_set import is_placeholder_card_text

PLAYABLE_CARD_MODES: frozenset[str] = frozenset(
    {"game_hidden_odds", "game_with_reveal", "discover"}
)

ALLOWED_COMBINATION_GENERATORS: frozenset[str] = frozenset(
    {
        "G1_parallel_family",
        "G2_persona_crossroads",
        "G5b_longshot_yardstick",
        "G6_llm_scout",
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
                subj = short_subj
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


def _parse_percent_int(raw: Mapping[str, Any]) -> int | None:
    if "percent" in raw and raw["percent"] is not None:
        val = raw["percent"]
        if isinstance(val, bool):
            raise ValueError("Boolean is not a valid percent")
        if isinstance(val, (int, float)):
            if not math.isfinite(float(val)):
                raise ValueError("Non-finite percent value")
            pct = int(round(float(val)))
        else:
            pct = int(round(float(str(val).strip().rstrip("%"))))
        if not 0 <= pct <= 100:
            raise ValueError(f"Percent out of range 0..100: {pct}")
        return pct

    for prob_key in ("probability", "prob", "current_probability", "price"):
        if prob_key in raw and raw[prob_key] is not None:
            val = raw[prob_key]
            if isinstance(val, bool):
                raise ValueError(f"Boolean is not a valid {prob_key}")
            fval = float(val)
            if not math.isfinite(fval):
                raise ValueError(f"Non-finite {prob_key} value")
            if fval <= 1.0:
                pct = int(round(fval * 100.0))
            else:
                pct = int(round(fval))
            if not 0 <= pct <= 100:
                raise ValueError(f"Probability out of range: {fval}")
            return pct
    return None


def _parse_probability_float(raw: Mapping[str, Any]) -> float | None:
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
    raw_list = item.get("preview_rows")
    if not raw_list:
        raw_list = item.get("options")
    if not raw_list:
        raw_list = item.get("outcomes")
    if not raw_list or not isinstance(raw_list, Sequence) or isinstance(raw_list, (str, bytes)):
        return []
    out: list[Mapping[str, Any]] = []
    for entry in raw_list:
        if isinstance(entry, Mapping):
            out.append(entry)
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

    rows: list[dict[str, Any]] = []
    for label, (_, _, opt) in zip(final_labels, parsed, strict=True):
        if mode == "game_hidden_odds":
            raw_dv = opt.get("display_value")
            if isinstance(raw_dv, str) and raw_dv.strip():
                dv = raw_dv.strip()
                if len(dv) > _MAX_DISPLAY_VALUE_LEN:
                    raise ValueError(f"display_value exceeds {_MAX_DISPLAY_VALUE_LEN} chars")
                # Refuse numeric percentage strings that would spoil hidden odds.
                if re.search(r"\d+\s*%", dv):
                    dv = "Hidden"
            else:
                dv = "Hidden"
            rows.append({"label": label, "percent": None, "display_value": dv})
        else:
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
    pcts = [int(round(float(m["probability"]) * 100.0)) for m in members]
    lo, hi = min(pcts), max(pcts)
    count = len(members)
    if source_generator == "G1_parallel_family":
        return f"{count} parallel outcomes side by side ({lo}% to {hi}%)."
    if source_generator == "G2_persona_crossroads":
        return f"Competing paths in one spotlight ({lo}% to {hi}%)."
    if source_generator == "G5b_longshot_yardstick":
        return f"Benchmarking a longshot against the field ({lo}% vs {hi}%)."
    return f"{count} connected storylines tracked together ({lo}% to {hi}%)."


def _normalize_member_identity(raw_val: Any, *, field_name: str) -> str | None:
    if raw_val is None:
        return None
    if isinstance(raw_val, bool):
        raise ValueError(f"Boolean is not a valid {field_name}")
    text = _collapse_ws(raw_val)
    if not text:
        raise ValueError(f"Empty {field_name} on bundle member")
    return text


def compile_discover_combination_bundle(combo: Mapping[str, Any]) -> dict[str, Any]:
    """Convert a verified multi-market combination into a Discover ``type: 'bundle'`` dict."""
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

    raw_why_now = _collapse_ws(combo.get("why_now"))
    if (
        raw_why_now
        and not is_placeholder_card_text(raw_why_now)
        and _contains_internal_study_marker(raw_why_now) is None
    ):
        why_now = raw_why_now
    else:
        why_now = _deterministic_combo_why_now(source_generator, members)

    bundle_id = f"combo:{source_generator}:{story_key}"
    return {
        "type": "bundle",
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

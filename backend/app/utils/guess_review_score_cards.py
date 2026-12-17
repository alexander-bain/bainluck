"""Review-score card helpers for the owner's three forms (Dec 15 direction, #15676).

Three forms:
1. Two films comparing an upward threshold: "Which has the higher chance of beating 65?"
2. Low-end comparison (2-film versus or 4-film leader): "Which has the higher chance of scoring below 30?"
3. Sequel against the first film: "The first film scored N. What are the chances the sequel scores higher?"

Pure module: zero database, network, or LLM imports.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Optional, Sequence

_SCALE_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "rotten_tomatoes_popcornmeter",
        "Popcornmeter",
        re.compile(r"\b(?:popcornmeter|popcorn\s+meter|audience\s+score)\b", re.IGNORECASE),
    ),
    (
        "rotten_tomatoes_tomatometer",
        "Rotten Tomatoes",
        re.compile(r"\b(?:rotten\s+tomatoes|tomatometer)\b", re.IGNORECASE),
    ),
    (
        "metacritic",
        "Metacritic",
        re.compile(r"\b(?:metacritic|metascore)\b", re.IGNORECASE),
    ),
)

_HIGH_GT_RE = re.compile(r"(?:^|\b)(?:above|over)\s+(\d{1,3})\b|>\s*(\d{1,3})\b", re.IGNORECASE)
_HIGH_GTE_RE = re.compile(
    r"(?:>=\s*(\d{1,3})\b|\bat\s+least\s+(\d{1,3})\b|\b(\d{1,3})\s*(?:\+|or\s+(?:more|higher|above|greater))\b)",
    re.IGNORECASE,
)
_LOW_LT_RE = re.compile(
    r"(?:(?:^|\b)(?:below|under|less\s+than|fewer\s+than)\s+(\d{1,3})\b|<\s*(\d{1,3})\b)",
    re.IGNORECASE,
)
_LOW_LTE_RE = re.compile(
    r"(?:<=\s*(\d{1,3})\b|\bat\s+most\s+(\d{1,3})\b|\b(\d{1,3})\s*or\s+(?:lower|below|less|fewer)\b)",
    re.IGNORECASE,
)

_COMPARISON_HIGH_RE = re.compile(
    r"^Which(?:\s+film)?\s+has\s+the\s+higher\s+chance\s+of\s+"
    r"(?:beating|scoring\s+(?:above|over))\s+(\d{1,3})\?$",
    re.IGNORECASE,
)
_COMPARISON_LOW_VERSUS_RE = re.compile(
    r"^Which(?:\s+film)?\s+has\s+the\s+higher\s+chance\s+of\s+scoring\s+"
    r"(?:below|under)\s+(\d{1,3})\?$",
    re.IGNORECASE,
)
_COMPARISON_LOW_LEADER_RE = re.compile(
    r"^Which(?:\s+film)?\s+has\s+the\s+highest\s+chance\s+of\s+(?:scoring\s+)?"
    r"(?:below|under)\s+(\d{1,3})\?$",
    re.IGNORECASE,
)
_SEQUEL_PROMPT_RE = re.compile(
    r"^([A-Za-z0-9\"'“”][^?.!]{1,90}?)\s+scored\s+(\d{1,3})(?:\s*(?:%|points?|on\s+[^?.!]{2,40}))?\.\s+"
    r"What\s+are\s+the\s+chances\s+([^?.!]{2,65}?)\s+scores?\s+higher\?$",
    re.IGNORECASE,
)
_SEQUEL_SUFFIX_RE = re.compile(
    r"\s+(?:part\s+(?:\d+|ii|iii|iv|v|vi|vii|viii|ix|x)|(?:\d+|ii|iii|iv|v|vi|vii|viii|ix|x))\s*$",
    re.IGNORECASE,
)
_GENERIC_FIRST_FILM_TITLES: frozenset[str] = frozenset(
    {"the first film", "first film", "the original film", "original film"}
)
_GENERIC_SEQUEL_PHRASES: frozenset[str] = frozenset(
    {"the sequel", "sequel", "the new film", "the follow up"}
)

_SCALE_MENTION_RE = re.compile(
    r"\b(?:rotten\s+tomatoes|tomatometer|popcornmeter|metacritic|metascore|critics?\s+score)\b",
    re.IGNORECASE,
)

_INVERT_COMPARATOR = {
    "gt": "lte",
    "gte": "lt",
    "lt": "gte",
    "lte": "gt",
}


def parse_review_scale(text: str) -> Optional[str]:
    """Return canonical review-score scale name from `text`, or None."""
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        return None
    for scale_id, _label, pattern in _SCALE_PATTERNS:
        if pattern.search(cleaned):
            return scale_id
    return None


def review_scale_label(scale_id: str) -> str:
    """Return human-facing scale name for hints and validation."""
    for sid, label, _ in _SCALE_PATTERNS:
        if sid == scale_id:
            return label
    return scale_id


def _first_match_int(pattern: re.Pattern[str], text: str) -> Optional[int]:
    m = pattern.search(text)
    if not m:
        return None
    for grp in m.groups():
        if grp is not None:
            val = int(grp)
            if 0 <= val <= 100:
                return val
    return None


def _extract_raw_comparator(text: str) -> Optional[tuple[str, int]]:
    for comp, pat in (
        ("gte", _HIGH_GTE_RE),
        ("gt", _HIGH_GT_RE),
        ("lte", _LOW_LTE_RE),
        ("lt", _LOW_LT_RE),
    ):
        val = _first_match_int(pat, text)
        if val is not None:
            return comp, val
    return None


def parse_review_threshold_from_market(
    market_name: str,
    outcome_name: str = "",
) -> Optional[tuple[str, str, int]]:
    """Extract ``(scale, effective_comparator, threshold)`` for a review-score market leg."""
    m_name = " ".join(str(market_name or "").split())
    o_name = " ".join(str(outcome_name or "").split())
    scale = parse_review_scale(f"{m_name} {o_name}")
    if scale is None:
        return None

    o_low = o_name.casefold()
    raw: Optional[tuple[str, int]] = None
    if o_low not in ("yes", "no") and o_name:
        raw = _extract_raw_comparator(o_name)
    if raw is None:
        raw = _extract_raw_comparator(m_name)
    if raw is None:
        return None

    comp, bound = raw
    if o_low == "no":
        comp = _INVERT_COMPARATOR[comp]
    return scale, comp, bound


def parse_review_comparison_prompt(prompt: str) -> Optional[dict[str, Any]]:
    """Parse two-film or four-film review-score comparison prompts."""
    cleaned = " ".join(str(prompt or "").split())
    if not cleaned:
        return None
    m_high = _COMPARISON_HIGH_RE.fullmatch(cleaned)
    if m_high:
        n = int(m_high.group(1))
        if 0 <= n <= 100:
            return {"kind": "versus", "direction": "high", "threshold": n}
        return None
    m_low_v = _COMPARISON_LOW_VERSUS_RE.fullmatch(cleaned)
    if m_low_v:
        n = int(m_low_v.group(1))
        if 0 <= n <= 100:
            return {"kind": "versus", "direction": "low", "threshold": n}
        return None
    m_low_l = _COMPARISON_LOW_LEADER_RE.fullmatch(cleaned)
    if m_low_l:
        n = int(m_low_l.group(1))
        if 0 <= n <= 100:
            return {"kind": "leader", "direction": "low", "threshold": n}
        return None
    return None


def is_review_score_versus_prompt(prompt: str) -> bool:
    """Return True when `prompt` is a valid two-film review-score comparison question."""
    parsed = parse_review_comparison_prompt(prompt)
    return bool(parsed and parsed.get("kind") == "versus")


def parse_review_sequel_prompt_detail(prompt: str) -> Optional[dict[str, Any]]:
    """Return prior title, sequel phrase, and prior score for a grounded sequel prompt."""
    cleaned = " ".join(str(prompt or "").split())
    if not cleaned:
        return None
    m = _SEQUEL_PROMPT_RE.fullmatch(cleaned)
    if not m:
        return None
    n = int(m.group(2))
    if not (0 <= n <= 100):
        return None
    return {
        "prior_title": m.group(1).strip(),
        "prior_score": n,
        "sequel_phrase": m.group(3).strip(),
    }


def parse_review_sequel_prompt(prompt: str) -> Optional[int]:
    """Return integer prior film score when `prompt` uses the grounded sequel question form."""
    detail = parse_review_sequel_prompt_detail(prompt)
    return int(detail["prior_score"]) if detail is not None else None


def effective_above_threshold(comparator: str, boundary: int, target_score: int) -> bool:
    """True when `(comparator, boundary)` compares strictly beating/above `target_score`."""
    if comparator == "gt":
        return boundary == target_score
    if comparator == "gte":
        return boundary == target_score + 1
    return False


def effective_exceeds_threshold(comparator: str, boundary: int, prior_score: int) -> bool:
    """True iff `(comparator, boundary)` means strictly higher than integer `prior_score`."""
    if comparator == "gt":
        return boundary == prior_score
    if comparator == "gte":
        return boundary == prior_score + 1
    return False


def effective_below_threshold(comparator: str, boundary: int, target_score: int) -> bool:
    """True iff `(comparator, boundary)` means strictly below integer `target_score`."""
    if comparator == "lt":
        return boundary == target_score
    if comparator == "lte":
        return boundary == target_score - 1
    return False


def is_low_end_review_leader_prompt(prompt: str) -> bool:
    """Return True iff `prompt` is the 4-film cross-market low-end review-score leader form."""
    spec = parse_review_comparison_prompt(prompt)
    return spec is not None and spec["kind"] == "leader" and spec["direction"] == "low"


_TITLE_STOP_WORDS = frozenset(
    {
        "the", "and", "for", "with", "part", "film", "movie",
        "rotten", "tomatoes", "tomatometer", "popcornmeter", "metacritic",
        "metascore", "audience", "score", "above", "below", "over", "under",
    }
)


def _normalize_film_title(text: str) -> str:
    """Normalize a film title while preserving sequel numbers and roman numerals."""
    s = str(text or "").strip().strip("\"'“”‘’")
    return re.sub(r"[^a-z0-9]+", " ", s.casefold()).strip()


def _film_identity_key(text: str) -> str:
    """Canonical key for duplicate-film comparison (ignores trailing (YYYY) and leading 'the')."""
    stripped = re.sub(r"\(\s*(?:19|20)\d{2}\s*\)\s*$", "", str(text or "").strip()).strip()
    norm = _normalize_film_title(stripped)
    norm = re.sub(r"\s+(?:19|20)\d{2}$", "", norm).strip()
    return re.sub(r"^the\s+", "", norm).strip()


def _strip_sequel_suffix(norm_title: str) -> tuple[str, Optional[str]]:
    m = _SEQUEL_SUFFIX_RE.search(norm_title)
    if not m:
        return norm_title, None
    return norm_title[: m.start()].strip(), m.group(0).strip()


_FILM_AFTER_PREP_RE = re.compile(
    r"\b(?:rotten\s+tomatoes(?:\s+score)?|tomatometer(?:\s+score)?|"
    r"popcornmeter(?:\s+score)?|popcorn\s+meter(?:\s+score)?|metacritic(?:\s+score)?|metascore|"
    r"audience\s+score|critics?\s+score|score)\b\s+(?:for|of)\s+(.+)$",
    re.IGNORECASE,
)
_MARKET_TAIL_CUT_RE = re.compile(
    r"(?:\b(?:rotten\s+tomatoes(?:\s+score)?|tomatometer(?:\s+score)?|"
    r"popcornmeter(?:\s+score)?|popcorn\s+meter(?:\s+score)?|metacritic(?:\s+score)?|metascore|"
    r"audience\s+score|critics?\s+score|score)\b|"
    r"\b(?:above|over|below|under|at\s+least|at\s+most|more\s+than|less\s+than|fewer\s+than)\s+\d+|"
    r"[><=]+\s*\d+)",
    re.IGNORECASE,
)
_THRESHOLD_TAIL_RE = re.compile(
    r"(?:\s+\b(?:above|over|below|under|at\s+least|at\s+most|more\s+than|less\s+than|fewer\s+than)\s+\d+.*$|"
    r"\s*[><=]+\s*\d+.*$|\s+on\s+(?:rotten\s+tomatoes|tomatometer|popcornmeter|metacritic|metascore).*$|"
    r"[?:!]+$)",
    re.IGNORECASE,
)


def _extract_market_film_title(market_name: str) -> str:
    cleaned = " ".join(str(market_name or "").split())
    q_m = re.search(r'"([^"]+)"|“([^”]+)”', cleaned)
    if q_m:
        head = (q_m.group(1) or q_m.group(2) or "").strip()
    else:
        cut_m = _MARKET_TAIL_CUT_RE.split(cleaned, maxsplit=1)
        head = cut_m[0].strip() if cut_m else ""
        if not head:
            prep_m = _FILM_AFTER_PREP_RE.search(cleaned)
            if prep_m:
                head = _THRESHOLD_TAIL_RE.sub("", prep_m.group(1)).strip()
    return re.sub(r"\(\s*\d{4}\s*\)$", "", head).strip()


def _title_content_tokens(text: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z]{3,}", str(text or "").lower())
        if tok not in _TITLE_STOP_WORDS
    }


def extract_review_score_fact_entries(detail: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return structured dict prior-score entries `(prior_title, prior_score, scale_id)`."""
    entries: list[dict[str, Any]] = []
    sources: list[Any] = []
    for container in (detail, detail.get("market_metadata")):
        if isinstance(container, Mapping):
            for key in ("review_score_facts", "facts"):
                raw = container.get(key)
                if isinstance(raw, (list, tuple)):
                    sources.extend(raw)
                elif raw is not None:
                    sources.append(raw)
    for entry in sources:
        if not isinstance(entry, Mapping):
            continue
        score = entry.get("prior_score")
        if score is None:
            score = entry.get("score")
        if score is None or isinstance(score, bool):
            continue
        try:
            score_int = int(score)
        except (TypeError, ValueError):
            continue
        raw_scale = str(entry.get("scale") or entry.get("metric") or "").strip()
        scale_id = parse_review_scale(raw_scale)
        prior_title = str(entry.get("prior_title") or entry.get("title") or "").strip()
        entries.append(
            {
                "prior_title": prior_title,
                "prior_score": score_int,
                "scale": raw_scale,
                "scale_id": scale_id,
                "year": entry.get("prior_year") or entry.get("year"),
            }
        )
    return entries


def extract_review_score_fact_lines(detail: Mapping[str, Any]) -> list[str]:
    """Read structured or plain-text prior review-score facts from detail/market_metadata."""
    lines: list[str] = []
    seen: set[str] = set()

    def _add(line: str) -> None:
        cleaned = " ".join(str(line or "").split())
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            lines.append(cleaned)

    def _ingest_entry(entry: Any) -> None:
        if isinstance(entry, str):
            _add(entry)
        elif isinstance(entry, Mapping):
            txt = entry.get("text") or entry.get("fact")
            if isinstance(txt, str) and txt.strip():
                _add(txt)
                return
            title = str(entry.get("prior_title") or entry.get("title") or "").strip()
            score = entry.get("prior_score")
            if score is None:
                score = entry.get("score")
            scale = str(entry.get("scale") or entry.get("metric") or "").strip()
            year = entry.get("prior_year") or entry.get("year")
            if title and score is not None and not isinstance(score, bool):
                scale_part = f" on {scale}" if scale else ""
                year_part = f" ({year})" if year else ""
                _add(f"{title}{year_part} scored {int(score)}{scale_part}.")

    for container in (detail, detail.get("market_metadata")):
        if isinstance(container, Mapping):
            for key in ("review_score_facts", "facts"):
                raw = container.get(key)
                if isinstance(raw, (list, tuple)):
                    for item in raw:
                        _ingest_entry(item)
                elif raw is not None:
                    _ingest_entry(raw)

    return lines


def validate_review_score_card(
    template: Mapping[str, Any],
    *,
    market_details: Mapping[int, Mapping[str, Any]],
) -> Optional[str]:
    """Validate TRUTH & scale-parity rules when a card uses one of the 3 review-score forms."""
    prompt = " ".join(str(template.get("prompt") or "").split())
    context = " ".join(str(template.get("context") or "").split())
    kind = str(template.get("kind") or "").strip()

    comp_spec = parse_review_comparison_prompt(prompt)
    if comp_spec is not None:
        if kind != comp_spec["kind"]:
            return "review_form_kind_mismatch"
        opts = template.get("options") or ()
        parsed_legs: list[tuple[str, str, int]] = []
        opt_films: list[str] = []
        for opt in opts:
            if not isinstance(opt, Mapping):
                return "invalid_options"
            raw_mid = opt.get("market_id") if opt.get("market_id") is not None else template.get("market_id")
            if raw_mid is None:
                return "review_missing_market"
            mid = int(raw_mid)
            detail = market_details.get(mid) or {}
            mname = str(detail.get("name") or "")
            oname = str(opt.get("outcome_name") or "")
            parsed = parse_review_threshold_from_market(mname, oname)
            if parsed is None:
                return "review_threshold_mismatch"
            scale, comp, bound = parsed
            target_n = int(comp_spec["threshold"])
            if comp_spec["direction"] == "high":
                if not effective_above_threshold(comp, bound, target_n):
                    return "review_threshold_mismatch"
            else:
                if not effective_below_threshold(comp, bound, target_n):
                    return "review_threshold_mismatch"
            film_norm = _film_identity_key(_extract_market_film_title(mname))
            if film_norm:
                if film_norm in opt_films:
                    return "review_duplicate_film"
                opt_films.append(film_norm)
            parsed_legs.append((scale, comp, bound))

        if len({leg[0] for leg in parsed_legs}) != 1:
            return "review_scale_mismatch"
        if comp_spec["direction"] == "high" and len({(leg[1], leg[2]) for leg in parsed_legs}) != 1:
            return "review_threshold_mismatch"

        if not _SCALE_MENTION_RE.search(context) or str(comp_spec["threshold"]) not in context:
            return "review_context_missing"
        return None

    sequel_spec = parse_review_sequel_prompt_detail(prompt)
    if sequel_spec is not None:
        prior_score = int(sequel_spec["prior_score"])
        named_prior_norm = _normalize_film_title(sequel_spec["prior_title"])
        sequel_phrase_norm = _normalize_film_title(sequel_spec["sequel_phrase"])
        src = template.get("source")
        if not isinstance(src, Mapping) or src.get("market_id") is None:
            return "review_missing_market"
        mid = int(src["market_id"])
        oname = str(src.get("outcome_name") or "")
        detail = market_details.get(mid) or {}
        market_name_raw = str(detail.get("name") or "")
        parsed = parse_review_threshold_from_market(market_name_raw, oname)
        if parsed is None:
            return "sequel_threshold_mismatch"
        market_scale, comp, bound = parsed
        if not effective_exceeds_threshold(comp, bound, prior_score):
            return "sequel_threshold_mismatch"

        market_film_norm = _normalize_film_title(_extract_market_film_title(market_name_raw))
        if not market_film_norm:
            return "sequel_prior_score_unverified"
        market_base_norm, _ = _strip_sequel_suffix(market_film_norm)
        if (
            sequel_phrase_norm
            and sequel_phrase_norm not in _GENERIC_SEQUEL_PHRASES
            and sequel_phrase_norm != market_film_norm
        ):
            return "sequel_prior_score_unverified"

        matched_entry = None
        is_generic_first = named_prior_norm in _GENERIC_FIRST_FILM_TITLES
        for entry in extract_review_score_fact_entries(detail):
            if entry["prior_score"] != prior_score:
                continue
            if entry["scale_id"] != market_scale:
                continue
            entry_title_norm = _normalize_film_title(entry["prior_title"])
            if not entry_title_norm:
                continue
            if is_generic_first:
                # Generic Rodeo wording ("The first film scored N") applies only to the original
                # franchise film itself, never to an intermediate sequel like Part 2 in a trilogy.
                entry_base_norm, entry_seq_suffix = _strip_sequel_suffix(entry_title_norm)
                if entry_seq_suffix is not None:
                    continue
                if market_base_norm and entry_base_norm != market_base_norm:
                    continue
            else:
                if entry_title_norm != named_prior_norm:
                    continue
                if market_film_norm and entry_title_norm == market_film_norm:
                    continue
            matched_entry = entry
            break
        if matched_entry is None:
            return "sequel_prior_score_unverified"

        score_pat = re.compile(rf"(?<!\d){prior_score}(?!\d)")
        if not _SCALE_MENTION_RE.search(context) or not score_pat.search(context):
            return "review_context_missing"
        return None

    return None


def find_review_score_pair_hints(
    candidates: Sequence[Mapping[str, Any]],
    *,
    max_pairs: int = 8,
) -> list[dict[str, Any]]:
    """Find candidate pairs/groups sharing a review scale + threshold for writer messages."""
    groups_high: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    groups_low: dict[tuple[str, int], list[dict[str, Any]]] = {}
    seen_subjects: dict[tuple[str, str, int], set[str]] = {}
    seen_low_films: dict[tuple[str, int], set[str]] = {}

    for cand in candidates:
        q = str(cand.get("q") or "").strip()
        if not q:
            continue
        mid = cand.get("id")
        if mid is None:
            continue
        film_key = _film_identity_key(_extract_market_film_title(q)) or q.lower().split(":")[0].strip()[:36]
        for out in cand.get("o") or ():
            if not isinstance(out, (list, tuple)) or len(out) < 2:
                continue
            oname = str(out[0])
            pct = int(out[1])
            parsed = parse_review_threshold_from_market(q, oname)
            if parsed is None:
                continue
            scale, comp, bound = parsed
            if comp in ("gt", "gte") and oname.casefold() != "no":
                gk = (scale, comp, bound)
                s_set = seen_subjects.setdefault(gk, set())
                if film_key in s_set:
                    continue
                s_set.add(film_key)
                groups_high.setdefault(gk, []).append(
                    {"id": int(mid), "q": q, "outcome_name": oname, "pct": pct}
                )
            elif comp in ("lt", "lte") and bound <= 40:
                # Only surface low-end thresholds (`<= 40`, i.e., bad-review thresholds) for
                # Form 2 so 65+ high-threshold markets stay paired under Form 1.
                target_n = bound if comp == "lt" else bound + 1
                lk = (scale, target_n)
                l_set = seen_low_films.setdefault(lk, set())
                if film_key in l_set:
                    continue
                entry = {"id": int(mid), "q": q, "outcome_name": oname, "pct": pct}
                existing = groups_low.setdefault(lk, [])
                if not any(x["id"] == int(mid) for x in existing):
                    l_set.add(film_key)
                    existing.append(entry)

    hints: list[dict[str, Any]] = []
    for (scale, _comp, bound), rows in sorted(groups_high.items()):
        if len(rows) < 2:
            continue
        rows_sorted = sorted(rows, key=lambda r: r["pct"])
        if rows_sorted[-1]["pct"] - rows_sorted[0]["pct"] < 8:
            continue
        hints.append(
            {
                "form": "two_films_beating",
                "prompt": f"Which has the higher chance of beating {bound}?",
                "scale": review_scale_label(scale),
                "threshold": bound,
                "options": [rows_sorted[0], rows_sorted[-1]],
            }
        )
        if len(hints) >= max_pairs:
            return hints

    for (scale, target_n), rows in sorted(groups_low.items()):
        if len(rows) < 2:
            continue
        hints.append(
            {
                "form": "low_end_below",
                "prompt": (
                    f"Which has the highest chance of scoring below {target_n}?"
                    if len(rows) >= 4
                    else f"Which has the higher chance of scoring below {target_n}?"
                ),
                "scale": review_scale_label(scale),
                "threshold": target_n,
                "options": rows[:4],
            }
        )
        if len(hints) >= max_pairs:
            return hints

    return hints

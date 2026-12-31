"""Call 383 Part 2 (#15876): Discover two-line card writer, truth guard, and blind pair builder.

The owner grades whether the writer's ``name_line`` + ``second_line`` improve on
today's Discover cards without ever changing what a market asks or resolves on:

- :func:`written_title_preserves_market_facts` — pure truth guard checking that
  every number, threshold, date, month, polarity word, and named entity in the
  source market title survives intact in the written ``name_line``.
- :func:`today_two_lines_for_feed_item` — extracts today's deterministic lines
  under Call 383 Part 1 (no restating ``leader at X%``, ``X% chance``, or gaps).
- :func:`build_card_lines_prompt` / :func:`parse_card_lines_response` — single-
  card prompt & JSON parser for the strong writer model (``discover_card_lines``).
- :func:`build_blind_card_lines_batch` — shuffles paired ``today`` vs ``writer``
  items with opaque ``cl2l-*`` keys and at least a 12-card spacing floor.
"""

from __future__ import annotations

import json
import random
import re
import secrets
import unicodedata
from pathlib import Path
from typing import Any, Mapping, Sequence

from app.utils.unified_labeling import (
    KEEP_FIX_DROP_CHOICES,
    KEEP_FIX_DROP_INSTRUCTIONS,
    SURFACE_LABEL_TRIAGE,
)

BATCH_CARD_LINES_PAIR = "label-card-lines-pair-v1"
CARD_LINES_PROMPT = "Keep, fix, dull, or drop this Discover card?"
CARD_LINES_WHAT_TO_CHECK = (
    "Is the name clear and accurate? If there is a second line, is it true and worth reading?"
)

_CARD_LEAK_TERMS: tuple[str, ...] = (
    "claude",
    "fable",
    "anthropic",
    "openai",
    "astra",
    "challenger",
    "head-to-head",
    "game card",
    "rodeo",
)

_MONTH_ALIASES: tuple[tuple[str, str], ...] = (
    ("january", "jan"),
    ("february", "feb"),
    ("march", "mar"),
    ("april", "apr"),
    ("may", "may"),
    ("june", "jun"),
    ("july", "jul"),
    ("august", "aug"),
    ("september", "sep"),
    ("october", "oct"),
    ("november", "nov"),
    ("december", "dec"),
)

_POLARITY_GROUPS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("before",), ("after",)),
    (("above", "over", "more than", "at least"), ("below", "under", "fewer than", "less than")),
)

_ENTITY_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "at",
        "be",
        "after",
        "an",
        "and",
        "annual",
        "are",
        "at",
        "awards",
        "be",
        "before",
        "best",
        "biggest",
        "by",
        "can",
        "champ",
        "champion",
        "championship",
        "combined",
        "companies",
        "company",
        "continue",
        "continues",
        "could",
        "countries",
        "country",
        "cup",
        "day",
        "days",
        "did",
        "division",
        "do",
        "does",
        "during",
        "election",
        "end",
        "exact",
        "fewest",
        "finish",
        "finishes",
        "first",
        "for",
        "from",
        "game",
        "games",
        "general",
        "governing",
        "growing",
        "headliner",
        "high",
        "highest",
        "how",
        "if",
        "in",
        "inflation",
        "is",
        "it",
        "largest",
        "last",
        "lead",
        "leader",
        "leaders",
        "least",
        "likely",
        "low",
        "lowest",
        "make",
        "makes",
        "market",
        "may",
        "mayor",
        "month",
        "months",
        "more",
        "most",
        "municipal",
        "net",
        "new",
        "next",
        "no",
        "not",
        "of",
        "office",
        "on",
        "open",
        "opening",
        "or",
        "peak",
        "per",
        "phase",
        "place",
        "player",
        "players",
        "playoff",
        "playoffs",
        "postseason",
        "presidential",
        "price",
        "prize",
        "qualify",
        "reach",
        "reaches",
        "record",
        "regular",
        "release",
        "released",
        "report",
        "resolve",
        "round",
        "run",
        "runs",
        "scheduled",
        "score",
        "season",
        "second",
        "series",
        "settle",
        "severe",
        "ship",
        "should",
        "since",
        "start",
        "state",
        "still",
        "team",
        "teams",
        "than",
        "that",
        "the",
        "their",
        "this",
        "through",
        "to",
        "top",
        "total",
        "totals",
        "under",
        "until",
        "up",
        "was",
        "week",
        "weekend",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "win",
        "winner",
        "winners",
        "wins",
        "with",
        "world",
        "would",
        "year",
        "years",
    }
)

_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_MONTH_RE = re.compile(
    r"\b(january|jan|february|feb|march|mar|april|apr|may|june|jun|"
    r"july|jul|august|aug|september|sep|sept|october|oct|november|nov|december|dec)\.?\b",
    re.IGNORECASE,
)
_QUOTED_RE = re.compile(r'"([^"]{2,})"')
_CAPITALIZED_WORD_RE = re.compile(r"\b[A-Z0-9][A-Za-z0-9&'.+-]*\b")

_LEAD_RESTATEMENT_RE = re.compile(
    r"^(?:.{1,90}?\s+leads?\s+at\s+\d+(?:\.\d+)?%|\d+(?:\.\d+)?%\s+chance\b|"
    r".{1,90}?\s+at\s+\d+(?:\.\d+)?%\b)",
    re.IGNORECASE,
)
_RESOLVE_CLAUSE_RE = re.compile(
    r"\b(resolv(?:es|ing)\s+within\s+(?:a\s+day|two\s+days|a\s+week|a\s+month))\b",
    re.IGNORECASE,
)
_MOVED_TODAY_OR_SINCE_BARE_RE = re.compile(
    r"^(up|down)\s+(\d+(?:\.\d+)?\s+points?)\s+(today|since\s+[A-Za-z]+\s+\d{1,2}(?:,\s*\d{4})?)",
    re.IGNORECASE,
)
_GAP_OR_RESTATE_SECOND_LINE_RE = re.compile(
    r"(?:\bleads?\s+(?:at\s+)?\d+(?:\.\d+)?%|\bleads?\s+.*?\bby\s+\d+(?:\.\d+)?\s+points?|"
    r"\b\d+(?:\.\d+)?%\s+chance\b|\bare\s+level\b)",
    re.IGNORECASE,
)


def _fold_ascii(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _canonical_month(tok: str) -> str | None:
    low = tok.lower().rstrip(".")
    if low == "sept":
        return "sep"
    for full, abbr in _MONTH_ALIASES:
        if low in (full, abbr):
            return abbr
    return None


def _extract_numeric_tokens(text: str) -> list[str]:
    out: list[str] = []
    for raw in _NUMBER_RE.findall(_fold_ascii(text)):
        clean = raw.replace(",", "")
        if "." in clean:
            clean = clean.rstrip("0").rstrip(".") or "0"
        if clean not in out:
            out.append(clean)
    return out


_ENTITY_EQUIVS: dict[str, tuple[str, ...]] = {
    "u.s": ("u.s", "us", "united states", "america"),
    "us": ("u.s", "us", "united states", "america"),
    "yoy": ("yoy", "year-over-year", "year over year"),
    "1st": ("1st", "first"),
    "2nd": ("2nd", "second"),
    "3rd": ("3rd", "third"),
    "ai": ("ai", "artificial intelligence"),
}


def _extract_entities(source_title: str) -> list[str]:
    """Return proper names, acronyms, and quoted works that must survive rewrite."""
    folded = _fold_ascii(source_title)
    entities: list[str] = []

    for quoted in _QUOTED_RE.findall(folded):
        clean_q = quoted.strip()
        if clean_q and clean_q not in entities:
            entities.append(clean_q)

    # Strip parenthetical exchange noise like `(HIGH)` and ticker suffixes like `NVIDIA (NVDA)`
    cleaned_for_caps = re.sub(r"\((?:HIGH|LOW)\)", " ", folded)
    cleaned_for_caps = re.sub(r"\b([A-Za-z][A-Za-z0-9&'.+-]{2,})\s*\([A-Z]{2,6}\)", r"\1", cleaned_for_caps)

    tokens = _CAPITALIZED_WORD_RE.findall(cleaned_for_caps)
    for tok in tokens:
        base = re.sub(r"['’]s$", "", tok).strip(".,:;!?()[]{}\"'")
        if not base or base.isdigit():
            continue
        low = base.lower()
        if low in _ENTITY_STOPWORDS or _canonical_month(low) is not None:
            continue
        if len(base) <= 1:
            continue
        if re.fullmatch(r"\d+(?:\.\d+)?[kmtb+%]+", low):
            continue
        if base not in entities:
            entities.append(base)
    return entities


def _token_present_in_written(entity: str, written_folded: str, written_compact: str) -> bool:
    low = entity.lower()
    variants = _ENTITY_EQUIVS.get(low, (low,))
    for var in variants:
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(var)}(?:['’]?s)?(?![A-Za-z0-9])", written_folded):
            return True
        compact = re.sub(r"[^a-z0-9]+", "", var)
        if compact and len(compact) >= 3 and compact in written_compact:
            return True
    return False


_PERCENT_JOIN = r"[\s\-\u2010-\u2015\u2212]{0,2}"
_PERCENT_UNIT_RE = re.compile(
    r"(?<![\w.])(\d{1,3}(?:\.\d+)?)"
    + _PERCENT_JOIN
    + r"(?:[%\uFF05\u066A]|percent\b|per"
    + _PERCENT_JOIN
    + r"cent\b|pct\b|p\.c\.|"
    r"(?:in|out\s+of)\s+(?:a\s+|one\s+)?(?:100|hundred)\b|/\s?100\b)",
    re.IGNORECASE,
)


def extract_percent_values(text: str) -> set[float]:
    """Return numeric values written with a percent unit (``%``, ``percent``, ``pct``, etc.)."""
    return {float(match.group(1)) for match in _PERCENT_UNIT_RE.finditer(str(text or ""))}


def written_title_preserves_market_facts(
    source_title: str,
    written_title: str,
) -> tuple[bool, list[str]]:
    """Call 383 Truth Guard: verify every number, date, bound, and name survives rewrite."""
    src = str(source_title or "").strip()
    dst = str(written_title or "").strip()
    if not dst:
        return False, ["empty_written_title"]
    if len(dst) > 140:
        return False, ["written_title_too_long"]
    if "..." in dst and "..." not in src:
        return False, ["truncated_written_title"]

    reasons: list[str] = []
    dst_folded = _fold_ascii(dst).lower()
    dst_compact = re.sub(r"[^a-z0-9]+", "", dst_folded)

    # 1. Every number / threshold / year in source_title must survive.
    src_nums = _extract_numeric_tokens(src)
    dst_nums = set(_extract_numeric_tokens(dst))
    for num in src_nums:
        # Handle sports/multi-year span like 2026-27 vs written 2026-2027 (both 2026 & 27)
        if num in dst_nums:
            continue
        if len(num) == 2 and f"20{num}" in dst_nums:
            continue
        reasons.append(f"missing_number:{num}")

    # 2. Check no ungrounded scale unit shift ($13.5B -> $13.5M) or inverted bound word.
    src_folded = _fold_ascii(src).lower()
    for unit_ch, unit_word in (("t", "trillion"), ("b", "billion"), ("m", "million"), ("k", "thousand")):
        if re.search(rf"\d(?:\.\d+)?\s*{unit_ch}\b", src_folded):
            if not (
                re.search(rf"\d(?:\.\d+)?\s*{unit_ch}\b", dst_folded)
                or unit_word in dst_folded
            ):
                reasons.append(f"missing_scale:{unit_word}")

    for side_a, side_b in _POLARITY_GROUPS:
        src_has_a = any(re.search(rf"\b{re.escape(w)}\b", src_folded) for w in side_a)
        src_has_b = any(re.search(rf"\b{re.escape(w)}\b", src_folded) for w in side_b)
        if src_has_a and not src_has_b and any(
            re.search(rf"\b{re.escape(w)}\b", dst_folded) for w in side_b
        ):
            reasons.append(f"inverted_bound:{side_a[0]}_to_{side_b[0]}")
        if src_has_b and not src_has_a and any(
            re.search(rf"\b{re.escape(w)}\b", dst_folded) for w in side_a
        ):
            reasons.append(f"inverted_bound:{side_b[0]}_to_{side_a[0]}")

    # 2b. Preserve required threshold percentage units ("over 50% of their games" != "over 50 games", #17023).
    src_percents = extract_percent_values(src)
    if src_percents:
        dst_percents = extract_percent_values(dst)
        for value in sorted(src_percents - dst_percents):
            reasons.append(f"title_percent_lost:{value:g}")

    # 3. Every month/date in source_title must survive (e.g. Dec <-> December).
    dst_months = {
        c
        for m in _MONTH_RE.findall(dst_folded)
        if (c := _canonical_month(m)) is not None
    }
    for m in _MONTH_RE.findall(src_folded):
        canon = _canonical_month(m)
        if canon and canon not in dst_months:
            reasons.append(f"missing_month:{canon}")

    # 4. Every proper entity / quoted title / acronym in source_title must survive.
    for entity in _extract_entities(src):
        if not _token_present_in_written(entity, dst_folded, dst_compact):
            reasons.append(f"missing_name:{entity}")

    return len(reasons) == 0, reasons


def normalize_today_second_line(
    *,
    market_name: str,
    headline: str | None = None,
    context_summary: str | None = None,
    reason: str | None = None,
) -> str:
    """Apply Call 383 Part 1's rule to a live feed card's current copy slots."""
    raw = str(context_summary or headline or "").strip()
    if not raw:
        return ""
    low = raw.lower()
    if "new favorite" in low:
        return raw

    # Move + trailing standing ("Rock at 68%, down 11 points since Feb 18") or a
    # leader-percent prefix ahead of a named mover ("Leader leads at 94%, Mover
    # down 33 points since Aug 18").
    m_prefix_stand = re.match(
        r"^(.{1,90}?)\s+(?:leads?\s+)?at\s+\d+(?:\.\d+)?%\s*,\s*((?:.{1,90}?\s+)?(?:up|down)\s+\d+(?:\.\d+)?\s+points?\s+.+)$",
        raw,
        re.IGNORECASE,
    )
    if m_prefix_stand:
        prefix_name = m_prefix_stand.group(1).strip()
        move_rest = m_prefix_stand.group(2).strip()
        if re.match(r"^(?:up|down)\b", move_rest, re.IGNORECASE):
            return f"{prefix_name} {move_rest[0].lower()}{move_rest[1:]}"
        return move_rest

    # Binary dated/today move without mover ("Up 86 points since Dec 8 — now 93% chance")
    clean_move = re.sub(r"\s*—\s*now\s+\d+(?:\.\d+)?%\s+chance\.?$", "", raw, flags=re.IGNORECASE)
    clean_move = re.sub(r"^\d+(?:\.\d+)?%\s+chance\s*,\s*", "", clean_move, flags=re.IGNORECASE).strip()
    m_bare = _MOVED_TODAY_OR_SINCE_BARE_RE.match(clean_move)
    if m_bare:
        return f"Yes is {m_bare.group(1).lower()} {m_bare.group(2).lower()} {m_bare.group(3)}"

    # Already names mover cleanly ("Yes is down 4 points since Feb 18", "X up 5 points today")
    if re.search(r"\b(?:up|down)\s+\d+(?:\.\d+)?\s+points?\s+(?:today|since\s+)", clean_move, re.IGNORECASE):
        return clean_move

    # Resolve window with optional restated leader/percent stripped out
    m_res = _RESOLVE_CLAUSE_RE.search(raw)
    if m_res:
        phrase = m_res.group(1).strip()
        if phrase.lower().startswith("resolving"):
            phrase = "Resolves" + phrase[len("resolving"):]
        return phrase[0].upper() + phrase[1:]

    # Pure standing / chance / date restatement -> silent under Part 1
    if _LEAD_RESTATEMENT_RE.match(raw):
        return ""
    if str(reason or "").strip().lower().startswith(str(market_name or "").strip().lower()):
        return ""
    return ""


def validate_card_lines(
    *,
    source_title: str,
    name_line: str,
    second_line: str,
) -> list[str]:
    """Validate both lines of a generated Discover card (truth guard + Part 1 hygiene)."""
    ok_truth, truth_faults = written_title_preserves_market_facts(source_title, name_line)
    faults = list(truth_faults)
    clean_second = str(second_line or "").strip()
    if "—" in clean_second or "—" in name_line:
        faults.append("em_dash_forbidden")
    if len(clean_second) > 130:
        faults.append("second_line_too_long")
    if clean_second and clean_second.lower() == str(name_line or "").strip().lower():
        faults.append("second_line_repeats_name")
    if clean_second and _GAP_OR_RESTATE_SECOND_LINE_RE.search(clean_second):
        faults.append("second_line_restates_board")
    combined_low = f"{name_line} {clean_second}".lower()
    for bad in _CARD_LEAK_TERMS:
        if bad in combined_low:
            faults.append(f"leak_term:{bad}")
    if not ok_truth and not faults:
        faults.append("truth_guard_failed")
    return faults


def _format_outcomes_for_prompt(data: Mapping[str, Any]) -> str:
    outs = data.get("top_outcomes") or []
    parts: list[str] = []
    for o in outs[:5]:
        name = str(o.get("name") or "").strip()
        if not name:
            continue
        pct = o.get("rendered_percent")
        if pct is None and o.get("probability") is not None:
            pct = int(round(float(o["probability"]) * 100))
        mv = o.get("probability_change_24h")
        mv_txt = ""
        if isinstance(mv, (int, float)) and abs(mv) >= 0.01:
            pts = int(round(abs(mv) * 100))
            mv_txt = f" ({'up' if mv > 0 else 'down'} {pts} pts 24h)"
        parts.append(f"{name}: {pct}%{mv_txt}" if pct is not None else name)
    return "; ".join(parts) or "none"


def build_card_lines_prompt(item: Mapping[str, Any]) -> str:
    """Build the single-market prompt for ``discover_card_lines``."""
    data = item.get("data") or {}
    name = str(data.get("name") or "").strip()
    cat = str(data.get("sport_name") or data.get("llm_sport_category") or "general").strip()
    mtype = str(data.get("market_type") or ("binary" if len(data.get("top_outcomes") or []) <= 2 else "multi"))
    res = str(data.get("resolution_date") or "")[:10] or "unspecified"
    today_ctx = normalize_today_second_line(
        market_name=name,
        headline=item.get("headline"),
        context_summary=item.get("context_summary"),
        reason=item.get("reason"),
    )
    return (
        "You are writing the two text lines on a casual-fan prediction market card for Bain Luck's Discover feed.\n\n"
        f"Original market title: {name}\n"
        f"Category: {cat}\n"
        f"Board type: {mtype}\n"
        f"Top outcomes: {_format_outcomes_for_prompt(data)}\n"
        f"Resolution date: {res}\n"
        f"Today's move/timing signal: {today_ctx or 'none'}\n\n"
        "Return strict JSON with exactly two string keys: {\"name_line\": \"...\", \"second_line\": \"...\"}.\n\n"
        "Rules for `name_line` (30-85 chars ideal, max 110):\n"
        "1. Write clean, direct casual-fan English — crisp front-page clarity, never raw exchange jargon.\n"
        "2. TRUTH GUARD (critical): Preserve EVERY number, dollar/threshold figure, percentage, date, month, season, and proper person/team/company/event name from the original title.\n"
        "3. Never flip before/after, over/under, above/below, or positive/negative.\n"
        "4. No trailing ellipsis (`...`).\n\n"
        "Rules for `second_line` (0-110 chars, plain English, or \"\" if nothing helpful adds beyond the card):\n"
        "1. Must tell a casual reader something the card's title and percentages do NOT already say (e.g., what moved and when, key context/stakes already clear from the market record, or upcoming resolution window).\n"
        "2. NEVER repeat `<name> leads at X%`, `<X>% chance`, or `<X> leads <Y> by <Z> points`.\n"
        "3. Do NOT invent unverified news, rumors, quotes, or dates outside the facts given above.\n"
        "4. Never use em-dashes (`—`). Use one concise sentence with no markdown."
    )


def parse_card_lines_response(raw_text: str) -> tuple[str, str]:
    """Parse ``{"name_line": ..., "second_line": ...}`` from model text."""
    text = str(raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.DOTALL).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        text = text[start : end + 1]
    obj = json.loads(text)
    if not isinstance(obj, Mapping):
        raise ValueError("card_lines_not_object")
    name_line = " ".join(str(obj.get("name_line") or "").split()).strip()
    second_line = " ".join(str(obj.get("second_line") or "").split()).strip()
    if not name_line:
        raise ValueError("empty_name_line")
    return name_line, second_line


def _preview_rows_for_feed_item(data: Mapping[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """Return ``(layout, preview_rows)`` matching Discover binary vs outcome rows."""
    outs = list(data.get("top_outcomes") or [])
    yes_row = next((o for o in outs if str(o.get("name") or "").strip().lower() == "yes"), None)
    no_row = next((o for o in outs if str(o.get("name") or "").strip().lower() == "no"), None)
    is_binary = bool(
        (len(outs) == 2 and yes_row and no_row)
        or (len(outs) == 1 and yes_row)
        or str(data.get("market_type") or "").lower() == "binary"
    )

    def _pct(o: Mapping[str, Any]) -> int | None:
        if o.get("rendered_percent") is not None:
            return int(o["rendered_percent"])
        if o.get("probability") is not None:
            return int(round(float(o["probability"]) * 100))
        return None

    if is_binary and yes_row is not None:
        yp = _pct(yes_row)
        np = _pct(no_row) if no_row is not None else (100 - yp if yp is not None else None)
        rows = [
            {"label": "Yes", "percent": yp, "display_value": None},
            {"label": "No", "percent": np, "display_value": None},
        ]
        return "binary", rows

    rows = []
    for o in outs[:4]:
        nm = str(o.get("name") or "").strip()
        if not nm:
            continue
        p = _pct(o)
        rows.append(
            {
                "label": nm,
                "percent": p,
                "display_value": None if p is not None else "Live",
            }
        )
    return "rows", rows


def build_discover_card_lines_item(
    *,
    item_key: str,
    feed_item: Mapping[str, Any],
    name_line: str,
    second_line: str,
) -> dict[str, Any]:
    """Build one blind Discover ``keep_fix_drop`` item for ``label-card-lines-pair-v1``."""
    data = feed_item.get("data") or {}
    cat_raw = str(data.get("sport_name") or data.get("llm_sport_category") or "Discover").strip()
    category = cat_raw[:1].upper() + cat_raw[1:] if cat_raw else "Discover"
    res_raw = str(data.get("resolution_date") or "").strip()
    date_line = res_raw[:10] if res_raw else "Open"
    layout, preview_rows = _preview_rows_for_feed_item(data)
    clean_second = str(second_line or "").strip() or None
    return {
        "item_key": str(item_key)[:120],
        "kind": "keep_fix_drop",
        "prompt": CARD_LINES_PROMPT,
        "card": {
            # UnifiedLabelCard Discover mode (`isGameCardLabelFace == false`):
            # `title` renders as primaryLine (the market name line), and
            # `headline` renders as secondaryLine (the second line).
            "title": str(name_line).strip(),
            "headline": clean_second,
            "source": "",
            "category": category,
            "date_line": date_line,
            "layout": layout,
            "preview_rows": preview_rows,
            "footer_note": None,
            "probability_text": None,
            "outcomes": [str(r["label"]) for r in preview_rows if r.get("label")],
            "issue_context": "",
            "what_to_check": [CARD_LINES_WHAT_TO_CHECK],
        },
    }


def _spread_pairs(
    entries: Sequence[dict[str, Any]],
    *,
    min_gap: int,
    rng: random.Random,
) -> list[dict[str, Any]]:
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in entries:
        grouped.setdefault(int(row["_market_id"]), []).append(dict(row))
    first_half: list[dict[str, Any]] = []
    second_half: list[dict[str, Any]] = []
    for pair in grouped.values():
        rng.shuffle(pair)
        first_half.append(pair[0])
        if len(pair) > 1:
            second_half.extend(pair[1:])
    rng.shuffle(first_half)
    first_pos = {int(it["_market_id"]): idx for idx, it in enumerate(first_half)}
    second_half.sort(key=lambda it: first_pos[int(it["_market_id"])])
    n_sec = len(second_half)
    slots: list[dict[str, Any] | None] = [None] * n_sec
    offset = len(first_half)
    for item in reversed(second_half):
        min_idx = max(0, first_pos[int(item["_market_id"])] + min_gap - offset)
        avail = [i for i in range(min_idx, n_sec) if slots[i] is None]
        if not avail:
            avail = [i for i in range(n_sec) if slots[i] is None]
        slots[rng.choice(avail)] = item
    return first_half + [s for s in slots if s is not None]


def build_blind_card_lines_batch(
    paired_results: Sequence[Mapping[str, Any]],
    *,
    seed: int | None = None,
    min_pair_gap: int = 12,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], int]:
    """Shuffle ``today`` vs ``writer`` cards into opaque ``cl2l-*`` pairs and a private key map."""
    used_seed = int(seed) if seed is not None else secrets.randbelow(2**31)
    rng = random.Random(used_seed)
    raw_entries: list[dict[str, Any]] = []
    for rec in sorted(paired_results, key=lambda r: int(r["market_id"])):
        mid = int(rec["market_id"])
        feed_item = rec["feed_item"]
        for variant_key in ("today", "writer"):
            pair_data = rec[variant_key]
            raw_entries.append(
                {
                    "_market_id": mid,
                    "_variant": variant_key,
                    "_feed_item": feed_item,
                    "_name_line": str(pair_data["name_line"]),
                    "_second_line": str(pair_data.get("second_line") or ""),
                    "_source_title": str(rec["source_title"]),
                }
            )
    ordered = _spread_pairs(raw_entries, min_gap=min_pair_gap, rng=rng)
    public_items: list[dict[str, Any]] = []
    key_map: dict[str, dict[str, Any]] = {}
    for idx, entry in enumerate(ordered, start=1):
        key = f"cl2l-{idx:03d}"
        item = build_discover_card_lines_item(
            item_key=key,
            feed_item=entry["_feed_item"],
            name_line=entry["_name_line"],
            second_line=entry["_second_line"],
        )
        public_items.append(item)
        key_map[key] = {
            "market_id": int(entry["_market_id"]),
            "variant": entry["_variant"],
            "source_title": entry["_source_title"],
            "name_line": entry["_name_line"],
            "second_line": entry["_second_line"],
        }
    return public_items, key_map, used_seed


_DEFAULT_CARD_LINES_BATCH_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "guess" / "discover_card_lines_eval_batch.json"
)


def load_card_lines_pair_spec(path: Path | None = None) -> dict[str, Any] | None:
    """Return owner-only Discover card-lines blind pair spec, or None if unavailable."""
    target = path or _DEFAULT_CARD_LINES_BATCH_PATH
    if not target.exists():
        return None
    payload = json.loads(target.read_text(encoding="utf-8"))
    raw_items = payload.get("items") if isinstance(payload, Mapping) else None
    items = [dict(it) for it in (raw_items or ()) if isinstance(it, Mapping)]
    if not items:
        return None
    return {
        "batch_id": BATCH_CARD_LINES_PAIR,
        "surface": SURFACE_LABEL_TRIAGE,
        "question_kind": "keep_fix_drop",
        "title": "Card lines",
        "short_label": "Card lines",
        "used_for": (
            "Your answers score today's Discover card lines against the writer's two lines "
            "on 40 real feed markets."
        ),
        "intro": (
            "Some markets appear twice with different wording. Judge each Discover card on "
            "its own: Keep, Fix, Dull, or Drop. Some cards have no second line. That is on "
            "purpose."
        ),
        "allow_market_repeats": True,
        "instructions": list(KEEP_FIX_DROP_INSTRUCTIONS),
        "choices": [dict(c) for c in KEEP_FIX_DROP_CHOICES],
        "custom_mixer": "sequential",
        "skip_category_filter": True,
        "examples": [],
        "real_items": items,
        "planted_items": [],
        "known_clean_items": [],
    }

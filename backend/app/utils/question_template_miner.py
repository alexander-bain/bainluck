"""General question-template miner & podium-chances bundling for NOW 2.3 grows (#14353)."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import re
from typing import Any, Callable, Iterable, Mapping, Sequence

_DEADLINE_SUFFIX_RE = re.compile(
    r"(?:\s+(?:before|by|in|on|during|until)\s+(?:the\s+end\s+of\s+)?"
    r"(?:20\d{2}|(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"(?:\s+\d{1,2}(?:,\s*20\d{2})?)?|(?:this|next)\s+(?:year|month|week|quarter))"
    r"|\s+this\s+(?:season|year|month))\s*\??$",
    re.IGNORECASE,
)
_LEAD_CATEGORY_PREFIX_RE = re.compile(r"^[A-Za-z0-9\s.&/'-]{2,35}:\s+")
_YEAR_TOKEN_RE = re.compile(r"\b20\d{2}(?:[-/]\d{2,4})?\b")
_NUMERIC_LADDER_RE = re.compile(
    r"(?:\$\d|\b\d+\+|\b\d+(?:\.\d+)?%|\b(?:above|below|over|under|at\s+least|fewer\s+than|more\s+than)\s+\$?\d"
    r"|\btop[-\s]\d+\b|\brecord\s+\d+|\breach\s+\d)",
    re.IGNORECASE,
)

_LOWER_SUBJECT_STOPS = frozenset(
    {"of", "the", "a", "an", "and", "or", "in", "on", "at", "to", "for", "from", "by", "with", "de", "la", "del", "van", "von"}
)
_SINGLE_VERB_ALLOWED = frozenset({"default", "ipo", "resign", "retire"})
_DECLARATIVE_SUBJECT_BAD_FIRST = frozenset({"will", "who", "what", "when", "where", "why", "how", "which", "is", "are", "does", "do"})
_DECLARATIVE_PRED_FIRST = frozenset(
    {
        "win", "lose", "be", "get", "have", "make", "reach", "finish", "qualify",
        "relegate", "relegated", "file", "declare", "announce", "release", "launch",
        "acquire", "sign", "join", "leave", "resign", "retire", "perform", "headline",
        "host", "enter", "default", "drop",
    }
)

_HEADLINE_DROP_WORDS = frozenset(
    {
        "will", "who", "which", "what", "be", "get", "have", "the", "a", "an",
        "in", "on", "at", "by", "for", "of", "to", "from", "with", "next",
        "and", "or", "his", "her", "their", "its",
    }
)
_HEADLINE_STAT_WORDS = frozenset({"is", "leads", "headlines", "fell", "rose", "likeliest", "point", "points"})

# Podium place detectors (distinct from "1st round", "2nd half", "2nd amendment", "3rd down").
_PLACE_1_RE = re.compile(
    r"\b(?:1st|first)\s+place\b|\bfinish(?:es|ing)?\s+1st\b|\bgold\s+medal\b",
    re.IGNORECASE,
)
_PLACE_2_RE = re.compile(
    r"\b(?:2nd|second)\s+place\b|\bfinish(?:es|ing)?\s+2nd\b|\brunner[\s-]+up\b|\bsilver\s+medal\b",
    re.IGNORECASE,
)
_PLACE_3_RE = re.compile(
    r"\b(?:3rd|third)\s+place\b|\bfinish(?:es|ing)?\s+3rd\b|\bbronze\s+medal\b",
    re.IGNORECASE,
)
_PLACE_ANY_RE = re.compile(
    r"\b(?:1st|first|2nd|second|3rd|third)\s+place\b"
    r"|\bfinish(?:es|ing)?\s+(?:1st|2nd|3rd)\b"
    r"|\brunner[\s-]+up\b|\b(?:gold|silver|bronze)\s+medal\b",
    re.IGNORECASE,
)
_PODIUM_TAIL_PAREN_RE = re.compile(r"\([^)]*\)")
_PODIUM_IN_CONTEST_RE = re.compile(
    r"\b(?:finish(?:es|ing)?\s+(?:1st|2nd|3rd)|(?:1st|2nd|3rd|first|second|third)\s+place|"
    r"runner[\s-]+up|(?:gold|silver|bronze)\s+medal)\s+(?:in|at|of)\s+(?:the\s+)?(.+?)\s*\??$",
    re.IGNORECASE,
)


def podium_contest_and_place(market_or_title: Mapping[str, Any] | str) -> tuple[str, int] | None:
    """Return ``(contest_key, place_rank)`` where ``place_rank in (1, 2, 3)``, else ``None``."""
    if isinstance(market_or_title, str):
        title = market_or_title
        group_id = ""
        event_id = ""
        event_title = ""
    else:
        title = str(market_or_title.get("name") or market_or_title.get("title") or "")
        group_id = str(market_or_title.get("group_id") or "").strip().lower()
        raw_ev_id = market_or_title.get("event_id")
        event_id = (
            ""
            if raw_ev_id is None or isinstance(raw_ev_id, bool)
            else str(raw_ev_id).strip().lower()
        )
        event_title = str(market_or_title.get("event_title") or "").strip()

    clean = " ".join(title.split())
    if not clean:
        return None
    if _PLACE_1_RE.search(clean):
        rank = 1
    elif _PLACE_2_RE.search(clean):
        rank = 2
    elif _PLACE_3_RE.search(clean):
        rank = 3
    else:
        return None

    # Prefer verified contest identity (group_id, then event_id) over title prefixes.
    if group_id:
        return f"group:{group_id}", rank
    if event_id:
        return f"event:{event_id}", rank

    # When no structured id exists, prefer the explicit named contest ("in/at/of the ...")
    # or the distinct post-colon contest clause / event_title over a broad prefix such as "Athletics:".
    contest = ""
    m_in = _PODIUM_IN_CONTEST_RE.search(clean)
    if m_in:
        contest = m_in.group(1).strip(" -–—,:;?")
    if not contest and ":" in clean:
        prefix, rest = clean.split(":", 1)
        clean_prefix = _PLACE_ANY_RE.sub("", prefix).strip(" -–—,:;?")
        clean_rest = _PLACE_ANY_RE.sub("", _PODIUM_TAIL_PAREN_RE.sub("", rest)).strip(" -–—,:;?")
        if clean_prefix and clean_rest:
            contest = f"{clean_prefix}: {clean_rest}"
        elif clean_rest:
            contest = clean_rest
        elif event_title and event_title.strip().lower() != clean.lower():
            contest = _PLACE_ANY_RE.sub("", _PODIUM_TAIL_PAREN_RE.sub("", event_title)).strip(" -–—,:;?")
        elif clean_prefix:
            contest = clean_prefix
    if not contest and event_title:
        contest = _PLACE_ANY_RE.sub("", _PODIUM_TAIL_PAREN_RE.sub("", event_title)).strip(" -–—,:;?")
    if not contest:
        stripped = _PLACE_ANY_RE.sub("", clean)
        stripped = _PODIUM_TAIL_PAREN_RE.sub("", stripped)
        contest = stripped.strip(" -–—,:;?")

    contest_norm = re.sub(r"\s+", " ", contest.lower()).strip()
    if not contest_norm:
        return None
    return contest_norm, rank


_WINNER_ROOT_RE = re.compile(r"\b(?:winner|champion|1st\s+place|first\s+place)\b", re.IGNORECASE)


def filter_podium_bundling(
    markets: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Keep contests with 1st place together and drop any standalone 2nd/3rd place market."""
    place_by_idx: dict[int, tuple[str, int]] = {}
    ranks_by_contest: dict[str, set[int]] = defaultdict(set)
    winner_roots: set[str] = set()
    winner_groups: set[str] = set()
    winner_events: set[str] = set()
    for idx, m in enumerate(markets):
        raw_title = str(m.get("name") or m.get("title") or "")
        low_title = " ".join(raw_title.lower().split())
        if _WINNER_ROOT_RE.search(low_title):
            gid = str(m.get("group_id") or "").strip().lower()
            raw_eid = m.get("event_id")
            eid = (
                ""
                if raw_eid is None or isinstance(raw_eid, bool)
                else str(raw_eid).strip().lower()
            )
            if gid:
                winner_groups.add(f"group:{gid}")
            if eid:
                winner_events.add(f"event:{eid}")
            if not gid and not eid:
                root = _WINNER_ROOT_RE.sub("", low_title).strip(" -–—,:;?")
                root = re.sub(r"\s+", " ", root)
                if root:
                    winner_roots.add(root)
        parsed = podium_contest_and_place(m)
        if parsed is not None:
            place_by_idx[idx] = parsed
            ranks_by_contest[parsed[0]].add(parsed[1])

    kept: list[dict[str, Any]] = []
    for idx, m in enumerate(markets):
        parsed = place_by_idx.get(idx)
        if parsed is not None:
            contest_key, rank = parsed
            if rank in (2, 3) and 1 not in ranks_by_contest.get(contest_key, set()):
                if contest_key.startswith("group:"):
                    if contest_key not in winner_groups:
                        continue
                elif contest_key.startswith("event:"):
                    if contest_key not in winner_events:
                        continue
                else:
                    contest_root = contest_key.split(":", 1)[0].strip() if ":" in contest_key else contest_key
                    if contest_key not in winner_roots and contest_root not in winner_roots:
                        continue
        kept.append(dict(m))
    return kept


def split_podium_contests(
    markets: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return ``(bundled_podium_markets, rejected)`` ordered cleanly ``(1st, 2nd, 3rd)`` per contest."""
    by_contest: dict[str, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    rejected: list[dict[str, Any]] = []
    for m in markets:
        parsed = podium_contest_and_place(m)
        if parsed is None:
            rejected.append(dict(m))
            continue
        contest_key, rank = parsed
        by_contest[contest_key].append((rank, dict(m)))

    bundled: list[dict[str, Any]] = []
    for contest_key in sorted(by_contest):
        entries = sorted(by_contest[contest_key], key=lambda item: (item[0], int(item[1].get("id") or 0)))
        ranks = {rank for rank, _ in entries}
        # Same contest 1st + at least one of 2nd/3rd stay together; standalone 2nd/3rd never stand alone.
        if 1 in ranks and (2 in ranks or 3 in ranks):
            for _rank, market in entries:
                bundled.append(market)
        else:
            for _rank, market in entries:
                rejected.append(market)
    return bundled, rejected


def extract_question_shape(title: str) -> tuple[str, str] | None:
    """Extract ``(question_shape, slot_value)`` with no hardcoded verb list."""
    raw = " ".join((title or "").split())
    if not raw or _NUMERIC_LADDER_RE.search(raw):
        return None
    if re.search(r"\bvs\.?\s+", raw, re.IGNORECASE):
        return None

    core = _DEADLINE_SUFFIX_RE.sub("", raw).rstrip("? ").strip()
    core = _YEAR_TOKEN_RE.sub("", core)
    core = " ".join(core.split())
    if _LEAD_CATEGORY_PREFIX_RE.match(core):
        rest = _LEAD_CATEGORY_PREFIX_RE.sub("", core, count=1)
        if rest.lower().startswith(("will ", "who ", "which ")):
            core = rest
    words = core.split()
    if len(words) < 3 or len(words) > 22:
        return None

    low0 = words[0].lower()
    if low0 == "will":
        for idx in range(2, min(7, len(words))):
            tok = words[idx]
            low_tok = tok.lower()
            if not tok[0].islower() or low_tok in _LOWER_SUBJECT_STOPS:
                continue
            slot = " ".join(words[1:idx]).strip()
            if (
                not slot
                or slot.lower() in _LOWER_SUBJECT_STOPS
                or re.fullmatch(r"[\d$.%+-]+", slot)
            ):
                continue
            pred_words = [w.lower() for w in words[idx:]]
            if any(re.search(r"\d", w) for w in pred_words):
                continue
            if len(pred_words) == 1 and pred_words[0] not in _SINGLE_VERB_ALLOWED:
                continue
            return f"Will ___ {' '.join(pred_words)}?", slot
        return None

    if low0 in ("who", "which") and "will" in [w.lower() for w in words[1:5]]:
        widx = next(i for i, w in enumerate(words[1:5], 1) if w.lower() == "will")
        if widx + 2 < len(words):
            pref_words = [w.lower() for w in words[: widx + 2]]
            # Never emit vacuous "Who will be ___?" / "Who will win ___?" catch-alls:
            # advance across lowercase predicate words up to the proper-noun/quoted slot.
            end_idx = widx + 2
            if pref_words[-1] in {"be", "win", "get", "become", "have"}:
                while (
                    end_idx < min(len(words) - 1, widx + 7)
                    and words[end_idx][0].islower()
                ):
                    pref_words.append(words[end_idx].lower())
                    end_idx += 1
            if pref_words[-1] in {"be", "win", "get", "become", "have"}:
                return None
            slot = " ".join(words[end_idx:]).strip()
            if (
                slot
                and slot.lower() not in _LOWER_SUBJECT_STOPS
                and not any(re.search(r"\d", w) for w in pref_words)
            ):
                return f"{' '.join(pref_words).capitalize()} ___?", slot
        return None

    # Frame C: declarative "<Subject> to <verb phrase>"
    if low0 not in _DECLARATIVE_SUBJECT_BAD_FIRST:
        for idx in range(1, min(6, len(words) - 2)):
            if words[idx].lower() == "to":
                subj_words = words[:idx]
                pred_words = [w.lower() for w in words[idx + 1 :]]
                if (
                    len(pred_words) >= 2
                    and pred_words[0] in _DECLARATIVE_PRED_FIRST
                    and any(w[0].isupper() for w in subj_words)
                    and not any(re.search(r"\d", w) for w in pred_words)
                ):
                    return f"___ to {' '.join(pred_words)}", " ".join(subj_words)
    return None


def template_shape_headline(shape: str) -> str:
    """Turn a template like 'Will ___ be acquired?' into a crisp 2-4 word container title."""
    cleaned = shape.replace("___", " ").replace("?", " ")
    tokens = [re.sub(r"[^A-Za-z0-9'-]", "", w) for w in cleaned.split()]
    content = [
        tok
        for tok in tokens
        if tok
        and tok.lower() not in _HEADLINE_DROP_WORDS
        and tok.lower() not in _HEADLINE_STAT_WORDS
    ]
    if not content:
        return "Market Template Watch"
    chosen = content[:3]
    if len(chosen) == 1:
        chosen.append("Outlook")
    elif len(chosen) > 4:
        chosen = chosen[:4]
    return " ".join(w if any(c.isupper() for c in w) else w.capitalize() for w in chosen)


def template_shape_slug(shape: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", shape.lower().replace("___", "x")).strip("-")
    if len(base) <= 44:
        return f"tpl-{base}" if base else "tpl-question"
    digest = hashlib.sha256(shape.encode("utf-8")).hexdigest()[:8]
    return f"tpl-{base[:35].rstrip('-')}-{digest}"


def _to_utc_dt(val: Any, fallback: datetime) -> datetime:
    if isinstance(val, datetime):
        return val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
    if isinstance(val, str) and val.strip():
        try:
            parsed = datetime.fromisoformat(val.strip().replace("Z", "+00:00"))
            return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return fallback
    return fallback


def mine_question_shapes(
    markets: Iterable[Mapping[str, Any]],
    *,
    min_markets: int = 5,
    min_slots: int = 4,
    min_events: int = 3,
    skip_market: Callable[[Mapping[str, Any]], bool] | None = None,
    distinct_event_fn: Callable[[Mapping[str, Any]], str] | None = None,
    scorer_fn: Callable[[Sequence[Mapping[str, Any]], str, str], float] | None = None,
    kicker_fn: Callable[[Sequence[Mapping[str, Any]]], str] | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Mine repeated question-shape templates across eligible open markets."""
    ref_now = now or datetime.now(timezone.utc)
    grouped: dict[str, list[tuple[str, str, Mapping[str, Any]]]] = defaultdict(list)

    for raw in markets:
        if skip_market is not None and skip_market(raw):
            continue
        title = str(raw.get("name") or raw.get("title") or "")
        extracted = extract_question_shape(title)
        if extracted is None:
            continue
        shape, slot = extracted
        ev_key = (
            distinct_event_fn(raw)
            if distinct_event_fn is not None
            else str(raw.get("group_id") or raw.get("id") or "")
        )
        grouped[shape].append((slot.lower(), ev_key, raw))

    min_ev = min(min_events, max(1, int(min_markets)))
    out: list[dict[str, Any]] = []
    for shape, entries in sorted(grouped.items()):
        seen_mids: set[int] = set()
        raw_members: list[dict[str, Any]] = []
        meta_by_mid: dict[int, tuple[str, str]] = {}
        for slot_low, ev_key, m in entries:
            mid = m.get("id")
            if mid is None:
                continue
            mid_int = int(mid)
            if mid_int in seen_mids:
                continue
            seen_mids.add(mid_int)
            raw_members.append(dict(m))
            meta_by_mid[mid_int] = (slot_low, ev_key)
        # Drop standalone 2nd/3rd place podium markets BEFORE counting distinct slots and events.
        members = filter_podium_bundling(raw_members)
        slots = {meta_by_mid[int(m["id"])][0] for m in members}
        events = {meta_by_mid[int(m["id"])][1] for m in members}
        if len(members) < min_markets or len(slots) < min_slots or len(events) < min_ev:
            continue
        slug = template_shape_slug(shape)
        headline = template_shape_headline(shape)
        kicker = kicker_fn(members[:20]) if kicker_fn is not None else "MARKETS"
        interest = (
            scorer_fn(members, slug, headline)
            if scorer_fn is not None
            else float(len(members))
        )
        first_dt = min(_to_utc_dt(m.get("created_at"), ref_now) for m in members)
        out.append(
            {
                "shape": shape,
                "slug": slug,
                "title": headline,
                "count": len(members),
                "distinct_slots": len(slots),
                "distinct_events": len(events),
                "kicker": kicker,
                "interest_score": interest,
                "member_ids": tuple(sorted(int(m["id"]) for m in members)),
                "members": members,
                "first_created_at": first_dt,
            }
        )

    out.sort(key=lambda row: (-float(row["interest_score"]), -int(row["count"]), row["shape"]))
    return out


__all__ = [
    "extract_question_shape",
    "filter_podium_bundling",
    "mine_question_shapes",
    "podium_contest_and_place",
    "split_podium_contests",
    "template_shape_headline",
    "template_shape_slug",
]

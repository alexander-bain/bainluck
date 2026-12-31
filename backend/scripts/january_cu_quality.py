"""Count-only content, evidence and repeat checks on final January previews."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

from app.utils import derived_cu_review as review
from app.utils.guess_daily_writer import has_banned_reader_language
from app.utils.guess_rodeo_card_kinds import context_line_faults
from app.utils.guess_rodeo_rules import (
    has_context_lean_language,
    is_disallowed_rodeo_subject,
    machine_sub_faults,
    statement_faults,
)

STAMP = "Practice · January 2027 · simulated"


# These title leaks can occur even without a number or an explicit probability.
_TITLE_LEAN = re.compile(
    r"\b(?:favou?rites?|favoured|odds[\s‑-]on|shoo[\s-]?in|sure thing|safe bet|"
    r"(?:almost|all but|virtually) certain|too close to call|(?:tipped|projected|poised) to win|"
    r"(?:slim|outside|little|no) chance|underdogs?|guaranteed|certain to win)\b",
    re.IGNORECASE,
)


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value.isprintable()


def _safe(line, percents=(), *, allow_event_year=False):
    # Apply the stricter ranking-leak guard to titles, names and composed copy alike.
    return (
        _text(line)
        and not _TITLE_LEAN.search(line)
        and not has_context_lean_language(line)
        and not is_disallowed_rodeo_subject(line)
        and not statement_faults(line)
        and not context_line_faults(
            line,
            card_kind="one_of_two",
            component_percents=percents,
            allowed_numbers=re.findall(r"\b20\d{2}\b", line) if allow_event_year else (),
        )
    )


def _normalize(text: str) -> str:
    words = re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold())
    return " ".join(w for w in words if not re.fullmatch(r"20\d\d", w))


def _claims(card: dict) -> list[str]:
    # Repeated question wrappers and fact hooks are not the claims.
    rows = card.get("preview_rows")
    return [r["label"] for r in rows] if rows else [card["prompt_text"]]


def _members(candidate: dict) -> tuple[int, ...]:
    if candidate["card_kind"] == review.DUEL:
        return tuple(sorted(candidate[k]["seed_id"] for k in ("side_a", "side_b")))
    if candidate["card_kind"] == "group_by_fact":
        f = candidate["formula"]
        meta = f["entity_metadata_by_outcome_id"]
        return tuple(sorted(meta[str(i)]["seed_id"] for i in f["matched_outcome_ids"]))
    return ()


def copy_faults(
    card: dict, candidate: dict, *, titles: dict[int, str] | None = None
) -> set[str]:
    """Recheck the exact visible text after composing milestones and fields."""
    faults = set()
    sub = card["sub_text"]
    claims = _claims(card)
    duel = candidate["card_kind"] == review.DUEL
    fixed_question = duel and card["prompt_text"] == "Which is more likely?"
    if duel:
        percents = [candidate[k]["percent"] for k in ("side_a", "side_b")]
        if not fixed_question or len(claims) != 2:
            faults.add("duel_shape")
    else:
        percents = [candidate["answer_rp"]]
    # The hint guard treats the neutral question's “more likely” as a lean.
    # Validate that fixed question exactly. Screen every variable line, even
    # when a side happens to contain the same words.
    lines = [sub, *claims, card["category"], card.get("date_line", "")]
    if duel and not fixed_question:
        lines.append(card["prompt_text"])
    for line in lines:
        if has_banned_reader_language(line):
            faults.add("banned_language")
        if is_disallowed_rodeo_subject(line):
            faults.add("off_brand")
        if has_context_lean_language(line):
            faults.add("spoiler")
    # Only claims can use a year, and only from their own source market.
    sources = [candidate["side_a"], candidate["side_b"]] if duel else [candidate]
    for index, line in enumerate([sub, *claims]):
        allowed = ()
        if titles and 0 < index <= len(sources):
            source = titles[sources[index - 1]["market_id"]]
            allowed = re.findall(r"\b20\d{2}\b", source)
        reasons = context_line_faults(
            line, card_kind="one_of_two", component_percents=percents, allowed_numbers=allowed
        )
        if any(
            reason.startswith("spoiler") or "ranking_leak" in reason
            for reason in reasons
        ):
            faults.add("spoiler")
        if reasons or not _safe(line, percents, allow_event_year=bool(allowed)):
            faults.add("unsafe_copy")
    if machine_sub_faults(sub) or any(statement_faults(line, sub) for line in claims):
        faults.add("statement")
    return faults


def quality_report(current: dict, chosen: list, previous: dict, baseline: list) -> dict:
    rows = current["drafts"]
    faults = Counter()
    if any(len(items) != 30 for items in (rows, chosen, previous["drafts"], baseline)):
        faults["short_batch"] += 1

    old_claims = {_normalize(x) for r in previous["drafts"] for x in _claims(r["card"])}
    old_members = {_members(c) for c in baseline} - {()}
    claims, members, markets = Counter(), Counter(), Counter()
    kinds, facts, hooks = Counter(), Counter(), Counter()
    worlds = Counter()
    gaps, unknown = [], []
    for row, candidate in zip(rows, chosen):
        card = row["card"]
        expected = review._draft(candidate, synthetic=True)
        expected["card"]["date_line"] = STAMP
        if row != expected:
            faults["preview_drift"] += 1
        faults.update(copy_faults(card, candidate))
        claims.update(_normalize(line) for line in _claims(card))
        members[_members(candidate)] += 1
        kind = candidate["card_kind"]
        kinds[kind] += 1
        worlds.update(candidate["worlds"])
        if kind == review.DUEL:
            a, b = candidate["side_a"], candidate["side_b"]
            markets.update([a["market_id"], b["market_id"]])
            gap = abs(a["percent"] - b["percent"])
            gaps.append(gap)
            if not 3 <= gap <= 25 or gap != candidate["gap_rp"]:
                faults["duel_gap"] += 1
            if any(
                side["citation"]["value"] != candidate["fact_value"] for side in (a, b)
            ):
                faults["bridge_mismatch"] += 1
            facts[candidate["fact_key"]] += 1
            hooks[_normalize(card["sub_text"])] += 1
        else:
            markets[candidate["market_id"]] += 1
            formula = candidate["formula"]
            facts[formula["fact_key"]] += 1
            unknown.append(candidate["unknown_mass"])
            if candidate["unknown_mass"] > 0.01 or formula["unknown_share"] > 1:
                faults["unknown_mass"] += 1

    repeats = {
        "reused_markets": markets.total() - len(markets),
        "repeated_claims": claims.total() - len(claims),
        "prior_claims": len(old_claims.intersection(claims)),
        "repeated_sets": members.total() - len(members),
        "prior_sets": len(old_members.intersection(members)),
    }
    faults.update({code: n for code, n in repeats.items() if n})
    if (
        set(worlds) != {"playoffs", "super_bowl", "oscars", "pga", "tech"}
        or worlds.total() != 45
    ):
        faults["world_coverage"] += 1
    if kinds != {"group_by_fact": 15, review.DUEL: 15}:
        faults["mix"] += 1
    return {
        "period": "2027-01",
        "cards": len(rows),
        "kinds": dict(kinds),
        "facts": dict(facts),
        "worlds": dict(worlds),
        "duel_gap_range_pp": [min(gaps, default=None), max(gaps, default=None)],
        "max_unknown_mass": max(unknown, default=None),
        "novelty": {
            "baseline": len(previous["drafts"]),
            "unique_claims": len(claims),
            "distinct_duel_hooks": len(hooks),
            **repeats,
        },
        "checks": {
            "cards_checked": min(len(rows), len(chosen)),
            "spoilers": faults["spoiler"],
            "banned_language": faults["banned_language"],
            "off_brand": faults["off_brand"],
        },
        "faults": dict(faults),
    }

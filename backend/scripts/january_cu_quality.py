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
from scripts.stage_derived_cu_candidates import _safe

STAMP = "Practice · January 2027 · simulated"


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


def copy_faults(card: dict, candidate: dict | None = None) -> set[str]:
    """Check a raw staged candidate or the exact preview supplied with its evidence."""
    if candidate is None:
        candidate = card
        try:
            card = review._draft(candidate, synthetic=False)["card"]
        except (KeyError, TypeError, ValueError):
            return {"invalid_candidate"}

    faults = set()
    sub = card["sub_text"]
    claims = _claims(card)
    duel = candidate["card_kind"] == review.DUEL
    fixed_question = duel and card["prompt_text"] == "Which is more likely?"
    if duel:
        percents = [candidate[k].get("percent") for k in ("side_a", "side_b")]
        if not fixed_question or len(claims) != 2:
            faults.add("duel_shape")
    elif candidate["card_kind"] == "group_by_fact" or "answer_rp" in candidate:
        percents = [candidate.get("answer_rp")]
    else:
        # Ordinary Rodeo specs omit the answer. Still forbid every ungrounded number.
        percents = []
    if any(type(p) is not int or not 0 <= p <= 100 for p in percents):
        return {"missing_evidence"}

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
    for line in [sub, *claims]:
        reasons = context_line_faults(
            line, card_kind="one_of_two", component_percents=percents
        )
        if any(
            reason.startswith("spoiler") or "ranking_leak" in reason
            for reason in reasons
        ):
            faults.add("spoiler")
        if reasons or not _safe(line, percents):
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

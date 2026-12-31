"""Read-only practice audit. Run from backend with no arguments for the grading table.

Use --json for counts, or --batches FIRST SECOND THIRD HUBS to check exported
envelopes against the pinned offline rehearsals in that order. No inbox access.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.utils import derived_cu_review as review
from app.utils.guess_daily_writer import has_banned_reader_language
from app.utils.guess_rodeo_rules import (
    has_context_lean_language,
    is_disallowed_rodeo_subject,
)
from scripts.derived_cu_fixtures import synthetic_markets
from scripts.january_cu_fixtures import DUELS, GROUPS
from scripts.january_cu_quality import STAMP as JANUARY
from scripts.january_cu_quality import _claims, _members, _normalize, copy_faults
from scripts.stage_flagship_event_hubs import flagship_review_batch, synthetic_snapshot
from scripts.stage_january_derived_cu import _first_rehearsal, _january
from scripts.staged_draft_reopen import verify_reopen
from scripts.wave_three_fixtures import STAMP, wave_three

from scripts import stage_derived_cu_candidates as staging

# Identify the original, unmodified inbox payloads independently of the new wave.
_PRIOR = ("3e233db047ac2f5d48d077ac", "5fcfccf900d8f28d61598022", "00a080fc52636f4a53282923")
_NAMES = ("Wave 1", "Wave 2", "Wave 3", "Flagships")
_TOPICS = ("sports", "culture", "economics", "tech", "geography")
_FORMATS = ("duels", "facts", "ranges", "named", "head_to_head", "field", "hubs")
# Count a series at most once per review item, across all four envelopes.
# This offline diversity budget permits several different side contests
# while keeping any one series below one sixth of the grading queue.
_MAX_SERIES_SHARE = 0.15
_LEAK = re.compile(
    r"[%$=]|[0-9]\s*[+*/]|(?:\b|_)(?:formula|answer|percent(?:age)?|probability|"
    r"odds|quotes?|basis points?|rendered_percent|market_id|outcome_ids?|rp|"
    r"higher_side|group_by_fact|sum_of_named_outcomes|one_of_two)(?:\b|_)",
    re.IGNORECASE,
)
_FOOTBALL = re.compile(r"\b(?:super\s*bowl|nfl|pro football|gridiron)\b", re.IGNORECASE)


def _first_evidence(catalog: dict, cards: list[dict]) -> None:
    """Recover prices omitted by the first rehearsal without altering its drafts."""
    markets = {m["id"]: m for m in synthetic_markets(catalog)}
    for card in cards:
        sides = [card["side_a"], card["side_b"]] if card["card_kind"] == review.DUEL else [card]
        fields = [markets[side["market_id"]] for side in sides]
        card["competitions"] = tuple(m["name"] for m in fields)
        card["worlds"] = tuple("culture" if m["domain"] == "awards" else "sports" for m in fields)
        if card["card_kind"] != review.DUEL and "answer_rp" not in card:
            field, _ = staging._field(fields[0], catalog, practice=True)
            people = {row["id"]: row["seed_id"] for row in field["outcomes"]}
            formula = card["formula"]
            if card["card_kind"] == "one_of_two":
                ids = (formula["outcome_a_id"], formula["outcome_b_id"])
            elif card["card_kind"] == "everyone_but_favorite":
                ids = people.keys() - {formula["favorite_outcome_id"]}
            else:
                ids = formula["outcome_ids"]
            card["members"] = tuple(sorted(people[i] for i in ids))
            matches = [
                s.answer_rp for s in staging.propose_derived_market_rodeo_specs(field)
                if s.card_kind == card["card_kind"] and s.formula == card["formula"]
            ]
            if len(matches) != 1:
                raise ValueError("missing_evidence")
            card["answer_rp"] = matches[0]


def rehearsals() -> tuple[list[dict], list[list[dict]]]:
    catalog = staging.load_catalog()
    one, first = _first_rehearsal(catalog)
    two, second = _january(catalog)
    three, third = wave_three(catalog)
    hubs = flagship_review_batch(synthetic_snapshot()).model_dump(mode="json", exclude_none=True)
    if tuple(review._digest(x)[:24] for x in (one, two, hubs)) != _PRIOR:
        raise ValueError("prior_batch_drift")
    _first_evidence(catalog, first)
    for i, (group, pair) in enumerate(zip(GROUPS, DUELS, strict=True)):
        second[2 * i]["competitions"] = (group.title,)
        second[2 * i + 1]["competitions"] = tuple(side.title for side in pair)
    return [one, two, three, hubs], [first, second, third]


def _contest(title: str) -> str:
    # An event is narrower than a sport or festival. Separate races within
    # one festival count separately, identical boards with a new year do not.
    name = _normalize(title)
    name = re.sub(r"^(?:the |winner of (?:the )?)", "", name)
    return re.sub(r" (?:winner|champion|winner market)$", "", name)


def _series(contest: str) -> str:
    """Group the venue circuit in Wave 1 and side contests at the four flagships."""
    for circuit in (
        "laurel prize", "hoops trophy", "gridiron cup", "invitational",
        "singles open", "paddle cup",
    ):
        if contest.endswith(" " + circuit):
            return circuit
    for event in ("nfl playoff", "super bowl", "oscars", "pga opener"):
        if contest == event + "s" or contest.startswith(event + " "):
            return event
    return contest


def _screen(card: dict, candidate: dict | None, *, third: bool) -> set[str]:
    faults = set()
    rows = card.get("preview_rows", [])
    if candidate is not None:
        faults.update(copy_faults(card, candidate))
        if any(set(row) != {"label"} for row in rows):
            faults.add("price_or_formula")
    fields = {"category", "source", "prompt_text", "sub_text", "date_line", "layout", "preview_rows"}
    if set(card) - fields:
        faults.add("price_or_formula")
    lines = [card["prompt_text"], card["sub_text"], card["category"], card["date_line"]]
    lines.extend(row["label"] for row in rows)
    for line in lines:
        text = unicodedata.normalize("NFKC", line)
        if _LEAK.search(text):
            faults.add("price_or_formula")
        if third and _FOOTBALL.search(text):
            faults.add("excluded_competition")
        if candidate is None:
            if has_banned_reader_language(text):
                faults.add("banned_language")
            if has_context_lean_language(text):
                faults.add("spoiler")
            if is_disallowed_rodeo_subject(text):
                faults.add("off_brand")
    return faults


def _check_candidate(candidate: dict, third: bool) -> None:
    if candidate["card_kind"] == review.DUEL:
        a, b = candidate["side_a"], candidate["side_b"]
        gap = abs(a["percent"] - b["percent"])
        if (
            gap != candidate["gap_rp"] or not 3 <= gap <= 25
            or any(s["citation"]["value"] != candidate["fact_value"] for s in (a, b))
            or (third and len(set(candidate["worlds"])) != 2)
        ):
            raise ValueError("duel_evidence")
    elif candidate["card_kind"] == "group_by_fact" and (
        candidate["unknown_mass"] > 0.01 or candidate["formula"]["unknown_share"] > 1
    ):
        raise ValueError("unknown_mass")


def _format(kind: str, third: bool) -> str:
    if kind == review.DUEL:
        return "duels"
    if kind == "group_by_fact":
        return "facts"
    if kind == "sum_of_named_outcomes":
        return "ranges" if third else "named"
    if kind == "one_of_two":
        return "head_to_head"
    if kind == "everyone_but_favorite":
        return "field"
    raise ValueError("unknown_format")


async def inspect_batches(bodies: list[dict], evidence: list[list[dict]]) -> dict:
    """Fail closed on any change. Return counts only, never prompts or answers."""
    if len(bodies) != 4 or len(evidence) != 3:
        raise ValueError("incomplete_rehearsal")
    if set(bodies[2]) != {"batch_id", "drafts"}:
        raise ValueError("unexpected_batch_metadata")
    claims, pairs, events, markets = Counter(), Counter(), Counter(), Counter()
    duel_pairs, series = Counter(), Counter()
    formats, topics = defaultdict(Counter), defaultdict(Counter)
    positions = defaultdict(list)
    faults = Counter()
    for wave, (body, cards) in enumerate(zip(bodies[:3], evidence, strict=True)):
        third = wave == 2
        for position, (item, candidate) in enumerate(zip(body["drafts"], cards, strict=True), 1):
            _check_candidate(candidate, third)
            card = item["card"]
            faults.update(_screen(card, candidate, third=third))
            expected = review._draft(candidate, synthetic=True)
            if third:
                expected["card"]["date_line"] = STAMP
            elif wave == 1:
                expected["card"]["date_line"] = JANUARY
            if item != expected:
                faults["preview_drift"] += 1
            lines = tuple(sorted(_normalize(line) for line in _claims(card)))
            claims.update(lines)
            if members := candidate.get("members") or _members(candidate):
                pairs[members] += 1
            contests = [_contest(t) for t in candidate["competitions"]]
            events.update(contests)
            series.update({_series(t) for t in contests})
            kind = candidate["card_kind"]
            if kind == review.DUEL:
                duel_pairs[lines] += 1
                markets.update(candidate[k]["market_id"] for k in ("side_a", "side_b"))
            else:
                markets[candidate["market_id"]] += 1
            fmt = _format(kind, third)
            formats[_NAMES[wave]][fmt] += 1
            if third:
                for topic in candidate["worlds"]:
                    topics[topic][fmt] += 1
                    positions[topic].append(position)

    # The four archived Discover snapshots deliberately show their original
    # simulated percentages. Require identical content, including each
    # display row. Derived previews may never carry any such values.
    hubs = bodies[-1]
    for row in hubs["drafts"]:
        card = row["card"]
        faults.update(_screen(card, None, third=False))
        contest = _contest(card["prompt_text"])
        events[contest] += 1
        series[_series(contest)] += 1
        claims.update(_normalize(line) for line in _claims(card))
        formats[_NAMES[-1]]["hubs"] += 1

    for reason, counts in (
        ("duplicate_claim", claims), ("duplicate_pair", pairs),
        ("duplicate_duel", duel_pairs),
        ("competition_repeat", events), ("reused_market", markets),
    ):
        if counts.total() != len(counts):
            faults[reason] += counts.total() - len(counts)
    largest = max(series.values(), default=0)
    if largest > _MAX_SERIES_SHARE * sum(len(body["drafts"]) for body in bodies):
        faults["series_dominance"] += 1
    if faults:
        raise ValueError(min(faults))
    if tuple(review._digest(x)[:24] for x in (bodies[0], bodies[1], hubs)) != _PRIOR:
        raise ValueError("prior_batch_drift")
    if bodies[2]["batch_id"] != review.BATCH_PREFIX + "wave3-" + review._digest(bodies[2]["drafts"])[:24]:
        raise ValueError("wave_three_drift")
    if formats["Wave 3"] != {"duels": 15, "facts": 6, "ranges": 9} or (
        set(topics) != set(_TOPICS) or any(t.total() != 9 for t in topics.values())
    ):
        raise ValueError("unbalanced_wave_three")
    reopened = await verify_reopen(bodies)
    return {
        "reopened": dict(zip(_NAMES, reopened, strict=True)),
        "formats": {k: dict(v) for k, v in formats.items()},
        "wave_three_by_topic": {k: dict(topics[k]) for k in _TOPICS},
        "wave_three_positions": dict(positions),
        "distinct_claims": len(claims),
        "distinct_duel_pairs": len(duel_pairs),
        "distinct_competitions": len(events),
        "largest_series": largest,
        "distinct_entity_sets": len(pairs),
        "snapshot_rows": sum(len(d["card"]["preview_rows"]) for d in hubs["drafts"]),
        "faults": {},
    }


def table(report: dict) -> str:
    """Count each draft once by format, then each Wave 3 duel side by topic."""
    lines = [
        "Practice batch     Duels   Facts  Ranges   Named    Pair   Field    Hubs   Reopened",
        "─" * 83,
    ]
    for name in _NAMES:
        values = report["formats"][name]
        cells = "".join(f"{values.get(k, 0):8d}" for k in _FORMATS)
        lines.append(f"{name:16}{cells}{report['reopened'][name]:11d}")
    lines.extend((
        "",
        "Wave 3 topic            Duel sides    Facts   Ranges   Review positions",
        "─" * 83,
    ))
    for key, name in zip(
        _TOPICS,
        ("Sports", "Awards and culture", "Economics", "Science and tech", "Geography and weather"),
        strict=True,
    ):
        counts = report["wave_three_by_topic"][key]
        positions = ", ".join(map(str, report["wave_three_positions"][key]))
        lines.append(
            f"{name:24}{counts['duels']:10d}{counts.get('facts', 0):9d}{counts.get('ranges', 0):9d}   {positions}"
        )
    lines.extend((
        "",
        (
            f"Reopened {sum(report['reopened'].values())}/94 in memory. "
            f"{report['distinct_duel_pairs']} distinct duel pairs. "
            f"{report['distinct_competitions']} distinct contests."
        ),
        f"The largest event series appears in {report['largest_series']}/94 items (15% limit).",
        f"Only the archived hubs display values ({report['snapshot_rows']} simulated rows).",
        "No claim repeats, contest repeats, spoilers, answer leaks or banned language detected.",
    ))
    return "\n".join(lines)


def checked_batch(paths: list[Path] | None = None) -> tuple[dict, dict]:
    """Recreate trusted evidence even when verifying a set of saved practice files."""
    bodies, evidence = rehearsals()
    if paths is not None:
        if len(paths) != 4 or any(p.suffix.lower() != ".json" for p in paths):
            raise ValueError("invalid_paths")
        bodies = [staging._read(path) for path in paths]
    report = asyncio.run(inspect_batches(bodies, evidence))
    return bodies[2], report


INVALID = (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, ArithmeticError, RecursionError)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Print aggregate counts as JSON.")
    parser.add_argument("--batches", type=Path, nargs=4, metavar=("FIRST", "SECOND", "THIRD", "HUBS"))
    args = parser.parse_args(argv)
    try:
        _, report = checked_batch(args.batches)
    except INVALID:
        parser.exit(2, '{"error":"invalid_practice_set"}\n')
    print(json.dumps(report, sort_keys=True) if args.json else table(report))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Score the frozen development profiles against reproducible, sourced references."""

from __future__ import annotations

import argparse
import gzip
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from run_cu_development_archive_13898 import (
    Row,
    _development_rows,
    _digest,
    _link_checks,
    _only_development,
    _profiles_and_facts,
    sha256_bytes,
)

from app.utils.cu_eval_scorecard import CU_SCORECARD_FIELDS, score_cu_eval_run
from app.utils.cu_event_facts import cu_event_facts
from app.utils.cu_frame import sanitize_cu_frame
from app.utils.cu_junk_flags import cu_junk_flags
from app.utils.feed_market_quality import is_us_state_legislative_district
from app.utils.sport_keys import get_llm_category_for_prefix, sport_family_key

MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
MONTH_DAY = rf"{MONTH}\s+\d{{1,2}}(?:,?\s+20\d{{2}})?"
DEADLINE = re.compile(
    rf"\bby\s+(?:the end of\s+)?(?:{MONTH_DAY}|20\d{{2}}-\d{{2}}-\d{{2}}|20\d{{2}})\s*\??$",
    re.IGNORECASE,
)
DAILY_HIGH = re.compile(
    rf"^Highest temperature in .+ on (?P<date>{MONTH_DAY})\??$", re.IGNORECASE
)
SEASON_THRESHOLD = re.compile(
    r"(?P<value>\d+(?:\.\d+)?)\+ (?:receiving |passing |rushing )?"
    r"(?P<unit>touchdowns|goals) in the 20\d{2}-\d{2} (?:NFL |NHL )?regular season\??$",
    re.IGNORECASE,
)
PHYSICAL_SPORTS = frozenset({"americanfootball", "basketball", "icehockey", "soccer"})
REGISTRY_KINDS = frozenset({"team", "person", "event_concept", "competition"})


def reference_frame(title: str) -> dict | None:
    daily = DAILY_HIGH.fullmatch(title)
    if daily:
        frame, _ = sanitize_cu_frame(
            {
                "measure": "high_temperature",
                "horizon_kind": "daily",
                "window_date": daily["date"],
            },
            title=title,
        )
        return frame
    threshold = SEASON_THRESHOLD.search(title)
    if threshold:
        frame, _ = sanitize_cu_frame(
            {
                "measure": threshold["unit"],
                "comparator": "gte",
                "value": threshold["value"],
                "unit": threshold["unit"],
                "horizon_kind": "annual",
            },
            title=title,
        )
        return frame
    return None


def derive_case(row: Row) -> dict[str, tuple[object, str]]:
    """Derive only the fields supported by the frozen row and the rubric."""
    title = row["title"]
    linked = row["event_id"] is not None
    start = datetime.fromisoformat(row["linked_start"]) if row["linked_start"] else None
    facts = cu_event_facts(
        title,
        linked_game_id=row["event_id"],
        linked_start=start,
        start_source=row["start_source"],
        linked_league=row["linked_league"],
        home_team_league=row["home_team_league"],
        away_team_league=row["away_team_league"],
    )
    district = is_us_state_legislative_district(title)
    refs = {
        key: (
            value,
            (
                "US district rule"
                if district and key != "event_date"
                else (
                    "linked event schedule/league" if linked else "US election calendar"
                )
            ),
        )
        for key, value in facts.items()
        if value is not None
    }
    sport = sport_family_key(row["linked_league"]) if linked else None
    if sport in PHYSICAL_SPORTS:
        refs["topic"] = "sports", "linked event sport"
        refs["subtopic"] = get_llm_category_for_prefix(sport), "linked event sport"
    elif sport == "esports":
        refs["topic"] = "esports", "linked event sport"
    elif district or (not linked and facts.get("event_date")):
        refs["topic"] = "politics", "US election office"
        refs["subtopic"] = "elections", "US election office"

    if DEADLINE.search(title):
        refs["temporal_class"] = "deadline", "explicit title deadline"
    elif DAILY_HIGH.fullmatch(title):
        refs["topic"] = "weather", "daily high-temperature template"
        refs["temporal_class"] = "periodic", "daily high-temperature template"
        refs["recurrence"] = "daily", "daily high-temperature template"
    elif (
        sport in PHYSICAL_SPORTS
        or sport == "esports"
        or (not linked and facts.get("event_date"))
    ):
        refs["temporal_class"] = "event_tied", "linked fixture or dated US election"

    if frame := reference_frame(title):
        refs["frame"] = frame, "explicit daily high or season threshold"
    if row["outcome_names"]:
        refs["junk_flags"] = (
            cu_junk_flags(row["outcome_names"], []),
            "frozen outcome labels",
        )
    if row["status"] == "resolved":
        refs["liveness"] = "resolved", "frozen market status"
    elif row["status"] == "open":
        probabilities = [
            out["prob"] for out in row["outcomes"] if out["prob"] is not None
        ]
        if not probabilities:
            liveness = "unknown"
        else:
            best = min(probabilities, key=lambda probability: abs(probability - 0.5))
            if best <= 0.02 or best >= 0.98:
                liveness = "dead"
            elif best <= 0.05 or best >= 0.95:
                liveness = "extreme"
            else:
                liveness = "active"
        refs["liveness"] = liveness, "frozen status and closest-to-even price"
    return refs


def _answer_rows(refs: dict[int, dict], eligible: set[int]) -> list[Row]:
    return [
        {
            "market_id": mid,
            "answers": {key: answer for key, (answer, _) in refs[mid].items()},
        }
        for mid in sorted(eligible)
        if refs[mid]
    ]


def _totals(answers: list[Row], predictions: list[Row], writer_rev: int) -> dict:
    scorecard = score_cu_eval_run(
        answers, predictions, as_of="2026-12-10", writer_rev=writer_rev, dataset="dev"
    )
    return {row["field"]: row["total"] for row in scorecard["fields"]}


def score_development(
    profiles: Path, links: Path, reviews: Path, entities: Path
) -> Row:
    cases, dev_hash = _only_development()
    raw = profiles.read_bytes()
    predictions, archived_facts, writer_rev = _profiles_and_facts(raw, cases)
    pilot_ids = {pred["market_id"] for pred in predictions}
    refs = {mid: derive_case(row) for mid, row in cases.items()}
    snapshot_activity = {
        mid: {"liveness": fields.pop("liveness")}
        for mid, fields in refs.items()
        if "liveness" in fields
    }
    # The frozen market prices were captured at a different time from the
    # writer profiles. The pilot's recorded no-price observations are concurrent.
    for mid, fields in archived_facts.items():
        if "liveness" in fields:
            refs[mid]["liveness"] = (
                fields["liveness"],
                "pilot observation at profile time",
            )

    archived_pairs = _development_rows(links, set(cases))
    reviewed = _link_checks(reviews, set(cases))
    needed = {row["wikidata_id"] for row in archived_pairs}
    with gzip.open(entities, "rt", encoding="utf-8") as stream:
        registry = {
            row["wikidata_id"]: row
            for line in stream
            if (row := json.loads(line))["wikidata_id"] in needed
        }

    verified_names = defaultdict(set)
    sure_names = defaultdict(set)
    title_ids = defaultdict(set)
    sure_title_ids = defaultdict(set)
    for row in archived_pairs:
        mid, qid = row["market_id"], row["wikidata_id"]
        if row["role"] != "title" or qid not in registry:
            continue
        record = registry[qid]
        grade = reviewed.get((mid, qid))
        title_ids[mid].add(qid)
        if grade == "correct":
            verified_names[mid].add(record["label"])
        if row["status"] == "sure" and grade not in {"wrong", "unclear"}:
            sure_names[mid].add(record["label"])
            if record["kind"] in REGISTRY_KINDS:
                sure_title_ids[mid].add(qid)
    for mid, names in verified_names.items():
        refs[mid]["entities"] = (
            sorted(names),
            "archived Checker-confirmed title identity",
        )

    # A unique plausible title ID can supply a candidate for review. The legacy
    # profile's entity:N and team:N refs have no frozen mapping to these QIDs.
    subject_candidates = {
        mid: next(iter(ids))
        for mid, ids in sorted(sure_title_ids.items())
        if len(ids) == 1 and title_ids[mid] == ids
    }
    comparison = _totals(_answer_rows(refs, pilot_ids), predictions, writer_rev)
    snapshot_scores = _totals(
        _answer_rows(snapshot_activity, pilot_ids & snapshot_activity.keys()),
        predictions,
        writer_rev,
    )
    provisional_names = {
        mid: {"entities": (sorted(names), "screened seed title link")}
        for mid, names in sure_names.items()
    }
    seed_scores = _totals(
        _answer_rows(provisional_names, pilot_ids & provisional_names.keys()),
        predictions,
        writer_rev,
    )
    return {
        "markets": len(cases),
        "stored_profiles": len(predictions),
        "writer_rev": writer_rev,
        "input_sha256": {
            "development": dev_hash,
            "profiles": sha256_bytes(raw),
            "screened_links": sha256_bytes(links.read_bytes()),
            "link_reviews": sha256_bytes(reviews.read_bytes()),
            "seed_entities": sha256_bytes(entities.read_bytes()),
        },
        "references_sha256": _digest(
            {
                "direct": refs,
                "frozen_activity": snapshot_activity,
                "seed_names": provisional_names,
            }
        ),
        "fields": {
            spec.key: {
                "sources": dict(
                    Counter(
                        fields[spec.key][1]
                        for fields in refs.values()
                        if spec.key in fields
                    )
                ),
                "score": comparison[spec.key],
            }
            for spec in CU_SCORECARD_FIELDS
        },
        "frozen_activity": {
            "cases": len(snapshot_activity),
            "values": dict(
                Counter(fields["liveness"][0] for fields in snapshot_activity.values())
            ),
            "cross_snapshot_score": snapshot_scores["liveness"],
        },
        "seed_names": {
            "markets": len(sure_names),
            "unverified_reference_agreement": seed_scores["entities"],
        },
        "seed_subject_candidates": subject_candidates,
        "supporting_structure": dict(
            Counter(
                flag
                for fields in refs.values()
                for flag in fields.get("junk_flags", ([], ""))[0]
            )
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("profiles", "links", "reviews", "entities"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            score_development(args.profiles, args.links, args.reviews, args.entities),
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

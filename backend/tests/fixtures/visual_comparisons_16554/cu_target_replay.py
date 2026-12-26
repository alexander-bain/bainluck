"""Offline only. PYTHONPATH=backend python cu_target_replay.py CATALOG.zip PROFILES.jsonl.gz

Pass --catalog-sha256 and --profiles-sha256 to pin the export. Only counts
leave this process. Unreviewed profiles never become reviewed here.
"""

import argparse
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from zipfile import ZipFile

from app.utils.discover_award_counts import build_award_counts
from app.utils.discover_college_wins import build_college_wins
from app.utils.discover_comparison_inputs import identifier, instant, markets
from app.utils.discover_cu_ladders import build_cu_ladders
from app.utils.discover_cu_targets import (
    MEASURES,
    _agrees,
    _monotone,
    _pair,
    _target,
    build_cu_targets,
)
from app.utils.discover_football_wins import build_football_wins
from app.utils.discover_ladders import build_ladder_cards
from app.utils.discover_opening_weekends import build_opening_weekends
from app.utils.discover_podium import build_podium_cards
from app.utils.discover_season_totals import build_season_totals


def links(cards):
    return [
        str(mid)
        for card in cards
        for mid in (card.get("market_ids") or [r["market_id"] for r in card["rows"]])
    ]


def build(rows, reviews, now):
    existing = build_podium_cards(rows, as_of=now)["cards"]
    for builder in (
        build_ladder_cards,
        build_opening_weekends,
        build_award_counts,
        build_season_totals,
        build_football_wins,
        build_college_wins,
    ):
        existing.extend(builder(rows, as_of=now))
    ladders = build_cu_ladders(
        rows, reviews, as_of=now, reserved_market_ids=links(existing)
    )
    targets = build_cu_targets(
        rows, reviews, as_of=now, reserved_market_ids=links(existing + ladders)
    )
    return existing, ladders, targets


def coverage(rows, reviews, now):
    """Report losses by stage. Neither ceiling is a count of valid cards.
    Never supply synthetic subjects, review flags or generation timestamps.
    """
    counts = {k: Counter() for k in MEASURES}
    by_id = {}
    for review in reviews:
        mid = str(review["market_id"])
        if mid in by_id:
            raise ValueError("Repeated profile")
        by_id[mid] = review["profile"]
    open_ids = {identifier(row) for row, _, _ in markets(rows, now)}
    curves = defaultdict(list)
    for row in rows:
        mid = identifier(row)
        profile = by_id.get(mid, {})
        measure = (profile.get("frame") or {}).get("measure")
        if measure in counts:
            counts[measure]["frames"] += 1
        if (
            row.get("source") != "polymarket"
            or row.get("market_type") != "container_member"
        ):
            continue
        if measure in counts:
            bucket = counts[measure]
            bucket["members"] += 1
            stamp = instant(profile.get("generated_at"))
            if profile.get("subject_resolved") is True:
                bucket["resolved"] += 1
                if stamp and now - timedelta(days=1) < stamp <= now:
                    bucket["fresh_resolved"] += 1
        t = _target(row["name"])
        if not t:
            continue
        c = counts[t.measure]
        c["literal_titles"] += 1
        if not profile:
            c["no_profile"] += 1
        elif not measure:
            c["frame_loss_" + str(profile.get("frame_drop_reason"))] += 1
        elif measure == t.measure:
            c["matching_measure"] += 1
            if _agrees(t, row, profile):
                c["matching_frame"] += 1
        pair = _pair(row, now) if mid in open_ids else None
        curves[t.curve].append((t, row, pair, profile))
        if pair:
            c["quoted_titles"] += 1
            if not measure:
                c["quoted_missing_frame"] += 1
            if profile.get("subject_resolved") is not True:
                c["quoted_unresolved"] += 1
            if not measure and profile.get("subject_resolved") is not True:
                c["quoted_missing_both"] += 1

    # Even perfect registry coverage cannot mend a missing or crossed
    # sibling quote. Group before looking at CU to bound the price supply.
    priced = Counter()
    agreed = Counter()
    for curve in curves.values():
        if not all(pair for _, _, pair, _ in curve):
            continue
        if not _monotone([(t, pair[0]) for t, _, pair, _ in curve]):
            continue
        for t, row, _, profile in curve:
            group = (
                t.measure,
                t.period,
                t.label,
                instant(row["resolution_date"]),
                t.event_key(row.get("group_id")),
            )
            priced[group] += 1
            if _agrees(t, row, profile):
                agreed[group] += 1
    for group, size in priced.items():
        if size >= 3:
            bucket = counts[group[0]]
            bucket["price_groups"] += 1
            bucket["grouped_contracts"] += size
            bucket["ceiling_without_cu"] += size // 3
            bucket["ceiling_with_matching_frames"] += agreed[group] // 3
    return counts


def compare(rows, reviews, now):
    existing, ladders, targets = build(rows, reviews, now)
    if (existing, ladders, targets) != build(rows[::-1], reviews[::-1], now):
        raise ValueError("Order-dependent comparison")
    cards = existing + ladders + targets
    by_id = {identifier(m): m for m in rows}
    if len(by_id) != len(rows) or len(set(links(cards))) != len(links(cards)):
        raise ValueError("Repeated market")
    for card in cards:
        if any(by_id[mid]["source"] != card["source"] for mid in links([card])):
            raise ValueError("Venue mismatch")
    for card in targets:
        for point in card["rows"]:
            parent = by_id[point["market_id"]]
            (yes,) = [o for o in parent["outcomes"] if o["name"] == "Yes"]
            if (
                identifier(yes) != point["outcome_id"]
                or yes["current_probability"] != point["probability"]
            ):
                raise ValueError("Wrong outcome or price")
    return dict(
        as_of=now.isoformat(),
        markets=len(rows),
        outcomes=sum(len(m["outcomes"]) for m in rows),
        profiles=len(reviews),
        verified=sum(m.get("verified") is True for m in reviews),
        existing=len(existing),
        existing_links=len(links(existing)),
        cu_ladders=len(ladders),
        cu_targets=Counter(c["measure"] for c in targets),
        cards=len(cards),
        distinct_links=len(links(cards)),
        short_of_30=max(0, 30 - len(cards)),
        coverage=coverage(rows, reviews, now),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("profiles", type=Path)
    parser.add_argument("--catalog-sha256", required=True)
    parser.add_argument("--profiles-sha256", required=True)
    args = parser.parse_args()
    for path, pin in [
        (args.catalog, args.catalog_sha256),
        (args.profiles, args.profiles_sha256),
    ]:
        if hashlib.sha256(path.read_bytes()).hexdigest() != pin:
            parser.error("Snapshot digest mismatch")
    with ZipFile(args.catalog) as archive:
        now = datetime.fromisoformat(
            json.loads(archive.read("manifest.json"))["exported_at_utc"]
        )
        rows = list(map(json.loads, archive.open("markets.jsonl")))
    with gzip.open(args.profiles) as stream:
        reviews = list(map(json.loads, stream))
    print(json.dumps(compare(rows, reviews, now), sort_keys=True, indent=2))

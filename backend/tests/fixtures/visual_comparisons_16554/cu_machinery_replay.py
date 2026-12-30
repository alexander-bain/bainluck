"""Dec 25 offline replay. Use either a direct links export or the applied Wave 1 inputs."""

import argparse
import csv
import gzip
import hashlib
import io
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

from app.utils.cu_frame import _is_season, sanitize_cu_frame
from app.utils.discover_award_counts import build_award_counts
from app.utils.discover_budget_balances import build_budget_balances
from app.utils.discover_college_wins import build_college_wins
from app.utils.discover_comparison_inputs import instant
from app.utils.discover_cu_machinery import (
    Rejected,
    _bind,
    _book,
    _validated_frame,
    build_cu_comparisons,
)
from app.utils.discover_football_wins import build_football_wins
from app.utils.discover_joint_fields import build_field_comparisons
from app.utils.discover_kalshi_ranks import build_kalshi_ranks
from app.utils.discover_ladders import build_ladder_cards
from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY
from app.utils.discover_milestones import build_milestones
from app.utils.discover_opening_weekends import build_opening_weekends
from app.utils.discover_podium import build_podium_cards
from app.utils.discover_season_totals import build_season_totals
from app.utils.futures_liveness import ENTITY_LINKS_METADATA_KEY

CATALOG = "e443f514348b6db3107f845e02272ea8b8d7b24992ddf5e988db8247e9fcb67a"
PROFILES = "ef0b82a66eb023110cc1c9479d2d7ba6f1f9b0fd6a65e42b21930c74b02332d7"
LINKS = "756daf41809146680b51de42e7731373db8cabf2769965253354a3d677c59d0c"
HOLDERS = "335732e45694697a5bb5f715211f90ab19070753e315bf426c2b36fd9800c400"
BATCH = "cu13903:wave1-20261225"


def checked(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Wrong digest for {path.name}")
    return data


def baseline(rows, now):
    cards = build_podium_cards(rows, as_of=now)["cards"]
    for build in (
        build_ladder_cards,
        build_opening_weekends,
        build_award_counts,
        build_season_totals,
        build_football_wins,
        build_college_wins,
        build_kalshi_ranks,
        build_milestones,
        build_field_comparisons,
        build_budget_balances,
    ):
        cards.extend(build(rows, as_of=now))
    ids = [
        mid
        for c in cards
        for mid in (c.get("market_ids") or [r["market_id"] for r in c["rows"]])
    ]
    if len(cards) != 37 or len(ids) != 125 or len(set(ids)) != 125:
        raise ValueError("Unexpected baseline or repeated market")
    return ids


def wave1(links, holders):
    # Mirrors plan_link_backfill's exact (kind, external_ref) join and SET semantics.
    # Only entities loaded by the applied batch. Never promote a collision or a plan.
    entities = {}
    refs = {}
    for h in csv.DictReader(io.StringIO(checked(holders, HOLDERS).decode())):
        if h["loaded_by"] != BATCH:
            continue
        eid = int(h["entity_id"])
        entities[eid] = {
            "id": eid,
            "kind": h["kind"],
            "canonical_name": h["canonical_name"],
            "source_team_id": int(h["source_team_id"]) if h["source_team_id"] else None,
            "sport_key": h["sport_key"] or None,
            "slug": None,
            "external_ref": h["external_ref"],
        }
        refs[h["kind"], h["external_ref"]] = eid
    payloads = defaultdict(lambda: {"title": set(), "options": set()})
    for line in gzip.decompress(checked(links, LINKS)).splitlines():
        x = json.loads(line)
        eid = refs.get((x["kind"], x["ref"]))
        if eid is not None:
            payloads[x["market_id"]][
                {"title": "title", "option": "options"}[x["role"]]
            ].add(eid)
    bound = {
        mid: {
            "batch": BATCH,
            "title": sorted(p["title"]),
            "options": sorted(p["options"]),
        }
        for mid, p in payloads.items()
    }
    ties = sum(len(p["title"]) + len(p["options"]) for p in bound.values())
    if (len(entities), len(bound), ties) != (6474, 18474, 56240):
        raise ValueError("Applied link totals changed")
    return bound, entities, {}


def refresh_cu_window(market):
    """Re-read an explicitly blank v2 window on a copy, before sibling discovery.

    A settlement can disambiguate a literal in the title. It cannot supply a
    missing date, clear a different refusal, or replace an existing window.
    """
    meta = market["market_metadata"]
    profile = meta.get(DISCOVER_LLM_METADATA_KEY)
    if (
        not isinstance(profile, dict)
        or profile.get("schema_version") != 2
        or profile.get("frame_drop_reason")
        or profile.get("frame_slot_drops")
        not in (None, {}, {"window_date": "invalid_window_date"})
    ):
        return market
    old = profile.get("frame")
    if (
        not isinstance(old, dict)
        or "window_date" not in old
        or old["window_date"] is not None
    ):
        return market
    stamp = instant(market.get("resolution_date"))
    if not stamp or not isinstance(market.get("name"), str):
        return market
    drops = {}
    frame, reason = sanitize_cu_frame(
        old, title=market["name"], settles_on=stamp.date(), slot_drops=drops
    )
    if not frame or reason or drops:
        return market
    window = frame["window_date"]
    if not window or window.startswith("--"):
        return market
    # A season has the length of a month but cannot prove one.
    if _is_season(window) and frame.get("horizon_kind") != "annual":
        return market
    updated = {**profile, "frame": frame, "frame_slot_drops": {}}
    return {**market, "market_metadata": {**meta, DISCOVER_LLM_METADATA_KEY: updated}}


def _window_counts(market, fresh, entities, book_ok, counts):
    """Count successive gates on unreserved, linked, windowless frames only."""
    old = market["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"]
    if old.get("window_date"):
        return
    counts["windowless"] += 1
    frame = fresh["market_metadata"][DISCOVER_LLM_METADATA_KEY]["frame"]
    if not frame.get("window_date"):
        # The writer also finds yearless dates. Keep them separate from
        # usable windows, and never give them a year from the settlement.
        candidate, _ = sanitize_cu_frame(
            old,
            title=market["name"],
            settles_on=datetime.fromisoformat(market["resolution_date"]).date()
            if market.get("resolution_date")
            else None,
        )
        if candidate:
            window = candidate.get("window_date") or ""
            if window.startswith("--"):
                counts["yearless"] += 1
            elif _is_season(window) and candidate.get("horizon_kind") != "annual":
                counts["incompatible_season"] += 1
        return
    counts["dated"] += 1
    try:
        _validated_frame(frame, market["name"])
        counts["valid_period"] += 1
        counts["valid_period_and_book"] += int(book_ok)
        key, level, subjects = _bind(fresh, entities)
    except Rejected:
        return
    counts["bound"] += 1
    counts["bound_and_book"] += int(book_ok)
    # Audit the historical 80-point cohort separately. This never selects
    # rows for the builder or limits the wider sibling check.
    if key[4:7] == ("points", "points", "gte") and level == 80 and len(subjects) == 1:
        counts["points_bound"] += 1
        exact = entities[subjects[0]]["canonical_name"] in market["name"]
        counts["points_exact"] += int(exact)
        counts["points_book"] += int(book_ok)
        counts["points_exact_and_book"] += int(exact and book_ok)
        if book_ok and old.get("horizon_kind") == "annual":
            counts["points_original_valid_period"] += 1
            counts["points_original_exact"] += int(exact)


def staged_report(report, reserved, now):
    """What review staging adds (#16673), in counts and ids only. Never a title or a name."""
    served = [mid for card in report.cards for mid in card["market_ids"]]
    staged = [mid for card in report.staged for mid in card["market_ids"]]
    if len(set(map(str, staged + served + reserved))) != len(staged + served + reserved):
        raise ValueError("A staged card repeats a market")
    return dict(
        staged_cards=len(report.staged),
        staged_markets=len(staged),
        staged_rejections=report.staged_rejections,
        staged=[
            dict(
                shape=card["cu"],
                columns=len(card["columns"]),
                blocked_by=card["review"]["blocked_by"],
                compared=card["review"]["compared"],
                rows_shown=len(card["rows"]),
                leaders_named=sum(high is not None for high in card["field_highs"]),
                withheld=Counter(w["reason"] for w in card["review"]["withheld"]),
                withheld_markets=sorted(
                    int(mid) for w in card["review"]["withheld"] for mid in w["market_ids"]
                ),
                withheld_options=sum(len(w["outcome_ids"]) for w in card["review"]["withheld"]),
                oldest_quote_hours=round(
                    (now - instant(card["oldest_quote"])).total_seconds() / 3600, 2
                ),
            )
            for card in report.staged
        ],
    )


def write_staged(report, now, path):
    """The staged cards themselves, for `scripts/stage_cu_partial_comparisons.py`.

    They hold titles and names, so they go to a new file the caller names and never
    into the report, which stays counts and ids only.
    """
    from scripts.stage_cu_partial_comparisons import cards_document

    with open(path, "x", encoding="utf-8") as out:
        # A staged card is plain data already: its times are text as the builder wrote them.
        json.dump(cards_document(report.staged, now), out, ensure_ascii=False)


def replay(
    catalog,
    profiles,
    bindings,
    *,
    refresh_windows=False,
    diagnostics=False,
    stage_partial=False,
    staged_out=None,
):
    with ZipFile(io.BytesIO(checked(catalog, CATALOG))) as z:
        now = datetime.fromisoformat(
            json.loads(z.read("manifest.json"))["exported_at_utc"]
        )
        markets = {m["id"]: m for m in map(json.loads, z.open("markets.jsonl"))}
    reserved = baseline(list(markets.values()), now)
    linked, entities, teams = bindings
    linked = {mid: x for mid, x in linked.items() if isinstance(x, dict)}
    for mid, m in markets.items():
        m["market_metadata"] = {ENTITY_LINKS_METADATA_KEY: linked.get(mid)}
    books = Counter()
    windows = Counter()
    seen = set()
    frame_entities = set()
    dated = 0
    dropped_windows = 0
    for line in gzip.decompress(checked(profiles, PROFILES)).splitlines():
        row = json.loads(line)
        mid = row["market_id"]
        m = markets[mid]
        if (
            mid in seen
            or row["title"] != m["name"]
            or row["source"] != m["source"]
            or row["external_id"] != m["external_id"]
            or Counter(row["outcome_external_ids"])
            != Counter(o["external_id"] for o in m["outcomes"])
        ):
            raise ValueError("Profile binding mismatch")
        seen.add(mid)
        m["market_metadata"][DISCOVER_LLM_METADATA_KEY] = row["profile"]
        frame = row["profile"].get("frame")
        if frame and frame.get("window_date"):
            dated += 1
        if mid in linked and frame and str(mid) not in reserved:
            if "window_date" in (row["profile"].get("frame_slot_drops") or {}):
                dropped_windows += 1
            for slot in ("title", "options"):
                frame_entities.update(linked[mid].get(slot, []))
            try:
                _book(m, now)
                book = "ok"
            except Rejected as exc:
                book = str(exc)
            books[book] += 1
            if refresh_windows:
                markets[mid] = refresh_cu_window(m)
                _window_counts(m, markets[mid], entities, book == "ok", windows)
    report = build_cu_comparisons(
        markets.values(),
        entities,
        teams,
        as_of=now,
        reserved_market_ids=reserved,
        stage_partial=stage_partial,
    )
    added = [mid for card in report.cards for mid in card["market_ids"]]
    if len(set(map(str, added + reserved))) != len(added) + len(reserved):
        raise ValueError("Repeated market")
    detail = {}
    if diagnostics:
        from tests.fixtures.visual_comparisons_16554.cu_group_audit import audit_groups

        detail["diagnostics"] = audit_groups(
            markets.values(), entities, now, reserved, report
        )
    if stage_partial:
        detail["review_staging"] = staged_report(report, reserved, now)
    if staged_out is not None:
        write_staged(report, now, staged_out)
    return dict(
        **detail,
        **({"window_replay": windows} if refresh_windows else {}),
        markets=len(markets),
        profiles=len(seen),
        linked=len(set(markets) & set(linked)),
        baseline=37,
        reserved=len(reserved),
        profiles_with_window=dated,
        linked_frame_window_drops=dropped_windows,
        distinct_entities_on_linked_frames=Counter(
            entities[i]["kind"] for i in frame_entities if i in entities
        ),
        candidate_groups=report.candidates,
        new_cards=len(report.cards),
        new_markets=len(added),
        combined_markets=len(added + reserved),
        market_rejections=report.market_rejections,
        group_rejections=report.group_rejections,
        book_check_on_linked_frames=books,
        artwork={
            k: {"shown": report.artwork[k], "total": report.displayed[k]}
            for k in report.displayed
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("profiles", type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--wave1", nargs=2, type=Path, metavar=("LINKS", "HOLDERS"))
    source.add_argument(
        "--snapshot",
        type=Path,
        help="JSON with markets (market_id, cu_entity_links), entities and teams arrays",
    )
    parser.add_argument(
        "--refresh-windows",
        action="store_true",
        help="Re-sanitize blank v2 windows from the frozen titles, offline only",
    )
    parser.add_argument(
        "--diagnostics",
        action="store_true",
        help="Check all sibling books and matrix gaps, including groups vetoed before pricing",
    )
    parser.add_argument(
        "--stage-partial",
        action="store_true",
        help="Also stage refused groups for review without their stale, unpriced or "
        "inexactly named contenders. Never changes the cards or the baseline",
    )
    parser.add_argument(
        "--staged-out",
        type=Path,
        help="With --stage-partial: write the staged cards to this new file, for "
        "scripts/stage_cu_partial_comparisons.py. The report still holds counts only",
    )
    args = parser.parse_args()
    if args.staged_out is not None and not args.stage_partial:
        parser.error("--staged-out needs --stage-partial")
    if args.wave1:
        bindings = wave1(*args.wave1)
    else:
        data = json.loads(args.snapshot.read_bytes())
        bindings = (
            {m["market_id"]: m[ENTITY_LINKS_METADATA_KEY] for m in data["markets"]},
            {e["id"]: e for e in data["entities"]},
            {t["id"]: t for t in data["teams"]},
        )
    result = replay(
        args.catalog,
        args.profiles,
        bindings,
        refresh_windows=args.refresh_windows,
        diagnostics=args.diagnostics,
        stage_partial=args.stage_partial,
        staged_out=args.staged_out,
    )
    print(json.dumps(result, sort_keys=True, indent=2))

"""Fictional night files and a bounded rank experiment. No service access.

Run python scripts/cu_nightly_replay.py demo DIRECTORY to write seven nights.
Run python scripts/cu_nightly_replay.py score DIRECTORY to replay those files.
Only accepts this synthetic projection. No changes are applied to a product.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from fractions import Fraction
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path

REASONS = ("unknown_subject", "too_hard", "too_obvious", "confusing", "not_interesting")
FACES = ("no", "okay", "good", "funny", "too_good")
READS = {
    "guess_admin_quality",
    "guess_admin_return_counts",
    "machinery_proposals",
    "ranking_grades",
    "ranking_label_summary",
    "ranking_label_flagged",
    "funnel_summary",
}
SURFACES = ("game", "discover", "search")
MIN_VOTES = 20
MIN_CARD_VOTES = 5
MIN_LATER_NIGHTS = 2
MARKER = "fictional-v1"


def sample(day: date, n: int):
    """One night's minimal projections. Never store text, reviewer IDs or users."""
    stamp = day.isoformat()
    cards = []
    for i, kind in enumerate(
        (
            "side",
            "versus",
            "side",
            "versus",
            "side",
            "four",
            "leader",
            "four",
            "leader",
            "four",
            *("chance",) * 5,
        )
    ):
        topic = ("Sports", "Stars", "Odd stuff", "Sports", "Stars")[i % 5]
        up = (5 if topic == "Sports" else 9 if topic == "Odd stuff" else 15) + (
            i + n
        ) % 3
        if n == 5 and i == 11:
            up = 4
        cards.append(
            dict(
                card_id=f"demo-{stamp}-{i}",
                kind=kind,
                step=("easy", "medium", "hard")[i // 5],
                topic=topic,
                card_up=up,
                card_down=20 - up,
                **{
                    "down_" + r: sum((j + n + i) % 5 == k for j in range(19 - up))
                    for k, r in enumerate(REASONS)
                },
                **{
                    "roast_" + f: 1 + (k + n + i) % 4 if kind == "chance" else 0
                    for k, f in enumerate(FACES)
                },
            )
        )
    grades = []
    for i in range(32):
        family = "bundle" if i % 2 else "futures"
        liked = bool(i % 2) if n != 6 else not i % 2
        if i // 2 == (n % 4):
            liked = not liked
        grades.append(
            dict(
                slate_id="demo-" + stamp,
                surface="discover",
                expert=True,
                item_key=f"{family}:demo-{stamp}-{i}",
                position=i + 1,
                grade=("interesting" if i % 3 else "shareable") if liked else "neither",
            )
        )
    flag = [
        dict(item_key=grades[0]["item_key"], drop_count=1, fix_count=2, keep_count=0)
    ]
    return dict(
        schema=MARKER,
        day=stamp,
        reads=dict(
            guess_admin_quality=dict(
                ratings_available=True,
                rows=[dict(day=stamp, layer3=dict(per_card=cards))],
            ),
            guess_admin_return_counts=dict(
                available=True,
                rows=[
                    dict(
                        first_played_date=(day - timedelta(days=1)).isoformat(),
                        day_n=j,
                        event="daily_game_played",
                        count=count,
                    )
                    for j, count in [(0, 125 + n), (1, 25 + n)]
                ],
            ),
            machinery_proposals=dict(
                latest_verdicts={
                    f"demo-{stamp}-{i}": dict(
                        review_day=stamp, label="keep" if (i + n) % 3 else "kill"
                    )
                    for i in range(8)
                }
            ),
            ranking_grades=dict(grades=grades),
            ranking_label_summary=dict(
                batch_id="demo-" + stamp,
                total_items=32,
                done_count=25 + n,
                peer_overlap_items=12,
                peer_matched_items=9,
            ),
            ranking_label_flagged=dict(
                selected=dict(day=stamp, flagged_count=len(flag), items=flag)
            ),
            funnel_summary=dict(
                available=True,
                doors=[
                    dict(
                        door=k,
                        per_day=[
                            dict(
                                day=stamp,
                                counts=dict(
                                    arrived=110 + n + j,
                                    first_card_answered=68 + j,
                                    easy_finished=45 + j,
                                    all_fifteen_finished=33 + j,
                                    market_tap_through=8 + j,
                                ),
                            )
                        ],
                    )
                    for j, k in enumerate("GSE")
                ],
            ),
        ),
    )


@dataclass(frozen=True)
class Item:
    key: str
    group: str
    position: int
    feature: str
    good: int
    bad: int

    @property
    def votes(self):
        return self.good + self.bad


def count(x):
    if type(x) is not int or x < 0:
        raise ValueError("invalid count")
    return x


def read_night(obj):
    if (
        obj.get("schema") != MARKER
        or set(obj) != {"schema", "day", "reads"}
        or set(obj["reads"]) != READS
    ):
        raise ValueError("expected fictional night projection")
    day = date.fromisoformat(obj["day"])
    r = obj["reads"]
    pools = {s: [] for s in SURFACES}
    q = r["guess_admin_quality"]
    if q["ratings_available"] is True:
        (row,) = q["rows"]
        if row["day"] != obj["day"]:
            raise ValueError("date mismatch")
        for pos, c in enumerate(row["layer3"]["per_card"], 1):
            down = count(c["card_down"])
            if sum(count(c["down_" + reason]) for reason in REASONS) > down:
                raise ValueError("excess reasons")
            for face in FACES:
                count(c["roast_" + face])
            pools["game"].append(
                Item(
                    c["card_id"],
                    c["step"] + "/" + c["kind"],
                    pos,
                    c["topic"],
                    count(c["card_up"]),
                    down,
                )
            )
    for g in r["ranking_grades"]["grades"]:
        if g["surface"] != "discover" or g["expert"] is not True:
            continue
        grade = g["grade"]
        if grade not in ("neither", "interesting", "shareable"):
            raise ValueError("unknown grade")
        pos = count(g["position"])
        if not 1 <= pos <= 500:
            raise ValueError("invalid position")
        family, sep, _ = g["item_key"].partition(":")
        if not sep or not family:
            raise ValueError("missing family")
        pools["discover"].append(
            Item(
                g["item_key"],
                g["slate_id"],
                pos,
                family,
                int(grade != "neither"),
                int(grade == "neither"),
            )
        )
    for surface, items in pools.items():
        if len({x.key for x in items}) != len(items) or len(
            {(x.group, x.position) for x in items}
        ) != len(items):
            raise ValueError("duplicate grade or position")
        if surface == "game":
            pools[surface] = [x for x in items if x.votes >= MIN_CARD_VOTES]
    # A review day has no rank and a funnel has no item preference.
    # Keep these counts separate, even when they are large.
    audit = {}
    audit["groupings"] = dict(
        Counter(
            v["label"]
            for v in r["machinery_proposals"]["latest_verdicts"].values()
            if v["review_day"] == obj["day"]
        )
    )
    audit["thumbs"] = (
        dict(
            up=sum(c["card_up"] for c in row["layer3"]["per_card"]),
            down=sum(c["card_down"] for c in row["layer3"]["per_card"]),
        )
        if q["ratings_available"]
        else None
    )
    for label, fields in [("down", REASONS), ("roast", FACES)]:
        audit[label] = (
            {
                f: sum(c[label + "_" + f] for c in row["layer3"]["per_card"])
                for f in fields
            }
            if q["ratings_available"]
            else None
        )
    returns = r["guess_admin_return_counts"]
    audit["return_counts"] = (
        [
            {k: record[k] for k in ("first_played_date", "day_n", "event", "count")}
            for record in returns["rows"]
            if date.fromisoformat(record["first_played_date"])
            + timedelta(days=count(record["day_n"]))
            <= day
        ]
        if returns["available"]
        else None
    )
    funnel = r["funnel_summary"]
    audit["door_counts"] = (
        {d["door"]: d["per_day"][0]["counts"] for d in funnel["doors"]}
        if funnel["available"]
        else None
    )
    audit["label_checks"] = {
        k: count(r["ranking_label_summary"][k])
        for k in (
            "total_items",
            "done_count",
            "peer_overlap_items",
            "peer_matched_items",
        )
    }
    selected = r["ranking_label_flagged"]["selected"]
    audit["flagged"] = (
        None
        if not selected
        else {
            k: sum(count(x[k]) for x in selected["items"])
            for k in ("keep_count", "fix_count", "drop_count")
        }
    )
    return day, pools, audit


def proposal(training):
    """One feature only, with a positive training advantage over the rest."""
    groups = defaultdict(Counter)
    for night in training:
        for x in night:
            groups[x.feature].update(good=x.good, votes=x.votes, items=1)
    total = sum(groups.values(), Counter())
    choices = []
    for feature, g in groups.items():
        other = total - g
        if (
            min(g["votes"], other["votes"]) < MIN_VOTES
            or min(g["items"], other["items"]) < 3
        ):
            continue
        gap = Fraction(g["good"], g["votes"]) - Fraction(other["good"], other["votes"])
        choices.append((gap, feature))
    if not choices:
        return None
    gap, feature = max(choices)
    return feature if gap > 0 else ""


def adjacent(items, feature):
    """Use only the existing order and feature. Each candidate moves at most one."""
    for _, it in groupby(
        sorted(items, key=lambda x: (x.group, x.position)), key=lambda x: x.group
    ):
        last = None
        for x in it:
            if (
                last
                and last.position + 1 == x.position
                and last.feature != feature
                and x.feature == feature
            ):
                yield last, x
                last = None
            else:
                last = x


def validate(swaps):
    up = down = tied = 0
    for a, b in swaps:
        diff = b.good * a.votes - a.good * b.votes
        up += int(diff > 0)
        down += int(diff < 0)
        tied += int(diff == 0)
    return dict(higher=up, lower=down, ties=tied)


def decide(train, later):
    change = proposal(train)
    result = dict(
        change=change,
        status="not enough votes",
        training_votes=sum(x.votes for day in train for x in day),
        holdout_votes=sum(x.votes for day in later for x in day),
        nights=[],
    )
    if change is None:
        return result
    if not change:
        return dict(result, status="reject")
    moved = [list(adjacent(night, change)) for night in later]
    reports = [validate(pairs) for pairs in moved]
    result["paired_votes"] = [
        sum(pair[index].votes for swaps in moved for pair in swaps) for index in (0, 1)
    ]
    result["nights"] = reports
    if (
        len(reports) < MIN_LATER_NIGHTS
        or result["holdout_votes"] < MIN_VOTES
        or any(v["higher"] + v["lower"] == 0 for v in reports)
        or min(result["paired_votes"]) < MIN_VOTES
    ):
        return result
    return dict(
        result,
        status="keep" if all(v["higher"] > v["lower"] for v in reports) else "reject",
    )


def evaluate(records, split=4):
    data = [read_night(x) for x in records]
    dates = [x[0] for x in data]
    if not 0 < split < len(dates) or dates != sorted(set(dates)):
        raise ValueError("invalid chronological split")
    report = {}
    for s in SURFACES:
        nights = [x[1][s] for x in data]
        keys = [x.key for night in nights for x in night]
        if len(set(keys)) != len(keys):
            raise ValueError("repeated example across nights")
        report[s] = decide(nights[:split], nights[split:])
    return dict(
        train=dates[:split],
        later=dates[split:],
        scores=report,
        audit=[x[2] for x in data],
    )


def scoreboard(report):
    for name, row in report["scores"].items():
        results = row["nights"]
        desc = (
            f"move {row['change']} up one place"
            if row["change"]
            else "no supported change"
        )
        pairs = ", ".join(
            f"{n['higher']} up / {n['lower']} down / {n['ties']} tied" for n in results
        )
        yield f"{name} · {row['status']} · {desc} · {pairs or 'no comparable pairs'}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("demo", "score"))
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    if args.mode == "demo":
        args.folder.mkdir(exist_ok=True, parents=True)
        for i in range(7):
            f = sample(date(2025, 1, 6) + timedelta(days=i), i)
            with (args.folder / (f["day"] + ".json")).open("x") as out:
                json.dump(f, out, indent=2, sort_keys=True)
    paths = sorted(args.folder.glob("????-??-??.json"))
    blobs = [p.read_bytes() for p in paths]
    records = [json.loads(b) for b in blobs]
    if any(p.stem != r["day"] for p, r in zip(paths, records)):
        raise ValueError("wrong day filename")
    report = evaluate(records)
    report["hashes"] = {p.name: sha256(b).hexdigest() for p, b in zip(paths, blobs)}
    (args.folder / "report.json").write_text(
        json.dumps(report, default=str, indent=2, sort_keys=True) + "\n"
    )
    lines = "\n".join(scoreboard(report))
    (args.folder / "scoreboard.txt").write_text(lines + "\n")
    print(lines)


if __name__ == "__main__":
    main()

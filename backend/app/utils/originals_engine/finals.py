"""Verified final scores and the comparisons a reader can check from them."""

from __future__ import annotations
from collections import defaultdict
from datetime import timezone
from decimal import Decimal
import re


def unique_fixtures(rows, instant, held):
    """One fixture can have two source IDs. Refuse the whole duplicate group."""
    records = defaultdict(list)
    for row in rows:
        if row["type"] != "event":
            continue
        kickoff = instant(row.get("start"))
        if not kickoff:
            continue
        teams = tuple(
            sorted(" ".join(re.findall(r"[^\W_]+", s.casefold())) for s in row["sides"])
        )
        records[row.get("league"), kickoff.astimezone(timezone.utc), teams].append(
            row["ref"]
        )
    repeated = {k for group in records.values() if len(group) > 1 for k in group}
    if repeated:
        held["duplicate fixture rows"] += len(repeated)
    return [r for r in rows if r["ref"] not in repeated]


def result_line(row):
    first, second = row["sides"]
    a, b = row["scores"]
    if b > a:
        return f"{second} {b}, {first} {a}"
    return f"{first} {a}, {second} {b}"


def score_unit(row):
    return {
        "soccer": "goals",
        "hockey": "goals",
        "handball": "goals",
        "baseball": "runs",
    }.get(row["category"], "points")


def show(v: int | Decimal) -> str:
    n = format(v, "f") if isinstance(v, Decimal) else str(v)
    return n.rstrip("0").rstrip(".") if "." in n else n


def amount(n: int | Decimal, unit: str) -> str:
    return show(n) + " " + (unit[:-1] if n == 1 else unit)


def comparisons(engine, day, fixtures):
    if len(fixtures) < 2:
        return
    league = fixtures[0]["league_label"]
    unit = score_unit(fixtures[0])
    if not league or any(
        r["league_label"] != league or score_unit(r) != unit for r in fixtures
    ):
        return
    pairs = sorted(fixtures, key=lambda x: (sum(x["scores"]), x["ref"]))
    # Match a full game with one winning side. Never claim season or league records.
    for i in range(len(pairs) // 2):
        low, high = pairs[i], pairs[-1 - i]
        a, b = high["scores"]
        if a == b:
            continue
        leader = high["sides"][int(b > a)]
        goal = sum(low["scores"])
        if max(a, b) <= goal or goal == 0:
            continue
        excess = max(a, b) - goal
        title = f"{day} PT · {leader} outscored {' and '.join(low['sides'])} combined. By how many {unit}?"
        if len({s.casefold() for r in [low, high] for s in r["sides"]}) < 4:
            continue
        engine.emit(
            "comparison.one_against_two",
            title,
            amount(excess, unit),
            f"{result_line(high)}. {result_line(low)}. {max(a,b)} minus {goal}.",
            [high, low],
            "one winning score minus the combined final score of both sides in a different game in the same league on the same Pacific start date",
            detail={"focus": high["ref"], "date": day, "unit": unit},
        )
    margins = sorted(
        [r for r in fixtures if r["winner"] != "draw"],
        key=lambda x: (abs(x["scores"][0] - x["scores"][1]), x["ref"]),
    )
    if len(margins) < 4:
        return
    high = margins[-1]
    a, b = high["scores"]
    margin = abs(a - b)
    side = high["sides"][int(b > a)]
    close = margins[:3]
    combined = sum(abs(r["scores"][0] - r["scores"][1]) for r in close)
    if (
        margin <= combined
        or len({s.casefold() for r in close + [high] for s in r["sides"]}) < 8
    ):
        return
    others = [r["sides"][int(r["scores"][1] > r["scores"][0])] for r in close]
    title = (
        f"{day} PT · By how many {unit} did {side}’s winning margin exceed "
        f"the combined winning margins of {others[0]}, {others[1]} and {others[2]}?"
    )
    engine.emit(
        "comparison.one_against_three",
        title,
        amount(margin - combined, unit),
        ". ".join(result_line(r) for r in [high] + close)
        + f". The gaps were {margin} against {combined} combined.",
        [high] + close,
        "a winning margin minus the other three winning margins in the four displayed finals",
        detail={"focus": high["ref"], "date": day, "unit": unit},
    )


def final_groups(engine, by_day):
    """A group is one calculation over all the displayed games. No invisible field."""
    for (league, day), rows in sorted(by_day.items()):
        name = rows[0]["league_label"]
        unit = score_unit(rows[0])
        if not name or any(
            r["league_label"] != name or score_unit(r) != unit for r in rows
        ):
            continue
        home = [r for r in rows if r["winner"] == "home"]
        road = [r for r in rows if r["winner"] == "away"]
        decided = home + road
        if len(decided) < 3:
            continue

        def gap(r):
            return abs(r["scores"][0] - r["scores"][1])

        def top(r):
            return max(r["scores"])

        cases = [
            (
                "cliffhanger",
                "The closest finishes",
                sorted(decided, key=lambda r: (gap(r), r["ref"])),
                False,
            ),
            (
                "road",
                "Road wins",
                sorted(road, key=lambda r: (-gap(r), r["ref"])),
                False,
            ),
            (
                "shutout",
                "Shutout wins",
                sorted(
                    [r for r in decided if min(r["scores"]) == 0],
                    key=lambda r: (-top(r), r["ref"]),
                ),
                True,
            ),
            (
                "home",
                "Home wins",
                sorted(home, key=lambda r: (-gap(r), r["ref"])),
                False,
            ),
            (
                "shootout",
                "High scores",
                sorted(rows, key=lambda r: (-sum(r["scores"]), r["ref"])),
                True,
            ),
        ]
        for code, angle, group, total in cases:
            if len(group) < 3:
                continue
            picked = group[:5]
            n = len(picked)
            if len({name.casefold() for r in picked for name in r["sides"]}) != 2 * n:
                continue
            if code == "cliffhanger":
                if gap(picked[-1]) > {"basketball": 5, "football": 8}.get(
                    rows[0]["category"], 1
                ):
                    continue
                angle = "Close finishes"
            if code == "shootout":
                if len(group) < 6 or sum(picked[-1]["scores"]) <= sum(
                    group[-1]["scores"]
                ):
                    continue
                angle = "Five high-scoring games"
            metric = "combined score" if total else "combined winning margin"
            values = [sum(r["scores"]) if total else gap(r) for r in picked]
            if not sum(values):
                continue
            group_title = f"{name} · {day} PT · {angle}"
            details = {
                "date": day,
                "unit": unit,
                "league": league,
                "label": name,
                "heading": group_title,
                "metric": metric,
                "rows": [
                    {"ref": r["ref"], "final": result_line(r), "value": v}
                    for r, v in zip(picked, values, strict=True)
                ],
            }
            engine.emit(
                "finals." + code,
                group_title + f" · What was the {metric} in these {n} games?",
                amount(sum(values), unit),
                ". ".join([result_line(r) for r in picked])
                + ". "
                + " + ".join(map(str, values))
                + " = "
                + str(sum(values))
                + ".",
                picked,
                "sum each listed game's "
                + ("combined final score" if total else "absolute final margin")
                + " once",
                detail=details,
            )

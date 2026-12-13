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


def score_story(a, b, first, second):
    """Find a shared constraint or reversal before choosing what to measure.

    Inputs are two non-overlapping, verified finals for one registry ID.
    Never describe these as the team's consecutive games or a season record.
    """
    x, u = a["scores"][first], a["scores"][1 - first]
    y, v = b["scores"][second], b["scores"][1 - second]
    m, n = x - u, y - v
    unit = score_unit(a)
    if score_unit(b) != unit or (x, u) == (y, v):
        return None

    def story(kind, question, left, right, reason, add=False):
        result = left + right if add else left - right
        if result <= 0:
            return None
        return (
            kind,
            question,
            amount(result, unit),
            f"{left} {'+' if add else 'minus'} {right} = {result}.",
            reason,
        )

    if m > 0 > n:
        if x == v and y == u:
            return story(
                "mirror",
                f"won and then lost by the exact reverse score. What was the margin in each game, in {unit}?",
                x,
                u,
                "winning score minus losing score, confirmed by the reversed final",
            )
        if x == y:
            return story(
                "same_attack",
                f"scored the same amount in a win and a loss. How many more {unit} did it allow in the loss?",
                v,
                u,
                "opposing score in the loss minus opposing score in the win",
            )
        if u == v:
            return story(
                "same_defense",
                f"allowed the same score in a win and a loss. How many fewer {unit} did it score in the loss?",
                x,
                y,
                "team score in the win minus team score in the loss",
            )
        if y > x:
            return story(
                "more_in_defeat",
                f"scored more in a loss than in a win. How many more {unit}?",
                y,
                x,
                "team score in the loss minus team score in the win",
            )
        if v < u:
            return story(
                "less_allowed",
                f"gave up fewer {unit} in a loss than in a win. How many fewer?",
                u,
                v,
                "opponent score in the win minus opponent score in the loss",
            )
    if m > 0 and n > 0:
        if u == v == 0:
            return story(
                "two_shutouts",
                f"held the opposition scoreless twice. How many {unit} did it score in those wins combined?",
                x,
                y,
                "sum of team scores with zero conceded in both wins",
                True,
            )
        if m == n:
            return story(
                "same_margin",
                f"won twice by the same margin. How many {unit} separated the two game totals?",
                max(x + u, y + v),
                min(x + u, y + v),
                "absolute difference of final totals on equal margins",
            )
        if x + u == y + v:
            return story(
                "same_total",
                f"won two games with identical totals. How many {unit} separated its winning margins?",
                max(m, n),
                min(m, n),
                "absolute difference of winning margins on equal totals",
            )
        if (x - y) * (m - n) < 0:
            return story(
                "narrower",
                f"scored more in the closer of two wins. How many more {unit} did it score?",
                max(x, y),
                min(x, y),
                "score in the narrower win minus score in the wider win",
            )
        if (u == 0) != (v == 0):
            return story(
                "one_shutout",
                f"won twice, once without conceding. How many {unit} did its opponents score in those two games combined?",
                u,
                v,
                "sum the opposing scores in two wins with exactly one shutout",
                True,
            )
    if m == 0 and n > 0:
        if x == y:
            return story(
                "draw_to_win",
                f"drew and then won with the same score of its own. How many fewer {unit} did it allow?",
                u,
                v,
                "opponent score in the draw minus opponent score in the win",
            )
        if u == v:
            return story(
                "level_defense",
                f"drew and then won while conceding the same amount. How many more {unit} did it score?",
                y,
                x,
                "team score in the win minus team score in the draw",
            )
    if m > 0 and n == 0 and x == y:
        return story(
            "win_to_draw",
            f"scored the same amount in a win and a draw. How many more {unit} did it allow in the draw?",
            v,
            u,
            "opponent score in the draw minus opponent score in the win",
        )
    return None

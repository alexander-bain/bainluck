"""Discover comparisons with two named subjects or a complete visible result set."""

from __future__ import annotations
from collections import defaultdict
from datetime import date
from decimal import Decimal
from itertools import combinations
import re

# Use direct statements about the subject, never a parent place promoted into a city.
_LINKS = {
    "educated_at": "both attended {value}.",
    "birthplace": "were both born in {value}.",
    "current_team": "are both listed with {value}.",
    "birth_year": "Both were born in {value}.",
    "height_cm": "are both listed at {value} cm.",
}


def _one(entity, key):
    values = [f for f in entity["facts"] if f["property"] == key]
    return values[0] if len(values) == 1 else None


def _born(entity, cutoff):
    fact = _one(entity, "birth_year")
    if not fact or not fact.get("day") or not fact.get("source", "").endswith("#P569"):
        return None
    try:
        born = date.fromisoformat(fact["day"])
    except ValueError:
        return None
    if born > cutoff or str(born.year) != fact["value"]:
        return None
    return born


def _number(f):
    if f and re.fullmatch(r"\d+(\.\d+)?", f["value"]):
        return Decimal(f["value"])
    return None


def _pair(engine, first, second, join, measure, readable, show):
    a, x, f = first
    b, y, g = second
    if a["ref"] == b["ref"] or x["qid"] == y["qid"] or x["label"] == y["label"]:
        return
    if not all(readable(s) for s in [x["label"], y["label"]]):
        return
    label = f["value"]
    if join not in {"birthday", "nearby"} and (
        label != g["value"]
        or not re.search(r"[^\W\d_]", label)
        and join not in {"birth_year", "height_cm"}
    ):
        return
    if join not in {"birthday", "nearby"} and f["key"] != g["key"]:
        return
    if join in {"educated_at", "birthplace", "current_team"} and not re.fullmatch(
        r"Q\d+", f["key"]
    ):
        return
    if join == "current_team":
        # Team affiliation is not proof that their tenures overlapped.
        if not all(
            z.get("start") and z["start"][:10] <= engine.at.date().isoformat()
            for z in (f, g)
        ):
            return
    one = _one(x, measure)
    two = _one(y, measure)
    if not one or not two:
        return
    left, right = _number(one), _number(two)
    if left is None or right is None:
        return
    born = [_born(person, engine.at.date()) for person in (x, y)]
    names = x["label"] + " and " + y["label"]
    proof = [dict(v) for v in [f, g, one, two]]
    reason = ""
    rule = ""
    unit = ""
    if join == "birthday":
        if None in born or born[0].strftime("%m-%d") != born[1].strftime("%m-%d"):
            return
        day = born[0].strftime("%B ") + str(born[0].day)
        if left == right:
            return
        statement = (
            f"{names} share a {day} birthday. How many years apart were they born?"
        )
        answer = show(abs(left - right))
        unit = "years"
        rule = "same month and day on both birth records, subtract calendar years"
        reason = f"{x['label']} was born on {born[0]} and {y['label']} on {born[1]}."
    elif measure == "birth_year" and join in {"birth_year", "nearby"}:
        if None in born or born[0] == born[1]:
            return
        gap = abs((born[0] - born[1]).days)
        if join == "nearby":
            if gap > 31 or born[0].year == born[1].year:
                return
            reason = "Their birthdays straddle New Year’s Day."
        elif born[0].year != born[1].year or gap > 31:
            return
        else:
            reason = f"Both were born in {born[0].year}."
        answer = str(gap)
        unit = "days"
        statement = f"{names} were born less than five weeks apart. How many days separate them?"
        reason += f" {x['label']} was born on {born[0]} and {y['label']} on {born[1]}."
        if gap <= 7:
            statement = (
                f"{names} were born within a week of each other. How many days apart?"
            )
        rule = "elapsed calendar days between two day-precision birth dates"
    else:
        if left == right:
            return
        lead = _LINKS[join].format(value=label)
        if measure == "height_cm":
            statement = f"{names} {lead} How many centimeters apart are they in height?"
            unit = "cm"
        else:
            statement = f"{names} {lead} How far apart are their birth years?"
            unit = "years"
        answer = show(abs(left - right))
        rule = "absolute difference between two recorded " + (
            "heights in centimeters" if unit == "cm" else "birth years"
        )
        reason = f"{x['label']} · {show(left)}{(' cm' if unit=='cm' else '')}. {y['label']} · {show(right)}{(' cm' if unit=='cm' else '')}."
    if not readable(statement) or len(statement) > 165:
        return
    role = {
        "birthday": "birthday",
        "nearby": "calendar",
        "birth_year": "calendar",
        "height_cm": "height",
    }.get(join, "connection")
    engine.emit(
        f"{role}.{join}.{measure}",
        statement,
        answer + " " + (unit[:-1] if answer == "1" and unit != "cm" else unit),
        reason,
        [a, b],
        rule,
        facts=tuple(
            {(z["entity"], z["property"], z["key"]): z for z in proof}.values()
        ),
        detail={
            "join": join,
            "measure": measure,
            "people": [x["qid"], y["qid"]],
            "topics": [a["category"], b["category"]],
            "subject_refs": [a["ref"], b["ref"]],
            "distance": answer,
        },
    )


def contrasts(engine, appearances, readable, show):
    """One contrast per pair, prefer concrete ties over a calendar coincidence."""
    entries = {}
    for row, person in sorted(appearances, key=lambda it: (it[0]["ref"], it[1]["qid"])):
        if person["kind"] != "person" or not _one(person, "birth_year"):
            continue
        if not readable(person["label"]) or not readable(row["name"]):
            continue
        if person.get("role") == "option" and row["category"] in {
            "politics",
            "legal",
            "geopolitics",
        }:
            continue
        key = person["qid"]
        if key not in entries or (
            entries[key][1].get("role") != "title" and person.get("role") == "title"
        ):
            entries[key] = (row, person)
    bags = defaultdict(dict)
    dates = []
    for q, (r, x) in entries.items():
        born = _born(x, engine.at.date())
        if born:
            f = _one(x, "birth_year")
            bags["birthday", born.strftime("%m-%d")][q] = (r, x, f)
            dates.append((born, q))
        for f in x["facts"]:
            if f["property"] in _LINKS:
                bags[f["property"], f["key"]][q] = (r, x, f)
    # Find near neighbors whose dates straddle a year boundary.
    dates.sort()
    for (d, p), (e, q) in zip(dates, dates[1:]):
        if d.year != e.year and (e - d).days <= 31:
            for k in (p, q):
                row, x = entries[k]
                bags["nearby", str(d.year)][k] = (row, x, _one(x, "birth_year"))
    already = set()
    uses = defaultdict(int)
    priority = [
        "birthday",
        "nearby",
        "educated_at",
        "birthplace",
        "current_team",
        "height_cm",
        "birth_year",
    ]
    for (join, key), group in sorted(
        bags.items(), key=lambda it: (priority.index(it[0][0]), it[0][1])
    ):
        if not 2 <= len(group) <= 90:
            continue
        for u, v in combinations(sorted(group), 2):
            if (u, v) in already:
                continue
            if join in {"height_cm", "birth_year"} and (
                uses[join, u] >= 2 or uses[join, v] >= 2
            ):
                continue
            a, b = group[u], group[v]
            if (
                join in {"birth_year", "nearby", "height_cm"}
                and a[0]["category"] == b[0]["category"]
            ):
                continue
            if join == "birth_year":
                dx, dy = _born(a[1], engine.at.date()), _born(b[1], engine.at.date())
                if not dx or not dy or abs((dx - dy).days) > 7:
                    continue
            if join == "height_cm":
                years = [int(_one(m[1], "birth_year")["value"]) for m in (a, b)]
                if abs(years[0] - years[1]) < 15:
                    continue
            pa, pb = _number(_one(a[1], "height_cm")), _number(_one(b[1], "height_cm"))
            measure = (
                "height_cm"
                if join in {"birthplace", "educated_at", "current_team"}
                and pa
                and pb
                and abs(pa - pb) >= 20
                else "birth_year"
            )
            count = len(engine.results)
            _pair(engine, a, b, join, measure, readable, show)
            if len(engine.results) > count:
                already.add((u, v))
                uses[join, u] += 1
                uses[join, v] += 1

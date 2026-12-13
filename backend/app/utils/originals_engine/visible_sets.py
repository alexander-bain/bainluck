"""Collections backed by one theme and operands on the face of every row."""

from __future__ import annotations
from collections import Counter, defaultdict
from datetime import date
from .originals import digest


def _detail(row, ref, line, value, rule, facts):
    idx = row["refs"].index(ref)
    return dict(
        id=digest([row["id"], ref, line])[:22],
        kind="visible.record",
        statement=line,
        number=value,
        rule=rule,
        working=line,
        refs=[ref],
        market_ids=[row["market_ids"][idx]],
        as_of=row["as_of"],
        times={ref: row["times"][ref]},
        facts=facts,
        linked=row.get("linked", []),
        category=row["category"],
        detail={},
    )


def _scores(row):
    doc = row["detail"]
    rows = doc["rows"]
    unit = doc["unit"]
    items = []
    for r in rows:
        label = "total" if "score" in doc["metric"] else "margin"
        items.append(
            _detail(row, r["ref"], r["final"], f'{label} {r["value"]}', row["rule"], [])
        )
    return dict(
        id=digest(["visible", row["id"]])[:22],
        statement=doc["heading"],
        kind="set." + row["kind"],
        working=doc["metric"].capitalize()
        + " · "
        + " + ".join(str(x["value"]) for x in rows)
        + " = "
        + row["number"],
        number=row["number"],
        rule=row["rule"],
        items=items,
        category=row["category"],
        market_ids=row["market_ids"],
        as_of=row["as_of"],
        facts=[],
        unit=unit,
    )


def _births(rows):
    groups = defaultdict(dict)
    for row in rows:
        d = row["detail"]
        if not d.get("people") or d["join"] not in {
            "birthday",
            "educated_at",
            "birthplace",
        }:
            continue
        for q, ref in zip(d["people"], d["subject_refs"], strict=True):
            recorded = [f for f in row["facts"] if f["entity"] == q]
            birth = next(
                (z for z in recorded if z["property"] == "birth_year" and z.get("day")),
                None,
            )
            if not birth:
                continue
            stamp = date.fromisoformat(birth["day"])
            reason = d["join"]
            facts = [birth]
            if reason == "birthday":
                label = stamp.strftime("%B ") + str(stamp.day)
                key = stamp.strftime("%m-%d")
                heading = "Born on " + label
            else:
                join = next((z for z in recorded if z["property"] == reason), None)
                if not join:
                    continue
                key = join["key"]
                facts.append(join)
                heading = {
                    "educated_at": "Attended ",
                    "birthplace": "Born in ",
                }[
                    reason
                ] + join["value"]
            groups[reason, key, heading].setdefault(
                q, (stamp, birth["name"], ref, row, facts)
            )
    for (reason, key, heading), g in groups.items():
        eligible = sorted(g.values(), key=lambda v: (v[0], v[1], v[2]))
        items = []
        used = set()
        chosen = []
        for stamp, name, ref, row, facts in eligible:
            if ref in used or name in used:
                continue
            used.update([name, ref])
            chosen.append(stamp)
            items.append(
                _detail(
                    row,
                    ref,
                    name,
                    stamp.strftime("%b ") + str(stamp.day) + ", " + str(stamp.year),
                    "day-precision birth record",
                    facts,
                )
            )
            if len(items) == 5:
                break
        if len(chosen) < 3:
            continue
        gap = chosen[-1].year - chosen[0].year
        if gap < 10:
            continue
        yield dict(
            id=digest([reason, key, [x["id"] for x in items]])[:22],
            kind="set." + reason,
            statement=heading,
            number=str(gap) + " years",
            working=f"Birth years span {gap} years, from {chosen[0].year} to {chosen[-1].year}.",
            rule="latest minus earliest of these displayed birth years",
            items=items,
            category=items[0]["category"],
            market_ids=[r["market_ids"][0] for r in items],
            as_of=items[0]["as_of"],
            facts=[f for x in items for f in x["facts"]],
        )


def _nominations(row):
    d = row["detail"]
    items = []
    axis = d["axis"]
    other = "work" if axis == "categories" else "category"
    single = row["kind"] == "nomination.one_work"
    for part in d["pairs"]:
        if single:
            items.append(
                _detail(
                    row, part["left"], part["label"], "1 open market", row["rule"], []
                )
            )
            continue
        refs = [part["left"], part["right"]]
        entry = _detail(row, refs[0], part["label"], "2 open markets", row["rule"], [])
        entry.update(
            refs=refs,
            market_ids=[row["market_ids"][row["refs"].index(k)] for k in refs],
            times={k: row["times"][k] for k in refs},
            working=f"One possible nomination for each {other}.",
        )
        items.append(entry)
    qualifier = (
        f"First five shared {axis} alphabetically"
        if d["available"] > d["shown"]
        else f"Shared {axis} on this board"
    )
    if single:
        qualifier = "Categories on this board"
    return dict(
        id=digest(["visible", row["id"], row["detail"]])[:22],
        statement=d["heading"] + " · Possible nominations",
        kind="set.nomination",
        working=qualifier + " · " + row["number"],
        number=row["number"],
        rule=row["rule"],
        items=items,
        category=row["category"],
        market_ids=row["market_ids"],
        as_of=row["as_of"],
        facts=[],
        unit=axis,
        subjects=d["subjects"],
    )


def visible_sets(rows):
    by_kind = defaultdict(list)
    for item in _births(rows):
        by_kind[item["kind"]].append(item)
    for row in rows:
        if row["kind"].startswith("finals."):
            item = _scores(row)
            by_kind[item["kind"]].append(item)
        elif row["kind"] in {
            "nomination.shared_categories",
            "nomination.shared_works",
            "nomination.one_work",
        }:
            item = _nominations(row)
            by_kind[item["kind"]].append(item)
    for k, group in by_kind.items():
        if k.startswith("set.finals."):
            group.sort(
                key=lambda x: (
                    x["items"][0]["times"][x["items"][0]["refs"][0]],
                    x["id"],
                ),
                reverse=True,
            )
        else:
            group.sort(
                key=lambda x: (
                    -len(x.get("subjects", ())),
                    -int(x["number"].split()[0]),
                    x["id"],
                )
            )
    seen = set()
    taken = Counter()
    output = []
    for slot in range(50):
        for name in sorted(by_kind):
            if taken[name] >= 9:
                continue
            while by_kind[name]:
                candidate = by_kind[name].pop(0)
                keys = {k for item in candidate["items"] for k in item["refs"]} | {
                    f["entity"] for f in candidate["facts"]
                }
                keys.update(candidate.get("subjects", ()))
                if not seen.isdisjoint(keys):
                    continue
                seen.update(keys)
                output.append(candidate)
                taken[name] += 1
                break
            if len(output) == 50:
                return output
    return output

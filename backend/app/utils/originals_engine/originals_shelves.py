"""Private projections for game, discovery and answer lookup from one frozen pool."""

from __future__ import annotations
from collections import Counter, defaultdict
from datetime import date, timedelta
import re
from .originals import digest

SIGNALS = (
    "card_up",
    "card_down",
    "down_unknown_subject",
    "down_confusing",
    "down_too_obvious",
    "down_not_interesting",
    "down_too_hard",
    "roast_no",
    "roast_okay",
    "roast_good",
    "roast_funny",
    "roast_too_good",
)


def learn(days: dict) -> dict:
    bins = defaultdict(Counter)
    for day, rows in days.items():
        date.fromisoformat(day)
        for row in rows:
            values = {k: row[k] for k in SIGNALS}
            if any(type(v) is not int or v < 0 for v in values.values()):
                raise ValueError("bad rating")
            for key in ("all", row["topic"]):
                bins[key].update(values)
    out = {}
    for k, c in bins.items():
        yes, no = c["card_up"], c["card_down"]
        all_votes = bins["all"]
        enough = yes + no >= 30 and min(yes, no) >= 5
        baseline = (all_votes["card_up"] + 1) / (
            all_votes["card_up"] + all_votes["card_down"] + 2
        )
        delta = (yes + 1) / (yes + no + 2) - baseline
        out[k] = {
            "counts": dict(c),
            "points": max(-2, min(2, round(delta * 10, 3))) if enough else 0,
            "signal": "bounded preference" if enough else "not enough votes",
            "review": [k for k in SIGNALS[2:7] if c[k] >= 5],
            "roast_review": sum(c[k] for k in SIGNALS[7:]) >= 20 and c["roast_no"] >= 5,
        }
    return out


def topic(r: dict) -> str:
    if r["category"] in (
        "soccer",
        "football",
        "baseball",
        "basketball",
        "hockey",
        "tennis",
        "golf",
        "handball",
    ):
        return "Sports"
    return "Stars" if r["category"] == "entertainment" else "Odd stuff"


def rank(r: dict, feedback: dict) -> float:
    """The guide supplies a prior for ordering, never a taste grade."""
    text = r["statement"]
    score = 5 * bool(r["facts"]) + 4 * bool(r["stakes"])
    score += 6 * r["kind"].startswith(("bridge.", "field.", "movement.", "connection."))
    score += 5 * ("cross_topic" in r["kind"] or "over_total" in r["kind"])
    score += 4 * bool(
        re.search(
            r"\b(?:grammy|oscars?|nba|nfl|world cup|super bowl|grand slam|finals|champion|olympics|winner)\b",
            text,
            re.I,
        )
    )
    score -= 6 * bool(
        re.search(
            r"\b(?:district|quarterfinal|division|conference|threshold|first round|rental|primary)\b",
            text,
            re.I,
        )
    )
    score -= 4 * bool(
        re.search(r"common_(?:occupation|country|citizenship)$", r["kind"])
    )
    score -= 3 * (len(text) > 140)
    score += 2 * int(len(text) < 110)
    return score + feedback.get(topic(r), {}).get("points", 0)


def diverse(rows: list[dict], feedback: dict) -> list[dict]:
    rows = sorted(rows, key=lambda r: (-rank(r, feedback), r["id"]))
    by_kind = Counter()
    by_story = Counter()
    weighted = []
    for r in rows:
        story = r["detail"].get("focus") or r["refs"][0]
        penalty = by_kind[r["kind"]] * 0.32 + by_story[story] * 2
        by_kind[r["kind"]] += 1
        by_story[story] += 1
        weighted.append((penalty - rank(r, feedback), r["id"], r))
    return [r for cost, identity, r in sorted(weighted)]


def tokens(r: dict) -> set[str]:
    return (
        set(r["refs"])
        | {"q:" + f["entity"] for f in r["facts"]}
        | set(r.get("linked", []))
    )


def _collections(rows: list[dict]) -> list[dict]:
    groups = defaultdict(list)
    for r in rows:
        if not r["facts"]:
            continue
        keys = set()
        for f in r["facts"]:
            if f["property"] in ("occupation", "country", "citizenship", "height_cm"):
                continue
            key = (f["property"], f["key"])
            if key not in keys:
                groups[key].append((r, f))
                keys.add(key)
    collections = []
    seen = set()
    quotas = Counter()
    for key, group in groups.items():
        if quotas[key[0]] >= 5 or len(collections) >= 42:
            continue
        picks = []
        held = set()
        for row, fact in group:
            if held.intersection(row["refs"]) or row["id"] in seen:
                continue
            held.update(row["refs"])
            picks.append(row)
            if len(picks) == 5:
                break
        if len(picks) < 3:
            continue
        quotas[key[0]] += 1
        seen.update(p["id"] for p in picks)
        fact = group[0][1]
        attribute = {
            "educated_at": "School",
            "birth_year": "Birth year",
            "headquarters_state": "Headquarters region",
            "current_team": "Team in the record",
            "creators": "Creator",
            "year": "Release year",
        }.get(key[0], key[0].replace("_", " ").capitalize())
        label = attribute + " · " + fact["value"]
        collections.append(
            {
                "id": digest([key, [p["id"] for p in picks]])[:22],
                "kind": "set." + key[0],
                "statement": label,
                "items": picks,
                "market_ids": sorted({i for p in picks for i in p["market_ids"]}),
                "number": str(len(picks)),
                "working": "Distinct records connected by this shared fact.",
                "category": picks[0]["category"],
                "as_of": picks[0]["as_of"],
                "facts": [
                    f
                    for p in picks
                    for f in p["facts"]
                    if (f["property"], f["key"]) == key
                ],
            }
        )
        if len(collections) == 50:
            break
    if len(collections) < 50:
        cohorts = defaultdict(list)
        for row in rows:
            if row["kind"].startswith("peer.") and row["detail"].get("cohort"):
                cohorts[tuple(row["detail"]["cohort"])].append(row)
        for key, group in cohorts.items():
            if quotas[key[0]] >= 4:
                continue
            items = []
            focus = set()
            kinds = set()
            for row in group:
                if (
                    row["id"] in seen
                    or row["kind"] in kinds
                    or row["detail"]["focus"] in focus
                ):
                    continue
                kinds.add(row["kind"])
                focus.add(row["detail"]["focus"])
                items.append(row)
            if len(items) < 3:
                continue
            quotas[key[0]] += 1
            label = items[0]["detail"]["league_label"] + " · " + key[1] + " PT"
            collections.append(
                {
                    "id": digest(key)[:22],
                    "kind": "set.finished",
                    "statement": label,
                    "items": items,
                    "market_ids": items[0]["market_ids"],
                    "number": str(len(items)),
                    "working": "Different games and measures from the same league and Pacific start date.",
                    "category": items[0]["category"],
                    "as_of": items[0]["as_of"],
                    "facts": [],
                }
            )
            if len(collections) == 50:
                break
    return collections


def shelves(rows: list[dict], feedback: dict, start: date, reserved: set[int]) -> dict:
    ranked = diverse(rows, feedback)
    reserved_tokens = set()
    for r in ranked:
        if reserved.intersection(r["market_ids"]):
            reserved_tokens.update(tokens(r))
    safe = [r for r in ranked if reserved_tokens.isdisjoint(tokens(r))]
    days = {
        (start + timedelta(days=n)).isoformat(): {"primary": [], "spares": []}
        for n in range(7)
    }
    blocked = set()
    # Deal one pick to each date before the next pick. Reserve all primary
    # places before any spare can consume a rare topic.
    deal = [
        row
        for row in safe
        if len(row["statement"]) <= 136
        and len(row["refs"]) <= 12
        and row["statement"].endswith("?")
        and not row["kind"].startswith(("matchup.", "stakes.", "movement.", "field."))
    ]
    groups = [(day, Counter(), Counter(), Counter()) for day in days.values()]
    for section, size, limit in [("primary", 15, 4), ("spares", 3, 6)]:
        for slot in range(size):
            for day, kinds, topics, patterns in groups:
                for r in deal:
                    pattern = r["kind"].split(".")[0]
                    if (
                        kinds[r["kind"]] >= 2
                        or topics[topic(r)] >= 8
                        or patterns[pattern] >= limit
                    ):
                        continue
                    if blocked.intersection(tokens(r)):
                        continue
                    blocked.update(tokens(r))
                    kinds[r["kind"]] += 1
                    topics[topic(r)] += 1
                    patterns[pattern] += 1
                    day[section].append(r)
                    break
            deal = [r for r in deal if blocked.isdisjoint(tokens(r))]
    public = [r for r in safe if blocked.isdisjoint(tokens(r))]
    collections = _collections(public)
    shown = []
    counts = Counter()
    queries = []
    qcounts = Counter()
    for row in public:
        pattern = row["kind"].split(".")[0]
        if counts[pattern] < 22 and len(shown) < 100:
            shown.append(row)
            counts[pattern] += 1
        if (
            row["statement"].endswith("?")
            and qcounts[pattern] < 45
            and len(queries) < 200
        ):
            queries.append(row)
            qcounts[pattern] += 1
    return {
        "game": days,
        "collections": collections,
        "search": queries,
        "preview": shown,
    }

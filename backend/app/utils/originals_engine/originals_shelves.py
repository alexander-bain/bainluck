"""Private projections for game, discovery and answer lookup from one frozen pool."""

from __future__ import annotations
from collections import Counter, defaultdict
from datetime import date, timedelta
from hashlib import sha256
import re
from .originals_identity import norm
from .visible_sets import visible_sets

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
    angle = r["kind"].split(".")[0]
    if r["detail"].get("people"):
        score += 11
        score += 4 * (len(set(r["detail"]["topics"])) > 1)
        score += 3 * (r["detail"]["join"] in ("educated_at", "birthplace"))
        score += 3 * (r["detail"]["join"] == "birthday")
        score += 2 * (int(float(r["detail"]["distance"])) >= 20)
    if r["kind"] == "comparison.one_against_two" or angle in {
        "turnaround",
        "reversal",
        "balance",
        "clock",
        "interval",
    }:
        score += 24
    if angle in {
        "peer",
        "catalog",
        "lineup",
        "winners",
        "stakes",
        "finals",
        "result",
    } or (angle == "connection" and not r["detail"].get("people")):
        score -= 25
    return score + feedback.get(topic(r), {}).get("points", 0)


def diverse(rows: list[dict], feedback: dict) -> list[dict]:
    rows = sorted(rows, key=lambda r: (-rank(r, feedback), r["id"]))
    by_kind = Counter()
    by_story = Counter()
    weighted = []
    for r in rows:
        story = r["detail"].get("focus") or r["refs"][0]
        # Preserve variety without eventually putting any hidden-field count
        # ahead of a self-contained question solely because its kind is rare.
        penalty = min(12, by_kind[r["kind"]] * 0.32) + by_story[story] * 2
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


def prompt_key(text: str) -> str:
    """Keep the private history free of copy. A digest is not access control."""
    if not isinstance(text, str) or not (key := norm(text)):
        raise ValueError("missing exposure text")
    return "prompt:" + sha256(key.encode()).hexdigest()


def exposure_keys(row: dict) -> set[str]:
    """Retain these in seen for viewed or review material, in game for private draws.

    Keep old aliases even when later identity records change. Historical source
    lists without copy still protect their known records and linked subjects.
    """
    return tokens(row) | {row["id"], prompt_key(row["statement"])}


def _playable(row):
    # Never ask someone to count hidden members or an unnamed cohort.
    k = row["kind"].split(".")[0]
    if k == "nomination":
        return False
    if row["kind"] in {"comparison.one_against_three", "turnaround.one_shutout"}:
        return False
    if row["kind"].startswith("lineup.distance_") or row["detail"].get("quotes"):
        return True
    return k not in {
        "catalog",
        "winners",
        "lineup",
        "peer",
        "result",
        "finals",
        "stakes",
    } and (k != "connection" or bool(row["detail"].get("people")))


def shelves(
    rows: list[dict],
    feedback: dict,
    start: date,
    reserved: set[int],
    embargo: dict | None = None,
    protected: set[str] | None = None,
) -> dict:
    ranked = diverse(rows, feedback)
    reserved_tokens = set(protected or ())
    if protected is None:
        # Without an index, conservatively block the entire comparison.
        for r in ranked:
            if reserved.intersection(r["market_ids"]):
                reserved_tokens.update(tokens(r))
    prior_game = set((embargo or {}).get("game", ()))
    prior_seen = set((embargo or {}).get("seen", ()))
    safe = [
        r
        for r in ranked
        if not reserved.intersection(r["market_ids"])
        and reserved_tokens.isdisjoint(tokens(r))
    ]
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
        and _playable(row)
        and (not prior_seen or prior_seen.isdisjoint(exposure_keys(row)))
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
    public = [
        r
        for r in safe
        if blocked.isdisjoint(tokens(r))
        and (not prior_game or prior_game.isdisjoint(exposure_keys(r)))
    ]
    collections = visible_sets(public)
    shown = []
    counts = Counter()
    queries = []
    qcounts = Counter()
    seen_sources = set()
    seen_people = set()
    for row in public:
        if not _playable(row):
            continue
        if not seen_sources.isdisjoint(row["refs"]) or not seen_people.isdisjoint(
            row["detail"].get("people") or row["detail"].get("interval_subjects", [])
        ):
            continue
        seen_sources.update(row["refs"])
        seen_people.update(
            row["detail"].get("people") or row["detail"].get("interval_subjects", [])
        )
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

"""Deterministic generation from a single, already screened catalog.

All arithmetic is on integers or exact decimals. A displayed subset is never
assumed to be the entire field. Scores and observed quote times are distinct.
"""

from __future__ import annotations
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from itertools import combinations
import json
import re
from zoneinfo import ZoneInfo
from .awards import nomination_boards
from .contrasts import contrasts
from .originals_identity import norm
from .patterns import calendar_patterns, score_patterns
from .finals import (
    unique_fixtures,
    comparisons,
    final_groups,
    score_unit,
    score_story,
    amount,
    show,
)

PT = ZoneInfo("America/Los_Angeles")
MAX_AGE = timedelta(hours=48)
BAD = re.compile(
    r"\.\.\.|…|\b(?:betting|odds|sportsbook|moneyline|kalshi|polymarket|spread|versus live|tbd)\b|[€£$]|(?:^|\s)[+-]\d{3,4}\b",
    re.I,
)


# A neutral fact about a person can still expose a sensitive allegation
# when the evidence drawer displays its source. Exclude the entire input.
_SENSITIVE = re.compile(
    r"\b(?:arrest(?:ed|s)?|indict\w*|convict\w*|criminal\w*|plead\w*|guilty|"
    r"prison|jail\w*|sentenc\w*|felon\w*|charged with|criminal charges?)\b",
    re.I,
)


def digest(value: object) -> str:
    return sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def instant(v: str | None) -> datetime | None:
    if not isinstance(v, str):
        return None
    try:
        t = datetime.fromisoformat(v)
    except ValueError:
        return None
    return t if t.utcoffset() is not None else None


def fresh(option: dict, at: datetime) -> Decimal | None:
    observed = instant(option.get("at"))
    if not observed or not timedelta(0) <= at - observed <= MAX_AGE:
        return None
    if option.get("state") not in ("single", "blend", "verified", "multiple"):
        return None
    try:
        p = Decimal(str(option.get("value")))
    except InvalidOperation:
        return None
    if not p.is_finite() or p <= 0 or p >= 1 or p.as_tuple().exponent < -10:
        return None
    return p * 100


def readable(text: str) -> bool:
    return bool(text and not BAD.search(text) and not text.strip().isnumeric())


def mid(values: list[int]) -> Decimal:
    values = sorted(values)
    n = len(values)
    return Decimal(values[(n - 1) // 2] + values[n // 2]) / 2


def _facts(person: dict) -> list[dict]:
    out = []
    for fact in person.get("facts", []):
        if not readable(fact["value"]) and fact["property"] not in {
            "birth_year",
            "year",
            "height_cm",
        }:
            continue
        out.append(fact)
    return out


def _traits(members: list[tuple]) -> dict:
    groups = defaultdict(list)
    for row, link in members:
        for f in _facts(link):
            groups[f["property"], f["key"]].append((row, link, f))
    return groups


def _short(f: dict) -> str:
    name = {
        "birth_year": "born in",
        "year": "released in",
        "occupation": "occupation",
        "height_cm": "height in cm",
        "current_league": "league in the record",
        "educated_at": "school",
        "headquarters_state": "headquarters region",
        "creators": "creator",
        "main_cast": "cast member",
        "birthplace_state": "birth region",
    }.get(f["property"], f["property"].replace("_", " "))
    return name + " · " + f["value"]


class Engine:
    def __init__(self, at: datetime):
        if at.utcoffset() is None:
            raise ValueError("catalog timestamp needs a zone")
        self.at = at
        self.results = {}
        self.held = Counter()
        self.seen = {}
        self.ambiguous = set()

    def emit(
        self,
        kind: str,
        question: str,
        number: str,
        working: str,
        inputs: list[dict],
        rule: str,
        *,
        facts: tuple = (),
        why: str = "",
        detail: dict | None = None,
    ) -> None:
        if (
            not inputs
            or not readable(question)
            or BAD.search(working)
            or len(question) > 245
        ):
            self.held["copy"] += 1
            return
        refs = sorted({r["ref"] for r in inputs})
        if not all(f.get("source") and f.get("entity") for f in facts):
            self.held["missing attribution"] += 1
            return
        ident = digest([kind, question, refs])[:22]
        # Search and assistive readers can collapse case and punctuation.
        # Withhold conflicting readings rather than picking one by input order.
        key = " ".join(re.findall(r"[^\W_]+", question.casefold()))
        if not key or key in self.ambiguous:
            return
        if key in self.seen:
            first = self.seen[key]
            if self.results[first]["number"] != number:
                self.ambiguous.add(key)
                del self.results[first]
                self.held["ambiguous question"] += 1
            return
        self.seen[key] = ident
        by_ref = {r["ref"]: r for r in inputs}
        stamps = {
            k: (
                by_ref[k].get("at")
                or by_ref[k].get("captured_at")
                or self.at.isoformat()
            )
            for k in refs
        }
        self.results[ident] = {
            "id": ident,
            "kind": kind,
            "statement": question,
            "number": number,
            "working": working,
            "refs": refs,
            "market_ids": [by_ref[k]["id"] for k in refs],
            "rule": rule,
            "facts": list(facts),
            "as_of": self.at.isoformat(),
            "times": stamps,
            "category": inputs[0]["category"],
            "stakes": why,
            "detail": detail or {},
        }

    def field(self, r: dict, links: dict, previous: dict | None = None) -> None:
        options = r["options"]
        name = r["name"].rstrip("? ")
        if not readable(name) or not options:
            return
        if r["status"] not in {"open", "scheduled"}:
            return
        close = instant(r.get("end") or r.get("start"))
        if not close or close <= self.at:
            self.held["unknown or elapsed deadline"] += 1
            return
        if len({o["name"].strip().casefold() for o in options}) != len(options) or any(
            not o["name"].strip() for o in options
        ):
            self.held["repeated choice"] += 1
            return
        quoted = [(o, fresh(o, self.at)) for o in options]
        good = [(o, p) for o, p in quoted if p is not None]
        if (
            previous
            and previous["status"] == "open"
            and previous["name"] == r["name"]
            and previous["ref"] == r["ref"]
            and len(set(o["name"] for o in previous["options"]))
            == len(previous["options"])
        ):
            old = {o["name"]: o for o in previous["options"]}
            for o, p in good:
                before = old.get(o["name"])
                if (
                    not before
                    or not o.get("id")
                    or before.get("id") != o["id"]
                    or o.get("won")
                    or before.get("won")
                    or not readable(o["name"])
                ):
                    continue
                then = instant(previous.get("captured_at"))
                if not then or then >= self.at:
                    continue
                was = fresh(before, then)
                if was is None or was == p or instant(before["at"]) >= instant(o["at"]):
                    continue
                sign = "rise" if p > was else "fall"
                if o["name"].casefold() == "no":
                    continue
                self.emit(
                    "movement." + sign,
                    f"{name} · How big was the {sign} for {o['name']} since {before['at']}?",
                    amount(abs(p - was), "points"),
                    f"{show(was)}% to {show(p)}% at {o['at']}",
                    [r],
                    "absolute difference of the same dated choice in percentage points",
                    detail={
                        "before": before,
                        "after": o,
                        "prior_capture": previous["captured_at"],
                    },
                )
        if any(
            o.get("at")
            and instant(o.get("at"))
            and self.at - instant(o["at"]) > MAX_AGE
            for o in options
        ):
            self.held["stale input rows"] += 1
        if len(good) < 2:
            self.held["too few dated choices"] += 1
            return
        if any(not readable(o["name"]) for o, p in good):
            return
        if r["type"] == "event":
            if len(good) != 2:
                return
            dated = sorted(good, key=lambda x: -x[1])
            (one, a), (two, b) = dated
            if a + b > 100 or a == b:
                return
            date = close.astimezone(PT).date()
            self.emit(
                "matchup.gap",
                f"{date} PT · How many percentage points separate the win chances of {one['name']} and {two['name']}?",
                amount(a - b, "percentage points"),
                f"{show(a)}% minus {show(b)}%",
                [r],
                "difference between two reported chances",
                detail={"quotes": [one, two]},
            )
            return
        if (
            r.get("exclusive") is not True
            or r.get("independent")
            or r.get("shape") in {"ladder", "range", "quantity"}
            or len({o.get("id") for o in options}) != len(options)
            or not all(o.get("id") for o in options)
            or any(o.get("won") or o.get("no_bid") for o in options)
            or r["total"] != len(good)
            or len(good) != len(options)
            or sum(p for o, p in good) != 100
        ):
            self.held["no complete exclusive field"] += 1
            return
        if len(good) < 3:
            return
        ranked = sorted(good, key=lambda x: -x[1])
        (lead, p), (next_row, q) = ranked[:2]

        def combine(kind, question, chosen, fs=()):
            if not 1 < len(chosen) < len(ranked):
                return
            total = sum(v for o, v in chosen)
            working = " + ".join(show(v) + "%" for o, v in chosen)
            self.emit(
                kind,
                name + " · " + question,
                show(total) + "%",
                working,
                [r],
                "sum of disjoint outcomes in a complete single-winner field",
                facts=fs,
                detail={"quotes": [o for o, v in chosen]},
            )

        if p > q:
            combine(
                "field.except_first",
                "What is the chance someone other than " + lead["name"] + " wins?",
                ranked[1:],
            )
        for (x, a), (y, b) in combinations(ranked[:3], 2):
            if p > q and lead not in (x, y) and len(ranked) == 3:
                continue
            combine(
                "field.pair",
                f"What is the chance of either {x['name']} or {y['name']}?",
                [(x, a), (y, b)],
            )
        matched = [
            (o, links["options"][o["name"]])
            for o, p in good
            if o["name"] in links["options"]
        ]
        if len(matched) != len(good) or len({x[1]["qid"] for x in matched}) != len(
            matched
        ):
            return
        common = set.intersection(
            *({f["property"] for f in _facts(ent)} for o, ent in matched)
        )
        for (attr, key), g in _traits(matched).items():
            if attr not in common or len({x["qid"] for o, x, f in g}) < 2:
                continue
            names = {o["name"] for o, _, _ in g}
            # Name the listed subset. A missing value never proves a negative.
            combine(
                "field.shared_" + attr,
                "What is the combined chance for these entries ("
                + _short(g[0][2])
                + ")? "
                + ", ".join(sorted(names)),
                [(o, v) for o, v in good if o["name"] in names],
                tuple(f for o, x, f in g),
            )
        if "birth_year" in common and all(
            len([f for f in _facts(ent) if f["property"] == "birth_year"]) == 1
            and ent["kind"] == "person"
            for o, ent in matched
        ):
            ys = {
                ent["qid"]: next(
                    f for f in _facts(ent) if f["property"] == "birth_year"
                )
                for o, ent in matched
            }
            if all(f["value"].isdecimal() for f in ys.values()):
                # A year alone can prove a strict bound only when every birthday agrees.
                ages = [self.at.year - int(f["value"]) for f in ys.values()]
                if 40 not in ages and all(0 <= a < 120 for a in ages):
                    young = {
                        o["name"]
                        for o, x in matched
                        if self.at.year - int(ys[x["qid"]]["value"]) < 40
                    }
                    combine(
                        "field.under_age",
                        "What is the combined chance for people under 40 on "
                        + self.at.date().isoformat()
                        + "?",
                        [(o, v) for o, v in good if o["name"] in young],
                        tuple(ys.values()),
                    )

    def relations(self, members: list[tuple], prefix: str = "catalog") -> None:
        # The denominator is always the recorded subset. Facts never imply a joint chance.
        for (attr, key), group in _traits(members).items():
            unique = {(r["ref"], x["qid"]): (r, x, f) for r, x, f in group}
            if len(unique) < 2:
                continue
            chosen = sorted(unique.values(), key=lambda z: (z[1]["qid"], z[0]["ref"]))
            entities = {x["qid"]: x["label"] for r, x, f in chosen}
            records = {r["ref"]: r for r, x, f in chosen}
            if (
                len(entities) < 2
                or len(records) < 2
                or len(entities) > 80
                or len(set(entities.values())) != len(entities)
            ):
                continue
            pool = list(records.values())
            fact_list = list({x["qid"]: f for r, x, f in chosen}.values())
            label = _short(fact_list[0])
            sample = ", ".join(list(entities.values())[:3])
            winning = prefix == "winners"
            stem = (
                "winning sides"
                if winning
                else "winning entries" if prefix == "settled" else "linked subjects"
            )
            text = (
                f"{label} · How many distinct {stem} share this link in the snapshot?"
            )
            # Every group member has a named witness. Duplicates across markets count once.
            detail = {
                "members": [[r["ref"], x["qid"], x["label"]] for r, x, f in chosen]
            }
            self.emit(
                prefix + ".distinct_" + attr,
                text,
                str(len(entities)),
                sample + " · " + str(len(pool)) + " records",
                pool,
                "count distinct linked identities with the same property ID and value",
                facts=fact_list,
                detail=detail,
            )
            categories = sorted({r["category"] for r in pool})
            if len(categories) >= 2:
                self.emit(
                    prefix + ".cross_topic_" + attr,
                    f"{label} · How many different topics connect {sample} and their group?",
                    str(len(categories)),
                    ", ".join(categories),
                    pool,
                    "distinct catalog categories across a shared fact",
                    facts=fact_list,
                    detail=detail,
                )
            if len(entities) >= 3 and len(pool) > len(entities):
                counts = Counter(x["qid"] for r, x, f in chosen)
                high = counts.most_common(2)
                if high[0][1] > high[1][1]:
                    q, n = high[0]
                    self.emit(
                        prefix + ".repeat_" + attr,
                        f"{label} · How many records feature {entities[q]}, the most frequent of these {stem}?",
                        str(n),
                        f"{n} distinct records out of {len(pool)}",
                        pool,
                        "count unique records per identity and require a unique maximum",
                        facts=fact_list,
                        detail=detail,
                    )

    def results_by_day(self, rows: list[dict], identities: dict) -> None:
        by_day = defaultdict(list)
        teams = defaultdict(list)
        matched = []
        for r in rows:
            if r["type"] != "event" or r["status"] != "completed":
                continue
            at = instant(r.get("at"))
            start = instant(r.get("start"))
            if (
                not at
                or not start
                or not start <= at <= self.at
                or not all(readable(s) for s in r["sides"])
            ):
                continue
            a, b = r["scores"]
            if not all(type(x) is int and x >= 0 for x in (a, b)):
                continue
            sign = 0 if a > b else 1 if b > a else 2
            if (
                r["winner"] != ("home", "away", "draw")[sign]
                or r["verdicts"]
                != [["Won", "Lost"], ["Lost", "Won"], ["Draw", "Draw"]][sign]
            ):
                self.held["conflicting or missing result"] += 1
                continue
            if r["category"] not in {
                "basketball",
                "soccer",
                "football",
                "hockey",
                "baseball",
                "handball",
            }:
                continue
            day = start.astimezone(PT).date().isoformat()
            if not r.get("league") or r["league"].endswith("_other"):
                continue
            by_day[r["league"], day].append(r)
            ids = identities[r["ref"]]["options"]
            for i, side in enumerate(r["sides"]):
                if side in ids:
                    if i == sign:
                        matched.append((r, ids[side]))
                    teams[r["league"], ids[side]["qid"]].append(
                        (start, r, i, ids[side])
                    )
        self.relations(matched, "winners")
        score_patterns(self, by_day, instant)
        final_groups(self, by_day)
        for (league, day), pool in sorted(by_day.items()):
            self._cohort(day, sorted(pool, key=lambda v: v["ref"]))
            comparisons(self, day, pool)
        for key, history in teams.items():
            history.sort(key=lambda x: x[0])
            starts = Counter(
                item[0].astimezone(PT).date().isoformat() for item in history
            )
            for old, new in zip(history, history[1:]):
                if old[0] >= new[0] or instant(old[1]["at"]) >= new[0]:
                    continue
                a, b = old[1], new[1]
                first, second = old[2], new[2]
                name = new[3]["label"]
                when = [v[0].astimezone(PT).date().isoformat() for v in (old, new)]
                if when[0] == when[1] or any(starts[day] != 1 for day in when):
                    continue
                before = a["scores"][first] - a["scores"][1 - first]
                after = b["scores"][second] - b["scores"][1 - second]
                if (
                    a["category"] != b["category"]
                    or score_unit(a) != score_unit(b)
                    or a["sides"][first] != b["sides"][second]
                    or old[3]["label"] != name
                    or a["sides"][first] != name
                    or not readable(name)
                ):
                    continue
                # Keep the named subject first on both dates, even after a loss.
                explanation = " ".join(
                    f"{day} PT · {name} {row['scores'][pos]}, {row['sides'][1-pos]} {row['scores'][1-pos]}."
                    for day, row, pos in ((when[0], a, first), (when[1], b, second))
                )
                if before >= 0 or after <= 0:
                    story = score_story(a, b, first, second)
                    if not story:
                        continue
                    kind, title, value, proof, rule = story
                    self.emit(
                        "turnaround." + kind,
                        f"{when[0]} and {when[1]} PT · {name} {title}",
                        value,
                        f"{explanation} {proof}",
                        [a, b],
                        rule,
                        detail={
                            "identity": key[1],
                            "positions": [first, second],
                            "source": "https://www.wikidata.org/wiki/" + key[1],
                        },
                    )
                    continue
                unit = score_unit(a)
                self.emit(
                    "turnaround.loss_to_win",
                    f"{name} lost on {when[0]} and won on {when[1]} PT. By how many {unit} did its margin improve?",
                    amount(after - before, unit),
                    f"{explanation} From {before} to +{after}.",
                    [a, b],
                    "positive improvement from a loss to a win for the same team, winning margin minus negative losing margin",
                    detail={
                        "identity": key[1],
                        "positions": [first, second],
                        "source": "https://www.wikidata.org/wiki/" + key[1],
                    },
                )

    def _cohort(self, day: str, pool: list[dict]) -> None:
        n = len(pool)
        if n < 3:
            return
        league = pool[0]["league_label"]
        if not readable(league) or any(r["league_label"] != league for r in pool):
            return
        base = f"{league} · {day} PT · {n} recorded games"
        meta = {"cohort": [pool[0]["league"], day], "count": n, "league_label": league}
        totals = [sum(r["scores"]) for r in pool]
        margins = [abs(a - b) for a, b in (r["scores"] for r in pool)]
        winners = [r["winner"] for r in pool]
        unit = score_unit(pool[0])
        one_score = {
            "soccer": 1,
            "hockey": 1,
            "basketball": 3,
            "football": 8,
            "baseball": 1,
            "handball": 1,
        }[pool[0]["category"]]
        flags = {
            "home_wins": (
                "went to the listed home side",
                [w == "home" for w in winners],
            ),
            "away_wins": (
                "went to the listed away side",
                [w == "away" for w in winners],
            ),
            "draws": ("finished level", [w == "draw" for w in winners]),
            "scoreless_side": (
                "had at least one side finish on zero",
                [min(r["scores"]) == 0 for r in pool],
            ),
            "close_decisions": (
                f"had a winning margin of {one_score} or less",
                [0 < m <= one_score for m in margins],
            ),
            "away_close": (
                f"went to the away side by {one_score} or less",
                [
                    w == "away" and 0 < m <= one_score
                    for m, w in zip(margins, winners, strict=True)
                ],
            ),
            "home_close": (
                f"went to the home side by {one_score} or less",
                [
                    w == "home" and 0 < m <= one_score
                    for m, w in zip(margins, winners, strict=True)
                ],
            ),
        }
        for k, (label, values) in flags.items():
            if not 0 < sum(values) < n:
                continue
            self.emit(
                "result." + k,
                f"{base} · How many {label}?",
                str(sum(values)),
                f"{sum(values)} of {n} recorded finals",
                pool,
                "count final score pairs satisfying the named test",
                detail={
                    **meta,
                    "threshold": one_score,
                    "matches": [
                        r["ref"] for r, v in zip(pool, values, strict=True) if v
                    ],
                },
            )
        for what, values in (("total", totals), ("margin", margins)):
            freq = Counter(values)
            frequent = freq.most_common(2)
            if len(frequent) == 2 and frequent[0][1] > frequent[1][1]:
                value, times = frequent[0]
                self.emit(
                    "result.mode_" + what,
                    f"{base} · Which {what} appeared most often?",
                    str(value),
                    f"{times} finishes shared it. The next value appeared {amount(frequent[1][1], 'times')}.",
                    pool,
                    "unique mode of combined scores or absolute margins",
                    detail=meta,
                )
            low, high = min(values), max(values)
            if low != high:
                self.emit(
                    "result.range_" + what,
                    f"{base} · How far apart were the largest and smallest {what}?",
                    str(high - low),
                    f"{high} minus {low}",
                    pool,
                    "maximum minus minimum",
                    detail=meta,
                )
        gap = sum(r["scores"][0] - r["scores"][1] for r in pool)
        if gap:
            side = "home" if gap > 0 else "away"
            self.emit(
                "result.aggregate",
                f"{base} · How far ahead were the listed {side} sides on combined scoring?",
                str(abs(gap)),
                f"Home {sum(r['scores'][0] for r in pool)}, away {sum(r['scores'][1] for r in pool)}",
                pool,
                "absolute difference between sums of final scores",
                detail=meta,
            )
        for i, r in enumerate(pool):
            title = f"{r['name']} · {day} PT"
            detail = {**meta, "focus": r["ref"]}

            def relative(kind, ask, ans, arithmetic, reason):
                self.emit(
                    "peer." + kind,
                    f"{title} · {ask}",
                    str(ans),
                    arithmetic,
                    pool,
                    reason,
                    detail=detail,
                )

            peers = n - 1
            for what, values, ask in (
                ("margin", margins, "had a tighter final margin"),
                ("total", totals, "had a higher total"),
            ):
                v = values[i]
                num = (
                    sum(t < v for t in values)
                    if what == "margin"
                    else sum(t > v for t in values)
                )
                if 0 < num < peers:
                    relative(
                        what + "_rank",
                        f"How many of the {peers} other recorded {league} games {ask}?",
                        num,
                        f"{num} of {peers} others. This game’s {what} was {v}.",
                        "strict comparison against each other final in the same league and Pacific start date",
                    )
            if peers >= 3:
                target = mid(totals[:i] + totals[i + 1 :])
                if target != totals[i]:
                    way = "above" if totals[i] > target else "below"
                    relative(
                        "total_distance",
                        f"How far {way} the median of the other {peers} {league} finals was this total?",
                        show(abs(target - totals[i])),
                        f"{amount(totals[i],unit)} against a median of {show(target)}.",
                        "absolute distance from the median of the other recorded totals",
                    )
            if margins[i] > 0:
                more = sum(margins[i] > v for v in totals)
                if more:
                    relative(
                        "margin_over_total",
                        f"How many other {league} games had fewer {unit} combined than this winning margin?",
                        more,
                        f"The margin was {margins[i]}. {more} totals were smaller.",
                        "count strictly smaller combined scores in the same recorded set",
                    )
            if n >= 4:
                tied = sum(t == totals[i] for t in totals) - 1
                if tied:
                    relative(
                        "same_total",
                        f"How many other recorded {league} games finished on this same total?",
                        tied,
                        f"{tied+1} totals of {totals[i]}, including this game.",
                        "count equal totals excluding the named game",
                    )
                top = max(r["scores"])
                bigger = sum(top > v for v in totals)
                if bigger and r["winner"] != "draw":
                    relative(
                        "winner_over_total",
                        f"How many other recorded {league} games did the winning side outscore on its own?",
                        bigger,
                        f"The winning side scored {top}, more than {bigger} other full games.",
                        "compare one winning score to each other combined score",
                    )

    def _linked_counts(self, r: dict, members: list[tuple], title: str) -> None:
        # A short list can support a count of recorded matches within it.
        # Neither the missing choices nor missing facts are negative evidence.
        total = r.get("total")
        options = r["options"]
        shown = len(options)
        linked = len(members)
        if (
            type(total) is not int
            or total < shown
            or not 2 <= linked <= shown
            or any(type(o.get("id")) is not int or o["id"] <= 0 for o in options)
            or len({o["id"] for o in options}) != shown
        ):
            self.held["unverified choice count"] += 1
            return
        scope = f"{shown} of {total} choices shown"
        linked_names = sorted(x["label"] for _, x in members)
        if not all(readable(label) for label in linked_names):
            return
        for (prop, _), parts in _traits(members).items():
            if len(parts) < 2:
                continue
            labels = sorted({x["label"] for o, x, f in parts})
            if len(labels) < 2 or len(labels) != len(parts):
                continue
            self.emit(
                "lineup.common_" + prop,
                f"{title} · {scope}. How many of the {linked} linked choices have a recorded match for {_short(parts[0][2])}?",
                str(len(labels)),
                "Linked choices · "
                + ", ".join(linked_names)
                + ". Recorded matches · "
                + ", ".join(labels),
                [r],
                "count distinct recorded matches among the linked choices shown only",
                facts=tuple(f for o, x, f in parts),
                detail={
                    "labels": labels,
                    "linked_choices": linked_names,
                    "shown": shown,
                    "total": total,
                    "linked_count": linked,
                },
            )

    def compare_facts(
        self, r: dict, members: list[tuple], *, unique_title: bool
    ) -> None:
        if (
            len(members) < 2
            or not readable(r["name"])
            or all(x["kind"] == "organisation" for o, x in members)
        ):
            return
        if len({x["qid"] for o, x in members}) != len(members) or len(
            {x["label"] for o, x in members}
        ) != len(members):
            return
        title = r["name"].rstrip("? ")
        # Different slice sizes must not make two identically named markets
        # look like distinct, unambiguous stories.
        if unique_title:
            self._linked_counts(r, members, title)
        else:
            self.held["ambiguous choice list"] += 1
        for prop, metric in [
            ("birth_year", "birth years"),
            ("height_cm", "recorded heights in cm"),
            ("year", "release years"),
        ]:
            found = []
            for o, x in members:
                attrs = [f for f in _facts(x) if f["property"] == prop]
                if len(attrs) == 1 and re.fullmatch(
                    r"\d+(?:\.\d+)?", attrs[0]["value"]
                ):
                    found.append((Decimal(attrs[0]["value"]), x["label"], attrs[0]))
            if len(found) < 2:
                continue
            found.sort(key=lambda item: item[:2])
            a, x, f = found[0]
            b, y, g = found[-1]
            if b > a:
                self.emit(
                    "lineup.distance_" + prop,
                    f"{title} · How far apart are {x} and {y} in {metric}?",
                    show(b - a),
                    f"{y} {show(b)}, {x} {show(a)}",
                    [r],
                    "subtract the smaller recorded value from the larger",
                    facts=(f, g),
                )

    def generate(
        self, rows: list[dict], identities: dict, prior: dict | None = None
    ) -> list[dict]:
        if len({r["ref"] for r in rows}) != len(rows):
            raise ValueError("duplicate source reference")
        rows = unique_fixtures(rows, instant, self.held)
        title_counts = Counter(
            norm(r["name"])
            for r in rows
            if r["type"] == "market" and r["status"] == "open"
        )
        members = []
        appearances = []
        winners = []
        for r in sorted(rows, key=lambda item: item["ref"]):
            if r["type"] == "market" and (
                r.get("category") == "legal" or _SENSITIVE.search(r["name"])
            ):
                self.held["sensitive source"] += 1
                continue
            record = identities[r["ref"]]
            if record["subject"] and r["status"] == "open":
                end = instant(r.get("end"))
                if (
                    end
                    and end > self.at
                    and not any(o.get("state") == "settled" for o in r["options"])
                ):
                    members.append((r, record["subject"]))
            linked = []
            for o in r["options"]:
                subject = record["options"].get(o["name"])
                if not subject:
                    continue
                linked.append((o, subject))
                settled = instant(o.get("settled_at"))
                if (
                    r["type"] == "market"
                    and r["status"] == "resolved"
                    and o.get("won") == "Won"
                    and settled
                    and settled <= self.at
                ):
                    winners.append(({**r, "at": o["settled_at"]}, subject))
            if (
                r["status"] == "open"
                and (instant(r.get("end")) or self.at) > self.at
                and not any(o.get("state") == "settled" for o in r["options"])
            ):
                if not re.search(
                    r"\b(?:district|state house|state senate)\b", r["name"], re.I
                ):
                    self.compare_facts(
                        r, linked, unique_title=title_counts[norm(r["name"])] == 1
                    )
                    appearances.extend((r, x) for o, x in linked)
            self.field(r, record, (prior or {}).get(r["ref"]))
        self.results_by_day(rows, identities)
        self.stakes(rows, identities)
        nomination_boards(self, members, readable)
        calendar_patterns(self, members, readable)
        contrasts(self, members + appearances, readable, show)
        self.bridges(members + appearances)
        self.discover(members + appearances)
        self.relations(members)
        self.relations(winners, "settled")
        # Bind visible subject aliases to the same spoiler boundary across shelves.
        for item in self.results.values():
            linked = set()
            for k in item["refs"]:
                rec = identities[k]
                if rec["subject"]:
                    linked.add("q:" + rec["subject"]["qid"])
                linked.update("q:" + x["qid"] for x in rec["options"].values())
            item["linked"] = sorted(linked)
        return list(self.results.values())

    def bridges(self, appearances: list[tuple]) -> None:
        """Discover contrasts using a shared property as the join and another as measure."""
        for (attr, key), m in _traits(appearances).items():
            # Count witnesses, never duplicate records of the same person.
            group = {ent["qid"]: (r, ent, f) for r, ent, f in m}
            if not 2 <= len(group) <= 60:
                continue
            for field, unit in (
                ("height_cm", "centimeters"),
                ("birth_year", "years"),
                ("year", "years"),
            ):
                if field == attr:
                    continue
                pairs = []
                for row, ent, f in group.values():
                    vals = [v for v in _facts(ent) if v["property"] == field]
                    if len(vals) == 1 and re.fullmatch(
                        r"\d+(?:\.\d+)?", vals[0]["value"]
                    ):
                        pairs.append(
                            (Decimal(vals[0]["value"]), ent["label"], row, f, vals[0])
                        )
                if len(pairs) < 2:
                    continue
                pairs.sort(key=lambda p: p[:2])
                a, b = pairs[0], pairs[-1]
                if a[2]["ref"] == b[2]["ref"] or a[0] == b[0] or a[1] == b[1]:
                    continue
                desc = {
                    "birth_year": "birth years",
                    "year": "release years",
                    "height_cm": "heights",
                }[field]
                self.emit(
                    f"bridge.{attr}.{field}",
                    f"{_short(a[3])} · How far apart are {a[1]} and {b[1]} in {desc}?",
                    amount(b[0] - a[0], unit),
                    f"{b[1]} {show(b[0])} minus {a[1]} {show(a[0])}",
                    [a[2], b[2]],
                    "two entities in distinct records sharing a sourced fact, subtract recorded values in the same unit",
                    facts=(a[3], b[3], a[4], b[4]),
                )

    def stakes(self, rows: list[dict], identities: dict) -> None:
        """What would a win change in this recorded set? No forecast is needed."""
        teams = defaultdict(list)
        for row in rows:
            if row["type"] != "event" or row["status"] not in {
                "completed",
                "scheduled",
            }:
                continue
            for i, side in enumerate(row["sides"]):
                ent = identities[row["ref"]]["options"].get(side)
                if ent:
                    teams[row["league"], ent["qid"]].append((row, i, ent))
        for (league, q), history in sorted(teams.items()):
            finished = []
            open_games = []
            for r, i, entity in history:
                if (
                    r["status"] == "completed"
                    and r.get("winner") in {"home", "away", "draw"}
                    and r["verdicts"]
                    == {
                        "home": ["Won", "Lost"],
                        "away": ["Lost", "Won"],
                        "draw": ["Draw", "Draw"],
                    }[r["winner"]]
                    and instant(r.get("at"))
                    and instant(r.get("start"))
                    and instant(r["start"]) <= instant(r["at"]) <= self.at
                    and r["verdicts"]
                    in (["Won", "Lost"], ["Lost", "Won"], ["Draw", "Draw"])
                    and all(type(z) is int and z >= 0 for z in r["scores"])
                    and r["verdicts"][i]
                    == (
                        "Won"
                        if r["scores"][i] > r["scores"][1 - i]
                        else "Lost" if r["scores"][i] < r["scores"][1 - i] else "Draw"
                    )
                ):
                    finished.append((r, i))
                elif (
                    r["status"] == "scheduled"
                    and instant(r["start"])
                    and instant(r["start"]) > self.at
                ):
                    open_games.append((r, i))
            if not finished or not open_games or league.endswith("_other"):
                continue
            future, idx = min(
                open_games, key=lambda x: (instant(x[0]["start"]), x[0]["ref"])
            )
            opponent = future["sides"][1 - idx]
            if not readable(opponent):
                continue
            victories = [r["ref"] for r, i in finished if r["verdicts"][i] == "Won"]
            day = instant(future["start"]).astimezone(PT).date().isoformat()
            action = f"A win would bring this recorded set to {amount(len(victories)+1, 'wins')}."
            self.emit(
                "stakes.win_count",
                f"{future['sides'][idx]} vs {opponent} on {day} PT · What win count would a victory give {future['sides'][idx]} across these games?",
                str(len(victories) + 1),
                f"{amount(len(victories), 'wins')} in {amount(len(finished), 'recorded finals')}, plus one.",
                [future] + [r for r, i in finished],
                "count settled wins for the same team and add exactly one conditional win",
                why=action,
                detail={"team": q, "wins": victories, "conditional": future["ref"]},
            )

    def discover(self, appearances: list[tuple]) -> None:
        """Find functional links between facts without enumerating names or thresholds.

        For a shared property A, look at each independent property B that is
        present for every entity. Require both a coincidence and a contrast.
        Neither a universal property nor a distinct value per person qualifies.
        """
        skip = {"occupation", "country", "citizenship", "height_cm", "year"}
        for (attr, key), matches in _traits(appearances).items():
            group = {link["qid"]: (row, link, f) for row, link, f in matches}
            if attr in skip or not 4 <= len(group) <= 25:
                continue
            people = sorted(group.values(), key=lambda x: x[1]["qid"])
            if (
                len({r["ref"] for r, x, f in people}) < 2
                or len({x["kind"] for r, x, f in people}) != 1
            ):
                continue
            attrs = set.intersection(
                *(
                    set(f["property"] for f in _facts(link))
                    for row, link, fact in people
                )
            )
            for prop in sorted(attrs - {attr, "occupation", "height_cm", "country"}):
                rows = []
                facts = []
                values = set()
                trace = []
                for row, link, fact in people:
                    others = [f for f in _facts(link) if f["property"] == prop]
                    if len(others) != 1:
                        break
                    value = others[0]
                    values.add(value["key"])
                    facts.extend([fact, value])
                    rows.append(row)
                    trace.append([row["ref"], link["qid"], link["label"], value["key"]])
                if len(rows) != len(people) or not 2 <= len(values) < len(rows):
                    continue
                if len({f["value"] for f in facts[1::2]}) != len(values):
                    continue
                attribute = {
                    "educated_at": "schools",
                    "birth_year": "birth years",
                    "birthplace_state": "birth regions",
                    "current_league": "leagues in the record",
                    "birthplace_city": "birth cities",
                    "citizenship": "countries of citizenship",
                    "headquarters_state": "headquarters regions",
                    "year": "release years",
                    "creators": "creators",
                    "birthplace": "birthplaces",
                }.get(prop, prop.replace("_", " ") + "s")
                value_names = sorted({f["value"] for f in facts[1::2]})
                title = _short(people[0][2])
                self.emit(
                    f"connection.{attr}.{prop}",
                    f"{title} · How many different {attribute} are represented by these {len(rows)} entries?",
                    str(len(values)),
                    ", ".join(value_names),
                    rows,
                    "distinct second properties among the listed identities with one shared first property",
                    facts=tuple(facts),
                    detail={"members": trace, "join": attr, "measure": prop},
                )

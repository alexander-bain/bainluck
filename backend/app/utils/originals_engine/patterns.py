"""Find checkable relationships among named records, independent of ranking."""

from __future__ import annotations
from collections import Counter, defaultdict
from datetime import date, timezone
from itertools import combinations
from zoneinfo import ZoneInfo

from .finals import amount, result_line, score_unit
from .originals_identity import norm

_WEEKDAYS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)

_PT = ZoneInfo("America/Los_Angeles")


def _matches(first, second, instant):
    """Use a single equation per pair. Measure times as scheduled, never actual."""
    a, b = sorted((first, second), key=lambda r: (-max(r["scores"]), r["ref"]))
    win, loss = max(a["scores"]), min(a["scores"])
    other, opponent = max(b["scores"]), min(b["scores"])
    if win == loss or other == opponent:
        return
    high, low = a["sides"][a["scores"].index(win)], a["sides"][a["scores"].index(loss)]
    upper = b["sides"][b["scores"].index(other)]
    unit = score_unit(a)
    if score_unit(b) != unit:
        return

    if loss > other:
        yield (
            "reversal.loser_outscored_winner",
            f"{low} lost but outscored {upper}, a winner. By how many {unit}?",
            amount(loss - other, unit),
            f"{loss} minus {other} = {loss-other}.",
            "losing score minus the winning score from a different final",
        )
    if loss == other:
        yield (
            "reversal.same_score",
            f"{low} lost and {upper} won with the same score. How many more {unit} did {low} allow?",
            amount(win - opponent, unit),
            f"{win} minus {opponent} = {win-opponent}.",
            "difference in opponent scores when equal scores led to opposite results",
        )
    if win > other and win - loss < other - opponent:
        yield (
            "reversal.smaller_win",
            f"{high} scored more than {upper} but won by less. How much narrower was the win in {unit}?",
            amount((other - opponent) - (win - loss), unit),
            f"({other} minus {opponent}) minus ({win} minus {loss}) = {(other-opponent)-(win-loss)}.",
            "subtract the smaller winning margin from the larger",
        )
    if win > other and win + loss == other + opponent:
        # One transfer changes both sides of a score by one unit.
        n = win - other
        yield (
            "balance.same_total",
            f"How many {unit} must move from {high} to its opponent to match the score of {upper}’s win?",
            amount(n, unit),
            f"{win} minus {n} = {other} and {loss} + {n} = {opponent}.",
            "transfer from the larger winner to its opponent, preserving the total and matching both other scores",
        )
    if (win, loss) == (other, opponent):
        starts = sorted(
            instant(row["start"]).astimezone(timezone.utc) for row in (a, b)
        )
        delta = starts[1] - starts[0]
        if (
            not delta.microseconds
            and not delta.days
            and delta.seconds >= 3600
            and delta.seconds % 60 == 0
        ):
            n = delta.seconds // 60
            yield (
                "clock.same_final",
                f"{high} and {upper} won by identical scores. How many minutes apart were the scheduled starts?",
                amount(n, "minutes"),
                f"{starts[0].isoformat()} to {starts[1].isoformat()} = {n} minutes.",
                "elapsed minutes between the two listed starts in UTC",
            )
    if (
        win > other
        and loss > opponent > 0
        and win % other == loss % opponent == 0
        and win // other == loss // opponent
    ):
        n = win // other
        yield (
            "balance.equal_scale",
            f"Multiply both scores from {upper}’s win to get the scores from {high}’s win. By what factor?",
            amount(n, "times"),
            f"{win} ÷ {other} = {loss} ÷ {opponent} = {n}.",
            "one exact integer factor for both positive scores, matching winners and losers",
        )


def score_patterns(engine, by_day, instant):
    """Compare within the same competition, sport and Pacific start day.

    Skip a side that appears twice, even if its two listings use different
    punctuation. A score is usable here only after the final-result screens.
    """
    for (league, day), group in sorted(by_day.items()):
        # Leave a complete trio for a visible set. A two-game slate
        # cannot make a set and is useful as a direct comparison.
        if not 2 <= len(group) <= 100 or len(group) in (3, 4):
            continue
        labels = Counter(norm(s) for r in group for s in r["sides"])
        pairs = defaultdict(list)
        entries = sorted(group, key=lambda r: r["ref"])
        for r, s in combinations(entries, 2):
            if (
                not r.get("league_label")
                or r["category"] != s["category"]
                or r["league_label"] != s.get("league_label")
            ):
                continue
            if any(
                not norm(x) or labels[norm(x)] != 1 for x in r["sides"] + s["sides"]
            ):
                continue
            for kind, prompt, answer, proof, rule in _matches(r, s, instant):
                title = f"{day} PT · {prompt}"
                if len(title) <= 165:
                    pairs[kind].append(
                        (len(title), r["ref"], s["ref"], title, answer, proof, rule)
                    )
        # Give rare patterns first choice. Repeated prompts about the same
        # two finals do not count as independent discoveries.
        chosen = set()
        index = {r["ref"]: r for r in entries}
        for kind in sorted(pairs, key=lambda k: (len(pairs[k]), k)):
            for _, x, y, title, answer, proof, rule in sorted(pairs[kind]):
                if len(group) > 2 and len(group) - len(chosen) < 5:
                    break
                if x in chosen or y in chosen:
                    continue
                r, s = index[x], index[y]
                prior = len(engine.results)
                engine.emit(
                    kind,
                    title,
                    answer,
                    f"{result_line(r)}. {result_line(s)}. {proof}",
                    [r, s],
                    rule,
                    detail={"date": day, "league": league, "focus": x},
                )
                if len(engine.results) > prior:
                    chosen.update((x, y))


def _day(subject, at):
    claims = [f for f in subject["facts"] if f["property"] == "birth_year"]
    if subject["kind"] != "person" or len(claims) != 1:
        return
    f = claims[0]
    if (
        not f.get("day")
        or f.get("via")
        or f["entity"] != subject["qid"]
        or f["source"] != "https://www.wikidata.org/wiki/" + subject["qid"] + "#P569"
    ):
        return
    try:
        stamp = date.fromisoformat(f["day"])
    except (TypeError, ValueError):
        return
    if stamp.isoformat() == f["day"] and str(stamp.year) == f["value"] and stamp < at:
        return stamp, f


def calendar_patterns(engine, appearances, readable):
    """Discover rare calendar relationships across topics on full dates only."""
    seen = {}
    for row, person in sorted(appearances, key=lambda t: (t[0]["ref"], t[1]["qid"])):
        if (
            person.get("role") != "title"
            or person.get("basis") != "screened seed surface"
            or not row.get("category")
            or not readable(person["label"])
            or not readable(row["name"])
        ):
            continue
        claim = _day(person, engine.at.astimezone(_PT).date())
        if claim:
            d, f = claim
            seen.setdefault(person["qid"], (d, person["label"], row, f))
    # Bucket by exact week phase or round day-count phase, so the number
    # of proposed links stays bounded even for a very large registry.
    buckets = defaultdict(list)
    for q in sorted(seen):
        d = seen[q][0]
        for size in (1000, 700):
            buckets[size, d.toordinal() % size].append(q)
    used = set()
    for (size, _), bucket in sorted(buckets.items(), reverse=True):
        if len(bucket) > 40:
            continue
        for x, y in combinations(bucket, 2):
            if x in used or y in used:
                continue
            a, b = sorted([seen[x], seen[y]], key=lambda v: v[0])
            d, label, r, f = a
            e, name, s, g = b
            if (
                r["category"] == s["category"]
                or r["ref"] == s["ref"]
                or norm(label) == norm(name)
            ):
                continue
            # Do not use the held shared-birthday or common-year formats.
            if d.year == e.year or (d.month, d.day) == (e.month, e.day):
                continue
            gap = (e - d).days
            if size == 1000 and gap >= 2000:
                kind = "interval.thousand_days"
                title = f"The gap between the birth dates of {label} and {name} is a multiple of 1,000. How many days is it?"
                value = amount(gap, "days")
                proof = f"{gap//1000} × 1,000 = {gap} days."
                rule = "elapsed calendar days, exactly divisible by one thousand"
            elif size == 700 and gap >= 1400:
                kind = "interval.hundred_weeks"
                title = f"{label} and {name} were both born on a {_WEEKDAYS[d.weekday()]}. How many full weeks separated their birth dates?"
                value = amount(gap // 7, "weeks")
                proof = f"{gap} days ÷ 7 = {gap//7} weeks."
                rule = "elapsed days divided by seven, exactly divisible by one hundred weeks"
            else:
                continue
            if not readable(title) or len(title) > 136:
                continue
            n = len(engine.results)
            engine.emit(
                kind,
                title,
                value,
                f"{label} · {d}. {name} · {e}. {proof}",
                [r, s],
                rule,
                facts=(f, g),
                detail={
                    "interval_subjects": [f["entity"], g["entity"]],
                    "topics": [r["category"], s["category"]],
                },
            )
            if len(engine.results) > n:
                used.update((x, y))

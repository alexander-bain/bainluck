"""Private, one-reviewer trials. No live ranking, fact or weekly approval writes."""

from collections import Counter
from datetime import date
from itertools import combinations

from app.utils.cu_label_inbox import fingerprint


def qualified(row: dict) -> bool:
    """Only independently reviewed signals may enter a ranking trial."""
    return row["status"] == "reviewed" and not row["rushed"]


def lookup_counts(book: dict) -> dict[str, int]:
    """Count qualified judgments only, never infer correctness from a preference."""
    counts = dict(
        fits=0,
        expected_another=0,
        expected_result=0,
        should_be_empty=0,
        correct_empty=0,
    )
    for row in book["signals"].values():
        if row["purpose"] != "lookup" or not qualified(row):
            continue
        empty = row["lookup"]["first_id"] is None
        key = {
            "fits": "fits",
            "miss": "expected_result" if empty else "expected_another",
            "nothing": "correct_empty" if empty else "should_be_empty",
        }[row["vote"]]
        counts[key] += 1
    return counts


def played_digest(book: dict, today: date) -> dict:
    """One reviewer only. The writer gets no copied text or guesses."""
    from app.utils.guess_ratings_digest import (
        DOWN_REASON_TO_WRITER_RULES,
        MIN_RATINGS_FOR_RATE,
    )
    from app.utils.cu_label_inbox import MAIN

    out = {}
    for r in book["signals"].values():
        if (
            r["purpose"] != "played"
            or not qualified(r)
            or date.fromisoformat(r["source_day"]) >= today
        ):
            continue
        group = r["family"] + "/" + r["category"]
        counts = out.setdefault(
            group,
            dict(votes=dict.fromkeys(MAIN["played"], 0), reasons={}, liked_share=None),
        )
        counts["votes"][r["vote"]] += 1
        if r["played_reason"]:
            why = r["played_reason"]
            mapping = DOWN_REASON_TO_WRITER_RULES["down_" + why]
            entry = counts["reasons"].setdefault(
                why,
                dict(
                    count=0,
                    sections=list(mapping.writer_brief_sections),
                    rule=mapping.recipe_action,
                ),
            )
            entry["count"] += 1
        votes = counts["votes"]
        if sum(votes.values()) >= MIN_RATINGS_FOR_RATE:
            counts["liked_share"] = (votes["great"] + votes["good"]) / sum(
                votes.values()
            )
    return out


def work(book: dict) -> list[dict]:
    """Producer reads these against its immutable candidates. Never expose typed notes."""
    queue = []
    for cid, row in book["signals"].items():
        if not qualified(row):
            continue
        purpose, vote = row["purpose"], row["vote"]
        if purpose in ("lookup", "played"):
            # Only aggregate review. No query replay or training on these votes.
            continue
        if purpose == "words":
            action = "replay_query"
        elif purpose == "identity":
            action = {
                "true": "verify_source",
                "false": "review_namesake",
                "cant_tell": "missing_evidence",
            }[vote]
        elif purpose == "group":
            action = {
                "keep": "weekly_review",
                "fix": "edit",
                "dull": "review_interest",
                "drop": "hold_version",
            }[vote]
        elif vote == "neither":
            action = "review_both"
        elif vote == "tie":
            action = "no_change"
        else:
            action = "compare"
        queue.append(
            dict(id=cid, binding=row["binding"], action=action, refs=list(row["refs"]))
        )
    return queue


def scope(row):
    return (row["purpose"], row["family"], row["category"], tuple(row["methods"]))


def propose(book: dict, day: date) -> list[str]:
    """Freeze a preference and its sources before later results. One account per book."""
    cutoff = day.isoformat()
    used = set()
    groups = {}
    for cid, s in sorted(
        book["signals"].items(), key=lambda item: item[1]["sequence"], reverse=True
    ):
        if s["day"] > cutoff:
            raise ValueError("Training cutoff is in the past")
        if not qualified(s) or s["purpose"] not in ("search", "visual", "group"):
            continue
        if used.intersection(s["evidence"]):
            continue
        used.update(s["evidence"])
        if s["purpose"] != "group" or s["vote"] not in ("fix", "dull"):
            groups.setdefault(scope(s), {})[cid] = s["vote"]
    frozen = []
    for (kind, family, category, methods), votes in groups.items():
        # Ties and neither stay in the denominator. A fix is an edit, not a rejection.
        if len(votes) < 5:
            continue
        choices = {
            "group": ("drop", "keep"),
            "visual": ("rows", "bars"),
            "search": methods,
        }[kind]
        counts = Counter(votes.values())
        winner = next((x for x in choices if 3 * counts[x] >= 2 * len(votes)), None)
        if winner is None or (kind != "group" and winner == choices[0]):
            continue
        spec = dict(
            kind=kind,
            family=family,
            category=category,
            methods=list(methods),
            day=cutoff,
            votes=votes,
            winner=winner,
            step=-1 if winner == "drop" else 1,
            prior=sorted(
                set(book["exposed"])
                | {t for s in book["signals"].values() for t in s["evidence"]}
            ),
        )
        if any(
            (
                other["spec"]["kind"],
                other["spec"]["family"],
                other["spec"]["category"],
                other["spec"]["methods"],
            )
            == (kind, family, category, list(methods))
            and ("result" not in other or other["spec"]["votes"] == votes)
            for other in book["trials"].values()
        ):
            continue
        trial = fingerprint(spec)
        book["trials"].setdefault(trial, dict(spec=spec))
        frozen.append(trial)
    return frozen


def _reorder(slate, rule):
    """Move an eligible collection one slot at most. Keep the ranked input intact."""
    result = list(slate)

    def weight(r):
        return rule["step"] if r["family"] == rule["family"] else 0

    i = 0
    while i + 1 < len(result):
        if weight(result[i]) < weight(result[i + 1]):
            result[i : i + 2] = result[i : i + 2][::-1]
            i += 2
        else:
            i += 1
    return result


def verdict(book: dict, trial: str) -> dict:
    """Use all subsequent comparable, checked replies. Never re-open a completed trial.

    For collections the producer must supply a common frozen slate and the
    original rank, independent of the order in which review tasks appeared.
    For Search and charts measure blind preference only. This cannot verify
    correctness of an answer or promote a Search result.
    """
    record = book["trials"][trial]
    rule = record["spec"]
    if fingerprint(rule) != trial:
        raise ValueError("Changed policy")
    if "result" in record:
        return dict(record["result"])
    kind = rule["kind"]
    seen = set(rule["prior"])
    buckets = {}
    evaluated = set()
    for cid, row in book["signals"].items():
        if (
            row["day"] <= rule["day"]
            or row["purpose"] != kind
            or row["category"] != rule["category"]
        ):
            continue
        if kind == "group":
            if not row["slate"]:
                continue
        elif scope(row) != (
            kind,
            rule["family"],
            rule["category"],
            tuple(rule["methods"]),
        ):
            continue
        if not qualified(row):
            if row["status"] == "pending":
                return {"decision": "waiting for checks"}
            continue
        if seen.intersection(row["evidence"]):
            record["result"] = {
                "decision": "discard",
                "reason": "reused source or alias",
            }
            return dict(record["result"])
        seen.update(row["evidence"])
        evaluated.add(cid)
        buckets.setdefault((row["day"], row["slate"]), []).append(row)
    days = set()
    before = after = total = 0
    lost = False
    counts = Counter()
    for (day, _), rows in sorted(buckets.items()):
        truth = Counter(r["vote"] for r in rows)
        if kind == "group":
            if len({r["rank"] for r in rows}) != len(rows):
                raise ValueError("Repeated position")
            if sorted(r["rank"] for r in rows) != list(
                range(1, rows[0]["slate_size"] + 1)
            ) or any(r["slate_size"] != len(rows) for r in rows):
                return {"decision": "incomplete slate"}
            original = sorted(rows, key=lambda r: r["rank"])
            proposed = _reorder(original, rule)

            def score(order):
                return sum(
                    a["vote"] == "keep" and b["vote"] == "drop"
                    for a, b in combinations(order, 2)
                )

            def top(order):
                return {r["binding"] for r in order[:3] if r["vote"] == "keep"}

            lost |= not top(original).issubset(top(proposed))
            # Every complete slate can reveal a lost Keep. Only a slate
            # with both verdicts can supply evidence for their ordering.
            if not (truth["keep"] and truth["drop"]):
                continue
            counts.update(truth)
            before += score(original)
            after += score(proposed)
            total += truth["keep"] * truth["drop"]
        else:
            base = rule["methods"][0] if kind == "search" else "rows"
            before += truth[base]
            after += truth[rule["winner"]]
            total += len(rows)
            if not (truth[base] or truth[rule["winner"]]):
                continue
        days.add(day)
    enough = len(days) >= 2 and (
        min(counts["keep"], counts["drop"]) >= 20
        if kind == "group"
        else before + after >= 20
    )
    if not enough:
        return {"decision": "not enough votes"}
    keep = after > before and not lost
    result = dict(
        decision="keep" if keep else "discard",
        days=len(days),
        before=before,
        after=after,
        total=total,
        lost_top=lost,
        sample=fingerprint(sorted(evaluated)),
    )
    record["result"] = result
    if keep:
        label = {
            "search": "First-result preferences",
            "visual": "Chart preferences",
            "group": "Kept collections ahead of dropped ones",
        }[kind]
        line = f"{label} rose from {before} to {after} of {total} in a later test."
        for cid in rule["votes"]:
            book["effects"].append(dict(id=cid, stage="verified", text=line))
    return dict(result)

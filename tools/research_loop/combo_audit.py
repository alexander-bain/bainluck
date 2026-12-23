"""Retrospective diagnostic on a checked, disjoint, single-grader return."""

from __future__ import annotations

from collections import Counter
from itertools import combinations

from .combo_engine import E2_ComboRanker


def _held_scores(rows, i, j):
    # Both sides scored by the same fit. No global label mean or feature fit.
    model = E2_ComboRanker()
    fit = model.fit([r for k, r in enumerate(rows) if k not in (i, j)])
    if fit["status"] != "ok":
        return None
    return tuple(
        model._raw(
            rows[k]["generator"], rows[k].get("feature_dict", {}), rows[k]["w1_score"]
        )
        for k in (i, j)
    )


def leave_pair_out(group):
    """Compare the frozen prior and fitted ranker on the same Great vs Keep pairs.

    Earlier studies have only the operator and frozen five-button score.
    Use additional features only if bound before the first offer.
    """
    rows = []
    ids = set()
    for c, grade in group:
        if c.get("match") or c["generator"] == "matched_random_control":
            continue
        if (
            c["surface"] != "label_private_draft"
            or set(c["atom_ids"]) & ids
            or len(c["atom_ids"]) < 2
        ):
            raise ValueError("need disjoint graded whole questions")
        ids.update(c["atom_ids"])
        prior = c["predictions"].get("M_combo_prior_v1")
        if not prior:
            return {"status": "missing_prior"}
        rows.append(
            {
                "generator": c["generator"],
                "w1_score": prior["w1_score"],
                "prior": prior["utility_score"],
                "feature_dict": c.get("fresh_v1", {}).get("features", {}),
                "answer": grade,
            }
        )
    counts = Counter(r["answer"] for r in rows)
    report = {
        "evidence": "retrospective_only",
        "n": len(rows),
        "great": counts["great"],
        "keep": counts["keep"],
        "comparisons": 0,
        "status": "insufficient_support",
    }
    if len(rows) < 8 or counts["great"] < 2 or counts["keep"] < 2:
        return report

    def credit(a, b):
        return 1.0 if a > b else 0.5 if a == b else 0.0

    baseline = trial = 0.0
    for i, j in combinations(range(len(rows)), 2):
        if {rows[i]["answer"], rows[j]["answer"]} != {"great", "keep"}:
            continue
        scores = _held_scores(rows, i, j)
        if scores is None:
            return report
        a, b = (0, 1) if rows[i]["answer"] == "great" else (1, 0)
        old = (rows[i]["prior"], rows[j]["prior"])
        baseline += credit(old[a], old[b])
        trial += credit(scores[a], scores[b])
    n = counts["great"] * counts["keep"]
    return {
        **report,
        "comparisons": n,
        "prior_great_keep": baseline / n,
        "e2_great_keep": trial / n,
        "delta": (trial - baseline) / n,
        "status": "complete",
    }


_MEMBER_PRECISION = "decimal12_half_even"


def _member_policy(cards):
    policies = {c["member_test_v1"].get("score_policy") for c in cards}
    if len(policies) != 1 or not policies <= {None, _MEMBER_PRECISION}:
        raise ValueError("inconsistent member score policy")
    return policies.pop()


def _member_scores(entry, forecasts, policy):
    """Compute once before ordering. Reproduce earlier locks byte for byte."""
    from fractions import Fraction
    import math

    if policy is None:
        # Existing proposals used binary arithmetic, including its tie breaks.
        whole = (entry["w1_score"] / 5 + entry["synergy_score"]) / 2
        mean = math.fsum(forecasts) / len(forecasts)
        return whole, 0.8 * whole + 0.2 * mean

    # Exact input decimals, no intermediate rounding even on a three-leg mean.
    whole = (
        Fraction(str(entry["w1_score"])) / 5 + Fraction(str(entry["synergy_score"]))
    ) / 2
    mean = sum(Fraction(str(p)) for p in forecasts) / len(forecasts)
    blend = (4 * whole + mean) / 5
    return float(round(whole, 12)), float(round(blend, 12))


def _member_records(entries, e1, *, previous=None):
    """Reproduce the comparison from ordered members and original forecasts."""
    from .schema import sha256_json

    policy = _MEMBER_PRECISION
    if previous is not None:
        frozen = [c for c in previous if "member_test_v1" in c]
        if not frozen:
            return {}
        policy = _member_policy(frozen)
    records = {}
    groups = {}
    for entry in entries:
        if entry.get("match") or entry["generator"] == "matched_random_control":
            continue
        members = entry["atom_ids"]
        # No fallback to predictions from a different universe or a proxy
        # for an unscored field leg. Never use grades or selection order.
        forecasts = [e1.get(aid, (None, {}))[1].get("p_great") for aid in members]
        if not all(type(p) in (int, float) and 0 <= p <= 1 for p in forecasts):
            continue
        whole, blended = _member_scores(entry, forecasts, policy)
        key = entry["combo_id"]
        records[key] = {
            **({"score_policy": policy} if policy else {}),
            "input_sha256": sha256_json([members, forecasts]),
            "prior": {"score": entry["score"]},
            "whole": {"score": whole},
            "with_e1": {"score": blended},
        }
        groups.setdefault("pair" if len(members) == 2 else "set", []).append(key)
    for group in groups.values():
        for name in ("prior", "whole", "with_e1"):
            ranked = sorted(
                group,
                key=lambda key: (-records[key][name]["score"], key),
            )
            for rank, key in enumerate(ranked, 1):
                records[key][name]["rank"] = rank
    return records


def bind_member_test(entries, e1, *, previous=None):
    """Precommit a sensitivity test, never an ingredient of the draw or display."""
    records = _member_records(entries, e1, previous=previous)
    for entry in entries:
        if entry["combo_id"] in records:
            entry["member_test_v1"] = records[entry["combo_id"]]


def member_commitment(entries, *, e1=None, previous=None):
    """Compare copies with a pre-bind projection, including omissions and ties."""
    from .schema import sha256_json

    if e1 is None:
        records = {
            entry["combo_id"]: entry["member_test_v1"]
            for entry in entries
            if "member_test_v1" in entry
        }
    else:
        records = _member_records(entries, e1, previous=previous)
    return sha256_json(
        [
            [
                e["combo_id"],
                e["atom_ids"],
                e["score"],
                e["w1_score"],
                e["synergy_score"],
                records.get(e["combo_id"]),
            ]
            for e in entries
        ]
    )


def member_test_report(group):
    """Common-pool ordering only. Never infer new grade calls from utility."""
    from .eval_harness import (
        _roc_auc,
        exact_discordant_permutation_test,
        judged_prefixes,
        paired_yield,
    )

    covered = [(c, g) for c, g in group if "member_test_v1" in c]
    n = len(covered)
    report = {"eligible": len(group), "covered": n, "unscored": len(group) - n}
    if not n:
        return report
    policy = _member_policy(c for c, _ in covered)
    report["score_policy"] = policy or "legacy_float"
    great = {c["target_key"] for c, g in covered if g == "great"}
    report["great"] = len(great)
    picks = {}
    rankings = {}
    for name in ("prior", "whole", "with_e1"):

        def forecast(card, method=name):
            return card["member_test_v1"][method]

        ranked = sorted(
            covered, key=lambda r: (-forecast(r[0])["score"], r[0]["target_key"])
        )
        if [forecast(c)["rank"] for c, g in ranked] != list(range(1, n + 1)):
            raise ValueError("inconsistent precommitted comparison ranks")
        rankings[name] = [(c["target_key"], forecast(c)["score"]) for c, _ in ranked]
        gk = [(c, g) for c, g in ranked if g in {"great", "keep"}]
        metrics = {
            "great_rest_auc": _roc_auc(
                [int(g == "great") for _, g in ranked],
                [forecast(c)["score"] for c, _ in ranked],
            ),
            "great_keep_auc": _roc_auc(
                [int(g == "great") for _, g in gk],
                [forecast(c)["score"] for c, _ in gk],
            ),
        }
        if n >= 20:
            chosen = {c["target_key"] for c, _ in ranked[:20]}
            picks[name] = chosen
            hits = len(chosen & great)
            metrics.update(
                top20=dict(Counter(g for _, g in ranked[:20])),
                precision_at_20=hits / 20,
                recall_at_20=hits / len(great) if great else None,
                tied_cutoff=n > 20
                and forecast(ranked[19][0])["score"]
                == forecast(ranked[20][0])["score"],
            )
        metrics["judged_order"] = judged_prefixes(
            [(g, forecast(c)["score"]) for c, g in ranked]
        )
        if n >= 20:
            metrics["top20_great_range"] = metrics["judged_order"]["cutoffs"]["20"][
                "great_cutoff_range"
            ]
        report[name] = metrics
    report["paired_yield"] = paired_yield(
        {c["target_key"]: grade for c, grade in covered}, rankings
    )
    if picks:
        report["whole_vs_with_e1"] = exact_discordant_permutation_test(
            picks["whole"], picks["with_e1"], great
        )
        a, b = report["whole"], report["with_e1"]
        lo_a, hi_a = a["top20_great_range"]
        lo_b, hi_b = b["top20_great_range"]
        report["whole_vs_with_e1"].update(
            cutoff_tie_sensitive=a["tied_cutoff"] or b["tied_cutoff"],
            delta_direction="whole_minus_with_e1",
            whole_minus_with_e1_bounds=[lo_a - hi_b, hi_a - lo_b],
        )
    return report

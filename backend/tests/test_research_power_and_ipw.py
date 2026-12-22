"""Small exhaustive checks and an optional 500-population recovery run."""

import copy
import itertools
import math
import random
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.research_loop import power_and_ipw as stats
from tools.research_loop import wave_integrity as integrity


def cells():
    # Purposefully strong alternative. Each group has a local six-card inversion.
    pool = []
    for t, base in enumerate((0.73, 0.10, 0.40)):
        for i in range(10):
            j = i + 3 if 2 <= i <= 4 else (i - 3 if 5 <= i <= 7 else i)
            pool.append(
                stats.Forecast(
                    f"{t}{i:02d}", base + i / 100, base + j / 100, t == 2, float(j >= 5)
                )
            )
    return pool


def test_exhaustive_distribution_and_swaps():
    pool = cells()[2:8]
    d, matches = stats.contrasts(pool, "auc")
    p = [0.11, 0.31, 0.42, 0.55, 0.77, 0.88]
    mean = reject = 0.0
    for y in itertools.product((False, True), repeat=6):
        probability = math.prod(q if v else 1 - q for q, v in zip(p, y))

        def change(outcomes, pool=pool):
            wins = [i for i, z in enumerate(outcomes) if z]
            losses = [i for i, z in enumerate(outcomes) if not z]
            if not wins or not losses:
                return 0
            return sum(
                int(pool[i].residual > pool[j].residual)
                - int(pool[i].max_e1 > pool[j].max_e1)
                for i in wins
                for j in losses
            ) / (len(wins) * len(losses))

        obs = change(y)
        mean += probability * obs
        result = stats.paired_test(pool, {r.key: z for r, z in zip(pool, y)}, "auc")
        assert (result["change"] or 0) == pytest.approx(obs)
        tail = 0
        for exchanges in itertools.product((False, True), repeat=len(matches)):
            other = list(y)
            for flip, (i, j, _) in zip(exchanges, matches):
                if flip:
                    other[i], other[j] = other[j], other[i]
            tail += abs(change(other)) >= abs(obs)
        assert result["p"] == pytest.approx(tail / (2 ** len(matches)))
        reject += probability * (result["p"] <= 0.25 and obs > 0)
    assert mean == pytest.approx(stats.expected(d, p, "auc"))
    assert stats._exact(matches, p, 0.25, 1000, d) == pytest.approx(reject)


def test_power_and_no_false_certification():
    deck = cells()
    best = stats.plan(deck, "auc", minimum=8)
    assert best["size"] == 29 and best["test"]["power"] >= 0.8
    assert stats.plan(deck[::-1], "auc", minimum=8) == best
    assert stats.plan(deck, "auc", minimum=8, max_size=28)["size"] is None
    assert stats.plan(deck, "great20", minimum=8)["status"] == "no_supported_split"
    assert (
        stats.plan(deck, "auc", minimum=8, budget=0, draws=10)["status"]
        == "indeterminate"
    )
    assert (
        stats.power([replace(r, residual=r.max_e1) for r in deck], "auc")["status"]
        == "target_unattainable"
    )
    simulated = stats.power(deck, "auc", budget=0, draws=2000)
    assert (
        simulated["bounds"][0]
        <= stats.power(deck, "auc")["power"]
        <= simulated["bounds"][1]
    )
    # Twenty baseline-only vs twenty residual-only, independent of tie order.
    top = [
        stats.Forecast(str(i), 0.8 if i < 20 else 0.6, 0.1 if i < 20 else 0.9)
        for i in range(40)
    ]
    result = stats.power(top, "great20")
    assert result["effect"] == pytest.approx(2.0)
    assert result["power"] < 0.8
    with pytest.raises(ValueError):
        stats.paired_test(top, {}, "auc")


def test_atomic_snapshot_and_rejection_mutations():
    report = integrity.self_audit()
    assert report["secondary_links"] == 504 and report["mutations_rejected"] == 12

    def reject(data):
        with pytest.raises(ValueError):
            integrity.audit(data, integrity.commitment(data))

    data = integrity.self_fixture()
    for i in (0, 1, 2):
        bad = copy.deepcopy(data)
        bad["offers"].pop(i)
        reject(bad)
    bad = copy.deepcopy(data)
    bad["market_atoms"][504]["active_game"] = True
    reject(bad)
    bad = copy.deepcopy(data)
    bad["market_atoms"][504]["secondary"] = ["x506"]
    reject(bad)
    bad = copy.deepcopy(data)
    bad["forecasts"][0]["members"].reverse()
    with pytest.raises(ValueError):
        integrity.audit(bad, integrity.commitment(data))
    bad = copy.deepcopy(data)
    bad["market_atoms"][1]["secondary"].append("x504")
    reject(bad)
    bad = copy.deepcopy(data)
    bad["story_membership"][-1]["fold"] = -1
    bad["forecasts"][0]["members"][0] = "m539"
    reject(bad)


def test_known_denominator_and_unsupported_designs():
    pool = cells()
    labels = {r.key: bool(r.chance) for r in pool}
    result = stats.evaluate(pool, labels, lambda *k: 1.0, great_total=15)
    assert result["recall20"]["method"] == "HT"
    for v in result.values():
        assert v["ci95"] == pytest.approx([v["estimate"]] * 2)
    assert stats.evaluate(pool, labels, lambda *k: 1.0)["recall20"]["method"] == "Hajek"
    with pytest.raises(ValueError):
        stats.evaluate(pool, {}, lambda *k: 0.0)
    with pytest.raises(ValueError):
        stats.evaluate(pool, labels, lambda *k: 1.0, great_total=999)
    with pytest.raises(ValueError):
        stats.evaluate(pool, {}, lambda *k: 0.9 if len(k) == 1 else 0.0)


def recovery(reps):
    rng = random.Random(472)
    errors = [[], [], []]
    covered = [0] * 3
    for _ in range(reps):
        pool = [
            stats.Forecast(str(i), rng.random(), rng.random(), i % 7 == 0)
            for i in range(80)
        ]
        truth = {r.key: rng.random() < r.residual for r in pool}
        prop = {r.key: 0.7 + 0.25 * r.max_e1 for r in pool}
        sample = {k: v for k, v in truth.items() if rng.random() < prop[k]}

        def probability(*keys, prop=prop):
            return math.prod(prop[k] for k in keys)

        result = stats.evaluate(
            pool, sample, probability, great_total=sum(truth.values())
        )
        # Independent census, no call to the ranking or weighting helpers.
        full = sorted(pool, key=lambda r: -r.residual)
        ordinary = [r for r in full if not r.control and r.max_e1 < 0.5]
        baseline = sorted(ordinary, key=lambda r: -r.max_e1)

        def hits(items, truth=truth):
            return sum(truth[r.key] for r in items)

        targets = (
            hits(full[:20]) / 20,
            hits(full[:20]) / sum(truth.values()),
            (hits(ordinary[:10]) - hits(baseline[:10])) / 10,
        )
        for j, (name, exact) in enumerate(
            zip(("precision20", "recall20", "ordinary_delta10"), targets)
        ):
            v = result[name]
            errors[j].append(v["estimate"] - exact)
            low, high = v["ci95"]
            covered[j] += low - 1e-12 <= exact <= high + 1e-12
    return [sum(col) / reps for col in errors], covered


def test_weighted_sample_recovery():
    bias, covered = recovery(50)
    assert max(map(abs, bias)) < 0.05
    assert min(covered) >= 47


if __name__ == "__main__":
    for metric in ("auc", "great20"):
        print(metric, stats.plan(cells(), metric, minimum=8))
    print("simulation", stats.power(cells(), "auc", budget=0, draws=10000))
    print(
        "top20",
        stats.power(
            [
                stats.Forecast(str(i), 0.8 if i < 20 else 0.6, 0.1 if i < 20 else 0.9)
                for i in range(40)
            ],
            "great20",
        ),
    )
    bias, covered = recovery(500)
    print("500 populations, mean errors and coverage counts", bias, covered)
    assert max(map(abs, bias)) < 0.01


def test_preregistration_and_frozen_scores():
    snapshot = integrity.self_fixture()
    pool = cells()
    snapshot["forecasts"] = [
        {
            **vars(r),
            "members": [f"m{504 + i}"],
            "display_hash": integrity.sha256_json(["fixture", i]),
        }
        for i, r in enumerate(pool)
    ]
    pair = copy.deepcopy(snapshot)
    pair["forecasts"][0]["members"].append("m534")
    pair["forecasts"][0]["display_hash"] = integrity.sha256_json(["fixture", "pair"])
    assert stats.preregister(pair, "auc", minimum=8)[1]["size"] == 29
    pair["market_atoms"][534]["secondary"] = ["x504"]
    with pytest.raises(ValueError):
        stats.preregister(pair, "auc", minimum=8)
    missing = copy.deepcopy(snapshot)
    missing["market_atoms"][504]["identities"].append(
        integrity.sha256_json(["venue", ["synthetic", "old"]])
    )
    missing["offers"].append(
        {"offer": "extra", "version": "w7", "stories": ["legacy4"], "answered": False}
    )
    with pytest.raises(ValueError):
        stats.preregister(missing, "auc", minimum=8)
    pin, planned = stats.preregister(snapshot, "auc", minimum=8)
    assert planned["basis"] == "exact"
    labels = {r.key: bool(r.chance) for r in pool[:-1]}
    snapshot["forecasts"].reverse()
    assert stats.postscore(snapshot, "auc", pin, labels, minimum=8)["change"] > 0
    with pytest.raises(ValueError):
        stats.postscore(snapshot, "auc", pin, {**labels, pool[-1].key: True}, minimum=8)
    with pytest.raises(ValueError):
        stats.preregister(snapshot, "great20", minimum=8)
    snapshot["forecasts"][0]["display_hash"] = "0" * 64
    with pytest.raises(ValueError):
        stats.postscore(snapshot, "auc", pin, labels, minimum=8)


def test_dependent_design_with_zero_joint_support():
    deck = cells()
    # Two mutually exclusive samples. Include all top-card targets in the population.
    halves = [{r.key: bool(r.chance) for r in deck[j::2]} for j in range(2)]

    def probability(*keys):
        return sum(set(keys) <= part.keys() for part in halves) / 2

    results = [stats.evaluate(deck, y, probability, great_total=15) for y in halves]
    full = stats.evaluate(deck, halves[0] | halves[1], lambda *keys: 1, great_total=15)
    for metric in full:
        assert sum(r[metric]["estimate"] for r in results) / 2 == pytest.approx(
            full[metric]["estimate"]
        )


def test_full_deck_and_matched_contrast_can_disagree():
    pool = []
    uncertain = 11011 / 14395
    for t in range(3):
        for i in range(8):
            j = 7 - i if t == 1 and i in (0, 7) else i
            chance = float((i < 5, i in (0, 1, 2, 6), i < 3)[t])
            if t == 2 and i == 3:
                chance = uncertain
            pool.append(
                stats.Forecast(
                    f"{t}{i}",
                    (0.8, 0.6, 0.2)[t] + i / 100,
                    (0.2, 0.6, 0.8)[t] + ((j + 4) % 8) / 100,
                    t == 1,
                    chance,
                )
            )
    exact = stats.power(pool, "auc")
    assert exact["power"] == pytest.approx(uncertain)
    assert stats.plan(pool, "auc", minimum=8)["size"] is None
    simulated = stats.power(pool, "auc", budget=0, draws=3000)
    assert simulated["bounds"][0] <= uncertain <= simulated["bounds"][1]
    for state, expected in ((False, -1 / 144), (True, 19 / 143)):
        outcomes = {r.key: bool(r.chance) for r in pool}
        outcomes["23"] = state
        test = stats.paired_test(pool, outcomes, "auc")
        assert test["p"] < 0.01 and test["matched_direction"] == 1
        assert test["change"] == pytest.approx(expected)
        assert test["positive_both"] is state


def test_same_fold_link_inside_pair():
    data = integrity.self_fixture()
    data["forecasts"][0]["members"][1] = "m534"
    integrity.audit(data, integrity.commitment(data))
    data["market_atoms"][534]["secondary"] = ["x504"]
    with pytest.raises(ValueError):
        integrity.audit(data, integrity.commitment(data))


def test_missing_venue_identity_before_pin():
    data = integrity.self_fixture()
    venue = integrity.sha256_json(["venue", ["synthetic", "old"]])
    data["market_atoms"][504]["identities"].append(venue)
    data["offers"].append(
        {"offer": "prior", "version": "w7", "answered": False, "stories": ["legacy4"]}
    )
    data["story_membership"].append(
        {"identity_digest": venue, "story": "legacy4", "fold": 4, "sealed": False}
    )
    with pytest.raises(ValueError):
        integrity.audit(data, integrity.commitment(data))
    data["story_membership"].pop()
    with pytest.raises(ValueError):
        integrity.audit(data, integrity.commitment(data))

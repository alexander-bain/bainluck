"""Synthetic forward folds and the two public, outcome-free replay tapes."""

import json
import math
import random
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from app.utils import learned_blend as lb
from app.utils.aggregation import (
    compute_aggregate_probability,
    compute_aggregate_probability_shadow,
    make_price_read,
)

START = datetime(2019, 1, 1, tzinfo=UTC)


def quote(k, p, t, age, books):
    observed = t - timedelta(seconds=age)
    entry = {
        "value": p,
        "updated_at": observed.isoformat(),
        "price_read": make_price_read(p, observed),
    }
    return lb.Quote(k, p, observed, t, books, entry=entry)


def regimes(n=300, seed=472):
    rng = random.Random(seed)
    for kind in ("fast_live", "sharp_books", "thin", "correlated"):
        for i in range(n):
            t = START + timedelta(days=i)
            z = rng.uniform(-1, 1)
            live = kind == "fast_live"
            # Compressed estimates, with independent venue errors except for
            # the correlated-book control. Only one sportsbook consensus.
            common = rng.gauss(0, 0.05)
            book = 0.5 + (0.20 * z if kind == "sharp_books" else 0.025 * z) + common
            venue = 0.5 + (0.19 * z if live else 0.075 * z)
            estimates = [book, venue + rng.gauss(0, 0.045), venue + rng.gauss(0, 0.045)]
            if kind == "correlated":
                estimates = [0.5 + common] * 3
            if kind == "thin":
                estimates = [0.5 + rng.uniform(-0.12, 0.12) for _ in range(3)]
            q = tuple(
                quote(k, round(p, 5), t, age, books)
                for k, p, age, books in zip(
                    ("betting", "kalshi", "polymarket"),
                    estimates,
                    (1100 if live else 25, 8, 5),
                    (1 if kind == "thin" else 9, 1, 1),
                    strict=True,
                )
            )
            lead = (
                1
                if live
                else 12
                if kind == "sharp_books"
                else 72
                if kind == "thin"
                else 210
            )
            s = lb.Snapshot(
                f"{kind}{i}",
                f"{kind}{i // 2}",
                "sport",
                t,
                t + timedelta(hours=lead),
                live,
                q,
                lb.BASIS,
                t - timedelta(hours=1) if live else None,
                "espn" if live else None,
            )
            y = int(rng.random() < 1 / (1 + math.exp(-4.5 * z)))
            yield lb.Settled(s, s.scheduled_result, y)


def boundary(day):
    return START + timedelta(days=day)


def test_walk_and_live_prior():
    rows = list(regimes(440))
    study, tests = lb.walk_forward(
        rows, [(boundary(200), boundary(360), boundary(440))]
    )[0]
    assert len(tests) == 320
    for v in study.validation.values():
        if v["pass"]:
            assert all(bounds[1] < 0 for bounds in v["intervals"].values())
    assert {c[0] for c in study.passed} >= {"in_play", "6–24h"}
    assert not {"1–7d", "7–30d"} & {c[0] for c in study.passed}
    assert all(o["eligible"] or o["heuristic"] == o["shadow"] for o, y in tests)
    a = rows[380].snapshot
    x = lb._features(a)[3]
    assert x["source", "betting"] == pytest.approx(
        lb._logit(a.quotes[0].probability) / 3
    )
    reverse = replace(a, quotes=a.quotes[::-1])
    assert compute_aggregate_probability_shadow(a, study=study) == study.shadow(reverse)
    assert study.shadow(a)["eligible"]
    assert not study.shadow(replace(a, category="unknown"))["eligible"]
    with pytest.raises(ValueError):
        study.shadow(replace(a, cluster=rows[0].snapshot.cluster))
    with pytest.raises(ValueError):
        study.shadow(replace(a, as_of=boundary(359)))
    # Test labels cannot affect training or the validation licence.
    flip = [
        replace(r, won=1 - r.won) if r.snapshot.as_of >= boundary(360) else r
        for r in rows
    ]
    again = lb.walk_forward(
        flip[::-1], [(boundary(200), boundary(360), boundary(440))]
    )[0]
    assert study == again[0] and [p for p, y in tests] == [p for p, y in again[1]]


def test_thin_and_clustered_cells_cannot_pass():
    rows = [(str(i), {"a": -0.02, "b": -0.03}) for i in range(49)]
    assert not lb._gate(rows * 10)["pass"]
    assert not lb._gate(rows + [("extra", {"a": -0.02, "b": 1.0})])["pass"]
    assert lb._gate(rows + [("extra", rows[0][1])])["pass"]
    r = list(regimes(15))
    study = lb.fit_shadow(iter(r), fit_until=boundary(6), validate_until=boundary(30))
    assert study.validation and not study.passed
    assert not study.shadow(
        replace(r[0].snapshot, as_of=boundary(32), event="fresh", cluster="new")
    )["eligible"]


@pytest.mark.parametrize(
    "change",
    [
        "future",
        "receipt",
        "inverted",
        "reconstruction",
        "naive",
        "duplicate",
        "truth",
        "settlement",
        "unstamped",
        "wrong_basis",
        "unavailable",
    ],
)
def test_refuse_time_and_truth_mutants(change):
    row = next(regimes())
    s = row.snapshot
    a, *rest = s.quotes
    if change == "future":
        a = replace(a, observed_at=boundary(1), recorded_at=boundary(1))
    elif change == "receipt":
        a = replace(a, recorded_at=boundary(1))
    elif change == "inverted":
        a = replace(a, recorded_at=boundary(-1))
    elif change == "reconstruction":
        a = replace(a, reconstructed_at=boundary(1))
    elif change == "naive":
        a = replace(a, observed_at=START.replace(tzinfo=None))
    elif change == "duplicate":
        rest.append(a)
    elif change == "truth":
        a = replace(a, source="final_result")
    elif change == "settlement":
        row = replace(row, settled_at=START)
    elif change == "unstamped":
        a = replace(a, recorded_at=None)
    elif change == "wrong_basis":
        s = replace(s, price_basis="closing")
    else:
        row = replace(row, settled_at=boundary(2))
    with pytest.raises(ValueError):
        lb.fit_shadow(
            [replace(row, snapshot=replace(s, quotes=(a, *rest)))],
            fit_until=boundary(1),
            validate_until=boundary(2),
        )


def test_horizon_floor_basis_and_boundaries():
    sample = [
        lb.Reading(
            str(i), START, START + timedelta(hours=h), 0.6, i % 2, live, "opening"
        )
        for i, (h, live) in enumerate(
            [(720, False), (168, False), (24, False), (6, False), (5, False), (1, True)]
        )
    ]

    def summary(d):
        return lb.by_horizon(d, price_basis="opening")["by_horizon"]["cells"]

    cells = summary(sample)
    assert all(
        c["n"] == 1 and c["status"] == "withheld_low_n" and c["brier"] is None
        for c in cells.values()
    )
    fifty = [replace(sample[0], event=f"e{i}", won=i % 2) for i in range(50)]
    assert summary(fifty[:-1])["30d+"]["avg_prob"] is None
    assert summary(fifty)["30d+"]["brier"] == pytest.approx(0.26)
    for mutant in (
        sample[0],
        replace(sample[0], price_basis="current"),
        replace(sample[5], settled_at=START),
        replace(sample[2], settled_at=boundary(-1)),
    ):
        with pytest.raises(ValueError):
            summary([*sample, mutant])


def historical():
    # Outcome-free tapes lack producer price bindings and proven kickoff.
    count = 0
    for path in sorted((Path(__file__).parent / "fixtures").glob("blend_tape_*.json")):
        seen = {}
        for source, stamp, p in sorted(
            json.loads(path.read_text())["readings"], key=lambda r: r[1]
        ):
            t = datetime.fromisoformat(stamp)
            seen[source] = lb.Quote(source, p, t, t, 0)
            if len(seen) < 2:
                continue
            s = lb.Snapshot(
                "fixture",
                "fixture",
                "sport",
                t,
                t,
                True,
                tuple(seen.values()),
                lb.BASIS,
            )
            empty = lb.fit_shadow([], fit_until=boundary(1), validate_until=boundary(2))
            with pytest.raises(ValueError, match="missing stored price"):
                empty.shadow(s)
            count += 1
    return count


def test_history_cannot_supply_promotion_evidence():
    assert historical() > 800


def test_block_crossing_fit_boundary_and_invalid_expand():
    rows = list(regimes(8))[:8]
    # One cluster has a training member on day 2 and a validation member on day 3.
    a = lb.fit_shadow(rows, fit_until=boundary(3), validate_until=boundary(9))
    assert sum(c["events"] for c in a.validation.values()) == 4
    with pytest.raises(ValueError):
        lb.walk_forward(
            rows,
            [
                (boundary(3), boundary(5), boundary(6)),
                (boundary(2), boundary(6), boundary(7)),
            ],
        )
    with pytest.raises(ValueError):
        lb.walk_forward([*rows, rows[-1]], [])
    # A result learned after the validation cutoff must not enter training.
    late = replace(rows[0], settled_at=boundary(12))
    assert not lb.walk_forward([late], [(boundary(2), boundary(5), boundary(7))])[0][
        0
    ].events


@pytest.mark.parametrize("support", [0, 1, 3, 12])
def test_ties_never_grant_a_licence(support):
    rows = []
    for i in range(110):
        t = boundary(i)
        p = (0.55 if i % 2 else 0.45) if i < 60 + support else 0.50
        s = lb.Snapshot(
            str(i),
            str(i),
            "sport",
            t,
            t + timedelta(hours=2),
            False,
            (quote("kalshi", p, t, 20, 1), quote("polymarket", p, t, 10, 1)),
            lb.BASIS,
        )
        rows.append(lb.Settled(s, s.scheduled_result, i % 2))
    study = lb.fit_shadow(rows, fit_until=boundary(60), validate_until=boundary(111))
    assert bool(study.passed) == (support == 12)


@pytest.mark.parametrize("ages", [(20, 10), (10, 20), (20, 20), (10, 10)])
def test_live_replays_actual_admission(ages):
    from types import SimpleNamespace

    s = next(regimes()).snapshot
    q = (
        quote("kalshi", 0.45, START, ages[0], 1),
        quote("polymarket", 0.55, START, ages[1], 1),
    )
    s = replace(s, commence_time=START - timedelta(seconds=15), quotes=q)
    baseline = compute_aggregate_probability(
        SimpleNamespace(
            status="live",
            commence_time=s.commence_time,
            commence_time_source="espn",
            win_probability_sources={r.source: r.entry for r in q},
            espn_win_prob_home=None,
        )
    )
    if max(ages) == min(ages) == 20:
        assert baseline is None
        with pytest.raises(ValueError, match="no admissible"):
            lb._features(s)
    else:
        assert lb._features(s)[1] == baseline
    for mutant in (
        replace(s, commence_time=None),
        replace(s, commence_time_source=None),
        replace(s, quotes=(replace(q[0], entry=q[1].entry), q[1])),
    ):
        with pytest.raises(ValueError):
            lb._features(mutant)

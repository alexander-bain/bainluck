"""Public additive game readouts. Synthetic rows only."""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from app.tasks import calibration_paired_publication as publisher
from app.utils import settled_calibration as settled
from app.utils.calibration_coverage_consumer import attach_coverage_census

NOW = datetime(2019, 5, 1, tzinfo=UTC)
DAY = timedelta(days=1)


def row(i, *, age=5, hours=5, rev=1, keys=("betting", "espn")):
    end = NOW - age * DAY
    at = end - timedelta(hours=hours)
    stamp = at.isoformat()
    return {
        "event_id": i,
        "sport": "sport",
        "rev": rev,
        "event_status": "scheduled",
        "home_score": 2,
        "away_score": 1,
        "recorded_at": at,
        "settled_at": end,
        "start": end - timedelta(hours=2),
        "blend_probability": 0.6,
        "sources": {k: {"value": 0.6, "updated_at": stamp} for k in keys},
        "source_clocks": dict.fromkeys(keys, stamp),
    }


def test_four_horizons_floor_after_pooling_last_day_and_one_matched_event():
    rows = [
        row(i, hours=h, rev=j)
        for i in range(50)
        for j, h in enumerate((720, 168, 24, 5 if i < 25 else 16), start=1)
    ]
    for r in rows:
        if r["rev"] == 4:
            r["blend_probability"] = 0.9
    out = settled.summarize(rows, NOW)
    assert settled.summarize(rows[::-1], NOW) == out
    cells = out["by_horizon"]["cells"]
    assert [c["n"] for c in cells.values()] == [50] * 4
    assert cells["<24h"]["avg_prob"] == pytest.approx(0.9)
    scores = out["blended_vs_sources"]
    assert set(scores["sources"]) == set(settled.SOURCES)
    assert scores["sources"]["betting"]["n"] == 50
    assert scores["sources"]["betting"]["brier"]["delta"] == pytest.approx(-0.15)
    assert scores["sources"]["kalshi"]["status"] == "withheld_low_n"
    assert scores["shadow"]["n"] == 0
    assert "recorded_at" in scores["clock"]
    json.dumps(out, allow_nan=False)


@pytest.mark.parametrize(
    "defect",
    [
        "equal",
        "after",
        "started",
        "future_truth",
        "truth_in_bag",
        "late_source",
        "bad_stamp",
        "broken_read",
        "bad_probability",
        "live",
        "tie",
        "missing_clock",
        "null",
        "mismatch",
    ],
)
def test_refuse_bad_last_price_without_backfilling_its_source_score(defect):
    bad = row(1, rev=2)
    entry = bad["sources"]["espn"]
    if defect == "equal":
        bad["recorded_at"] = bad["settled_at"]
    elif defect == "after":
        bad["recorded_at"] = bad["settled_at"] + DAY
    elif defect == "started":
        bad["recorded_at"] = bad["start"]
    elif defect == "future_truth":
        bad["settled_at"] = NOW + DAY
    elif defect == "truth_in_bag":
        bad["sources"]["final_result"] = 1
    elif defect == "late_source":
        entry["updated_at"] = bad["source_clocks"]["espn"] = NOW.isoformat()
    elif defect == "bad_stamp":
        entry["updated_at"] = "bad"
    elif defect == "broken_read":
        entry["price_read"] = {"value": 0.7, "observed_at": entry["updated_at"]}
    elif defect == "bad_probability":
        entry["value"] = float("nan")
    elif defect == "live":
        bad["event_status"] = "live"
    elif defect == "tie":
        bad["away_score"] = 2
    elif defect == "missing_clock":
        bad["source_clocks"].pop("espn")
    elif defect == "null":
        bad["blend_probability"] = None
    elif defect == "mismatch":
        bad["source_clocks"]["espn"] = (bad["recorded_at"] - DAY).isoformat()
    out = settled.summarize([row(1, hours=30), bad], NOW)
    assert out["by_horizon"]["refused_revisions"] == 1
    assert sum(c["n"] for c in out["by_horizon"]["cells"].values()) == 1
    assert out["blended_vs_sources"]["sources"]["espn"]["n"] == 0


def test_source_subsets_and_floor_are_independent():
    rows = [row(i, keys=settled.SOURCES if i else ("betting",)) for i in range(50)]
    out = settled.summarize(rows, NOW)
    sources = out["blended_vs_sources"]["sources"]
    assert sources["betting"]["brier"]["delta"] == 0
    for name in ("espn", "stat_model", "polymarket", "kalshi"):
        assert sources[name]["n"] == 49
        assert sources[name]["status"] == "withheld_low_n"
        assert set(sources[name]["log_loss"].values()) == {None}
    cell = settled.summarize(rows[1:], NOW)["by_horizon"]["cells"]["<24h"]
    assert cell["n"] == 49 and cell["status"] == "withheld_low_n"
    assert (
        cell["brier"] is cell["log_loss"] is cell["actual"] is cell["avg_prob"] is None
    )


def test_real_forward_gate_needs_distinct_validation_and_exact_replay():
    train, valid, test = [
        [row(i + age * 100, age=age) for i in range(60)] for age in (75, 45, 15)
    ]

    def shadow(rows):
        return settled.summarize(rows, NOW)["blended_vs_sources"]["shadow"]

    assert shadow(train + test)["n"] == 0
    reported = shadow(train + valid + test)
    assert reported["n"] == 60 and reported["brier"]["delta"] < 0
    for r in test:
        r["home_score"] = 0
    # A flip after the cutoff reverses the sign. A fit seeing test labels fails.
    assert shadow(train + valid + test)["brier"]["delta"] > 0
    for r in valid:
        r["blend_probability"] = 0.77
    assert shadow(train + valid + test)["n"] == 0


@pytest.mark.asyncio
async def test_publisher_and_serve_boundaries_preserve_legacy_cache(monkeypatch):
    async def collect(*args):
        return [], publisher.admit_events([]), [], []

    async def read(*args):
        return settled.summarize([row(1)], NOW)

    stamp = NOW.isoformat()
    monkeypatch.setattr(publisher, "_collect", collect)
    monkeypatch.setattr(publisher, "_settled_fields", read)
    block = await publisher.build_paired_accuracy(generated_at=stamp, as_of=NOW)
    payload = {"generated_at": stamp, "paired_accuracy": block}
    original = deepcopy(payload)
    served = attach_coverage_census(payload, published=None, cursor=None)
    assert served["blended_vs_sources"]["sources"]["betting"]["n"] == 1
    assert "settled_readout" not in served["paired_accuracy"]
    assert payload == original
    stale = attach_coverage_census(
        {**payload, "generated_at": "other"}, published=None, cursor=None
    )
    assert (
        "by_horizon" not in stale and "settled_readout" not in stale["paired_accuracy"]
    )
    assert attach_coverage_census(served, published=None, cursor=None) is served


@pytest.mark.asyncio
async def test_optional_failure_cannot_block_publication(monkeypatch):
    calls = []

    async def fail(*args):
        calls.append(1)
        raise RuntimeError("statement timeout")

    monkeypatch.setattr(publisher, "_settled_fields", fail)
    prior = {"published_with_generated_at": NOW.isoformat(), "status": "available"}
    for budget in (0, 4):
        result = await publisher._with_settled_fields(prior, NOW, budget)
        assert result["status"] == "available"
        assert result["settled_readout"]["by_horizon"] == {"status": "unavailable"}
    assert len(calls) == 1

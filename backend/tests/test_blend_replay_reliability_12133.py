"""#12133 / #12108 — the combined probability graded beside each source, with a
reliability floor and a scoring-time lookahead refusal.

Every export here goes through the real `build_export` and `score_export`, so
the blend is the real `compute_aggregate_probability_tiered` replay. Fixed,
far-from-today clocks only (gotcha #44).
"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
from datetime import timedelta

import pytest

from app.utils.probability_publication import build_publication
from scripts.evals import blend_replay_reliability as rel
from scripts.evals.blend_replay_export import build_export
from scripts.evals.blend_scorer import score_export
from tests.test_blend_replay_12108 import STAMP, SWITCH, packet


def _event(
    event_id: int, outcome: int, sources: dict, *, after_start: list | None = None
):
    """One settled game with one recorded publication before every horizon.

    ``after_start`` adds publications recorded AFTER the game started, carrying
    whatever they carry (the result, a moved price). A zero-lookahead replay
    must not be able to see them.
    """
    pkt = packet(event_id=event_id, cluster=f"c-{event_id}")
    start = SWITCH + timedelta(days=2, minutes=event_id)
    pkt["event"]["start"] = start.isoformat()
    pkt["event"]["outcome"] = outcome
    publications = []
    for rev, (bag, recorded_at) in enumerate(
        [(sources, SWITCH + timedelta(minutes=event_id))]
        + [(b, start + timedelta(hours=3)) for b in (after_start or [])],
        start=1,
    ):
        pub = build_publication(
            event_id=event_id,
            sources=bag,
            rev=rev,
            status="scheduled",
            espn_win_prob_home=None,
            opening_home_probability=None,
            observations=[
                {
                    "source": "betting",
                    "value": bag["betting"]["value"],
                    "returned_sources": bag,
                    "removed": False,
                    "rev": rev,
                    "stamped_at": recorded_at.isoformat(),
                    "prior_txn_row_write": False,
                }
            ],
            queued_frame=None,
        )
        pub["recorded_at"] = recorded_at.isoformat()
        publications.append(pub)
    pkt["publications"] = publications
    # The snapshots a reconstruction reads, confirmed through the start, carry
    # exactly the recorded bag: the scorer's served-vs-reconstructed agreement
    # passes, so a clean world is a clean upstream, not a FAIL we ignore.
    pkt["odds_snapshots"] = [
        {
            "id": event_id * 10 + i,
            "bookmaker": f"book-{i}",
            "captured_at": STAMP,
            "valid_until": start.isoformat(),
            "home_win_probability": sources["betting"]["value"],
        }
        for i in range(1, 4)
    ]
    pkt["win_prob_snapshots"] = [
        {
            "id": event_id * 10 + 9,
            "source": name,
            "captured_at": STAMP,
            "valid_until": start.isoformat(),
            "home_win_probability": entry["value"],
        }
        for name, entry in sources.items()
        if name not in {"betting", "betting_book_count"} and isinstance(entry, dict)
    ]
    return pkt


def _bag(betting: float, kalshi: float | None = None) -> dict:
    bag = {"betting": {"value": betting, "updated_at": STAMP}, "betting_book_count": 3}
    if kalshi is not None:
        bag["kalshi"] = {"value": kalshi, "updated_at": STAMP}
    return bag


def _world(n: int, home_wins: int, *, kalshi_every: int = 1, first_id: int = 1000):
    """``n`` games priced ~63% home; exactly ``home_wins`` of them won at home."""
    return [
        _event(
            first_id + i,
            1 if i < home_wins else 0,
            _bag(0.62, 0.64 if i % kalshi_every == 0 else None),
        )
        for i in range(n)
    ]


def _score(packets):
    export = build_export(packets, SWITCH)
    receipt = score_export(export, replicates=100, seed=7)
    return export, receipt


def _entry(report, source, horizon="start", kind="served"):
    return next(
        e
        for e in report["blend_vs_sources"]["per_source_matched"]
        if e["league"] == "all"
        and e["source"] == source
        and e["horizon"] == horizon
        and e["kind"] == kind
        and e["split"] == "held_out"
    )


def _reportable(block):
    return [b for b in block["buckets"] if b["status"] == "REPORTABLE"]


# ── planted miscalibration ──────────────────────────────────────────────────


def test_planted_miscalibration_is_visible_through_the_floor_and_control_is_not():
    # PLANTED: priced ~63%, home won 30%. CONTROL: priced ~63%, home won 63%.
    planted = rel.reliability_report(*_score(_world(100, 30)))
    control = rel.reliability_report(*_score(_world(100, 63, first_id=5000)))
    assert planted["result"] == control["result"] == "REPORTED"

    for report, expected_gap in ((planted, 0.33), (control, 0.0)):
        for source, block_key in (("betting", "blend"), ("betting", "source_metrics")):
            (band,) = _reportable(_entry(report, source)[block_key])
            assert band["n"] == 100
            assert band["avg_prob"] - band["actual"] == pytest.approx(
                expected_gap, abs=0.02
            )
    assert (
        _entry(planted, "betting")["blend"]["brier"]
        > _entry(control, "betting")["blend"]["brier"]
    )


# ── missing-source resilience ───────────────────────────────────────────────


def test_missing_source_shrinks_only_its_own_matched_set():
    # Kalshi on every third game: 34 of 100.
    report = rel.reliability_report(*_score(_world(100, 63, kalshi_every=3)))
    betting, kalshi = _entry(report, "betting"), _entry(report, "kalshi")
    assert betting["n_games"] == 100
    assert kalshi["n_games"] == 34
    # Both directions (gotcha #43): the thin source is floored, the full one is not.
    assert kalshi["verdict"] == "UNDERPOWERED"
    assert _reportable(kalshi["blend"]) == []
    assert betting["verdict"] != "UNDERPOWERED"
    assert len(_reportable(betting["blend"])) == 1


def test_a_world_without_the_second_source_still_reports():
    report = rel.reliability_report(*_score(_world(60, 38, kalshi_every=10**6)))
    sources = {e["source"] for e in report["blend_vs_sources"]["per_source_matched"]}
    assert "betting" in sources
    assert report["result"] == "REPORTED"


# ── zero lookahead ──────────────────────────────────────────────────────────


def test_publications_after_start_change_nothing():
    clean = [_event(i, i % 2, _bag(0.55, 0.57)) for i in range(1, 61)]
    with_future = [
        _event(
            i,
            i % 2,
            _bag(0.55, 0.57),
            after_start=[
                {
                    "betting": {"value": 0.99 if i % 2 else 0.01, "updated_at": STAMP},
                    "final_result": {"value": float(i % 2), "updated_at": STAMP},
                }
            ],
        )
        for i in range(1, 61)
    ]
    a, b = rel.reliability_report(*_score(clean)), rel.reliability_report(
        *_score(with_future)
    )
    assert a["lookahead"]["result"] == b["lookahead"]["result"] == "CLEAN"
    assert a["blend_vs_sources"] == b["blend_vs_sources"]


@pytest.mark.parametrize(
    ("plant", "reason"),
    [
        (
            lambda r: r["sources"]["betting"].update(updated_at=r["start"]),
            "reading_after_horizon",
        ),
        (
            lambda r: r["sources"].update(
                final_result={"value": 1.0, "updated_at": STAMP}
            ),
            "outcome_truth_in_bag",
        ),
        (
            lambda r: r.update(recorded_at=(SWITCH + timedelta(days=30)).isoformat()),
            "recorded_at_after_horizon",
        ),
        (
            lambda r: r["source_clocks"].update(
                kalshi=(SWITCH + timedelta(days=30)).isoformat()
            ),
            "source_clock_after_horizon",
        ),
    ],
)
def test_one_planted_leak_refuses_the_whole_report(plant, reason):
    export, receipt = _score(_world(60, 38))
    leaked = copy.deepcopy(export)
    served = next(
        r
        for r in leaked["rows"]
        if r["kind"] == "served" and r["horizon"] == "t_minus_1h"
    )
    # Rows of one game share their bag objects; plant into this row alone.
    served["sources"] = copy.deepcopy(served["sources"])
    served["source_clocks"] = copy.deepcopy(served["source_clocks"])
    plant(served)
    report = rel.reliability_report(leaked, receipt)
    assert report["result"] == "REFUSED_LEAK"
    assert report["lookahead"]["violating_rows"] == 1
    assert reason in report["lookahead"]["by_reason"]
    assert "blend_vs_sources" not in report
    # The untouched export stays clean: the audit flags the plant, not the world.
    assert rel.audit_lookahead(export)["result"] == "CLEAN"


PASSING_RECEIPT = {
    "result": "BASELINE_REPLAY_ONLY",
    "reconstruction_agreement": {"result": "PASS"},
    "blend_vs_sources": {},
}


def test_empty_export_is_refused_not_reported_clean():
    report = rel.reliability_report({"rows": []}, PASSING_RECEIPT)
    assert report["result"] == "REFUSED_EMPTY"


# ── floor and verdict units ─────────────────────────────────────────────────


def test_floor_keeps_counts_drops_rates_below_fifty_and_never_mutates():
    raw = [
        {"bucket_idx": 6, "n": 49, "winners": 30, "actual": 30 / 49, "avg_prob": 0.63},
        {"bucket_idx": 7, "n": 50, "winners": 36, "actual": 0.72, "avg_prob": 0.74},
    ]
    before = copy.deepcopy(raw)
    thin, thick = rel.floor_buckets(raw)
    assert raw == before
    assert (thin["status"], thin["n"], thin["winners"]) == ("UNDERPOWERED", 49, 30)
    assert thin["actual"] is None and thin["avg_prob"] is None
    assert (thick["status"], thick["actual"]) == ("REPORTABLE", 0.72)
    assert rel.MIN_RELIABILITY_BIN_N == 50


@pytest.mark.parametrize(
    ("n", "bounds", "verdict"),
    [
        (49, [-0.2, -0.1], "UNDERPOWERED"),
        (50, [-0.2, -0.1], "BLEND_BETTER"),
        (50, [0.1, 0.2], "SOURCE_BETTER"),
        (50, [-0.1, 0.1], "CANNOT_TELL"),
        (50, None, "CANNOT_TELL"),
    ],
)
def test_comparison_verdict_reads_the_paired_log_loss_interval(n, bounds, verdict):
    entry = {"n_games": n, "interval95": {"bounds": bounds and {"log_loss": bounds}}}
    assert rel.comparison_verdict(entry) == verdict


def test_report_states_its_price_basis_and_is_not_the_coalesce_population():
    report = rel.reliability_report(*_score(_world(60, 38)))
    basis = report["price_basis"]
    assert "compute_aggregate_probability_tiered" in basis["blend"]
    assert (
        "COALESCE(calibration_probability, opening_probability)"
        in basis["not_this_population"]
    )
    assert report["activation"] == "NONE"


# ── CLI ─────────────────────────────────────────────────────────────────────


def _write(tmp_path, export, receipt_override=None):
    export_raw = json.dumps(export, sort_keys=True).encode()
    export_path = tmp_path / "export.json"
    export_path.write_bytes(export_raw)
    digest = hashlib.sha256(export_raw).hexdigest()
    receipt = {"input_sha256": digest, **score_export(export, replicates=100, seed=7)}
    receipt.update(receipt_override or {})
    receipt_path = tmp_path / "receipt.json"
    receipt_path.write_text(json.dumps(receipt))
    return export_path, digest, receipt_path


def _argv(export_path, digest, receipt_path, out):
    return [
        "blend_replay_reliability",
        "--export",
        str(export_path),
        "--export-sha256",
        digest,
        "--receipt",
        str(receipt_path),
        "--output",
        str(out),
    ]


def test_cli_writes_an_immutable_receipt(tmp_path, monkeypatch, capsys):
    export, _ = _score(_world(60, 38))
    export_path, digest, receipt_path = _write(tmp_path, export)
    out = tmp_path / "reliability.json"
    monkeypatch.setattr(sys, "argv", _argv(export_path, digest, receipt_path, out))
    assert rel.main() == 0
    written = json.loads(out.read_text())
    assert written["export_sha256"] == digest
    assert written["result"] == "REPORTED"
    with pytest.raises(FileExistsError):
        rel.main()


@pytest.mark.parametrize("bad", ["export_digest", "receipt_digest"])
def test_cli_refuses_a_receipt_or_export_it_cannot_tie_together(
    tmp_path, monkeypatch, bad
):
    export, _ = _score(_world(60, 38))
    override = {"input_sha256": "0" * 64} if bad == "receipt_digest" else None
    export_path, digest, receipt_path = _write(tmp_path, export, override)
    if bad == "export_digest":
        digest = "f" * 64
    out = tmp_path / "reliability.json"
    monkeypatch.setattr(sys, "argv", _argv(export_path, digest, receipt_path, out))
    with pytest.raises(SystemExit):
        rel.main()
    assert not out.exists()


# ── upstream failures refuse (review of #16338 at 71ffdd7a4d) ──────────────


def test_a_clean_world_passes_both_upstream_stages():
    """The fixture itself: a clean world is a clean upstream, never a FAIL."""
    export, receipt = _score(_world(60, 38))
    assert export["result"] == "EXPORTED_NOT_VALIDATED" and not export["failures"]
    assert receipt["result"] == "BASELINE_REPLAY_ONLY"
    assert receipt["reconstruction_agreement"]["result"] == "PASS"
    report = rel.reliability_report(export, receipt)
    assert report["result"] == "REPORTED"
    assert report["blend_vs_sources"]["per_source_matched"]


def test_an_unknown_outcome_fails_the_export_and_refuses_every_comparison():
    packets = _world(51, 30)
    packets[0]["event"]["outcome"] = None  # as test_blend_replay_12108's case
    export, receipt = _score(packets)
    assert export["result"] == "FAIL" and receipt["result"] == "FAIL"
    report = rel.reliability_report(export, receipt)
    assert report["result"] == "REFUSED_UPSTREAM_EXPORT_FAIL"
    assert "blend_vs_sources" not in report and "verdict_counts" not in report


def test_zero_reconstruction_agreements_refuse_every_comparison():
    packets = _world(51, 30)
    for pkt in packets:  # snapshots that expired long before any horizon
        for row in pkt["odds_snapshots"] + pkt["win_prob_snapshots"]:
            row["valid_until"] = STAMP
    export, receipt = _score(packets)
    assert not export["failures"]
    assert receipt["reconstruction_agreement"]["k"] == 0
    assert receipt["result"] == "FAIL"
    report = rel.reliability_report(export, receipt)
    assert report["result"] == "REFUSED_UPSTREAM_SCORER_FAIL"
    assert "blend_vs_sources" not in report


@pytest.mark.parametrize(
    ("override", "result"),
    [
        ({"result": "UNKNOWN"}, "REFUSED_UPSTREAM_SCORER_UNKNOWN"),
        ({"result": None}, "REFUSED_UPSTREAM_SCORER_MISSING"),
        (
            {"reconstruction_agreement": {"result": "UNKNOWN"}},
            "REFUSED_UPSTREAM_RECONSTRUCTION_AGREEMENT",
        ),
    ],
)
def test_any_scorer_state_but_a_clean_replay_refuses(override, result):
    export, receipt = _score(_world(60, 38))
    report = rel.reliability_report(export, {**receipt, **override})
    assert report["result"] == result
    assert "blend_vs_sources" not in report


def test_cli_exits_failing_on_an_upstream_failure_and_writes_no_comparisons(
    tmp_path, monkeypatch
):
    packets = _world(51, 30)
    packets[0]["event"]["outcome"] = None
    export, _ = _score(packets)
    export_path, digest, receipt_path = _write(tmp_path, export)
    out = tmp_path / "reliability.json"
    monkeypatch.setattr(sys, "argv", _argv(export_path, digest, receipt_path, out))
    assert rel.main() == 1
    written = json.loads(out.read_text())
    assert written["result"] == "REFUSED_UPSTREAM_EXPORT_FAIL"
    assert "blend_vs_sources" not in written

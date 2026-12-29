"""Frozen synthetic ladders and podiums. The audit can never supply a quote."""

from copy import deepcopy
from datetime import timedelta

import pytest

from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY as PROFILE
from tests.fixtures.visual_comparisons_16554.cu_group_audit import audit_groups
from tests.fixtures.visual_comparisons_16554.cu_machinery_replay import (
    refresh_cu_window,
)
from tests.test_discover_cu_machinery_16673 import ENTITIES, NOW, build, sample


def audit(rows, reserved=()):
    report = build(rows, reserved)
    before = deepcopy((rows, report))
    detail = audit_groups(rows, ENTITIES, NOW, reserved, report)
    assert (rows, report) == before
    assert detail == audit_groups(reversed(rows), ENTITIES, NOW, reserved, report)
    return report, {group["shape"]: group for group in detail["groups"]}


def test_healthy_matrices_retain_exact_links_and_reserved_markets():
    rows = sample()
    report, groups = audit(rows)
    assert len(report.cards) == len(groups) == 3
    assert groups["ladder"]["levels"] == groups["podium"]["levels"] == 3
    for group in groups.values():
        assert group["missing_cells"] == group["repeated_cells"] == 0
        assert group["primary_book_results"] == {"ok": group["markets"]}
        assert group["stale_markets"] == 0
    assert {mid for card in report.cards for mid in card["market_ids"]} == {
        str(m["id"]) for m in rows
    }
    report, groups = audit(rows, [m["id"] for m in rows[:15]])
    assert set(groups) == {"podium", "field"}
    assert len(report.cards) == 2


def test_hidden_stale_middle_rung_reports_both_gaps_and_never_promotes_the_rest():
    rows = sample()[:15]
    leg = rows[1]["outcomes"][0]
    leg.update(last_updated=NOW - timedelta(hours=12), current_probability=None)
    report, groups = audit(rows)
    assert not report.cards
    ladder = groups["ladder"]
    assert ladder["primary_book_results"] == {"ok": 14, "quote_age": 1}
    assert ladder["oldest_stale_outcome_per_market"] == {"12_to_24h": 1}
    assert ladder["other_gaps_by_market"] == {
        "missing_probability": 1,
        "stale_with_other_gap": 1,
    }
    assert ladder["missing_probability_outcomes"] == 1
    assert leg["current_probability"] is None


def test_podium_inspects_every_leg_and_counts_a_parent_only_once():
    rows = sample()[15:18]
    legs = rows[0]["outcomes"]
    legs[0]["last_updated"] = NOW - timedelta(hours=24)
    legs[1]["last_updated"] = NOW - timedelta(days=7)
    legs[1]["current_yes_bid"] = None
    legs[2]["last_updated"] = NOW + timedelta(seconds=1)
    legs[3]["last_updated"] = None
    report, groups = audit(rows)
    assert not report.cards
    group = groups["podium"]
    assert group["stale_markets"] == 1
    assert group["stale_outcomes"] == 2
    assert group["oldest_stale_outcome_per_market"] == {"168h_or_more": 1}
    assert group["other_gaps_by_market"] == {
        "missing_side": 1,
        "future_timestamp": 1,
        "missing_timestamp": 1,
        "stale_with_other_gap": 1,
    }


def test_missing_rank_and_duplicate_rung_do_not_cancel_out():
    rows = sample()[:18]
    rows[1]["market_metadata"][PROFILE]["frame"]["value"] = 10
    rows[1]["name"] = rows[0]["name"]
    del rows[16]  # Second place absent. No rank inference from third.
    report, groups = audit(rows)
    assert not report.cards
    assert groups["ladder"]["missing_cells"] == groups["ladder"]["repeated_cells"] == 1
    assert groups["podium"]["missing_cells"] == 5


def test_vetoed_group_keeps_stale_and_wide_book_diagnostics():
    rows = sample()[:15]
    rows[0]["market_metadata"].clear()
    rows[-1]["outcomes"][0].update(
        last_updated=NOW - timedelta(hours=80), current_yes_ask=0.98
    )
    report, groups = audit(rows)
    assert not report.cards
    assert groups["ladder"]["sibling_veto"] == "unbound_sibling"
    assert groups["ladder"]["stale_hours_range"] == [80, 80]
    assert groups["ladder"]["other_gaps_by_market"]["wide_spread"] == 1


def test_diagnostic_does_not_reconstruct_an_invalid_identity():
    rows = sample()
    rows[0]["id"] = rows[1]["id"]
    with pytest.raises(ValueError, match="reconcile"):
        audit(rows)


def old_curve():
    rows = sample()[:15]
    for m in rows:
        m["resolution_date"] = NOW + timedelta(days=460)
        m["name"] = m["name"].replace("2032", "in the 2032-33 season")
        profile = m["market_metadata"][PROFILE]
        profile["frame"].update(window_date=None, horizon_kind=None)
        profile["frame_slot_drops"] = {"window_date": "invalid_window_date"}
    return rows


def test_explicit_title_window_recovers_one_whole_curve_without_changing_the_export():
    rows = old_curve()
    before = deepcopy(rows)
    assert not build(rows).cards
    fresh = [refresh_cu_window(row) for row in rows]
    assert rows == before
    report, groups = audit(fresh)
    assert len(report.cards) == 1
    assert "2032-33" in report.cards[0]["title"]
    assert groups["ladder"]["primary_book_results"] == {"ok": 15}
    assert all(refresh_cu_window(m) is m for m in fresh)


@pytest.mark.parametrize(
    "problem", ["missing", "stored", "dropped", "partial", "unit", "value"]
)
def test_no_guessing_windows_or_clearing_other_drops(problem):
    row = old_curve()[0]
    profile = row["market_metadata"][PROFILE]
    frame = profile["frame"]
    if problem == "missing":
        del frame["window_date"]
    elif problem == "stored":
        frame["window_date"] = "2031"
    elif problem == "dropped":
        profile["frame_drop_reason"] = "invalid_frame"
    elif problem == "partial":
        row["name"] = f"wins 10 by {row['resolution_date']:%B %d}"
    elif problem == "unit":
        profile["frame_slot_drops"]["unit"] = "invalid_unit"
    else:
        row["name"] = "wins in the 2032 - 33 season"
        frame["value"] = "33"
    assert refresh_cu_window(row) is row


def test_six_stale_books_are_six_parents_even_when_a_probability_is_missing():
    rows = sample()[:15]
    for i, hours in enumerate((62, 63, 64, 116, 193, 311)):
        leg = rows[i]["outcomes"][0]
        leg.update(name="Yes", last_updated=NOW - timedelta(hours=hours))
        p = 1 - leg["current_probability"]
        other = {
            **leg,
            "id": leg["id"] + 100000,
            "external_id": leg["external_id"] + "-other",
            "name": "No",
            "current_probability": p,
            "current_yes_bid": p - 0.02,
            "current_yes_ask": p + 0.02,
        }
        rows[i]["outcomes"].append(other)
    for leg in rows[5]["outcomes"]:
        leg["current_probability"] = None
    report, groups = audit(rows)
    assert not report.cards
    group = groups["ladder"]
    assert group["stale_markets"] == 6
    assert group["stale_outcomes"] == 12
    assert group["oldest_stale_outcome_per_market"] == {
        "24_to_72h": 3,
        "72_to_168h": 1,
        "168h_or_more": 2,
    }
    assert group["missing_probability_outcomes"] == 2
    assert group["other_gaps_by_market"]["stale_with_other_gap"] == 1
    # Fresh timestamps alone cannot repair a missing probability.
    for row in rows:
        for leg in row["outcomes"]:
            leg["last_updated"] = NOW
    assert build(rows).group_rejections == {"missing_quote": 1}

"""Unit and regression tests for Call 409 Sheet v3 R01, G3, R16, and R18 fixes."""

from __future__ import annotations

from app.utils.guess_sheet_v3_pairings import (
    PairingContext,
    classify_pairing_group,
    pairing_field_differences,
    validate_sheet_v3_pair_card,
)
from app.utils.guess_sheet_v3_rules import SheetV3Context, validate_sheet_v3_single_card


def _versus_template(
    mid_a: int,
    mid_b: int,
    *,
    label_a: str,
    label_b: str,
    context: str,
    prompt: str = "Which is more likely?",
    short: str = "Harbor vs Northbay",
) -> dict:
    return {
        "kind": "versus",
        "topic": "Odd stuff",
        "emoji": "⚖️",
        "prompt": prompt,
        "short": short,
        "context": context,
        "options": [
            {"market_id": mid_a, "outcome_name": "Yes", "label": label_a, "short": label_a, "emoji": "🔹"},
            {"market_id": mid_b, "outcome_name": "Yes", "label": label_b, "short": label_b, "emoji": "🔸"},
        ],
    }


def test_r01_explicit_time_limits_clear_even_when_catalog_end_dates_differ():
    # 1. Both claims state "in 2024" and catalog close dates sit in Jan/Feb 2025 settlement buffer -> PASS.
    faults_buf = pairing_field_differences(
        PairingContext(
            claim_a="Orion Harbor finishes top ten in 2024",
            claim_b="Northbay Port clears two million units in 2024",
            label_a="Orion Harbor",
            label_b="Northbay Port",
            evidence="Official annual reports count results in 2024.",
            rules_a="Settles based on official results in 2024.",
            rules_b="Settles based on official filings in 2024.",
            deadline_a="2025-01-08T04:59:00+00:00",
            deadline_b="2025-02-01T04:59:00+00:00",
        )
    )
    assert faults_buf == []

    # 2. Both claims state "before 2025" and each closing date sits within 3 days of 2024-12-31 -> PASS.
    faults_before = pairing_field_differences(
        PairingContext(
            claim_a="Maren Solis wins a trophy before the 2025 finals",
            claim_b="Lukas Novak reaches the top tier before 2025",
            label_a="Maren Solis",
            label_b="Lukas Novak",
            evidence="Recorded on December 16, 2024.",
            rules_a="Wins before the 2025 finals qualify.",
            rules_b="Counts if reached before 2025.",
            deadline_a="2024-12-31T23:59:00+00:00",
            deadline_b="2025-01-01T04:59:00+00:00",
        )
    )
    assert faults_before == []

    # 3. Regression guard: same "by 2025" year with one mid-year close MUST still refuse R01.
    faults_mid_year = pairing_field_differences(
        PairingContext(
            claim_a="Orion clears its milestone by 2025",
            claim_b="Northbay clears its milestone by 2025",
            label_a="Orion",
            label_b="Northbay",
            evidence="Two milestones ahead of 2025.",
            rules_a="Resolves by mid-year cutoff.",
            rules_b="Resolves at year-end cutoff.",
            deadline_a="2024-06-30T23:59:00+00:00",
            deadline_b="2024-12-31T23:59:00+00:00",
        )
    )
    assert faults_mid_year == ["R01:pair_deadline_difference_hidden"]

    # 4. Regression guard: same named year in claims & rules with mid-year vs next-year close MUST refuse R01.
    faults_year_drift = pairing_field_differences(
        PairingContext(
            claim_a="Orion posts an award in 2024",
            claim_b="Northbay posts an award in 2024",
            label_a="Orion",
            label_b="Northbay",
            evidence="Two milestones in 2024.",
            rules_a="Measures 2024 results.",
            rules_b="Measures 2024 results.",
            deadline_a="2024-06-30T23:59:00+00:00",
            deadline_b="2025-01-08T04:59:00+00:00",
        )
    )
    assert faults_year_drift == ["R01:pair_deadline_difference_hidden"]

    # 5. Regression guard: distinct month+day deadlines inside rules MUST still refuse R01.
    faults_diff = pairing_field_differences(
        PairingContext(
            claim_a="Orion wins an opening award in 2024",
            claim_b="Northbay wins a closing award in 2024",
            label_a="Orion",
            label_b="Northbay",
            evidence="Two different awards in 2024.",
            rules_a="Cutoff is February 14, 2024.",
            rules_b="Cutoff is March 31, 2024.",
            deadline_a="2024-02-15T15:00:00+00:00",
            deadline_b="2024-04-01T15:00:00+00:00",
        )
    )
    assert faults_diff == ["R01:pair_deadline_difference_hidden"]


def test_g3_routes_view_split_measures_and_same_event_away_from_creative_link():
    # G6 view-split with "credits" / "annual vs debut" must route to G6, not G3.
    group_view = classify_pairing_group(
        PairingContext(
            claim_a="Harbor Chronicles posts annual vs debut box office",
            claim_b="Opening credits count on streaming release",
            label_a="Annual total",
            label_b="Debut total",
            evidence="Worldwide ticket totals split annual vs debut across the same film.",
            rules_a="Official annual receipts.",
            rules_b="Opening weekend receipts.",
        )
    )
    assert group_view == "G6"

    # Two parts of the same event without cross-work spinoff must route away from G3.
    tmpl = _versus_template(
        9801,
        9802,
        label_a="Harbor Film wins best score at the festival",
        label_b="Harbor Film wins best cinematography at the festival",
        context="Both prizes settle at the same ceremony for the same film without any extra link.",
    )
    details = {
        9801: {"id": 9801, "name": "Does Harbor Film win best score?", "rules": "Festival jury vote."},
        9802: {"id": 9802, "name": "Does Harbor Film win best cinematography?", "rules": "Screen credits count."},
    }
    group, faults = validate_sheet_v3_pair_card(
        {**tmpl, "pair_approved": True},
        market_details=details,
        approved_pairs={(9801, 9802)},
        pair_build_merged=True,
    )
    assert group != "G3"
    assert "G3:creative_link_missing" not in faults

    # Genuine missing cross-work creative link stays refused under G3.
    _, bad_faults = validate_sheet_v3_pair_card(
        {
            **_versus_template(
                9803,
                9804,
                label_a="Harbor Film sequel releases",
                label_b="Desert Spin-off cast joins Harbor Film",
                context="Rumor in talks with no casting confirmed between titles.",
            ),
            "pair_approved": True,
        },
        market_details={
            9803: {"id": 9803, "name": "Harbor Film sequel"},
            9804: {"id": 9804, "name": "Desert Spin-off"},
        },
        approved_pairs={(9803, 9804)},
        pair_build_merged=True,
    )
    assert "G3:creative_link_missing" in bad_faults


def test_r16_allows_music_chart_runner_up_and_keeps_contestant_placing_refused():
    assert (
        validate_sheet_v3_single_card(
            SheetV3Context(
                claim="Kestrel peaks inside the weekly top five",
                evidence="The cutoff is the runner-up spot on Billboard Hot 100.",
            )
        )
        == []
    )
    faults = validate_sheet_v3_single_card(
        SheetV3Context(
            claim="Contestant Maren reaches the finals",
            evidence="The runner-up finishes in 2nd place on the baking show.",
        )
    )
    assert "R16:contestant_placing" in faults


def test_r18_allows_singular_project_noun_names_and_excluded_estimates():
    for ok_ev in (
        "Her next solo project counts only upon official studio release.",
        "The River Project opens to paying riders before winter.",
        "Settles on actual audited receipts; early box-office estimates do not count.",
        "Official finals exclude preliminary midday readings and initial projections.",
    ):
        faults = validate_sheet_v3_single_card(
            SheetV3Context(
                claim="Alden Harbor opens its line before winter",
                evidence=ok_ev,
            )
        )
        assert "R18:final_value_estimate" not in faults, (ok_ev, faults)
        assert "R18:final_value_partial" not in faults, (ok_ev, faults)

    bad_faults = validate_sheet_v3_single_card(
        SheetV3Context(
            claim="Alden Harbor totals 50 million riders",
            evidence="Settlement uses an initial studio estimate at close.",
        )
    )
    assert "R18:final_value_estimate" in bad_faults

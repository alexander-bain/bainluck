"""Unit and regression tests for Call 409 Sheet v3 R01 and R16 fixes."""

from __future__ import annotations

from app.utils.guess_sheet_v3_pairings import PairingContext, pairing_field_differences
from app.utils.guess_sheet_v3_rules import SheetV3Context, validate_sheet_v3_single_card


def test_r01_in_year_settlement_buffer_clears_and_guards_drift():
    # 1. Both claims state "in/of 2024" and catalog close dates sit in Jan/Feb 2025 settlement buffer -> PASS.
    faults_buf = pairing_field_differences(
        PairingContext(
            claim_a="Orion Harbor finishes top ten in 2024",
            claim_b="Northbay Port clears two million units of 2024",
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

    # 2. Regression guard: same named year with mid-year vs next-year close MUST still refuse R01.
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

    # 3. Regression guard: close past Feb 15 settlement buffer MUST still refuse R01.
    faults_late_buf = pairing_field_differences(
        PairingContext(
            claim_a="Orion Harbor finishes top ten in 2024",
            claim_b="Northbay Port clears two million units in 2024",
            label_a="Orion Harbor",
            label_b="Northbay Port",
            evidence="Official annual reports count results in 2024.",
            rules_a="Settles based on official results in 2024.",
            rules_b="Settles based on official filings in 2024.",
            deadline_a="2025-01-08T04:59:00+00:00",
            deadline_b="2025-03-05T04:59:00+00:00",
        )
    )
    assert faults_late_buf == ["R01:pair_deadline_difference_hidden"]

    # 4. Regression guard: explicit month-day cutoffs on either side must STILL block
    #    _explicit_time_limits_clear when cutoffs are not matched by both deadlines
    #    (e.g., side A states Jan 10 while side B hides Feb 14 behind "of 2024", or side cutoff mismatches).
    for ctx_md in (
        PairingContext(
            claim_a="Orion Harbor finishes top ten in 2024, by Jan 10 2025",
            claim_b="Northbay Port clears two million units of 2024",
            label_a="Orion Harbor",
            label_b="Northbay Port",
            evidence="Settlement dates differ even inside early 2025.",
            rules_a="Settles by Jan 10 2025.",
            rules_b="Settles on Feb 14 2025.",
            deadline_a="2025-01-10T23:59:00+00:00",
            deadline_b="2025-02-14T23:59:00+00:00",
        ),
        PairingContext(
            claim_a="Orion Harbor finishes top ten in 2024, by Jan 10 2025",
            claim_b="Northbay Port clears two million units of 2024, by Jan 25 2025",
            label_a="Orion Harbor",
            label_b="Northbay Port",
            evidence="Stated cutoffs do not match actual deadlines.",
            rules_a="Settles on Jan 20 2025.",
            rules_b="Settles on Jan 28 2025.",
            deadline_a="2025-01-20T23:59:00+00:00",
            deadline_b="2025-01-28T23:59:00+00:00",
        ),
    ):
        assert pairing_field_differences(ctx_md) == ["R01:pair_deadline_difference_hidden"]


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

    # Dropped generic tokens must STILL be refused when not tied to a named music/box-office chart.
    for ev in (
        "The finalist took 2nd place on a billboard downtown.",
        "The runner-up finished inside the design poll top 100.",
        "The runner-up finished inside the dance-off top 40.",
    ):
        dropped_faults = validate_sheet_v3_single_card(
            SheetV3Context(
                claim="Kestrel reaches the cutoff",
                evidence=ev,
            )
        )
        assert "R16:contestant_placing" in dropped_faults

    # Specific chart phrasing remains allowed.
    for ev in (
        "The runner-up spot on the top 40 chart counts.",
        "The runner-up spot on the Billboard 200 counts.",
    ):
        assert (
            validate_sheet_v3_single_card(
                SheetV3Context(
                    claim="Kestrel finishes high this week",
                    evidence=ev,
                )
            )
            == []
        )

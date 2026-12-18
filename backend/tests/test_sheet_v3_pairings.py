"""Tests for Sheet v3 pairing relations (G1..G8) and 839: A limits (#15847, #15676).

Pure unit & integration-contract tests using invented subjects and past dates only.
"""

from __future__ import annotations

import ast
from pathlib import Path

from app.utils import guess_sheet_v3_pairings as pairings
from app.utils.guess_sheet_v3_pairings import (
    DAILY_MAX_TWO_MARKET_CARDS,
    PAIRING_GROUP_IDS,
    PairingContext,
    canonical_pair_key,
    classify_pairing_group,
    pair_is_owner_approved,
    pairing_field_differences,
    pairing_group_faults,
    validate_sheet_v3_pair_card,
)


def test_pairing_module_is_pure_stdlib():
    src = Path(pairings.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    forbidden = {"sqlalchemy", "httpx", "aiohttp", "urllib", "requests", "openai", "anthropic", "app"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden
    assert len(PAIRING_GROUP_IDS) == 8
    assert DAILY_MAX_TWO_MARKET_CARDS == 1


def test_canonical_pair_and_exact_owner_approval_r17_839a():
    assert canonical_pair_key(200, 100) == (100, 200)
    assert canonical_pair_key(100, 200) == (100, 200)
    assert canonical_pair_key(100, 100) is None
    assert canonical_pair_key(None, 200) is None

    approved = frozenset({(100, 200)})
    assert pair_is_owner_approved(200, 100, approved) is True
    assert pair_is_owner_approved(100, 300, approved) is False

    # Never infer pair approval from two singles or unmerged code:
    grp, faults = pairing_group_faults(
        PairingContext(
            claim_a="Lori wins the Ember Cup vs Tem wins the Ember Cup",
            evidence="Sole winners only. Each graded Great alone.",
            market_id_a=100,
            market_id_b=300,
            approved_pairs=approved,
        )
    )
    assert grp == "G2"
    assert "R17:pair_no_exact_grade" in faults

    grp2, faults2 = pairing_group_faults(
        PairingContext(
            claim_a="Lori wins the Ember Cup vs Tem wins the Ember Cup",
            evidence="Sole winners only.",
            market_id_a=100,
            market_id_b=200,
            approved_pairs=approved,
            pair_build_merged=False,
        )
    )
    assert grp2 == "G2"
    assert "R17:pair_build_not_merged" in faults2

    # Swapping button order keeps the exact same canonical approval and clean pass:
    grp3, faults3 = pairing_group_faults(
        PairingContext(
            claim_a="Tem wins the Ember Cup vs Lori wins the Ember Cup",
            evidence="Sole winners only.",
            market_id_a=200,
            market_id_b=100,
            approved_pairs=approved,
            pair_build_merged=True,
        )
    )
    assert grp3 == "G2"
    assert faults3 == []


def test_every_pairing_group_g1_to_g8_passes_valid_and_refuses_invalid():
    cases = [
        # (expected_group, clean_ctx, bad_ctx, expected_fault)
        (
            "G1",
            PairingContext(
                claim_a="Snow at Norr Pier vs Norr wins match",
                evidence="May 8, 2024 local pier gauge; a trace counts.",
            ),
            PairingContext(
                claim_a="Snow at Norr Pier vs Norr wins match",
                evidence="County report shows different days: June 2, 2024 and June 3, 2024.",
            ),
            "G1:wrong_station_or_site",
        ),
        (
            "G2",
            PairingContext(
                claim_a="Marn vs Pell announces exit",
                evidence="Both must stop before fall; formal notice by June 2024.",
            ),
            PairingContext(
                claim_a="Dalo confirmed vs Wera confirmed",
                evidence="Wera needs a contract, proof hidden.",
            ),
            "G2:comparable_test_refusal",
        ),
        (
            "G3",
            PairingContext(
                claim_a="More Lint Bay vs new spinoff show about its cook",
                evidence="Both require studio notices; shared original work verified.",
                metadata={"creative_link_verified": True},
            ),
            PairingContext(
                claim_a="Moth Road returns vs another show airs",
                evidence="Any show on cable; no parody or creative link.",
                metadata={"creative_link_verified": False},
            ),
            "G3:creative_link_missing",
        ),
        (
            "G4",
            PairingContext(
                claim_a="Tarn locks open vs boats sail",
                evidence="Both tests run in spring; departure needs a harbor log.",
            ),
            PairingContext(
                claim_a="Tarn locks open vs boats sail",
                evidence="Open locks force departures by invented link.",
            ),
            "G4:two_steps_refusal",
        ),
        (
            "G5",
            PairingContext(
                claim_a="Ora flight seven docks vs Ora flight seven lands",
                evidence="Both require runway contact on the same flight.",
            ),
            PairingContext(
                claim_a="Kiro One folds vs its case floats",
                evidence="Base device vs accessory standing in for the device.",
            ),
            "G5:two_details_refusal",
        ),
        (
            "G6",
            PairingContext(
                claim_a="Lark tops Vea vs global chart",
                evidence="Fenn annual audio plays across Vea and global lists.",
            ),
            PairingContext(
                claim_a="Olo weekdays vs weekends",
                evidence="Friday in both; each shower earns a fraction.",
            ),
            "G6:two_views_refusal",
        ),
        (
            "G7",
            PairingContext(
                claim_a="Pell gets 36 runs vs 28 stops",
                evidence="May 2, 2024 career totals: 31 runs and 23 stops.",
            ),
            PairingContext(
                claim_a="Vek catches vs yards record",
                evidence="Team yardage stands in for player mark.",
            ),
            "G7:two_measures_refusal",
        ),
        (
            "G8",
            PairingContext(
                claim_a="Soli wins Kite vs Reed",
                evidence="Players vote for Kite, league points decide Reed award.",
            ),
            PairingContext(
                claim_a="Lina wins Dew vs Ash",
                evidence="Crowd stands in for coaches; wrong voters.",
            ),
            "G8:two_distinctions_refusal",
        ),
    ]

    for expected_group, good_ctx, bad_ctx, expected_fault in cases:
        g_ok, f_ok = pairing_group_faults(good_ctx)
        assert g_ok == expected_group, (expected_group, g_ok, f_ok)
        assert f_ok == [], (expected_group, f_ok)

        g_bad, f_bad = pairing_group_faults(bad_ctx)
        assert expected_fault in f_bad, (expected_group, g_bad, f_bad)


def test_g3_without_verified_link_and_unrelated_pair_are_refused():
    # Fable: "The 'creative link' group fit 1 of 3: a pair that fits no other group is refused."
    g_unlinked, f_unlinked = pairing_group_faults(
        PairingContext(
            claim_a="Kiro acts in Silver Harbour vs Fia directs Red Lantern",
            evidence="Two performers appearing in separate film releases.",
        )
    )
    assert g_unlinked == "G3"
    assert "G3:creative_link_missing" in f_unlinked

    # Fits no group (unrelated or topic-only or complements):
    g_none, f_none = pairing_group_faults(
        PairingContext(
            claim_a="Nol tops Dusk vs Nol not first",
            evidence="Complements of one table.",
        )
    )
    assert g_none is None
    assert "pair_no_valid_relation" in f_none

    assert (
        classify_pairing_group(
            PairingContext(
                claim_a="Zera paints a mural",
                claim_b="Kova wins a sailing heat",
                evidence="Broad category only; no common action.",
            )
        )
        is None
    )

    # Call 409 G3: parallel comparable G2 tests and two-part G5 event checks route to G2/G5, not G3.
    g2_parallel, f2_parallel = pairing_group_faults(
        PairingContext(
            claim_a="Alden directs the winter drama",
            claim_b="Bryn directs the spring comedy",
            evidence="Both studio schedules close before opening night.",
        )
    )
    assert g2_parallel == "G2"
    assert f2_parallel == []

    g5_occurrence, f5_occurrence = pairing_group_faults(
        PairingContext(
            claim_a="Opening aria is sung vs bell is heard",
            evidence="Both signals occur during the same broadcast.",
        )
    )
    assert g5_occurrence == "G5"
    assert f5_occurrence == []


def test_field_by_field_differences_and_r22_r23_gates():
    # R01: deadline asymmetry hidden -> refused; shown in both labels/clue -> passes
    hidden_deadline = PairingContext(
        claim_a="Tovi closes early",
        claim_b="Senn closes later",
        evidence="Both wrap up in summer 2024.",
        deadline_a="2024-06-02",
        deadline_b="2024-07-06",
    )
    assert "R01:pair_deadline_difference_hidden" in pairing_field_differences(hidden_deadline)

    exposed_deadline = PairingContext(
        claim_a="Tovi closes June 2, 2024",
        claim_b="Senn closes July 6, 2024",
        evidence="Tovi closes June 2, 2024 while Senn closes July 6, 2024.",
        deadline_a="2024-06-02",
        deadline_b="2024-07-06",
    )
    assert pairing_field_differences(exposed_deadline) == []

    # Call 409 R01: explicit real time limits / short dates / 1-day UTC skew pass without forcing close dates;
    # genuinely hidden differing closing windows still refuse.
    for clear_ctx in (
        PairingContext(
            claim_a="Tovi passes before 2023",
            claim_b="Senn passes before 2024",
            evidence="Compare the two multi-year cutoffs directly.",
            deadline_a="2023-01-01",
            deadline_b="2024-01-01",
        ),
        PairingContext(
            claim_a="Tovi ships in Jun 2024",
            claim_b="Senn ships in Jul 2024",
            evidence="Both shipping notices must appear in Jun 2 or Jul 6 bulletins.",
            deadline_a="2024-06-02",
            deadline_b="2024-07-06",
        ),
        PairingContext(
            claim_a="Tovi opens in Q1 2024",
            claim_b="Senn opens in Q2 2024",
            evidence="Quarter-by-quarter launch milestones.",
            deadline_a="2024-04-15",
            deadline_b="2024-07-15",
        ),
        PairingContext(
            claim_a="Norr Harbor hosts the 2024 final",
            claim_b="Kestrel Field hosts the 2024 final",
            evidence="Midnight UTC rollover differs by 5 hours on the same US calendar day.",
            deadline_a="2024-08-31T23:59:00+00:00",
            deadline_b="2024-09-01T04:59:00+00:00",
        ),
        PairingContext(
            claim_a="Norr closes before 2024",
            claim_b="Kestrel closes by March 31, 2024",
            evidence="Compare year-end and first-quarter cutoffs.",
            deadline_a="2024-01-01T04:59:00+00:00",
            deadline_b="2024-04-01T03:59:00+00:00",
        ),
    ):
        assert pairing_field_differences(clear_ctx) == [], clear_ctx

    # All 4 Reviewer 2 hidden-deadline failure shapes refuse:
    for hidden_ctx in (
        # 24h apart at the same local hour on consecutive calendar days (one includes an extra day)
        PairingContext(
            claim_a="Norr opens",
            claim_b="Kestrel opens",
            evidence="Timestamps 24h apart on consecutive local days.",
            deadline_a="2024-08-31T20:00:00+00:00",
            deadline_b="2024-09-01T20:00:00+00:00",
        ),
        # Bare fractions (3/4, 1/2) must never count as dates
        PairingContext(
            claim_a="Tovi wins 3/4 rounds",
            claim_b="Senn wins 1/2 rounds",
            evidence="Compare tournament round ratios.",
            deadline_a="2024-06-02",
            deadline_b="2024-09-05",
        ),
        # Past years or wrong-deadline side limits must not mask real deadline differences
        PairingContext(
            claim_a="Tovi champion in 2020",
            claim_b="Senn champion in 2021",
            evidence="Former champions compete this fall.",
            deadline_a="2024-06-02",
            deadline_b="2024-09-05",
        ),
        PairingContext(
            claim_a="Tovi opens in March 2024",
            claim_b="Senn opens in October 2024",
            evidence="Mismatched months contradict real closing dates.",
            deadline_a="2024-07-06",
            deadline_b="2024-06-02",
        ),
        # "by YYYY" / "before YYYY" counts only for end of (YYYY-1), never YYYY itself
        PairingContext(
            claim_a="Norr Harbor completes work by 2024",
            claim_b="Kestrel Field completes work by 2024",
            evidence="Both claim before 2024 yet Kestrel closes a year later.",
            deadline_a="2023-12-31T23:59:00+00:00",
            deadline_b="2024-12-31T23:59:00+00:00",
        ),
        PairingContext(
            claim_a="Norr Harbor completes work before 2024",
            claim_b="Kestrel Field completes work before 2024",
            evidence="Both claim before 2024 yet Kestrel closes mid-2024.",
            deadline_a="2023-12-31T23:59:00+00:00",
            deadline_b="2024-06-30T23:59:00+00:00",
        ),
    ):
        assert "R01:pair_deadline_difference_hidden" in pairing_field_differences(hidden_ctx), hidden_ctx

    # Distinct stated year-end cutoffs ("by 2023" -> 2022-12-31 vs "by 2024" -> 2023-12-31) remain allowed.
    assert (
        pairing_field_differences(
            PairingContext(
                claim_a="Norr Harbor completes work by 2023",
                claim_b="Kestrel Field completes work by 2024",
                evidence="Distinct target years for each side.",
                deadline_a="2022-12-31T23:59:00+00:00",
                deadline_b="2023-12-31T23:59:00+00:00",
            )
        )
        == []
    )
    # Hyphenated season spans ("before the 2022-23 season") must not be stripped as "before 2022".
    assert (
        pairings.pairing_field_differences(
            PairingContext(
                claim_a="Norr Harbor opens before the 2022-23 season begins",
                claim_b="Kestrel Field completes work before 2025",
                evidence="Compare the season start and year-end cutoffs directly.",
                deadline_a="2022-11-15T04:59:00+00:00",
                deadline_b="2025-01-01T04:59:00+00:00",
            )
        )
        == []
    )
    assert "R01:pair_deadline_difference_hidden" in pairings.pairing_field_differences(
        PairingContext(
            claim_a="Norr Harbor opens before the 2022-23 season begins",
            claim_b="Kestrel Field completes work before 2025",
            evidence="Compare the season start and mid-year cutoffs directly.",
            deadline_a="2022-11-15T04:59:00+00:00",
            deadline_b="2024-06-30T23:59:00+00:00",
        )
    )
    # Non-span spaced hyphen + single digit ("by 2023 - 5 entries") must still be stripped and refused.
    assert "R01:pair_deadline_difference_hidden" in pairings.pairing_field_differences(
        PairingContext(
            claim_a="Norr Harbor ships by 2023 - 5 entries",
            claim_b="Kestrel Field ships by 2023 - 5 entries",
            evidence="Compare the submission totals side by side.",
            deadline_a="2022-12-31T23:59:00+00:00",
            deadline_b="2023-12-31T23:59:00+00:00",
        )
    )
    # Identical season-span phrasing on both sides ("by 2023/24") with Dec 31 closes a year apart must still refuse.
    assert "R01:pair_deadline_difference_hidden" in pairings.pairing_field_differences(
        PairingContext(
            claim_a="Norr Harbor clears hurdles by 2023/24",
            claim_b="Kestrel Field clears hurdles by 2023/24",
            evidence="Compare the season-span submission windows directly.",
            deadline_a="2022-12-31T23:59:00+00:00",
            deadline_b="2023-12-31T23:59:00+00:00",
        )
    )

    from app.utils.guess_daily_writer import validate_written_card
    from datetime import datetime, timezone
    from tests.test_guess_daily_writer_14482 import _detail_for

    now_r01 = datetime(2023, 6, 1, 12, 0, tzinfo=timezone.utc)
    det_eoy = _detail_for(
        992001,
        [("Yes", 0.42), ("No", 0.58)],
        stamp="2023-06-01T11:00:00+00:00",
        name="Northbay Tunnel opens before 2024",
        resolution_date="2023-12-31T23:59:00+00:00",
    )
    assert validate_written_card(
        {
            "kind": "side",
            "topic": "Odd stuff",
            "emoji": "🚇",
            "extras": ["🛤️", "⏳"],
            "prompt": "Northbay Tunnel opens before 2024",
            "short": "Northbay Tunnel opens in 2023",
            "context": "End-of-year municipal schedule runs through December 31, 2023.",
            "source": {"market_id": 992001, "outcome_name": "Yes"},
        },
        expected_step="easy",
        market_details={992001: det_eoy},
        reference_time=now_r01,
        day_seed="2023-06-02",
        played_fps=set(),
    )

    # Mid-year resolution_date with an unrelated Dec 31 in rules must NOT ground "before next year".
    det_midyear = _detail_for(
        992002,
        [("Yes", 0.42), ("No", 0.58)],
        stamp="2023-06-01T11:00:00+00:00",
        name="Northbay Tunnel opens this summer",
        resolution_date="2023-07-15T23:59:00+00:00",
    )
    det_midyear["rules"] = "Preliminary filings reference December 31, 2023 baselines only."
    r_midyear: list[str] = []
    assert not validate_written_card(
        {
            "kind": "side",
            "topic": "Odd stuff",
            "emoji": "🚇",
            "extras": ["🛤️", "⏳"],
            "prompt": "Northbay Tunnel opens before 2024",
            "short": "Northbay Tunnel opens before 2024",
            "context": "Filing schedule follows standard summer notice periods.",
            "source": {"market_id": 992002, "outcome_name": "Yes"},
        },
        expected_step="easy",
        market_details={992002: det_midyear},
        reference_time=now_r01,
        day_seed="2023-06-02",
        played_fps=set(),
        reasons_out=r_midyear,
    )
    assert r_midyear == ["deadline_mismatch_end_date"]

    still_hidden = PairingContext(
        claim_a="Tovi passes in 2024",
        claim_b="Senn passes in 2024",
        evidence="Same year milestone.",
        deadline_a="2024-06-02",
        deadline_b="2024-12-31",
    )
    assert "R01:pair_deadline_difference_hidden" in pairing_field_differences(still_hidden)

    # R02: tie-rule asymmetry hidden -> refused; stated -> passes
    hidden_tie = PairingContext(
        claim_a="Pev vs Lio wins",
        evidence="Compare summer table outcomes.",
        tie_rule_a="sole_only",
        tie_rule_b="joint_counts",
    )
    assert "R02:pair_tie_asymmetry_hidden" in pairing_field_differences(hidden_tie)

    exposed_tie = PairingContext(
        claim_a="Pev wins outright vs Lio shares or wins",
        evidence="Only Pev settles a tie apart; Lio counts joint wins.",
        tie_rule_a="sole_only",
        tie_rule_b="joint_counts",
    )
    assert pairing_field_differences(exposed_tie) == []

    # Full template validation via validate_sheet_v3_pair_card (839: A Daily limit + R23 reveal):
    details = {
        701: {
            "id": 701,
            "name": "Does Lori win the 2024 Ember Cup?",
            "description": "Sole winners only.",
            "resolution_date": "2024-09-01T00:00:00+00:00",
        },
        702: {
            "id": 702,
            "name": "Does Tem win the 2024 Ember Cup?",
            "description": "Sole winners only.",
            "resolution_date": "2024-09-01T00:00:00+00:00",
        },
    }
    card = {
        "kind": "versus",
        "prompt": "Which is more likely?",
        "context": "Sole winners only for the 2024 Ember Cup.",
        "options": [
            {"market_id": 701, "outcome_name": "Yes", "label": "Lori wins the Ember Cup", "short": "Lori"},
            {"market_id": 702, "outcome_name": "Yes", "label": "Tem wins the Ember Cup", "short": "Tem"},
        ],
    }

    grp, errs = validate_sheet_v3_pair_card(
        card,
        market_details=details,
        approved_pairs={(701, 702)},
        daily_pair_count=1,
        pair_build_merged=True,
        pair_reveal={
            "choices": [{"id": 701, "reading": 61}, {"id": 702, "reading": 34}],
            "expected_by_id": {701: 61, 702: 34},
        },
    )
    assert grp == "G2"
    assert errs == []

    # R22: second Daily pair in the same set is refused; R23: combined or swapped reveal refused
    _, err_r22 = validate_sheet_v3_pair_card(
        card,
        market_details=details,
        approved_pairs={(701, 702)},
        daily_pair_count=2,
        pair_build_merged=True,
    )
    assert "R22:daily_limit_exceeded" in err_r22

    _, err_r23 = validate_sheet_v3_pair_card(
        card,
        market_details=details,
        approved_pairs={(701, 702)},
        daily_pair_count=1,
        pair_build_merged=True,
        pair_reveal={"rescaled": True},
    )
    assert "R23:pair_reveal_combined" in err_r23

    _, err_r23_swap = validate_sheet_v3_pair_card(
        card,
        market_details=details,
        approved_pairs={(701, 702)},
        daily_pair_count=1,
        pair_build_merged=True,
        pair_reveal={
            "choices": [{"id": 702, "reading": 61}, {"id": 701, "reading": 34}],
            "expected_by_id": {701: 61, 702: 34},
        },
    )
    assert "R23:pair_reveal_wrong_label" in err_r23_swap


def test_rodeo_allows_multiple_pairs_while_requiring_owner_great_839a():
    from app.utils.guess_sheet_v3_pairings import validate_rodeo_pair_card

    details = {
        801: {"id": 801, "name": "Does Lori win the Cup?", "description": "Final cup race.", "resolution_date": "2024-09-01"},
        802: {"id": 802, "name": "Does Tem win the Cup?", "description": "Final cup race.", "resolution_date": "2024-09-01"},
        803: {"id": 803, "name": "Does Nori win the Medal?", "description": "Track medal.", "resolution_date": "2024-09-01"},
        804: {"id": 804, "name": "Does Soli win the Medal?", "description": "Track medal.", "resolution_date": "2024-09-01"},
    }
    rodeo_pair_1 = {
        "kind": "versus",
        "prompt": "Which is more likely?",
        "context": "Compare Cup chances for Lori and Tem.",
        "options": [
            {"market_id": 801, "outcome_name": "Yes", "label": "Lori wins Cup", "short": "Lori"},
            {"market_id": 802, "outcome_name": "Yes", "label": "Tem wins Cup", "short": "Tem"},
        ],
    }
    rodeo_pair_2 = {
        "kind": "versus",
        "prompt": "Which is more likely?",
        "context": "Compare Medal chances for Nori and Soli.",
        "options": [
            {"market_id": 803, "outcome_name": "Yes", "label": "Nori wins Medal", "short": "Nori"},
            {"market_id": 804, "outcome_name": "Yes", "label": "Soli wins Medal", "short": "Soli"},
        ],
    }
    approved = {(801, 802), (803, 804)}
    assert validate_rodeo_pair_card(rodeo_pair_1, market_details=details, approved_pairs=approved)[1] == []
    assert validate_rodeo_pair_card(rodeo_pair_2, market_details=details, approved_pairs=approved)[1] == []

    # Unapproved pair is refused even in Rodeo:
    _, unapproved_errs = validate_rodeo_pair_card(
        rodeo_pair_2,
        market_details=details,
        approved_pairs={(801, 802)},
    )
    assert "R17:pair_no_exact_grade" in unapproved_errs


async def test_load_owner_great_pairings_reads_latest_grade_and_maps_reversed_pairs(monkeypatch):
    from app.utils import fun_label_batch, fun_pairs

    manifest_pairs = {
        (("kalshi", "KX-A"), ("kalshi", "KX-B")): "rivals",
        (("kalshi", "KX-C"), ("kalshi", "KX-D")): "rivals",
    }
    monkeypatch.setattr(fun_label_batch, "fun_manifest", lambda: ({}, manifest_pairs))
    monkeypatch.setattr(fun_pairs, "fun_manifest", lambda: ({}, manifest_pairs))

    k_ab = fun_label_batch.fun_item_key(("kalshi", "KX-A"), ("kalshi", "KX-B"))
    k_cd = fun_label_batch.fun_item_key(("kalshi", "KX-C"), ("kalshi", "KX-D"))

    # Latest row per item_key wins (DB returns ordered newest first):
    # - k_ab newest is `great` (older was `dull`) -> kept
    # - k_cd newest is `dull` (older was `great`) -> excluded
    grade_rows = [
        (k_ab, "great"),
        (k_cd, "dull"),
        (k_ab, "dull"),
        (k_cd, "great"),
        ("fun:99:12", "great"),
    ]
    market_rows = [
        (502, "kalshi", "KX-A"),
        (501, "kalshi", "KX-B"),
        (503, "kalshi", "KX-C"),
        (504, "kalshi", "KX-D"),
    ]

    class _FakeResult:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return self._rows

    class _FakeDB:
        def __init__(self):
            self.calls = 0

        async def execute(self, _stmt):
            self.calls += 1
            return _FakeResult(grade_rows if self.calls == 1 else market_rows)

    approved = await fun_pairs.load_owner_great_pairings(_FakeDB())
    assert approved == frozenset({(12, 99), (501, 502)})


def test_daily_writer_and_reveal_enforce_sheet_v3_pairings_839a():
    from datetime import datetime, timezone
    from app.utils.guess_daily import resolve_card_from_markets
    from app.utils.guess_daily_writer import validate_written_card
    from app.utils.guess_sheet_v3_pairings import validate_daily_versus_reveal

    now = datetime(2024, 6, 1, 12, 0, tzinfo=timezone.utc)
    updated_iso = now.isoformat()
    details = {
        901: {
            "id": 901,
            "status": "open",
            "representation": "verified_title",
            "name": "Does Lori win the Cup?",
            "description": "Lori wins Cup by June 2, 2024.",
            "end_date": "2024-06-02T00:00:00+00:00",
            "outcomes": [{"id": 9011, "name": "Yes", "probability": 0.62, "rendered_percent": 62, "last_updated": updated_iso}],
        },
        902: {
            "id": 902,
            "status": "open",
            "representation": "verified_title",
            "name": "Does Tem win the Cup?",
            "description": "Tem wins Cup by July 6, 2024.",
            "end_date": "2024-07-06T00:00:00+00:00",
            "outcomes": [{"id": 9021, "name": "Yes", "probability": 0.31, "rendered_percent": 31, "last_updated": updated_iso}],
        },
    }
    card_hidden_diff = {
        "id": "e_pair_1",
        "kind": "versus",
        "topic": "Sports",
        "emoji": "⚡",
        "prompt": "Which is more likely?",
        "short": "Lori wins Cup vs Tem wins Cup",
        "context": "Lori wins Cup while Tem wins Cup in summer play.",
        "options": [
            {"market_id": 901, "outcome_name": "Yes", "label": "Lori wins Cup", "short": "Lori", "emoji": "🔥"},
            {"market_id": 902, "outcome_name": "Yes", "label": "Tem wins Cup", "short": "Tem", "emoji": "🌊"},
        ],
    }

    reasons_diff: list[str] = []
    assert not validate_written_card(
        card_hidden_diff,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2024-06-01",
        played_fps=set(),
        approved_pairs={(901, 902)},
        enforce_pairing_groups=True,
        reasons_out=reasons_diff,
    )
    assert reasons_diff == ["pair_deadline_difference_hidden"]

    card_ok = dict(
        card_hidden_diff,
        context="Lori closes June 2, 2024 while Tem closes July 6, 2024.",
    )
    reasons_unapproved: list[str] = []
    assert not validate_written_card(
        card_ok,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2024-06-01",
        played_fps=set(),
        approved_pairs=frozenset(),
        enforce_pairing_groups=True,
        reasons_out=reasons_unapproved,
    )
    assert reasons_unapproved == ["pair_not_owner_approved"]

    reasons_ok: list[str] = []
    assert validate_written_card(
        card_ok,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2024-06-01",
        played_fps=set(),
        approved_pairs={(901, 902)},
        enforce_pairing_groups=True,
        reasons_out=reasons_ok,
    )
    assert reasons_ok == []

    built = resolve_card_from_markets(card_ok, details, now, day_seed="2024-06-01")
    assert built is not None
    built_card, _prov = built
    assert validate_daily_versus_reveal(built_card) == []
    assert [opt["percent"] for opt in built_card["options"]] == [62, 31]
    assert "R23:pair_reveal_combined" in validate_daily_versus_reveal(
        {**built_card, "combined_percent": 93}
    )


def test_assemble_day_entry_enforces_at_most_one_daily_pair_839a():
    from datetime import date, datetime, timezone
    from app.utils.guess_daily_writer import _assemble_day_entry
    from tests.test_guess_daily_writer_14482 import _market_details_for_sample, _sample_written_cards

    now = datetime(2024, 6, 1, 12, 0, tzinfo=timezone.utc)
    cards = [
        {"id": f"w_sample_{idx}", **c} if not c.get("id") else dict(c)
        for idx, c in enumerate(_sample_written_cards())
    ]
    details = _market_details_for_sample(now)
    # Add one extra Sports `side` spare so easy still fills 5 primaries (3+ per topic) when
    # `max_daily_pairs=1` caps the second cross-market `versus` card.
    extra_sid = 900099
    details[extra_sid] = {
        "id": extra_sid,
        "status": "open",
        "representation": "verified_title",
        "name": "Does Miami make the conference semifinals?",
        "resolution_date": "2024-09-01T00:00:00+00:00",
        "outcomes": [
            {"id": 9000991, "name": "Yes", "probability": 0.64, "rendered_percent": 64, "last_updated": now.isoformat()}
        ],
    }
    extra_side = {
        "id": "w_e_extra_sport",
        "kind": "side",
        "topic": "Sports",
        "emoji": "🏀",
        "extras": ["🔥", "🏆"],
        "prompt": "Miami reaches the conference semifinals this season",
        "short": "Miami reaches conference semifinals",
        "context": "Miami holds a clear bracket path ahead of playoffs.",
        "source": {"market_id": extra_sid, "outcome_name": "Yes"},
    }
    by_step = {
        "easy": [c for c in cards if c["kind"] in ("side", "versus")] + [extra_side],
        "medium": [c for c in cards if c["kind"] in ("four", "leader")],
        "hard": [c for c in cards if c["kind"] == "chance"],
    }
    failure_out: dict[str, str] = {}
    entry = _assemble_day_entry(
        by_step,
        day_pt=date(2024, 6, 1),
        market_details=details,
        reference_time=now,
        failure_out=failure_out,
        max_daily_pairs=1,
    )
    assert entry is not None, failure_out
    easy_pairs = [c for c in entry["step_cards"]["easy"] if c.get("kind") == "versus"]
    assert len(easy_pairs) == 1
    total_pairs = [
        c
        for c in (entry["step_cards"]["easy"] + entry["spares"]["easy"])
        if c.get("kind") == "versus"
    ]
    assert len(total_pairs) == 1


async def test_load_owner_great_pairings_fails_closed_on_timeout_and_missing_table():
    from sqlalchemy.exc import OperationalError
    from app.utils import fun_pairs

    class _TimeoutDB:
        async def execute(self, _stmt):
            raise OperationalError("SELECT 1", {}, Exception("canceling statement due to statement timeout"))

    class _MissingTableDB:
        async def execute(self, _stmt):
            raise OperationalError("SELECT 1", {}, Exception("no such table: ranking_grades"))

    # Timeout/DB error MUST fail closed: empty frozenset (NOT None) so 839:A gates stay ON.
    assert await fun_pairs.load_owner_great_pairings(_TimeoutDB()) == frozenset()
    # Only minimal SQLite fixture without ranking_grades returns None.
    assert await fun_pairs.load_owner_great_pairings(_MissingTableDB()) is None


async def test_write_guess_daily_day_never_ships_uncapped_built_day_entry_r22():
    from datetime import date, datetime, timezone
    from types import SimpleNamespace
    import json
    from app.utils.guess_daily_writer import write_guess_daily_day
    from tests.test_guess_daily_writer_14482 import _market_details_for_sample, _sample_written_cards

    now = datetime(2024, 6, 1, 12, 0, tzinfo=timezone.utc)
    cards = [
        {"id": f"w_sample_{idx}", **c} if not c.get("id") else dict(c)
        for idx, c in enumerate(_sample_written_cards())
    ]
    details = _market_details_for_sample(now)
    # 2 cross-market versus pairs and only 3 side cards in sample -> under max_daily_pairs=1
    # only 4 easy primaries can fit (3 side + 1 versus), so capped assembly must return None
    # and NO earlier uncapped built_day_entry (spare_only_pass or second_look) may ship.
    by_step = {
        "easy": [c for c in cards if c["kind"] in ("side", "versus")][:5],
        "medium": [c for c in cards if c["kind"] in ("four", "leader")],
        "hard": [c for c in cards if c["kind"] == "chance"],
    }
    plan_payload = {
        step_k: [
            (
                {"kind": c["kind"], "market_ids": [o["market_id"] for o in c["options"]], "outcome_names": [o["outcome_name"] for o in c["options"]]}
                if c["kind"] == "versus"
                else (
                    {"kind": "leader", "market_id": c["market_id"], "outcome_names": [o["outcome_name"] for o in c["options"]]}
                    if c["kind"] == "leader"
                    else {"kind": c["kind"], "market_id": c["source"]["market_id"], "outcome_name": c["source"]["outcome_name"]}
                )
            )
            for c in step_cards
        ]
        for step_k, step_cards in by_step.items()
    }
    step_responses = [json.dumps({"cards": by_step["easy"]}), json.dumps({"cards": by_step["medium"]}), json.dumps({"cards": by_step["hard"]})]

    class _MockClient:
        def __init__(self):
            self.idx = 0

        class _Completions:
            def __init__(self, parent):
                self._p = parent

            def create(self, **kwargs):
                payload = self._p._next(kwargs)
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=payload), finish_reason="stop")],
                    usage=SimpleNamespace(prompt_tokens=10, completion_tokens=10, total_tokens=20),
                )

        def _next(self, _kwargs):
            if self.idx == 0:
                self.idx += 1
                return json.dumps(plan_payload)
            val = step_responses[min(self.idx - 1, len(step_responses) - 1)]
            self.idx += 1
            return val

        @property
        def chat(self):
            return SimpleNamespace(completions=self._Completions(self))

    # Trim easy to exactly 3 sides + 2 cross-market versus pairs so uncapped would pass 5-card minimum
    # while capped max_daily_pairs=1 has only 4 eligible cards.
    three_sides_two_pairs = [c for c in by_step["easy"] if c["kind"] == "side"][:3] + [
        c for c in by_step["easy"] if c["kind"] == "versus"
    ][:2]
    step_responses[0] = json.dumps({"cards": three_sides_two_pairs})

    entry, _metrics = await write_guess_daily_day(
        target_day=date(2024, 6, 1),
        candidates=[{"market_id": mid} for mid in details],
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=_MockClient(),
        second_look_enabled=False,
        max_calls=6,
        today=date(2024, 5, 31),
        max_daily_pairs=1,
    )
    assert entry is None


def test_reviewer2_wording_patterns_rivals_series_as_many_and_valid_device_accessory():
    # 1. Two rivals competing for the same contest/cup/prize without shared 4-letter verb:
    rivals_ctx = PairingContext(
        claim_a="Kori wins",
        claim_b="Pell lifts trophy",
        evidence="Two rivals battle for the same Oak Cup.",
    )
    g_rivals, f_rivals = pairing_group_faults(rivals_ctx)
    assert g_rivals in ("G2", "G8")
    assert f_rivals == []

    # 2. "series" and "as many" do NOT misclassify sports/ordinary pairs into G3:
    series_ctx = PairingContext(
        claim_a="Nori wins as many games in October",
        claim_b="Pell takes the postseason series",
        evidence="Both clubs reach at least five wins in the postseason series.",
    )
    g_series, f_series = pairing_group_faults(series_ctx)
    assert g_series in ("G2", "G4", "G8")
    assert f_series == []

    # 2b. "as <Name>" comparisons ("Hawks score as many runs as Rams") are not cast as acting roles:
    as_comp_ctx = PairingContext(
        claim_a="Hawks score as many runs as Rams",
        claim_b="Rams win the Cup final",
    )
    g_comp, f_comp = pairing_group_faults(as_comp_ctx)
    assert g_comp in ("G2", "G8")
    assert f_comp == []

    # 3. Valid device + official accessory comparison passes G5, while accessory-standing-in still refuses:
    valid_dev_ctx = PairingContext(
        claim_a="Kiro One battery lasts 12 hours",
        claim_b="Kiro One fast charger ships in box",
        evidence="Test one device and its official accessory at launch.",
    )
    g_dev, f_dev = pairing_group_faults(valid_dev_ctx)
    assert g_dev == "G5"
    assert f_dev == []



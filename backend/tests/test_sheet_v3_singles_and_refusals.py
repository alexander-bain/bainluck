"""Invented tests for Sheet v3's 10 single forms (S01..S10) and 23 refusals (R01..R23)."""

from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from app.utils.guess_daily_writer import validate_written_card
from app.utils.guess_sheet_v3_rules import (
    REFUSAL_IDS,
    REFUSAL_NAMES,
    SINGLE_FORM_IDS,
    SINGLE_FORM_NAMES,
    classify_single_form,
    rodeo_writer_sheet_v3_faults,
    sheet_v3_refusal_faults,
    single_form_faults,
)
from tests.test_guess_daily_writer_14482 import _detail_for


# ---------------------------------------------------------------------------
# Completeness and purity
# ---------------------------------------------------------------------------


def test_sheet_v3_module_is_pure_and_complete():
    assert SINGLE_FORM_IDS == tuple(f"S{i:02d}" for i in range(1, 11))
    assert set(SINGLE_FORM_NAMES.values()) == {
        "streak",
        "first",
        "sweep",
        "honour",
        "list",
        "one-off",
        "notice",
        "role",
        "milestone",
        "record",
    }
    assert REFUSAL_IDS == tuple(f"R{i:02d}" for i in range(1, 24))
    assert len(REFUSAL_NAMES) == 23

    path = Path(__file__).resolve().parents[1] / "app" / "utils" / "guess_sheet_v3_rules.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    for mod in imported:
        assert not mod.startswith("app.")
        assert mod.split(".")[0] in {"__future__", "dataclasses", "re", "typing"}


# ---------------------------------------------------------------------------
# 10 Single Forms (S01..S10): Pass 1, Pass 2, Fail 1, Fail 2 (40 tests)
# ---------------------------------------------------------------------------


_SINGLE_FORM_CASES: list[tuple[str, str, str, bool]] = [
    # S01 streak
    ("S01", "Tarn wins eight straight", "Six league wins since a loss as of May 2, 2025", True),
    ("S01", "Pell goes unbeaten at home", "Four wins and a draw by May 2, 2025, cups excluded", True),
    ("S01", "Tarn wins eight straight", "Eight wins in ten", False),
    ("S01", "Pell stays unbeaten at home", "Only road games checked", False),
    # S02 first
    ("S02", "Lio wins her first Kite Cup", "Full winners roll shows no earlier win", True),
    ("S02", "Orra reaches Beacon before Pym", "First landing wins, a flyover misses", True),
    ("S02", "Lio wins her first cup", "Only this spring checked", False),
    ("S02", "Orra beats Pym", "Orra arrives by June 2, 2025", False),
    ("S02", "Norr enters the top three while Kestrel beats Marlow's pace", "Top three on June 2, 2025 yearbook", True),
    # S03 sweep
    ("S03", "Miv takes both winter flags", "East and west finals in one season", True),
    ("S03", "Rill fills the top three", "All three songs on one June 2025 chart", True),
    ("S03", "Miv takes both flags", "Either final counts", False),
    ("S03", "Rill fills three slots", "Three different charts", False),
    # S04 honour
    ("S04", "Evi wins the winter Quill outright", "A tie has its own result", True),
    ("S04", "Noll earns the Reed Medal", "The Reed jury counts joint winners", True),
    ("S04", "Evi wins the Quill", "Finalist notice counts", False),
    ("S04", "Noll wins outright", "Joint wins count", False),
    # S05 list
    ("S05", "Venn enters the Rune weekly top four", "Leaving the list after one June 2025 issue is fine", True),
    ("S05", "Pilo tops the local Gale yearbook", "Ties go by town name", True),
    ("S05", "Venn makes a hit list", "Any list counts", False),
    ("S05", "Pilo is first nationwide", "Gale ranks towns locally", False),
    # S06 one-off
    ("S06", "A ferry touches Lemm Pier by June 6, 2025", "Passing the buoy is too soon", True),
    ("S06", "Ossa opens the night garden in July 2025", "Anyone can enter, even free", True),
    ("S06", "A ferry arrives in June 2025", "The timetable is out", False),
    ("S06", "Ossa opens to all", "Guests by invitation only", False),
    # S07 notice
    ("S07", "Tavi announces a winter show by May 8, 2025", "The show can be canceled", True),
    ("S07", "The Nayr board names its next captain by July 2025", "Taking office can wait", True),
    ("S07", "Tavi performs by May 8, 2025", "Notice alone settles it", False),
    ("S07", "A fan names the captain", "Board alone decides", False),
    # S08 role
    ("S08", "Vela plays or is named as Pip in Fog Lantern", "Official casting suffices", True),
    ("S08", "Kett sings at the Loom Fair", "One live chorus counts", True),
    ("S08", "Vela appears on screen", "Casting alone counts", False),
    ("S08", "Kett hosts the fair", "Singing is required", False),
    # S09 milestone
    ("S09", "Ulo reaches 43 murals by fall", "On May 2, 2025 the register showed 37 finished murals", True),
    ("S09", "Lenn collects more than 920 shells by June 2025", "May 2, 2025 count was 805 shells", True),
    ("S09", "Ulo reaches 43", "The target is 43", False),
    ("S09", "Lenn exceeds 920 shells", "She had 930 on May 2, 2025", False),
    # S10 record
    ("S10", "Jori breaks the solo loop record", "Beat the 71 seconds set in April 2043", True),
    ("S10", "Nemm sets a hall record", "438 seats filled by May 2, 2025 against 512 seats in 2041", True),
    ("S10", "Jori breaks 71 seconds", "Exactly 71 qualifies", False),
    ("S10", "Nemm breaks the hall record", "Compared with outdoor shows", False),
]


@pytest.mark.parametrize("expected_form,claim,evidence,should_pass", _SINGLE_FORM_CASES)
def test_sheet_v3_ten_single_forms_invented_cases(
    expected_form: str,
    claim: str,
    evidence: str,
    should_pass: bool,
):
    classified = classify_single_form(claim, evidence)
    assert classified == expected_form, f"{claim!r} / {evidence!r} classified as {classified}, expected {expected_form}"
    faults = single_form_faults(claim, evidence)
    if should_pass:
        assert faults == [], f"Expected pass for {expected_form} ({claim!r}), got {faults}"
    else:
        assert any(f.startswith(f"{expected_form}:") for f in faults), (
            f"Expected failure under {expected_form} for {claim!r} / {evidence!r}, got {faults}"
        )


# ---------------------------------------------------------------------------
# 23 Refusals (R01..R23): Pass 1, Pass 2, Fail 1, Fail 2 (92 tests)
# ---------------------------------------------------------------------------


_REFUSAL_CASES: list[tuple[str, dict[str, Any], bool]] = [
    # R01 clock
    ("R01", {"claim": "Tovi closes June 2, 2025 vs Senn closes July 6, 2025", "evidence": "Both dates shown"}, True),
    ("R01", {"claim": "Iro ends at noon UTC and Yva at 2 PM UTC+2", "evidence": "Both close at the same instant"}, True),
    ("R01", {"claim": "Tovi and Senn close by July 6, 2025", "evidence": "Tovi ends in June"}, False),
    ("R01", {"claim": "Iro and Yva run through June 4, 2025", "evidence": "Iro stops before June 4, 2025"}, False),
    # R02 tie
    ("R02", {"claim": "Pev wins outright vs Lio shares or wins", "evidence": "Only Pev has a separate tie result"}, True),
    ("R02", {"claim": "Vem vs Orr takes the cup", "evidence": "Joint wins count on each side"}, True),
    ("R02", {"claim": "Pev vs Lio wins", "evidence": "Only Pev needs a sole win"}, False),
    ("R02", {"claim": "Vem wins vs Orr wins", "evidence": "Only one side breaks ties by name"}, False),
    # R03 definition
    ("R03", {"claim": "Jev makes the roster vs Tira starts", "evidence": "Sitting out counts only for Jev"}, True),
    ("R03", {"claim": "Emi tops ink vs cloth sales", "evidence": "Same town and full-year ledger"}, True),
    ("R03", {"claim": "Jev vs Tira plays", "evidence": "Selection suffices for Jev"}, False),
    ("R03", {"claim": "Emi tops sales twice", "evidence": "One side includes free samples"}, False),
    # R04 announcement
    ("R04", {"claim": "Nol announces the pier by June 2025", "evidence": "Opening can wait"}, True),
    ("R04", {"claim": "Ria plays or is officially named as Vex", "evidence": "Either works"}, True),
    ("R04", {"claim": "Nol builds the pier", "evidence": "A notice alone wins"}, False),
    ("R04", {"claim": "Ria is rumored as Vex", "evidence": "Only the studio can confirm"}, False),
    # R05 scale
    ("R05", {"claim": "Nym tops 517 parcels", "evidence": "May 2, 2025 depot total 471 parcels"}, True),
    ("R05", {"claim": "Pell wins eleven points in one set", "evidence": "Same court and set"}, True),
    ("R05", {"claim": "Nym tops 517 parcels", "evidence": "June 3, 2025 is the deadline"}, False),
    ("R05", {"claim": "Talla tops 61 feet", "evidence": "Previous reading was 58"}, False),
    # R06 count
    ("R06", {"claim": "Ceri passes 26 murals", "evidence": "May 3, 2025 log shows 22 finished this season"}, True),
    ("R06", {"claim": "Yen earns seven badges", "evidence": "Five distinct badges through May 4, 2025"}, True),
    ("R06", {"claim": "Ceri passes 26 murals", "evidence": "Last year ended at 29"}, False),
    ("R06", {"claim": "Yen earns seven badges", "evidence": "Seven already logged"}, False),
    # R07 both-readings
    ("R07", {"claim": "Elo vs Ivi gate visits", "evidence": "May 7, 2025 recreation totals 811 and 729 visits"}, True),
    ("R07", {"claim": "Oli reviews vs revenue", "evidence": "May 8, 2025 panel 71 points and hall sales 91 crowns"}, True),
    ("R07", {"claim": "Elo vs Ivi visitors", "evidence": "Ivi counts ticket scans"}, False),
    ("R07", {"claim": "Oli reviews vs revenue", "evidence": "Blank panel shown as zero"}, False),
    # R08 conflict
    ("R08", {"claim": "Tavi has 38 goals May 4, 2025", "evidence": "League log and independent tally agree"}, True),
    ("R08", {"claim": "Lola has 17 wins May 2, 2025", "evidence": "Later correction explains the old 16, two logs now agree"}, True),
    ("R08", {"claim": "Tavi has 39", "evidence": "Same cutoff shows 38 and 40"}, False),
    ("R08", {"claim": "Lola has 17", "evidence": "Two sites copy one wire"}, False),
    # R09 band
    ("R09", {"claim": "Linn channel open from 7 to 12 feet", "evidence": "Shallower grounds boats, deeper shuts the bridge, May 1, 2025 depth 9 feet"}, True),
    ("R09", {"claim": "Yaro clay sets from 61 to 74 degrees", "evidence": "Below stays wet, above cracks, May 3, 2025 kiln at 66 degrees"}, True),
    ("R09", {"claim": "Linn between 7 and 12 feet", "evidence": "No reason for 12"}, False),
    ("R09", {"claim": "Yaro 61 to 74 degrees", "evidence": "Middle of six buckets"}, False),
    # R10 binary
    ("R10", {"claim": "Noll records rain on May 8, 2025", "evidence": "One qualifying report decides it"}, True),
    ("R10", {"claim": "Vim awards a blue seal by June 2025", "evidence": "Issued or absent"}, True),
    ("R10", {"claim": "Noll rain", "evidence": "Each wet day adds a fraction"}, False),
    ("R10", {"claim": "Vim issues both seals", "evidence": "Combined from two independent readings"}, False),
    # R11 usage
    ("R11", {"claim": "Ril opens its drawing tool to the public", "evidence": ""}, True),
    ("R11", {"claim": "Pax wins the winter design ribbon", "evidence": ""}, True),
    ("R11", {"claim": "Ril reaches 83,000 active accounts", "evidence": ""}, False),
    ("R11", {"claim": "Pax adds 48,000 followers", "evidence": ""}, False),
    # R12 gaming
    ("R12", {"claim": "Lemi appears on a printed travel guide", "evidence": ""}, True),
    ("R12", {"claim": "Tovi designs a concert poster", "evidence": ""}, True),
    ("R12", {"claim": "Lemi fronts a racing game box", "evidence": ""}, False),
    ("R12", {"claim": "Tovi hosts a video game final", "evidence": ""}, False),
    ("R12", {"claim": "Maren scores for a project", "evidence": "An annual award category honoring video game music."}, True),
    ("R12", {"claim": "Bramble earns a nomination", "evidence": "Eligible under the video games prize rules."}, True),
    ("R12", {"claim": "Lemi wins the trophy", "evidence": "First prize at a video game tournament."}, False),
    ("R12", {"claim": "Venn tops the sales list", "evidence": "Ranks a video game release by download volume."}, False),
    ("R12", {"claim": "Will Orme Quest sell 5 million units?", "evidence": "video game category"}, False),
    ("R12", {"claim": "Tovi wins the esports award", "evidence": "Honors the top esports nomination."}, False),
    # R13 team-result
    ("R13", {"claim": "Ari accepts a coaching job by July 2025", "evidence": ""}, True),
    ("R13", {"claim": "Ivo releases a training film by fall", "evidence": ""}, True),
    ("R13", {"claim": "Arlo FC wins its cup", "evidence": ""}, False),
    ("R13", {"claim": "Vera cuts a ribbon if Arlo FC qualifies", "evidence": ""}, False),
    # R14 technical
    ("R14", {"claim": "Keli opens a public workshop", "evidence": ""}, True),
    ("R14", {"claim": "Mero gives a live public demonstration", "evidence": ""}, True),
    ("R14", {"claim": "Keli crosses 87 on the Vex processor test", "evidence": ""}, False),
    ("R14", {"claim": "Mero becomes advanced", "evidence": "Any of three lab tests"}, False),
    # R15 body
    ("R15", {"claim": "Veni wins a ribbon for a puppet costume", "evidence": ""}, True),
    ("R15", {"claim": "Leni narrates the spring parade", "evidence": ""}, True),
    ("R15", {"claim": "Veni changes hairline by June 2025", "evidence": ""}, False),
    ("R15", {"claim": "Leni looks thinner in a portrait", "evidence": ""}, False),
    # R16 placing
    ("R16", {"claim": "Brin wins the Reed prize for its script", "evidence": ""}, True),
    ("R16", {"claim": "Hush tops the Vell library list", "evidence": ""}, True),
    ("R16", {"claim": "Oni finishes third in a talent contest", "evidence": ""}, False),
    ("R16", {"claim": "Nia reaches the last six on a reality show", "evidence": ""}, False),
    # R17 pair-approval
    ("R17", {"claim": "Eko and Nara graded Great together", "evidence": "Daily accepts", "is_pair": True, "pair_approved": True, "pair_build_merged": True}, True),
    ("R17", {"claim": "Nara and Eko reversed after merge", "evidence": "Rodeo accepts", "is_pair": True, "pair_approved": True, "pair_build_merged": True}, True),
    ("R17", {"claim": "Pev and Niri each graded Great alone", "evidence": "", "is_pair": True, "pair_approved": False, "pair_build_merged": True}, False),
    ("R17", {"claim": "Eko and Nara together graded Great", "evidence": "", "is_pair": True, "pair_approved": True, "pair_build_merged": False}, False),
    # R18 final-value
    ("R18", {"claim": "Toll fair tops 417 flags", "evidence": "Final guild log had 398 flags in July 2046"}, True),
    ("R18", {"claim": "Koro tops 63 jars", "evidence": "May 2, 2025 noon count was 41 jars so far"}, True),
    ("R18", {"claim": "Toll tops 417", "evidence": "Uses the lunch count as last year's finish"}, False),
    ("R18", {"claim": "Koro tops 63", "evidence": "Maker predicts 58"}, False),
    # R19 unit-scope
    ("R19", {"claim": "Zera passes 386 entries", "evidence": "May 2, 2025 total 341 gate entries including returns"}, True),
    ("R19", {"claim": "Pelo reaches 83 bundles", "evidence": "All three depots counted 67 bundles on May 4, 2025"}, True),
    ("R19", {"claim": "Zera passes 386 entries", "evidence": "Counts each visitor once"}, False),
    ("R19", {"claim": "Pelo reaches 83", "evidence": "Only two depots reported"}, False),
    # R20 publication
    ("R20", {"claim": "Venn posts six climbs in spring", "evidence": "Four distinct uploads by May 2, 2025, including winter climbs"}, True),
    ("R20", {"claim": "Liro wins five races in May 2025", "evidence": "Two finish dates by May 8, 2025, reports can follow"}, True),
    ("R20", {"claim": "Venn posts six", "evidence": "Uses filming day"}, False),
    ("R20", {"claim": "Liro wins five", "evidence": "Same race reported twice"}, False),
    # R21 prior-rate
    ("R21", {"claim": "Ero vs Yal entry rates", "evidence": "Fall 2045 first-timers admitted per thousand were 43 and 51"}, True),
    ("R21", {"claim": "Siv vs Myr pass rates", "evidence": "April 2046 first attempts passed per thousand were 723 and 708"}, True),
    ("R21", {"claim": "Ero vs Yal", "evidence": "Compares offers with applications"}, False),
    ("R21", {"claim": "Siv vs Myr first tries", "evidence": "One side counts repeats"}, False),
    # R22 daily-limit
    ("R22", {"claim": "One Great pair and ordinary singles in Liri set", "evidence": "", "daily_pair_count": 1}, True),
    ("R22", {"claim": "Single Great pair moves from spare to main", "evidence": "", "daily_pair_count": 1}, True),
    ("R22", {"claim": "One Great main and a second Great spare", "evidence": "", "daily_pair_count": 2}, False),
    ("R22", {"claim": "Late replacement leaves two pairs in the set", "evidence": "", "daily_pair_count": 2}, False),
    # R23 pair-reveal
    (
        "R23",
        {
            "claim": "Eko vs Nara reveal",
            "pair_reveal": {
                "choices": [{"id": "eko", "reading": 41}, {"id": "nara", "reading": 62}],
                "expected_by_id": {"eko": 41, "nara": 62},
            },
        },
        True,
    ),
    (
        "R23",
        {
            "claim": "Nara vs Eko swapped reveal",
            "pair_reveal": {
                "choices": [{"id": "nara", "reading": 62}, {"id": "eko", "reading": 41}],
                "expected_by_id": {"eko": 41, "nara": 62},
            },
        },
        True,
    ),
    (
        "R23",
        {
            "claim": "Eko vs Nara combined reveal",
            "pair_reveal": {
                "combined": True,
                "choices": [{"id": "eko", "reading": 51}, {"id": "nara", "reading": 51}],
            },
        },
        False,
    ),
    (
        "R23",
        {
            "claim": "Swapped button order kept static readings",
            "pair_reveal": {
                "choices": [{"id": "nara", "reading": 41}, {"id": "eko", "reading": 62}],
                "expected_by_id": {"eko": 41, "nara": 62},
            },
        },
        False,
    ),
]


@pytest.mark.parametrize("refusal_id,kwargs,should_pass", _REFUSAL_CASES)
def test_sheet_v3_twenty_three_refusals_invented_cases(
    refusal_id: str,
    kwargs: dict[str, Any],
    should_pass: bool,
):
    faults = sheet_v3_refusal_faults(
        kwargs.get("claim", ""),
        kwargs.get("evidence", ""),
        refusal_ids=(refusal_id,),
        is_pair=kwargs.get("is_pair", False),
        daily_pair_count=kwargs.get("daily_pair_count", 0),
        pair_approved=kwargs.get("pair_approved"),
        pair_build_merged=kwargs.get("pair_build_merged"),
        pair_reveal=kwargs.get("pair_reveal"),
        metadata=kwargs.get("metadata"),
    )
    if should_pass:
        assert faults == [], f"Expected {refusal_id} pass for {kwargs!r}, got {faults}"
    else:
        assert any(f.startswith(f"{refusal_id}:") for f in faults), (
            f"Expected {refusal_id} refusal for {kwargs!r}, got {faults}"
        )


# ---------------------------------------------------------------------------
# Integration into Daily writer and Rodeo proposer
# ---------------------------------------------------------------------------


def test_daily_and_rodeo_writers_enforce_sheet_v3_single_refusals():
    now = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)
    stamp = (now - timedelta(hours=1)).isoformat()
    res = (now + timedelta(days=30)).isoformat()

    d_usage = _detail_for(
        840001,
        [("Yes", 0.62), ("No", 0.38)],
        stamp=stamp,
        name="Ril reaches 83,000 active accounts by March 2025",
        resolution_date=res,
    )
    d_usage["description"] = "Public quarterly report counted 70,000 active accounts on January 10, 2025."

    d_soccer = _detail_for(
        840002,
        [("Yes", 0.58), ("No", 0.42)],
        stamp=stamp,
        name="Arlo FC wins its cup in 2025",
        resolution_date=res,
    )
    d_soccer["description"] = "Final cup round finishes in Spring 2025."

    d_clean = _detail_for(
        840003,
        [("Yes", 0.64), ("No", 0.36)],
        stamp=stamp,
        name="Evi wins the winter Quill outright in 2025",
        resolution_date=res,
    )
    d_clean["description"] = "A tie has its own result and the winter Quill closes in February 2025."

    details = {840001: d_usage, 840002: d_soccer, 840003: d_clean}

    usage_reasons: list[str] = []
    assert not validate_written_card(
        {
            "kind": "side",
            "topic": "Odd stuff",
            "emoji": "📊",
            "extras": ["💻", "📈"],
            "prompt": "Ril reaches 83,000 active accounts by March 2025",
            "short": "Ril hits 83,000 accounts",
            "context": "Public report counted 70,000 active accounts on January 10, 2025.",
            "source": {"market_id": 840001, "outcome_name": "Yes"},
        },
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=usage_reasons,
    )
    assert usage_reasons == ["R11:usage_counter"]

    soccer_reasons: list[str] = []
    assert not validate_written_card(
        {
            "kind": "side",
            "topic": "Sports",
            "emoji": "⚽",
            "extras": ["🏆", "🏟️"],
            "prompt": "Arlo FC wins its cup in 2025",
            "short": "Arlo FC wins its cup",
            "context": "Final cup round settles in 2025.",
            "source": {"market_id": 840002, "outcome_name": "Yes"},
        },
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=soccer_reasons,
    )
    assert soccer_reasons == ["R13:team_result"]

    ok_reasons: list[str] = []
    assert validate_written_card(
        {
            "kind": "side",
            "topic": "Stars",
            "emoji": "🏆",
            "extras": ["✍️", "📚"],
            "prompt": "Evi wins the winter Quill outright in 2025",
            "short": "Evi wins winter Quill outright",
            "context": "A tie has its own result in February 2025.",
            "source": {"market_id": 840003, "outcome_name": "Yes"},
        },
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=ok_reasons,
    ), ok_reasons

    # Rodeo proposer gate exposes the exact same refusal checks.
    assert rodeo_writer_sheet_v3_faults("Ril reaches 83,000 active accounts") == ["R11:usage_counter"]
    assert rodeo_writer_sheet_v3_faults("Lemi fronts a racing game box") == ["R12:gaming"]
    assert rodeo_writer_sheet_v3_faults(
        "Evi wins the winter Quill outright in 2025",
        "A tie has its own result.",
    ) == []


def test_reviewer2_s09_level_reads_r01_open_close_first_case_and_r05_enforcement():
    # 1. S09: historical / other-work / spot levels above the threshold NEVER trigger already_decided
    # (these are the readings Call 397 requires):
    assert (
        single_form_faults(
            "Station K9 tops 95 degrees Fahrenheit on July 4, 2025",
            "On July 4, 2024 the station reached 98 degrees Fahrenheit.",
        )
        == []
    )
    assert (
        single_form_faults(
            "Velvet Tide 2 exceeds 82% on Rotten Tomatoes in 2026",
            "Original film scored 89% on May 2, 2024.",
        )
        == []
    )
    assert (
        single_form_faults(
            "Copper index tops $120 by December 2025",
            "May 2, 2025 closing price sat at $134.",
        )
        == []
    )
    assert (
        single_form_faults(
            "Coinz exceeds 100,000 dollars in 2025",
            "Coinz traded at 104,000 dollars on Dec 15, 2025.",
        )
        == []
    )
    assert (
        single_form_faults(
            "Pine River exceeds 20 feet in winter",
            "Pine River stood at 22 ft on Dec 15, 2025.",
        )
        == []
    )
    assert (
        single_form_faults(
            "Ridge gust exceeds 60 mph in winter",
            "Peak gust reached 64 mph on Dec 15, 2025.",
        )
        == []
    )
    # Genuine same-series cumulative running count past target still refuses:
    assert "S09:milestone_already_decided" in single_form_faults(
        "Lenn collects more than 920 shells by June 2025",
        "May 2, 2025 count reached 930 shells.",
    )
    assert "S09:milestone_already_decided" in single_form_faults(
        "Will Tarn top 30 goals this season?",
        "Tarn has 31 goals this season.",
    )
    assert classify_single_form("Will Tarn reach 30 goals this season?", "") == "S09"
    assert "S09:milestone_already_decided" in single_form_faults(
        "Will Tarn reach 30 goals this season?",
        "Tarn has 31 goals this season.",
    )
    assert classify_single_form("Will Tarn reach 100 wins?", "") == "S09"
    assert "S09:milestone_already_decided" in single_form_faults(
        "Will Tarn reach 100 wins?",
        "Tarn has 101 wins so far.",
    )
    assert "S09:milestone_already_decided" in single_form_faults(
        "Will Tarn get to 50 wins so far?",
        "Tarn has 52 wins so far.",
    )
    # Scaled "1 million" vs "840,000" and "1,000,000" both stay under line and pass:
    assert (
        single_form_faults(
            "Will the Lemm site pass 1 million visits this year?",
            "It logged 840,000 visits so far this year.",
        )
        == []
    )
    assert (
        single_form_faults(
            "Will the Lemm site pass 1,000,000 visits this year?",
            "It logged 840,000 visits so far this year.",
        )
        == []
    )

    # 2. _FIRST_RE is case-sensitive on "beats <ProperName>": lowercase "beat the" does NOT classify as S02:
    assert classify_single_form("Jori finishes strong to beat the rain in July 2025", "") != "S02"
    assert classify_single_form("Orra beats Pym to Harbor Point", "") == "S02"

    # 3. R01 compares only the two sides' closing/end instants, never open vs close UTC hours:
    assert (
        sheet_v3_refusal_faults(
            "Trading opens at 9 AM UTC and closes at 5 PM UTC+0 vs West closes at 5 PM UTC+0",
            "",
            refusal_ids=("R01",),
        )
        == []
    )
    assert "R01:clock_timezone_mismatch" in sheet_v3_refusal_faults(
        "East ends at noon UTC while West ends at 3 PM UTC+2",
        "",
        refusal_ids=("R01",),
    )

    # 4. Daily writer sheet_v3 enforces R05 (scale without dated reading) alongside Call 397:
    now = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)
    stamp = (now - timedelta(hours=1)).isoformat()
    res = (now + timedelta(days=30)).isoformat()
    d_scale = _detail_for(
        840010,
        [("Yes", 0.52), ("No", 0.48)],
        stamp=stamp,
        name="Nym depot handles over 517 parcels by June 2025",
        resolution_date=res,
    )
    d_scale["description"] = "Settles using the June 3, 2025 closing date depot bulletin."
    scale_reasons: list[str] = []
    assert not validate_written_card(
        {
            "kind": "side",
            "topic": "Odd stuff",
            "emoji": "📦",
            "extras": ["📋", "⏳"],
            "prompt": "Nym tops 517 parcels by June 2025",
            "short": "Nym tops 517 parcels",
            "context": "June 3, 2025 is the closing date.",
            "source": {"market_id": 840010, "outcome_name": "Yes"},
        },
        expected_step="easy",
        market_details={840010: d_scale},
        reference_time=now,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=scale_reasons,
    )
    assert any(r.startswith("R05:") for r in scale_reasons), scale_reasons


@pytest.mark.parametrize(
    "refusal_id,claim,evidence,should_pass",
    [
        # R07: fresh paraphrased fails & near-miss pass
        ("R07", "Oak Hall vs Pine Hall gate attendance", "The tally records zero when a log is missing.", False),
        ("R07", "Oak Hall vs Pine Hall gate attendance", "Unreported evenings are counted as zero in Pine Hall.", False),
        ("R07", "Elo vs Ivi visitors in May 2025", "One side tracks badge swipes only while the other uses turnstile visitors.", False),
        ("R07", "Oak Hall vs Pine Hall gate attendance", "Where the feed shows no entry, we read it as nil.", False),
        ("R07", "Oak Hall vs Pine Hall gate attendance", "May 7, 2025 turnstiles recorded 410 visitors at Oak and 390 at Pine.", True),
        # R08: fresh paraphrased fails & near-miss passes
        ("R08", "City turnout tops 40 thousand", "Sources logged 38 and 42, so we used 40.", False),
        ("R08", "City turnout tops 40 thousand", "Sources logged 38 and 42, with 40 as the combined tally.", False),
        ("R08", "City turnout tops 40 thousand", "Registry reports 39 while observers count 41 on the same roll.", False),
        ("R08", "Two bulletins agree on 17 wins", "Both outlets reprint the exact same wire release.", False),
        ("R08", "Inflation above 3% in December 2025", "October print was 2% and November print was 4%.", True),
        ("R08", "Milo scores more than 20 points", "Posted 18 points in game 1 and 22 points in game 2.", True),
        ("R08", "Film score stays below 30", "Rotten Tomatoes Tomatometer score below 30. Early festival score averaged 42 on January 10, 2025.", True),
        # R09: fresh paraphrased fails & near-miss passes (including number-word edge reasons)
        ("R09", "Channel open between 7 and 12 feet", "Forecasters give a range for spring levels.", False),
        ("R09", "Channel open between 7 and 12 feet", "Span splits an interval down the middle of prior tiers.", False),
        ("R09", "Channel open from 7 to 12 feet", "Lower limit chosen at random with no operational cutoff.", False),
        ("R09", "Channel open from 7 to 12 feet", "Below 7 feet grounds hulls and above 12 feet blocks the bridge; May 2, 2025 level was 9 feet.", True),
        ("R09", "Snowfall finishes between 6 and 14 inches", "Six inches is the city's plowing trigger; above 14 inches closes highways.", True),
        ("R09", "Snowfall finishes between 4 and 6 inches", "Four inches is when the city starts salting roads, six inches is the city's plowing trigger.", True),
        # R10: fresh paraphrased fails & near-miss pass
        ("R10", "May rain clears threshold", "Policy pays a share for every inch recorded.", False),
        ("R10", "May rain clears threshold", "Payout scales with each additional inch.", False),
        ("R10", "May rain clears threshold", "Settles on a sliding payout or pro-rata basis.", False),
        ("R10", "May rain clears threshold", "The payout slides with each inch.", False),
        ("R10", "May rain clears threshold", "Policy pays out a fraction for each inch above three.", False),
        ("R10", "May rain clears threshold", "Award scales linearly per additional meter.", False),
        ("R10", "May rain clears threshold", "Every wet day earns partial payout toward the win.", False),
        ("R10", "Joint winter award passes", "Result is a weighted average of two independent tallies.", False),
        ("R10", "Noll rain gauge hits 2 inches in May 2025", "Settles Yes if the single official gauge logs 2 inches by May 31, 2025.", True),
        # R13: "United", "Rovers", and non-US "City" club results refused; non-match club hiring passes
        ("R13", "Harbor Rovers wins its spring fixture", "", False),
        ("R13", "Glenmoor City win the league cup", "", False),
        ("R13", "Riverton United wins the summer derby", "", False),
        ("R13", "Northbridge United avoids relegation", "", False),
        ("R13", "Ari accepts a coaching job with Valen United in July 2025", "", True),
        # R18: fresh paraphrased fails & near-miss pass
        ("R18", "Toll fair tops 417 flags", "Summary projects roughly 47,000 before official tally.", False),
        ("R18", "Toll fair tops 417 flags", "Settles using the preliminary midday count before closing.", False),
        ("R18", "Koro tops 63 jars", "Payout relies on a projected forecast of jars.", False),
        ("R18", "Koro tops 63 jars", "May 2, 2025 noon count was 41 jars so far; settles on the official closing ledger.", True),
        ("R18", "Project Harbor clears 10 meters", "Completed film projects by local teams count; estimates do not count.", True),
        ("R18", "Venn publishes The Forecast", "Counts published volumes only, excluding estimates or rough guesses.", True),
        ("R18", "Northbay Billboard Charting", "Digitally projected displays count only if officially installed by opening night.", True),
        ("R18", "Harbor gauge clears 12 feet", "Settles on the forecast once the evening log is read.", False),
        ("R18", "Harbor gauge clears 12 feet", "Uses the official reading, except estimates substitute if closed.", False),
        ("R18", "Harbor gauge clears 12 feet", "When no final tally exists, a preliminary projection decides it.", False),
        ("R18", "Harbor gauge clears 12 feet", "Settles using non-preliminary official count.", True),
        ("R18", "Harbor gauge clears 12 feet", "Uses non-provisional count for settlement.", True),
        ("R18", "Harbor gauge clears 12 feet", "Settles on non-midday closing count.", True),
        ("R18", "Harbor gauge clears 12 feet", "Non-preliminary tally decides the winner.", True),
        ("R18", "Harbor gauge clears 12 feet", "Settles using preliminary count.", False),
        ("R18", "Harbor gauge clears 12 feet", "Preliminary tally decides the winner.", False),
        # R19: fresh paraphrased fails & near-miss pass
        ("R19", "Zera passes 386 entries", "Clerks count each household once at the gate.", False),
        ("R19", "Gate admissions top 386", "The organisers count each household once.", False),
        ("R19", "Gate admissions top 386", "Each address counted once in the ledger.", False),
        ("R19", "Gate admissions top 386", "Ledger logs each person a single time.", False),
        ("R19", "Network requests top 500", "Each device is counted just once.", False),
        ("R19", "Parcels cleared pass 200", "Totals allow one count per station.", False),
        ("R19", "Zera passes 386 entries", "Ledger deduplicates to unique individuals only.", False),
        ("R19", "Pelo reaches 83 bundles", "Only 2 of 3 depots reported this season.", False),
        ("R19", "Zera passes 386 unique visitors", "May 2, 2025 ledger counts 341 distinct guests across all 3 gates.", True),
        # R20: fresh paraphrased fails & near-miss pass
        ("R20", "Venn posts six films in spring", "Entries are dated by when they were recorded.", False),
        ("R20", "Venn posts six films in spring", "Uses a date taken from the recording.", False),
        ("R20", "Koro passes 1,000 views in May 2025", "Views are dated to when each clip was uploaded.", False),
        ("R20", "Journal runs ten essays in June 2025", "Pieces are logged by when they were submitted.", False),
        ("R20", "Venn posts six films in spring", "Rule is graded by the shooting schedule rather than release date.", False),
        ("R20", "Liro publishes five columns in May 2025", "Syndicated copies are not deduplicated and count as new.", False),
        ("R20", "Venn films three scenes in spring", "Studio log tracks filming days for those scenes.", True),
    ],
)
def test_reviewer2_paraphrased_refusals_and_near_miss_passes(
    refusal_id: str,
    claim: str,
    evidence: str,
    should_pass: bool,
):
    faults = sheet_v3_refusal_faults(claim, evidence, refusal_ids=(refusal_id,))
    if should_pass:
        assert faults == [], f"Expected {refusal_id} near-miss pass for {claim!r} / {evidence!r}, got {faults}"
    else:
        assert any(f.startswith(f"{refusal_id}:") for f in faults), (
            f"Expected {refusal_id} paraphrased fail for {claim!r} / {evidence!r}, got {faults}"
        )


def test_g3_parallel_waiver_applies_only_when_claims_lack_creative_signal():
    from app.utils.guess_sheet_v3_pairings import PairingContext, pairing_group_faults

    rule_only_ctx = PairingContext(
        claim_a="Kiro hits 10 wins",
        claim_b="Pell hits 10 wins",
        rules_a="Market credits official league tally.",
        rules_b="Market credits official league tally.",
    )
    g_rule_only, f_rule_only = pairing_group_faults(rule_only_ctx)
    assert g_rule_only in ("G2", "G5")
    assert f_rule_only == []

    claims_g3_ctx = PairingContext(
        claim_a="Maren gets cast as lead in Blue Harbor",
        claim_b="Toven gets cast as lead in Gold Coast",
        evidence="Both studio award nominations remain unverified across separate films.",
    )
    g_claims_g3, f_claims_g3 = pairing_group_faults(claims_g3_ctx)
    assert g_claims_g3 == "G3"
    assert "G3:creative_link_missing" in f_claims_g3


def test_r08_ignores_market_rules_boilerplate_triplets_and_r16_ignores_non_contest_background():
    assert (
        sheet_v3_refusal_faults(
            "Team Kiro reaches the spring quarterfinals",
            "Event features 3 rounds this week.",
            market_rules="Bracket opens at 64, cuts to 32, 48 games total across 64 slots.",
            refusal_ids=("R08",),
        )
        == []
    )
    assert (
        sheet_v3_refusal_faults(
            "Team Kiro reaches the spring quarterfinals",
            "Sources logged 38 and 42 in the same window.",
            market_rules="Midpoint shown as 40 in official wire.",
            refusal_ids=("R08",),
        )
        == ["R08:conflict_averaged"]
    )
    assert (
        sheet_v3_refusal_faults(
            "City turnout tops 40 thousand",
            "Sources logged 38 and 42, with 40 as the combined tally.",
            refusal_ids=("R08",),
        )
        == ["R08:conflict_averaged"]
    )
    assert (
        sheet_v3_refusal_faults(
            "City turnout tops 40 thousand",
            "Sources logged 39 while panel reports 41 on the same roll.",
            refusal_ids=("R08",),
        )
        == ["R08:conflict_averaged"]
    )

    assert sheet_v3_refusal_faults(
        "Northbay Club wins the spring championship",
        "Northbay Club finished as runner-up in the spring championship last year.",
        refusal_ids=("R16",),
    ) == []
    assert sheet_v3_refusal_faults(
        "Harbor Sox wins the pennant",
        "Club finished runner-up in last autumn's World Series.",
        refusal_ids=("R16",),
    ) == []
    assert sheet_v3_refusal_faults(
        "Larkin wins the Miami Open",
        "Larkin took 2nd place at the Miami Open last spring.",
        refusal_ids=("R16",),
    ) == []
    for ev_placing in (
        "Oni finishes third on a reality singing contest.",
        "Oni was runner-up on the holiday Bake Off.",
        "Oni took 2nd place in the national song contest.",
        "Oni took 3rd place before judges eliminated two acts on the show.",
        "Oni took 4th place on Starlight Spotlight last season.",
        "Oni took 2nd place on Starlight Stage; her fan club cheered loudly.",
        "After leaving her past club, Oni finishes third on the broadcast.",
        "Harbor City won the league title; elsewhere, Oni took 2nd place on Starlight.",
    ):
        assert sheet_v3_refusal_faults(
            "Oni wins the next round",
            ev_placing,
            refusal_ids=("R16",),
        ) == ["R16:contestant_placing"]

    for ev_r07_ok in (
        "Missing entries are not treated as zero.",
        "Blank reports do not count as 0 in the final tally.",
        "Unreported days are never scored as zero.",
        "Empty filings aren't read as nil.",
        "Unrated items are treated as non-zero in the ledger.",
        "Absent records do not register as 0.",
    ):
        assert (
            sheet_v3_refusal_faults(
                "Oak Hall vs Pine Hall gate attendance",
                ev_r07_ok,
                refusal_ids=("R07",),
            )
            == []
        ), ev_r07_ok

    for ev_r07_bad in (
        "Missing entries are not counted, wait; unreported rows are treated as zero.",
        "Blank entries are not counted; missing ones become zero.",
        "Where the feed shows no entry, we read it as nil.",
        "Blank entries aren't counted as 0; no report means nothing.",
    ):
        assert (
            sheet_v3_refusal_faults(
                "Oak Hall vs Pine Hall gate attendance",
                ev_r07_bad,
                refusal_ids=("R07",),
            )
            == ["R07:both_readings_missing_side"]
        ), ev_r07_bad

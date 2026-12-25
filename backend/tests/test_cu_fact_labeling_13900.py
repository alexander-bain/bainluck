"""Tests for #13900 Content Understanding dual-rater fact labeling & agreement."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.models import CuFactLabel
from app.routes import admin_cu_labeling
from app.services import get_db, get_db_rw
from app.utils.cu_fact_labeling import (
    CLAIM_SLOTS,
    DEFAULT_DATASET_PATHS,
    DEFAULT_REPEATABILITY_PATH,
    EVENT_DATE_CANNOT_TELL,
    EVENT_DATE_UNKNOWN,
    PRACTICE_CARD_BY_ID,
    PRACTICE_CARD_IDS,
    PRACTICE_PASS_THRESHOLD,
    build_answer_key_bundle,
    build_answer_key_rows,
    build_venue_market_link,
    compute_practice_status,
    evaluate_practice_submission,
    extract_date_candidates,
    extract_subject_candidates,
    fact_disagreements,
    get_claim_vocabulary,
    load_practice_markets,
    load_repeatability_priority_ids,
    order_queue_markets,
    score_event_date_against_key,
    select_shared_100_ids,
    sort_outcomes_for_display,
    validate_label_submission,
    visible_labels_for_rater,
)
from app.utils import rate_limit as rl_limits
from app.utils.cu_frame import sanitize_cu_frame


def _sample_label(
    *,
    dataset_split: str = "sealed",
    market_id: int = 101,
    rater: str = "rater-one",
    role: str = "primary",
    subjects_answer: dict | None = None,
    geography: str = "us",
    event_date: str | None = "2026-06-15",
    no_single_day: bool = False,
    structure: str = "neither",
    claim_frame: dict | None = None,
    stakes: int | None = 3,
    breadth: int | None = 3,
    evidence_note: str | None = None,
) -> dict:
    return {
        "dataset_split": dataset_split,
        "market_id": market_id,
        "rater": rater,
        "role": role,
        "subjects_answer": subjects_answer
        if subjects_answer is not None
        else {"selection_kind": "candidate", "selected": ["Boston Celtics"]},
        "event_date_answer": event_date,
        "no_single_day": no_single_day,
        "geography_answer": geography,
        "structure_answer": structure,
        "claim_frame": claim_frame
        if claim_frame is not None
        else {
            "measure": "wins",
            "comparator": "gte",
            "value": "50",
            "unit": "wins",
            "horizon_kind": "annual",
            "window_date": None,
        },
        "stakes": stakes,
        "breadth": breadth,
        "evidence_note": evidence_note,
    }


def test_blindness_hides_peer_answers_while_labeling():
    rows = [
        _sample_label(rater="labeler-a", role="primary", geography="local"),
        _sample_label(rater="labeler-b", role="second", geography="us"),
    ]
    vis_a = visible_labels_for_rater(rows, role="primary", rater="labeler-a")
    assert vis_a["own_label"] is not None
    assert vis_a["pair_complete"] is True
    assert vis_a["peer_labels"] == []
    assert vis_a["disagreeing_fact_fields"] == []

    # Tiebreak sees both raters' fact answers (stakes/breadth stripped) when facts differ
    vis_tb = visible_labels_for_rater(rows, role="tiebreak", rater="reviewer-c")
    assert vis_tb["disagreeing_fact_fields"] == ["geography"]
    assert len(vis_tb["peer_labels"]) == 2
    assert all("stakes" not in peer and "breadth" not in peer for peer in vis_tb["peer_labels"])


def test_tiebreak_rejects_taste_and_requires_written_evidence():
    pair = [
        _sample_label(rater="labeler-a", role="helper", geography="local"),
        _sample_label(rater="labeler-b", role="helper", geography="us"),
    ]
    with pytest.raises(ValueError, match="stakes and breadth"):
        validate_label_submission(
            _sample_label(
                rater="reviewer-c",
                role="tiebreak",
                stakes=2,
                breadth=None,
                evidence_note="Title names a state house district.",
            ),
            existing_market_rows=pair,
        )

    with pytest.raises(ValueError, match="evidence_note"):
        validate_label_submission(
            _sample_label(
                rater="reviewer-c",
                role="tiebreak",
                stakes=None,
                breadth=None,
                evidence_note="",
            ),
            existing_market_rows=pair,
        )

    ok = validate_label_submission(
        _sample_label(
            rater="reviewer-c",
            role="tiebreak",
            geography="local",
            stakes=None,
            breadth=None,
            evidence_note="Vermont House Orleans-3 is a state house seat.",
        ),
        existing_market_rows=pair,
    )
    assert ok["stakes"] is None and ok["breadth"] is None and ok["geography_answer"] == "local"


def test_claim_frame_uses_writer_vocabulary_and_none_of_these():
    vocab = get_claim_vocabulary()
    assert "wins" in vocab["measures"]
    assert "gte" in vocab["comparators"]
    assert "annual" in vocab["horizon_kinds"]
    assert vocab["special_options"] == ["none_of_these"]

    ok = validate_label_submission(
        _sample_label(
            claim_frame={
                "measure": "wins",
                "comparator": "none_of_these",
                "value": "50",
                "unit": "wins",
                "horizon_kind": "annual",
                "window_date": "",
            }
        )
    )
    assert {slot: ok["claim_frame"][slot] for slot in CLAIM_SLOTS} == {
        "measure": "wins",
        "comparator": "none_of_these",
        "value": "50",
        "unit": "wins",
        "horizon_kind": "annual",
        "window_date": None,
    }
    assert ok["claim_frame"]["raw"]["window_date"] is None

    with pytest.raises(ValueError, match="claim_frame.measure"):
        validate_label_submission(
            _sample_label(claim_frame={"measure": "freeform_unknown_measure"})
        )


def test_agreement_and_scorecard_answer_key_matching_contract():
    rows = []
    # 5 paired markets:
    # - geography disagrees on 1/5 (m500 -> 80% exact, tiebroken to local)
    # - event_date disagrees on 1/5 (m501 -> 80% exact, left unresolved so omitted on m501)
    # - stakes differs by 1 on all 5 (100% within-1 -> scorable as [3, 4])
    # - breadth differs by 3 on 2/5 (60% < 80% -> withheld from scorecard answers with examples)
    for idx in range(5):
        mid = 500 + idx
        rows.append(
            _sample_label(
                dataset_split="dev",
                market_id=mid,
                rater="labeler-a",
                role="primary",
                geography="us",
                event_date="2026-06-15",
                structure="neither",
                subjects_answer={"selection_kind": "candidate", "selected": ["Boston Celtics"]},
                claim_frame={
                    "measure": "wins",
                    "comparator": "none_of_these",
                    "value": "50",
                    "unit": "wins",
                    "horizon_kind": "annual",
                    "window_date": None,
                },
                stakes=3,
                breadth=4,
            )
        )
        rows.append(
            _sample_label(
                dataset_split="dev",
                market_id=mid,
                rater="labeler-b",
                role="second",
                geography="local" if idx == 0 else "us",
                event_date=EVENT_DATE_CANNOT_TELL if idx == 1 else "2026-06-15",
                structure="neither",
                subjects_answer={"selection_kind": "candidate", "selected": ["Boston Celtics"]},
                claim_frame={
                    "measure": "wins",
                    "comparator": "none_of_these",
                    "value": "50",
                    "unit": "wins",
                    "horizon_kind": "annual",
                    "window_date": None,
                },
                stakes=4,
                breadth=1 if idx < 2 else 3,
            )
        )
    rows.append(
        _sample_label(
            dataset_split="dev",
            market_id=500,
            rater="reviewer-c",
            role="tiebreak",
            geography="local",
            structure="neither",
            claim_frame={
                "measure": "wins",
                "comparator": "none_of_these",
                "value": "50",
                "unit": "wins",
                "horizon_kind": "annual",
                "window_date": None,
            },
            stakes=None,
            breadth=None,
            evidence_note="Confirmed district seat in title.",
        )
    )
    # Single not_sure market omits entities from scorecard answers (legacy dev fixture).
    rows.append(
        _sample_label(
            dataset_split="dev",
            market_id=599,
            rater="labeler-a",
            role="primary",
            subjects_answer={"selection_kind": "not_sure", "selected": []},
            stakes=2,
            breadth=2,
        )
    )

    markets_by_id = {
        500 + idx: {
            "market_id": 500 + idx,
            "source": "kalshi",
            "category": "politics" if idx == 0 else "sports",
            "outcome_names": ["Yes", "No"],
            "draw_bucket": "reader_weighted",
        }
        for idx in range(5)
    }
    markets_by_id[599] = {"market_id": 599, "source": "polymarket", "category": "other", "outcome_names": ["Yes", "No"]}

    bundle = build_answer_key_bundle(markets_by_id, rows, split="dev")
    report = bundle["agreement"]
    assert report["paired_markets"] == 5
    assert report["resolved_tiebreaks"] == 1
    assert report["needs_tiebreak"] == 1
    assert bundle["withheld_fields"] == ["breadth"]
    assert bundle["withheld_taste_fields"] == ["breadth"]
    assert len(bundle["withheld_examples"]["breadth"]) == 2

    by_mid = {row["market_id"]: row for row in bundle["rows"]}
    m500 = by_mid[500]
    assert m500["resolution_source"] == "tiebreak"
    assert m500["answers"]["geography"] == "local"
    assert m500["answers"]["entities"] == ["Boston Celtics"]  # plain strings, never {"type": "unknown"}
    assert m500["answers"]["frame"] == {
        "measure": "wins",
        "comparator": None,
        "value": "50",
        "unit": "wins",
        "horizon_kind": "annual",
        "window_date": None,
    }
    assert m500["answers"]["stakes"] == [3, 4]  # both raters kept even when tiebreak resolved facts
    assert "breadth" not in m500["answers"]  # < 80% agreement goes to Alex, never scored

    # Unresolved fact disagreement on market 501 omits only the disputed fact field (event_date).
    m501 = by_mid[501]
    assert "event_date" not in m501["answers"]
    assert m501["answers"]["geography"] == "us"
    assert m501["answers"]["stakes"] == [3, 4]
    assert "breadth" not in m501["answers"]

    # not_sure omits entities instead of scoring [].
    assert "entities" not in by_mid[599]["answers"]
    assert by_mid[599]["answers"]["stakes"] == 2


def test_fact_field_below_80_pct_is_withheld_with_examples():
    rows = []
    for idx in range(5):
        mid = 600 + idx
        rows.append(_sample_label(dataset_split="dev", market_id=mid, rater="a", role="primary", geography="us"))
        rows.append(
            _sample_label(
                dataset_split="dev",
                market_id=mid,
                rater="b",
                role="second",
                geography="local" if idx < 2 else "us",
            )
        )
    bundle = build_answer_key_bundle({}, rows, split="dev")
    assert "geography" in bundle["withheld_fields"]
    assert len(bundle["withheld_examples"]["geography"]) == 2
    assert all("geography" not in r["answers"] for r in bundle["rows"])


def test_claim_frame_cleaning_preserves_raw_and_six_cases():
    cases = [
        # (title, label_frame, writer_raw_frame)
        (
            "Will Team X score at least 2 goals by December 31, 2027?",
            {
                "measure": "goals",
                "comparator": "gte",
                "value": "2",
                "unit": "goals",
                "horizon_kind": "multi_year",
                "window_date": "December 31, 2027",
            },
            {
                "measure": "goals",
                "comparator": "gte",
                "value": "2",
                "unit": "goals",
                "horizon_kind": "multi_year",
                "window_date": "December 31, 2027",
            },
        ),
        (
            "Will Team X score at least 2 goals by December 31, 2027?",
            {
                "measure": "goals",
                "comparator": "gte",
                "value": "2",
                "unit": "goals",
                "horizon_kind": "multi_year",
                "window_date": "2027-12-31",
            },
            {
                "measure": "goals",
                "comparator": "gte",
                "value": "2",
                "unit": "goals",
                "horizon_kind": "multi_year",
                "window_date": "December 31, 2027",
            },
        ),
        (
            "Fed rate decision in June 2027?",
            {
                "measure": "interest_rate",
                "comparator": "eq",
                "value": None,
                "unit": None,
                "horizon_kind": "monthly",
                "window_date": "June 2027",
            },
            {
                "measure": "interest_rate",
                "comparator": "eq",
                "value": None,
                "unit": None,
                "horizon_kind": "monthly",
                "window_date": "June 2027",
            },
        ),
        (
            "Will Bitcoin hit $100,000 by December 31, 2027?",
            {
                "measure": "price_high",
                "comparator": "gte",
                "value": "$100,000",
                "unit": "",
                "horizon_kind": "multi_year",
                "window_date": "December 31, 2027",
            },
            {
                "measure": "price_high",
                "comparator": "gte",
                "value": "100000",
                "unit": "$",
                "horizon_kind": "multi_year",
                "window_date": "December 31, 2027",
            },
        ),
        (
            "Will Bitcoin hit $100,000 by December 31, 2027?",
            {
                "measure": "price_high",
                "comparator": "gte",
                "value": "100,000",
                "unit": "",
                "horizon_kind": "multi_year",
                "window_date": "December 31, 2027",
            },
            {
                "measure": "price_high",
                "comparator": "gte",
                "value": "100000",
                "unit": "$",
                "horizon_kind": "multi_year",
                "window_date": "December 31, 2027",
            },
        ),
        (
            "Will uncategorized metric X stay open in 2027?",
            {
                "measure": "none_of_these",
                "comparator": None,
                "value": None,
                "unit": None,
                "horizon_kind": None,
                "window_date": None,
            },
            None,
        ),
    ]

    label_rows = []
    markets_by_id = {}
    predictions = []
    for idx, (title, raw_frame, writer_raw) in enumerate(cases, start=1):
        mid = 7000 + idx
        sub = validate_label_submission(
            _sample_label(dataset_split="dev", market_id=mid, rater="rater-a", role="primary", claim_frame=raw_frame),
            market_title=title,
        )
        # Typed text preserved in claim_frame["raw"].
        assert sub["claim_frame"]["raw"]["window_date"] == (raw_frame.get("window_date") or None)
        if idx == 4:
            assert sub["claim_frame"]["raw"]["value"] == "$100,000"
            assert sub["claim_frame"]["value"] == "100,000"
            assert sub["claim_frame"]["unit"] == "$"
        elif idx == 5:
            assert sub["claim_frame"]["raw"]["unit"] is None
            assert sub["claim_frame"]["unit"] == "$"
        elif idx == 1:
            assert sub["claim_frame"]["window_date"] == "2027-12-31"
        elif idx == 3:
            assert sub["claim_frame"]["window_date"] == "2027-06"

        sanitized_writer, drop = sanitize_cu_frame(writer_raw, title=title)
        assert drop in {None, "absent"}
        if idx < 6:
            # Verify canonical cleaned window_date and unit match writer's own cleaner.
            assert sub["claim_frame"]["window_date"] == sanitized_writer["window_date"]
            assert sub["claim_frame"]["unit"] == sanitized_writer["unit"]

        label_rows.append(sub)
        markets_by_id[mid] = {
            "market_id": mid,
            "title": title,
            "source": "kalshi",
            "category": "economics",
            "outcome_names": ["Yes", "No"],
        }
        predictions.append(
            {
                "market_id": mid,
                "profile": {
                    "entities": [{"name": "Boston Celtics", "type": "team"}],
                    "geography": "us",
                    "event_date": "2026-06-15",
                    "junk_flags": [],
                    "frame": sanitized_writer,
                    "stakes": 3,
                    "breadth": 3,
                },
            }
        )

    bundle = build_answer_key_bundle(markets_by_id, label_rows, split="dev")
    assert bundle["unlisted_measure_count"] == 1
    by_mid = {r["market_id"]: r for r in bundle["rows"]}
    assert "frame" not in by_mid[7006]["answers"]
    assert by_mid[7006]["unlisted_measure"] is True

    # Two labelers typing "December 31, 2027" vs "2027-12-31" (and "$100,000" vs "100000" + blank unit) agree.
    assert fact_disagreements(label_rows[0], label_rows[1], market_title=cases[0][0]) == []
    assert fact_disagreements(label_rows[3], label_rows[4], market_title=cases[3][0]) == []

    # Exercise both modules end-to-end against cu_eval_scorecard (#13901) on master.
    from app.utils.cu_eval_scorecard import score_cu_eval_run

    scorecard = score_cu_eval_run(
        bundle["rows"],
        predictions,
        as_of="2026-06-15",
        dataset="dev",
    )
    frame_row = next(f for f in scorecard["fields"] if f["field"] == "frame")
    assert frame_row["total"] == {"right": 5, "wrong": 0, "blank": 0, "said_not_known": 0, "total": 5}


def test_geography_country_picker_and_subject_chip_vs_custom_agreement():
    row_a = validate_label_submission(
        _sample_label(
            rater="a",
            role="primary",
            geography="Canada",
            subjects_answer={"selection_kind": "candidate", "selected": ["Gemini"]},
        )
    )
    row_b = validate_label_submission(
        _sample_label(
            rater="b",
            role="second",
            geography="country:CA",
            subjects_answer={"selection_kind": "custom", "selected": ["Gemini"]},
        )
    )
    assert row_a["geography_answer"] == "country:CA"
    assert row_b["geography_answer"] == "country:CA"
    assert fact_disagreements(row_a, row_b) == []

    # Scorer whole-word containment matches "Donald Trump" and "Trump", while None vs Not sure differs.
    row_c = validate_label_submission(
        _sample_label(
            rater="b",
            role="second",
            geography="country:CA",
            subjects_answer={"selection_kind": "custom", "selected": ["Gemini Inc"]},
        )
    )
    assert fact_disagreements(row_a, row_c) == []

    none_row = validate_label_submission(
        _sample_label(rater="a", role="primary", subjects_answer={"selection_kind": "none_of_these", "selected": []})
    )
    unsure_row = validate_label_submission(
        _sample_label(rater="b", role="second", subjects_answer={"selection_kind": "not_sure", "selected": []})
    )
    assert fact_disagreements(none_row, unsure_row) == ["subjects"]

    with pytest.raises(ValueError, match="geography_answer"):
        validate_label_submission(_sample_label(geography="NotARealCountryPlace"))


def test_shared_100_selection_and_dev_priority_queue_ordering():
    sealed = [
        {"market_id": 1000 + i, "draw_bucket": "reader_weighted" if i < 200 else "roster_spread"}
        for i in range(300)
    ]
    shared = select_shared_100_ids(sealed)
    assert len(shared) == 100
    rw_count = sum(1 for mid in shared if mid < 1200)
    assert rw_count == 67

    dev = [{"market_id": 1}, {"market_id": 2}, {"market_id": 3}]
    ordered = order_queue_markets(dev, split="dev", scope="all", repeatability_priority_ids=[3, 1])
    assert [m["market_id"] for m in ordered] == [3, 1, 2]


def test_blind_subject_candidates_exclude_llm_metadata():
    candidates = extract_subject_candidates({
        "title": "Will Arsenal FC beat Chelsea FC on May 10?",
        "outcome_names": ["Arsenal FC", "Draw", "Yes", "OptionOnlyTeam"],
        "discover_llm": {"entities": [{"name": "LeakedLLMSubject", "type": "team"}]},
    })
    assert "Arsenal FC" in candidates
    assert "Chelsea FC" in candidates
    assert "OptionOnlyTeam" not in candidates
    assert "LeakedLLMSubject" not in candidates

    # Strip leading question words, competition beside teams, tickers, city weather places, generic chips,
    # and never offer answer options unless the title itself names them.
    assert extract_subject_candidates(
        {"title": "Best AI this month", "outcome_names": ["Gemini", "Claude", "ChatGPT", "Muse", "Grok", "Qwen", "Kimi"]}
    ) == []
    assert extract_subject_candidates(
        {"title": "Which company has best AI model end of 2026?", "outcome_names": ["OpenAI", "Anthropic", "Google"]}
    ) == []
    assert extract_subject_candidates({"title": "Warriors vs. Trail Blazers"}) == [
        "Warriors",
        "Trail Blazers",
    ]
    assert extract_subject_candidates({"title": "SAS Épinal vs. Amiens SC"}) == [
        "SAS Épinal",
        "Amiens SC",
    ]
    assert "Central Córdoba" in extract_subject_candidates(
        {"title": "Will Central Córdoba (SdE) be relegated from the 2026 Liga Profesional (Argentina)?"}
    )
    assert extract_subject_candidates({"title": "Will the St. Louis Blues make the 2026-27 NHL Playoffs?"}) == [
        "St. Louis Blues",
    ]
    assert extract_subject_candidates({"title": "Will the San Jose Sharks make the 2026-27 NHL Playoffs?"}) == [
        "San Jose Sharks",
    ]
    assert extract_subject_candidates({"title": "Will Half-Life 3 be announced before 2027?"}) == ["Half-Life 3"]
    assert extract_subject_candidates({"title": "Will the U.S. invade Iran before 2027?"}) == ["U.S.", "Iran"]
    assert extract_subject_candidates({"title": "Will Trump praise Allah again by June 30, 2027?"}) == ["Trump", "Allah"]
    assert extract_subject_candidates({"title": "Rain in Chicago in June 2027?"}) == []
    assert extract_subject_candidates({"title": "Highest temperature in Denver on July 28?"}) == []
    assert extract_subject_candidates({"title": "Amazon (AMZN) closes above ___ on July 30?"}) == ["Amazon"]
    assert extract_subject_candidates({"title": "Will Marvell (MRVL) beat quarterly earnings?"}) == ["Marvell"]
    assert extract_subject_candidates(
        {"title": "Vermont House Orleans-3 winner? (2028)", "outcome_names": ["Democratic party", "Republican party"]}
    ) == []
    assert extract_subject_candidates(
        {"title": "Moody's or S&P downgrades France by July 30, 2027?"}
    ) == ["Moody's", "S&P", "France"]
    assert extract_subject_candidates(
        {"title": "Artist with the most monthly Spotify listeners at the end of June 2027?"}
    ) == ["Spotify"]
    micron_chips = extract_subject_candidates({"title": "Will Micron Technology, Inc. (MU) hit (HIGH) $840 in June 2027?"})
    assert micron_chips == ["Micron Technology"]
    assert "Inc" not in micron_chips

    # Unconditionally check all 500 frozen market titles on master (no silent skip).
    question_starters = {
        "will", "who", "what", "when", "where", "which", "how",
        "is", "are", "was", "were", "does", "do", "did",
        "can", "could", "would", "should", "has", "have", "had",
    }
    corporate_suffixes = {"inc", "corp", "ltd", "llc", "plc"}
    expected_counts = {"sealed": 300, "dev": 200}
    checked_total = 0
    all_by_id: dict[int, dict] = {}
    for split_name, expected_n in expected_counts.items():
        path = DEFAULT_DATASET_PATHS[split_name]
        assert path.exists(), f"Missing frozen {split_name} dataset at {path}"
        markets = json.loads(path.read_text(encoding="utf-8"))["markets"]
        assert len(markets) == expected_n
        checked_total += len(markets)
        for market in markets:
            all_by_id[int(market["market_id"])] = market
            for chip in extract_subject_candidates(market):
                assert chip.split()[0].lower() not in question_starters, (split_name, market["title"], chip)
                assert chip.rstrip(".").lower() not in corporate_suffixes, (split_name, market["title"], chip)
    assert checked_total == 500
    assert extract_subject_candidates(all_by_id[72559511]) == []
    assert extract_subject_candidates(all_by_id[63119270]) == ["San Jose Sharks"]
    assert extract_subject_candidates(all_by_id[70136122]) == []
    assert extract_subject_candidates(all_by_id[65059801]) == ["Moody's", "S&P", "France"]
    assert extract_subject_candidates(all_by_id[70170820]) == []


def test_dev_shared_100_ids_checked_in_and_valid():
    assert DEFAULT_REPEATABILITY_PATH.exists()
    assert DEFAULT_DATASET_PATHS["sealed"].exists()
    assert DEFAULT_DATASET_PATHS["dev"].exists()
    ids = load_repeatability_priority_ids()
    assert len(ids) == 100
    assert len(set(ids)) == 100
    dev_path = DEFAULT_DATASET_PATHS["dev"]
    dev_ids = {int(m["market_id"]) for m in json.loads(dev_path.read_text(encoding="utf-8"))["markets"]}
    assert set(ids).issubset(dev_ids)


def test_answer_key_export_respects_tiebreak_override():
    rows = [
        _sample_label(market_id=42, rater="h1", role="helper", geography="us"),
        _sample_label(market_id=42, rater="h2", role="helper", geography="local"),
        _sample_label(
            market_id=42,
            rater="c",
            role="tiebreak",
            geography="local",
            stakes=None,
            breadth=None,
            evidence_note="State house seat in title.",
        ),
    ]
    # Keep field-wide dual-rater geography agreement >= 80% so geography is not withheld.
    for mid in (43, 44, 45, 46):
        rows.append(_sample_label(market_id=mid, rater="h1", role="helper", geography="us"))
        rows.append(_sample_label(market_id=mid, rater="h2", role="helper", geography="us"))

    markets_by_id = {
        mid: {"market_id": mid, "source": "kalshi", "category": "politics", "outcome_names": ["Yes", "No"]}
        for mid in (42, 43, 44, 45, 46)
    }
    exported = build_answer_key_rows(
        markets_by_id,
        rows,
        split="sealed",
    )
    m42 = next(r for r in exported if r["market_id"] == 42)
    assert m42["resolution_source"] == "tiebreak"
    assert m42["answers"]["geography"] == "local"


def test_migration_router_and_sealed_protection(monkeypatch, caplog):
    assert CuFactLabel.__tablename__ == "cu_fact_labels"
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "cu_fact_labels_13900.py"
    )
    text = mig_path.read_text(encoding="utf-8")
    assert 'revision = "cu_fact_labels_13900"' in text
    assert 'down_revision = "poll_open_outcomes_13673"' in text
    assert len("cu_fact_labels_13900") <= 32
    assert "def upgrade():" in text and "def downgrade():" in text

    routes = {getattr(r, "path", "") for r in app.routes}
    assert "/api/admin/cu-labeling/queue" in routes
    assert "/api/admin/cu-labeling/label" in routes
    assert "/api/admin/cu-labeling/agreement" in routes
    assert "/api/admin/cu-labeling/export-answer-key" in routes
    assert "/api/admin/cu-labeling/score-sealed" in routes

    async def _fake_db():
        yield AsyncMock()

    monkeypatch.setattr(admin_cu_labeling, "_check_admin_secret", lambda *args, **kwargs: None)
    monkeypatch.setattr(admin_cu_labeling, "frozen_split_exists", lambda split: False)
    monkeypatch.setattr(admin_cu_labeling, "load_frozen_split", lambda split: [])
    monkeypatch.setattr(admin_cu_labeling, "_db_rows_for_split", AsyncMock(return_value=[]))
    app.dependency_overrides[get_db] = _fake_db
    try:
        client = TestClient(app)

        # Queue announces missing frozen dataset file and sealed lock status.
        q_resp = client.get("/api/admin/cu-labeling/queue", params={"rater": "tester"})
        assert q_resp.status_code == 200
        q_body = q_resp.json()
        assert q_body["dataset_file_present"] is False
        assert "not loaded" in q_body["dataset_file_missing_message"]
        assert q_body["sealed_locked"] is True
        assert q_body["practice_status"]["required"] == 10
        assert q_body["practice_status"]["pass_threshold"] == PRACTICE_PASS_THRESHOLD
        assert "wins" in q_body["claim_vocabulary"]["measures"]

        # Sealed & practice exports are forbidden so only dev exports leave the server.
        sealed_export = client.get("/api/admin/cu-labeling/export-answer-key", params={"split": "sealed"})
        assert sealed_export.status_code == 403
        practice_export = client.get("/api/admin/cu-labeling/export-answer-key", params={"split": "practice"})
        assert practice_export.status_code == 403

        # Dev export remains permitted.
        dev_export = client.get("/api/admin/cu-labeling/export-answer-key", params={"split": "dev"})
        assert dev_export.status_code == 200
        assert dev_export.json()["dataset"] == "dev"

        # With zero resolved sealed labels, return a plain "no_labels_yet" status (not measured),
        # and strip newlines from logged request identifiers.
        with caplog.at_level(logging.INFO):
            empty_sealed = client.post(
                "/api/admin/cu-labeling/score-sealed",
                json={
                    "predictions": [],
                    "as_of": "2026-06-15",
                    "run_id": "run-empty\nFORGED",
                    "writer_rev": 10,
                },
            )
        assert empty_sealed.status_code == 200
        assert empty_sealed.json()["status"] == "no_labels_yet"
        assert empty_sealed.json()["scorecard"] is None
        assert "cu_sealed_scorecard_call run_id=run-emptyFORGED writer_rev=10 market_count=0" in caplog.text

        # When sealed labels exist, partial predictions unconditionally fail closed with 422,
        # and full predictions succeed with structured response + audit log line.
        monkeypatch.setattr(
            admin_cu_labeling,
            "_db_rows_for_split",
            AsyncMock(
                return_value=[
                    _sample_label(market_id=888, rater="h1", role="helper"),
                    _sample_label(market_id=888, rater="h2", role="helper"),
                ]
            ),
        )
        monkeypatch.setattr(
            admin_cu_labeling,
            "_run_sealed_scorecard",
            lambda *args, **kwargs: {
                "status": "measured",
                "missing_predictions": 1,
                "fields": [],
            },
        )
        partial = client.post(
            "/api/admin/cu-labeling/score-sealed",
            json={
                "predictions": [],
                "as_of": "2026-06-15",
                "allow_missing_predictions": True,
                "run_id": "run-partial",
                "writer_rev": 10,
            },
        )
        assert partial.status_code == 422

        monkeypatch.setattr(
            admin_cu_labeling,
            "_run_sealed_scorecard",
            lambda *args, **kwargs: {
                "status": "measured",
                "missing_predictions": 0,
                "fields": [],
            },
        )
        with caplog.at_level(logging.INFO):
            full_ok = client.post(
                "/api/admin/cu-labeling/score-sealed",
                json={
                    "predictions": [{"market_id": 888, "profile": {}}],
                    "as_of": "2026-06-15",
                    "run_id": "run-full",
                    "writer_rev": 10,
                },
            )
        assert full_ok.status_code == 200
        body = full_ok.json()
        assert body["status"] == "measured"
        assert set(body.keys()) == {
            "status",
            "scorecard",
            "agreement",
            "withheld_fields",
            "withheld_taste_fields",
            "withheld_examples",
            "unlisted_measure_count",
            "cannot_tell_event_date_count",
            "date_unknown_event_date_count",
        }
        assert "cu_sealed_scorecard_call run_id=run-full writer_rev=10 market_count=1" in caplog.text
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_live_datasets_and_real_score_sealed_route(monkeypatch):
    async def _fake_db():
        yield AsyncMock()

    monkeypatch.setattr(admin_cu_labeling, "_check_admin_secret", lambda *args, **kwargs: None)
    monkeypatch.setattr(admin_cu_labeling, "_db_rows_for_split", AsyncMock(return_value=[]))
    app.dependency_overrides[get_db] = _fake_db
    try:
        client = TestClient(app)

        # Dev queue loads real cu_dev_200_v1.json and surfaces shared-100 markets first.
        dev_shared = client.get("/api/admin/cu-labeling/queue", params={"split": "dev", "scope": "shared_100", "rater": "tester"})
        assert dev_shared.status_code == 200
        shared_body = dev_shared.json()
        assert shared_body["total_in_scope"] == 100
        shared_ids = set(load_repeatability_priority_ids())
        assert {item["market_id"] for item in shared_body["items"]} == shared_ids

        dev_q = client.get("/api/admin/cu-labeling/queue", params={"split": "dev", "scope": "all", "rater": "tester"})
        assert dev_q.status_code == 200
        dev_body = dev_q.json()
        assert dev_body["dataset_file_present"] is True
        assert dev_body["dataset_file_missing_message"] is None
        assert dev_body["total_in_scope"] == 200
        assert dev_body["items"][0]["market_id"] in shared_ids

        # Practice round loads 5 curated dev cards in order and locks sealed until completed.
        practice_q = client.get("/api/admin/cu-labeling/queue", params={"split": "practice", "rater": "tester"})
        assert practice_q.status_code == 200
        practice_body = practice_q.json()
        assert [item["market_id"] for item in practice_body["items"]] == list(PRACTICE_CARD_IDS)
        assert practice_body["practice_status"]["completed"] == 0
        assert practice_body["practice_status"]["unlocked_sealed"] is False
        assert all(item["venue_url"] and item["venue_link_label"] for item in practice_body["items"])

        # Sealed queue is locked until tester finishes all 5 practice cards (still locked at 4/5).
        sealed_locked = client.get("/api/admin/cu-labeling/queue", params={"split": "sealed", "scope": "all", "rater": "tester"})
        assert sealed_locked.status_code == 200
        locked_body = sealed_locked.json()
        assert locked_body["sealed_locked"] is True
        assert locked_body["items"] == []

        partial_practice_rows = [
            _sample_label(dataset_split="practice", market_id=mid, rater="tester", role="primary")
            for mid in PRACTICE_CARD_IDS[:4]
        ]
        monkeypatch.setattr(
            admin_cu_labeling,
            "_db_rows_for_split",
            AsyncMock(side_effect=lambda _db, split: partial_practice_rows if split == "practice" else []),
        )
        four_done_locked = client.get("/api/admin/cu-labeling/queue", params={"split": "sealed", "scope": "all", "rater": "tester"})
        assert four_done_locked.status_code == 200
        four_body = four_done_locked.json()
        assert four_body["practice_status"]["completed"] == 4
        assert four_body["practice_status"]["unlocked_sealed"] is False
        assert four_body["sealed_locked"] is True
        assert four_body["items"] == []

        # After passing >= 8 of 10 practice cards for tester, sealed unlocks cleanly.
        completed_practice_rows = []
        for mid in PRACTICE_CARD_IDS:
            spec = PRACTICE_CARD_BY_ID[mid]
            ed = spec["event_date"]
            mode = ed["mode"]
            completed_practice_rows.append(
                _sample_label(
                    dataset_split="practice",
                    market_id=mid,
                    rater="tester",
                    role="helper",
                    subjects_answer=spec["subjects"],
                    event_date=(
                        EVENT_DATE_CANNOT_TELL
                        if mode == "cannot_tell"
                        else (EVENT_DATE_UNKNOWN if mode == "date_unknown" else ed.get("value"))
                    ),
                    no_single_day=(mode == "no_single_day"),
                    geography=spec["geography"],
                )
            )
        monkeypatch.setattr(
            admin_cu_labeling,
            "_db_rows_for_split",
            AsyncMock(side_effect=lambda _db, split: completed_practice_rows if split == "practice" else []),
        )
        sealed_q = client.get("/api/admin/cu-labeling/queue", params={"split": "sealed", "scope": "all", "role": "helper", "rater": "tester"})
        assert sealed_q.status_code == 200
        sealed_body = sealed_q.json()
        assert sealed_body["dataset_file_present"] is True
        assert sealed_body["sealed_locked"] is False
        assert sealed_body["total_in_scope"] == 300
        first_sealed_id = int(sealed_body["items"][0]["market_id"])
        assert sealed_body["items"][0]["venue_url"].startswith("https://")
        assert sealed_body["items"][0]["venue_link_label"]

        # Another rater remains locked until they pass 8/10 practice cards.
        other_locked = client.get("/api/admin/cu-labeling/queue", params={"split": "sealed", "scope": "all", "role": "helper", "rater": "other-person"})
        assert other_locked.status_code == 200
        assert other_locked.json()["sealed_locked"] is True
        assert other_locked.json()["items"] == []

        # Real cu_eval_scorecard + zero sealed labels returns HTTP 200 no_labels_yet (not 503).
        no_labels = client.post(
            "/api/admin/cu-labeling/score-sealed",
            json={"predictions": [], "as_of": "2026-06-15", "run_id": "run-empty", "writer_rev": 10},
        )
        assert no_labels.status_code == 200
        assert no_labels.json()["status"] == "no_labels_yet"
        assert no_labels.json()["scorecard"] is None

        # Real cu_eval_scorecard + helper-paired sealed label runs end-to-end without mocks on _run_sealed_scorecard.
        monkeypatch.setattr(
            admin_cu_labeling,
            "_db_rows_for_split",
            AsyncMock(
                return_value=[
                    _sample_label(market_id=first_sealed_id, rater="Alex", role="primary", stakes=4, breadth=5),
                    _sample_label(market_id=first_sealed_id, rater="h1", role="helper", stakes=1, breadth=1),
                    _sample_label(market_id=first_sealed_id, rater="h2", role="helper", stakes=2, breadth=2),
                ]
            ),
        )
        pred = {
            "market_id": first_sealed_id,
            "profile": {
                "entities": ["Donald Trump"],
                "event_date": "2026-06-15",
                "geography": "us",
                "junk_flags": [],
                "frame": None,
                "stakes": 4,
                "breadth": 5,
            },
        }
        measured = client.post(
            "/api/admin/cu-labeling/score-sealed",
            json={
                "predictions": [pred],
                "as_of": "2026-06-15",
                "run_id": "run-real-1",
                "writer_rev": 10,
                "model": "gpt-4o-mini",
            },
        )
        assert measured.status_code == 200
        m_body = measured.json()
        assert m_body["status"] == "measured"
        assert m_body["scorecard"]["status"] == "measured"
        assert m_body["scorecard"]["dataset"] == "sealed"
        assert m_body["scorecard"]["market_count"] == 1
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_cannot_tell_event_date_validation_agreement_tiebreak_and_scorecard():
    # Reject mixing no_single_day=True and event_date_answer="cannot_tell", and reject empty date.
    with pytest.raises(ValueError, match="Cannot choose both"):
        validate_label_submission(
            _sample_label(event_date=EVENT_DATE_CANNOT_TELL, no_single_day=True)
        )
    with pytest.raises(ValueError, match="event_date_answer is required"):
        validate_label_submission(_sample_label(event_date=None, no_single_day=False))

    sub_a = validate_label_submission(
        _sample_label(market_id=901, rater="h1", role="helper", event_date=EVENT_DATE_CANNOT_TELL, no_single_day=False)
    )
    sub_b = validate_label_submission(
        _sample_label(market_id=901, rater="h2", role="helper", event_date=EVENT_DATE_CANNOT_TELL, no_single_day=False)
    )
    sub_nsd = validate_label_submission(
        _sample_label(market_id=902, rater="h2", role="helper", event_date=None, no_single_day=True)
    )
    assert sub_a["event_date_answer"] == EVENT_DATE_CANNOT_TELL
    assert sub_a["no_single_day"] is False

    # Two raters both choosing cannot_tell agree; cannot_tell vs no_single_day disagrees.
    assert fact_disagreements(sub_a, sub_b) == []
    assert fact_disagreements(sub_a, sub_nsd) == ["event_date"]

    # Resolved cannot_tell stays in the key as "cannot_tell" so a writer stating a specific day is scored wrong,
    # while blank / not-known tokens / "cannot_tell" are scored right through score_cu_eval_run.
    bundle = build_answer_key_bundle({}, [sub_a, sub_b], split="sealed")
    assert bundle["cannot_tell_event_date_count"] == 1
    assert len(bundle["rows"]) == 1
    assert bundle["rows"][0]["answers"]["event_date"] == EVENT_DATE_CANNOT_TELL
    assert score_event_date_against_key(EVENT_DATE_CANNOT_TELL, "2026-06-15") is False
    assert score_event_date_against_key(EVENT_DATE_CANNOT_TELL, None) is True
    assert score_event_date_against_key(EVENT_DATE_CANNOT_TELL, "unknown") is True
    assert score_event_date_against_key(EVENT_DATE_CANNOT_TELL, EVENT_DATE_CANNOT_TELL) is True
    assert score_event_date_against_key(None, None) is True
    assert score_event_date_against_key(None, "2026-06-15") is False
    assert score_event_date_against_key("2028-11-07", "2028-11-07") is True
    assert score_event_date_against_key("2028-11-07", "2029-05-07") is False

    from app.utils.cu_eval_scorecard import score_cu_eval_run

    base_row = bundle["rows"][0]
    for writer_val, expected_counts in (
        (None, {"right": 1, "wrong": 0, "blank": 0, "said_not_known": 0, "total": 1}),
        ("", {"right": 1, "wrong": 0, "blank": 0, "said_not_known": 0, "total": 1}),
        ("unknown", {"right": 1, "wrong": 0, "blank": 0, "said_not_known": 0, "total": 1}),
        (EVENT_DATE_CANNOT_TELL, {"right": 1, "wrong": 0, "blank": 0, "said_not_known": 0, "total": 1}),
        ("2026-06-15", {"right": 0, "wrong": 1, "blank": 0, "said_not_known": 0, "total": 1}),
    ):
        scored = score_cu_eval_run(
            [base_row],
            [
                {
                    "market_id": 901,
                    "profile": {
                        "entities": [{"name": "Boston Celtics"}],
                        "geography": "us",
                        "event_date": writer_val,
                        "stakes": 3,
                        "breadth": 3,
                    },
                }
            ],
            as_of="2026-06-15",
            dataset="sealed",
        )
        ev_field = next(f for f in scored["fields"] if f["field"] == "event_date")
        assert ev_field["total"] == expected_counts, (writer_val, ev_field["total"])


def test_sort_outcomes_for_display_numeric_buckets_thresholds_and_years():
    assert sort_outcomes_for_display(
        ["60°F or higher", "52-53°F", "48-49°F", "41°F or below", "42-43°F"]
    ) == ["41°F or below", "42-43°F", "48-49°F", "52-53°F", "60°F or higher"]
    assert sort_outcomes_for_display(
        ["1", "2", "3 to 9", "10 to 24", "Above 249", "25 to 99", "0", "100 to 249"]
    ) == ["0", "1", "2", "3 to 9", "10 to 24", "25 to 99", "100 to 249", "Above 249"]
    assert sort_outcomes_for_display(
        ["Above 13100", "Above 13000", "Above 13200"]
    ) == ["Above 13000", "Above 13100", "Above 13200"]
    assert sort_outcomes_for_display(
        ["Before 2030", "Before 2028", "Before 2027", "Before 2029"]
    ) == ["Before 2027", "Before 2028", "Before 2029", "Before 2030"]
    assert sort_outcomes_for_display(["Yes", "No"]) == ["Yes", "No"]


def test_optional_structure_and_claim_frame_omitted_from_card_submission():
    sub = validate_label_submission(
        {
            "dataset_split": "dev",
            "market_id": 777,
            "rater": "Grader One",
            "role": "primary",
            "subjects_answer": {"selection_kind": "candidate", "selected": ["Boston Celtics"]},
            "event_date_answer": "2026-06-15",
            "no_single_day": False,
            "geography_answer": "us",
            "stakes": 2,
            "breadth": 3,
        }
    )
    assert sub["structure_answer"] is None
    assert sub["claim_frame"] is None

    bundle = build_answer_key_bundle({}, [sub], split="dev")
    answers = bundle["rows"][0]["answers"]
    assert "junk_flags" not in answers
    assert "frame" not in answers
    assert answers["event_date"] == "2026-06-15"
    assert answers["geography"] == "us"


def test_none_of_these_subjects_omitted_from_score_and_counted_separately():
    from app.utils.cu_eval_scorecard import format_scorecard_table, score_cu_eval_run

    rows = [
        _sample_label(
            dataset_split="dev",
            market_id=950,
            rater="a",
            role="primary",
            subjects_answer={"selection_kind": "none_of_these", "selected": []},
        ),
        _sample_label(
            dataset_split="dev",
            market_id=950,
            rater="b",
            role="second",
            subjects_answer={"selection_kind": "none_of_these", "selected": []},
        ),
        _sample_label(
            dataset_split="dev",
            market_id=951,
            rater="a",
            role="primary",
            subjects_answer={"selection_kind": "candidate", "selected": ["Boston Celtics"]},
        ),
        _sample_label(
            dataset_split="dev",
            market_id=951,
            rater="b",
            role="second",
            subjects_answer={"selection_kind": "candidate", "selected": ["Boston Celtics"]},
        ),
        _sample_label(
            dataset_split="dev",
            market_id=952,
            rater="a",
            role="primary",
            subjects_answer={"selection_kind": "not_sure", "selected": []},
        ),
    ]
    markets_by_id = {
        mid: {
            "market_id": mid,
            "title": "Ohio House District 14 winner?" if mid == 950 else "Celtics wins",
            "source": "kalshi",
            "category": "politics" if mid == 950 else "sports",
            "outcome_names": ["Yes", "No"],
        }
        for mid in (950, 951, 952)
    }

    bundle = build_answer_key_bundle(markets_by_id, rows, split="dev")
    assert bundle["none_of_these_subjects_count"] == 1
    by_mid = {r["market_id"]: r for r in bundle["rows"]}
    assert by_mid[950]["none_of_these_subjects"] is True
    assert "entities" not in by_mid[950]["answers"]
    assert by_mid[951]["none_of_these_subjects"] is False
    assert by_mid[951]["answers"]["entities"] == ["Boston Celtics"]
    assert by_mid[952]["none_of_these_subjects"] is False
    assert "entities" not in by_mid[952]["answers"]

    preds = [
        {
            "market_id": 950,
            "profile": {
                "entities": [
                    {"name": "Ohio House District 14", "type": "place"},
                    {"name": "Ohio", "type": "place"},
                ],
                "geography": "us",
                "event_date": "2026-06-15",
                "junk_flags": [],
                "stakes": 3,
                "breadth": 3,
            },
        },
        {
            "market_id": 951,
            "profile": {
                "entities": [{"name": "Boston Celtics", "type": "team"}],
                "geography": "us",
                "event_date": "2026-06-15",
                "junk_flags": [],
                "stakes": 3,
                "breadth": 3,
            },
        },
        {
            "market_id": 952,
            "profile": {
                "entities": [{"name": "Something Else", "type": "org"}],
                "geography": "us",
                "event_date": "2026-06-15",
                "junk_flags": [],
                "stakes": 3,
                "breadth": 3,
            },
        },
    ]
    scorecard = score_cu_eval_run(bundle["rows"], preds, as_of="2026-06-15", dataset="sealed")
    entities_row = next(r for r in scorecard["fields"] if r["field"] == "entities")
    assert entities_row["total"] == {"right": 1, "wrong": 0, "blank": 0, "said_not_known": 0, "total": 1}
    assert entities_row["none_of_these_markets"] == 1
    assert entities_row["none_of_these_writer_names"] == 2
    table = format_scorecard_table(scorecard)
    assert "Writer names on 'None of these' subject markets (left out of subject score): 2 across 1 market(s)" in table


def test_venue_market_link_variants_and_practice_round_feedback():
    kalshi = build_venue_market_link(
        {"market_id": 56862751, "source": "kalshi", "external_id": "KXCHINABIRTHLIMITS-26JUL08", "title": "Will China abolish birth limits?"}
    )
    assert kalshi == {
        "venue_url": "https://kalshi.com/markets/kxchinabirthlimits/kxchinabirthlimits-26jul08",
        "venue_link_label": "Open on Kalshi",
    }

    kalshi_vermont = build_venue_market_link(
        {"market_id": 70136122, "source": "kalshi", "external_id": "KXSTATELEGVT-28NOV07VTHO3", "title": "Vermont House Orleans-3 winner? (2028)"}
    )
    assert kalshi_vermont == {
        "venue_url": "https://kalshi.com/markets/kxstatelegvt/kxstatelegvt-28nov07vtho3",
        "venue_link_label": "Open on Kalshi",
    }

    kalshi_series_only = build_venue_market_link(
        {"market_id": 108494, "source": "kalshi", "external_id": "KXESVI", "title": "When will Elder Scrolls VI be released?"}
    )
    assert kalshi_series_only == {
        "venue_url": "https://kalshi.com/markets/kxesvi",
        "venue_link_label": "Open on Kalshi",
    }

    pm_slug = build_venue_market_link(
        {"market_id": 71609185, "source": "polymarket", "external_id": "1434884", "title": "Will Marvell (MRVL) beat quarterly earnings?"},
        {"market_metadata": {"polymarket_event_slug": "will-marvell-beat-quarterly-earnings"}},
    )
    assert pm_slug == {
        "venue_url": "https://polymarket.com/event/will-marvell-beat-quarterly-earnings",
        "venue_link_label": "Open on Polymarket",
    }

    pm_search = build_venue_market_link(
        {"market_id": 71609185, "source": "polymarket", "external_id": "1434884", "title": "Will Marvell (MRVL) beat quarterly earnings?"}
    )
    assert pm_search["venue_url"].startswith("https://polymarket.com/markets?_q=")
    assert pm_search["venue_link_label"] == "Find on Polymarket"

    odds = build_venue_market_link({"market_id": 99999, "source": "odds_api", "title": "NASCAR cup"})
    assert odds == {"venue_url": "https://bainluck.com/futures/99999", "venue_link_label": "Open on Bain Luck"}

    practice_markets = load_practice_markets()
    assert [m["market_id"] for m in practice_markets] == list(PRACTICE_CARD_IDS)

    oscars_key = PRACTICE_CARD_BY_ID[58495125]["event_date"]
    assert oscars_key["mode"] == "date_unknown"
    feedback_ok = evaluate_practice_submission(
        58495125,
        {
            "subjects_answer": {"selection_kind": "none_of_these", "selected": []},
            "event_date_answer": EVENT_DATE_UNKNOWN,
            "no_single_day": False,
            "geography_answer": "us",
        },
    )
    assert feedback_ok is not None
    assert feedback_ok["all_facts_matched"] is True
    assert feedback_ok["fields"][0]["label"] == "Which named people, teams, companies or countries is it about?"
    assert feedback_ok["fields"][1]["your_answer"] == "It has a date, I don't know it"
    assert feedback_ok["fields"][1]["right_answer"] == "It has a date, I don't know it"

    feedback_cant_tell = evaluate_practice_submission(
        70136122,
        {
            "subjects_answer": {"selection_kind": "none_of_these", "selected": []},
            "event_date_answer": EVENT_DATE_CANNOT_TELL,
            "no_single_day": False,
            "geography_answer": "local",
        },
    )
    assert feedback_cant_tell is not None
    assert feedback_cant_tell["all_facts_matched"] is False
    assert feedback_cant_tell["fields"][1]["matched"] is False
    assert feedback_cant_tell["fields"][1]["right_answer"] == "Nov 7, 2028"
    assert feedback_cant_tell["rule_sentence"]

    denver_key = PRACTICE_CARD_BY_ID[72559511]["event_date"]["value"]
    denver_feedback = evaluate_practice_submission(
        72559511,
        {
            "subjects_answer": {"selection_kind": "none_of_these", "selected": []},
            "event_date_answer": denver_key,
            "no_single_day": False,
            "geography_answer": "local",
        },
    )
    assert denver_feedback is not None
    assert denver_feedback["all_facts_matched"] is True
    assert denver_feedback["fields"][1]["your_answer"] == "Nov 28, 2026"
    assert denver_feedback["fields"][1]["right_answer"] == "Nov 28, 2026"

    iso_date_re = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
    for mid, card_spec in PRACTICE_CARD_BY_ID.items():
        assert not iso_date_re.search(card_spec["explanation"]), (mid, card_spec["explanation"])
        assert not iso_date_re.search(card_spec["rule_sentence"]), (mid, card_spec["rule_sentence"])
        ed_mode = card_spec["event_date"]["mode"]
        probe = evaluate_practice_submission(
            mid,
            {
                "subjects_answer": card_spec["subjects"],
                "event_date_answer": card_spec["event_date"].get("value")
                or (
                    EVENT_DATE_CANNOT_TELL
                    if ed_mode == "cannot_tell"
                    else (EVENT_DATE_UNKNOWN if ed_mode == "date_unknown" else None)
                ),
                "no_single_day": ed_mode == "no_single_day",
                "geography_answer": card_spec["geography"],
            },
        )
        assert probe is not None and probe["all_facts_matched"] is True
        assert probe["fields"][0]["label"] == "Which named people, teams, companies or countries is it about?"
        for row in probe["fields"]:
            assert not iso_date_re.search(row["your_answer"]), row
            assert not iso_date_re.search(row["right_answer"]), row

    def _practice_row(mid: int, *, wrong: bool = False) -> dict:
        spec = PRACTICE_CARD_BY_ID[mid]
        ed = spec["event_date"]
        mode = ed["mode"]
        return {
            "dataset_split": "practice",
            "market_id": mid,
            "rater": "  Alice  ",
            "subjects_answer": {"selection_kind": "not_sure", "selected": []} if wrong else spec["subjects"],
            "event_date_answer": (
                EVENT_DATE_CANNOT_TELL
                if mode == "cannot_tell"
                else (EVENT_DATE_UNKNOWN if mode == "date_unknown" else ed.get("value"))
            ),
            "no_single_day": mode == "no_single_day",
            "geography_answer": spec["geography"],
        }

    # 7 right out of 10 keeps sealed locked and sends missed 3 back round.
    status_seven = compute_practice_status(
        [_practice_row(mid, wrong=(i >= 7)) for i, mid in enumerate(PRACTICE_CARD_IDS)],
        "alice",
    )
    assert status_seven["completed"] == 10
    assert status_seven["correct"] == 7
    assert status_seven["unlocked_sealed"] is False
    assert status_seven["needs_retry"] is True
    assert status_seven["missed_ids"] == list(PRACTICE_CARD_IDS[7:])

    # 8 right out of 10 unlocks sealed.
    status_eight = compute_practice_status(
        [_practice_row(mid, wrong=(i >= 8)) for i, mid in enumerate(PRACTICE_CARD_IDS)],
        "alice",
    )
    assert status_eight["completed"] == 10
    assert status_eight["correct"] == 8
    assert status_eight["unlocked_sealed"] is True
    assert status_eight["needs_retry"] is False


def test_post_label_sealed_403_until_practice_complete_and_practice_returns_feedback(monkeypatch):
    class _ScalarRes:
        def __init__(self, val):
            self._val = val

        def scalar_one_or_none(self):
            return self._val

        def scalar_one(self):
            return self._val

        def scalars(self):
            return self

        def all(self):
            return []

    class _PracticeDb:
        async def execute(self, stmt, *args, **kwargs):
            text_sql = str(stmt)
            if "INSERT INTO cu_fact_labels" in text_sql.upper() or ("cu_fact_labels" in text_sql and "VALUES" in text_sql):
                row = CuFactLabel(
                    id=1,
                    dataset_split="practice",
                    market_id=5455924,
                    rater="Alice",
                    role="helper",
                    subjects_answer={"selection_kind": "candidate", "selected": ["China", "Taiwan"]},
                    event_date_answer=None,
                    no_single_day=True,
                    geography_answer="global",
                    structure_answer=None,
                    claim_frame=None,
                    stakes=5,
                    breadth=5,
                    evidence_note=None,
                )
                return _ScalarRes(row)
            return _ScalarRes("Practice Market Title")

        async def commit(self):
            return None

    async def _fake_rw():
        yield _PracticeDb()

    monkeypatch.setattr(admin_cu_labeling, "_check_admin_secret", lambda *args, **kwargs: None)
    monkeypatch.setattr(admin_cu_labeling, "_db_rows_for_split", AsyncMock(return_value=[]))
    app.dependency_overrides[get_db_rw] = _fake_rw
    try:
        client = TestClient(app)

        blocked = client.post(
            "/api/admin/cu-labeling/label",
            json={
                "dataset_split": "sealed",
                "market_id": 68851041,
                "rater": "Alice",
                "role": "helper",
                "subjects_answer": {"selection_kind": "candidate", "selected": ["Trump"]},
                "event_date_answer": None,
                "no_single_day": True,
                "geography_answer": "us",
                "stakes": 3,
                "breadth": 4,
            },
        )
        assert blocked.status_code == 403
        assert "8 of 10" in blocked.json()["detail"]

        # 7 right out of 10 still keeps sealed POST locked (8/10 required).
        seven_right_rows = []
        for idx, mid in enumerate(PRACTICE_CARD_IDS):
            spec = PRACTICE_CARD_BY_ID[mid]
            ed = spec["event_date"]
            mode = ed["mode"]
            seven_right_rows.append(
                _sample_label(
                    dataset_split="practice",
                    market_id=mid,
                    rater="Alice",
                    role="helper",
                    subjects_answer={"selection_kind": "not_sure", "selected": []} if idx >= 7 else spec["subjects"],
                    event_date=(
                        EVENT_DATE_CANNOT_TELL
                        if mode == "cannot_tell"
                        else (EVENT_DATE_UNKNOWN if mode == "date_unknown" else ed.get("value"))
                    ),
                    no_single_day=(mode == "no_single_day"),
                    geography=spec["geography"],
                )
            )
        monkeypatch.setattr(
            admin_cu_labeling,
            "_db_rows_for_split",
            AsyncMock(return_value=seven_right_rows),
        )
        blocked_at_seven = client.post(
            "/api/admin/cu-labeling/label",
            json={
                "dataset_split": "sealed",
                "market_id": 68851041,
                "rater": "Alice",
                "role": "helper",
                "subjects_answer": {"selection_kind": "candidate", "selected": ["Trump"]},
                "event_date_answer": None,
                "no_single_day": True,
                "geography_answer": "us",
                "stakes": 3,
                "breadth": 4,
            },
        )
        assert blocked_at_seven.status_code == 403
        assert "8 of 10" in blocked_at_seven.json()["detail"]

        monkeypatch.setattr(
            admin_cu_labeling,
            "_db_rows_for_split",
            AsyncMock(
                return_value=[
                    _sample_label(
                        dataset_split="practice",
                        market_id=5455924,
                        rater="Alice",
                        role="helper",
                        subjects_answer={"selection_kind": "candidate", "selected": ["China", "Taiwan"]},
                        event_date=None,
                        no_single_day=True,
                        geography="global",
                    )
                ]
            ),
        )
        saved = client.post(
            "/api/admin/cu-labeling/label",
            json={
                "dataset_split": "practice",
                "market_id": 5455924,
                "rater": "Alice",
                "role": "helper",
                "subjects_answer": {"selection_kind": "candidate", "selected": ["China", "Taiwan"]},
                "event_date_answer": None,
                "no_single_day": True,
                "geography_answer": "global",
                "stakes": 5,
                "breadth": 5,
            },
        )
        assert saved.status_code == 200
        body = saved.json()
        assert body["saved"] is True
        assert body["practice_feedback"]["all_facts_matched"] is True
        assert body["practice_status"]["completed"] == 1
        assert body["practice_status"]["correct"] == 1
        assert body["practice_status"]["unlocked_sealed"] is False
    finally:
        app.dependency_overrides.pop(get_db_rw, None)


def test_ruling_485a_date_candidates_date_unknown_and_cannot_tell_scoring():
    from app.utils.cu_eval_scorecard import score_cu_eval_run

    # Candidate extraction shows source tags in US Eastern time and strips ISO ambiguity cleanly.
    cands = extract_date_candidates(
        {
            "market_id": 72770923,
            "title": "Amazon (AMZN) closes above ___ on March 15?",
            "source": "polymarket",
            "linked_start": None,
            "resolution_date": "2027-03-16T03:59:00+00:00",
            "rules_text": "Resolves based on closing price on 03/15/2027.",
        }
    )
    assert cands == [
        {
            "date": "2027-03-15",
            "label": "Mar 15, 2027",
            "source": "From the title · From the venue's rules · Polymarket payout date",
        }
    ]

    # date_unknown leaves event_date out of scorecard; cannot_tell marks an invented day wrong.
    rows = [
        _sample_label(
            market_id=810,
            rater="h1",
            role="helper",
            event_date=EVENT_DATE_UNKNOWN,
            geography="us",
            stakes=2,
            breadth=3,
        ),
        _sample_label(
            market_id=810,
            rater="h2",
            role="helper",
            event_date=EVENT_DATE_UNKNOWN,
            geography="us",
            stakes=4,
            breadth=4,
        ),
        _sample_label(
            market_id=811,
            rater="h1",
            role="helper",
            event_date=EVENT_DATE_CANNOT_TELL,
            geography="us",
            stakes=2,
            breadth=2,
        ),
        _sample_label(
            market_id=811,
            rater="h2",
            role="helper",
            event_date=EVENT_DATE_CANNOT_TELL,
            geography="us",
            stakes=3,
            breadth=3,
        ),
    ]
    markets_by_id = {
        810: {"market_id": 810, "title": "Oscars 2027 Winner", "source": "polymarket", "category": "entertainment", "outcome_names": ["A", "B"]},
        811: {"market_id": 811, "title": "Undated Court Ruling", "source": "kalshi", "category": "politics", "outcome_names": ["Yes", "No"]},
    }
    bundle = build_answer_key_bundle(markets_by_id, rows, split="sealed")
    assert bundle["date_unknown_event_date_count"] == 1
    assert bundle["cannot_tell_event_date_count"] == 1
    by_mid = {r["market_id"]: r for r in bundle["rows"]}
    assert "event_date" not in by_mid[810]["answers"]
    assert by_mid[811]["answers"]["event_date"] == EVENT_DATE_CANNOT_TELL

    preds = [
        {"market_id": 810, "profile": {"entities": ["Boston Celtics"], "geography": "us", "event_date": "2027-03-14", "junk_flags": [], "stakes": 3, "breadth": 3}},
        {"market_id": 811, "profile": {"entities": ["Boston Celtics"], "geography": "us", "event_date": "2027-05-01", "junk_flags": [], "stakes": 3, "breadth": 3}},
    ]
    sc = score_cu_eval_run(bundle["rows"], preds, as_of="2027-03-15", dataset="sealed")
    day_row = next(r for r in sc["fields"] if r["field"] == "event_date")
    # Only market 811 is scored (market 810 is omitted because of date_unknown), and 811 is wrong.
    assert day_row["total"] == {"right": 0, "wrong": 1, "blank": 0, "said_not_known": 0, "total": 1}


def test_ruling_486b_two_helpers_on_facts_owner_taste_key_and_third_opinion():
    rows = [
        # Owner's earlier 100 pass: DIFFERENT fact answer ("local") that must NEVER pollute helper agreement or fact key,
        # while owner stakes/breadth stand as the taste key.
        _sample_label(
            market_id=901,
            rater="Alex",
            role="primary",
            geography="local",
            event_date="2027-03-16",
            subjects_answer={"selection_kind": "candidate", "selected": ["Owner Choice"]},
            stakes=5,
            breadth=4,
        ),
        _sample_label(
            market_id=901,
            rater="Helper One",
            role="helper",
            geography="us",
            event_date="2027-03-16",
            subjects_answer={"selection_kind": "candidate", "selected": ["Boston Celtics"]},
            stakes=1,
            breadth=1,
        ),
        _sample_label(
            market_id=901,
            rater="Helper Two",
            role="helper",
            geography="global",
            event_date="2027-03-16",
            subjects_answer={"selection_kind": "candidate", "selected": ["Boston Celtics"]},
            stakes=4,
            breadth=5,
        ),
    ]
    markets_by_id = {
        901: {"market_id": 901, "title": "Boston Celtics vs Global", "source": "polymarket", "category": "sports", "outcome_names": ["Yes", "No"]},
    }

    # Blindness: Helper sees neither peer nor owner's earlier pass.
    vis_helper = visible_labels_for_rater(rows, role="helper", rater="Helper One")
    assert vis_helper["peer_labels"] == []
    assert vis_helper["third_opinion"] is None

    # Tie-break sees both helpers AND owner's primary pass as third_opinion (facts only).
    vis_tb = visible_labels_for_rater(rows, role="tiebreak", rater="Alex")
    assert vis_tb["disagreeing_fact_fields"] == ["geography"]
    assert [p["rater"] for p in vis_tb["peer_labels"]] == ["Helper One", "Helper Two"]
    assert vis_tb["third_opinion"]["rater"] == "Alex"
    assert vis_tb["third_opinion"]["geography_answer"] == "local"
    assert "stakes" not in vis_tb["third_opinion"]

    bundle = build_answer_key_bundle(markets_by_id, rows, split="sealed")
    ag = bundle["agreement"]
    assert ag["protocol_mode"] == "two_helpers_facts_owner_taste"
    assert ag["paired_markets"] == 1
    assert ag["taste_comparison"]["owner_taste_cards"] == 1
    assert len(ag["taste_comparison"]["samples"]) == 1
    assert ag["taste_comparison"]["samples"][0]["owner"]["stakes"] == 5
    # Helpers disagreed by >1 on stakes (1 vs 4), yet stakes is NOT withheld because owner's taste stands as key!
    assert "stakes" not in bundle["withheld_fields"]

    by_mid = {r["market_id"]: r for r in bundle["rows"]}
    assert by_mid[901]["answers"]["stakes"] == 5
    assert by_mid[901]["answers"]["breadth"] == 4
    # Fact disagreement between helpers stays unresolved until tiebreak (owner did not auto-decide or agree it).
    assert "geography" not in by_mid[901]["answers"]
    assert by_mid[901]["answers"]["entities"] == ["Boston Celtics"]


def test_cu_labeling_rate_limit_bucket_14009(monkeypatch):
    from collections import defaultdict
    from fastapi import FastAPI

    monkeypatch.setattr(rl_limits, "_cu_labeling_limit", None)
    monkeypatch.setattr(rl_limits, "_anon_limit", None)
    monkeypatch.setattr(rl_limits, "CU_LABELING_RATE_LIMIT", "5/minute")
    monkeypatch.setattr(rl_limits, "_CU_LABELING_MAX", 5)
    monkeypatch.setattr(rl_limits, "ANON_RATE_LIMIT", "2/minute")
    monkeypatch.setattr(rl_limits, "_ANON_MAX", 2)
    monkeypatch.setattr(rl_limits, "_resolve_trusted_uid", lambda token: "helper-uid" if token == "fb-token" else None)

    calls = defaultdict(int)
    monkeypatch.setattr(rl_limits, "_get_async_rl_redis", lambda: object())

    async def _hit(client, key, now):
        calls[key] += 1
        return calls[key]

    monkeypatch.setattr(rl_limits, "_redis_fixed_window_hit", _hit)

    rl_app = FastAPI()
    rl_app.add_middleware(rl_limits.RateLimitMiddleware)

    async def _ok():
        return {"ok": True}

    rl_app.add_api_route("/api/admin/cu-labeling/label", _ok, methods=["POST"])
    rl_app.add_api_route("/api/events/1", _ok, methods=["GET"])

    client = TestClient(rl_app, headers={"Authorization": "Bearer fb-token"})
    for _ in range(5):
        assert client.post("/api/admin/cu-labeling/label").status_code == 200
    blocked = client.post("/api/admin/cu-labeling/label")
    assert blocked.status_code == 429
    assert blocked.json()["retry_after"] >= 1
    assert any(k.startswith("cu-labeling:") for k in calls)
    # Ordinary traffic uses its separate bucket cleanly.
    assert client.get("/api/events/1").status_code == 200


def test_revision_preserves_first_submission_and_practice_retry_returns_missed_cards(monkeypatch):
    from app.utils.cu_fact_labeling import (
        compute_cu_fact_agreement,
        extract_review_metadata,
        merge_review_into_claim_frame,
        _snapshot_answers,
    )

    first_row = _sample_label(
        market_id=501,
        rater="Alex",
        role="primary",
        subjects_answer={"selection_kind": "none_of_these", "selected": []},
        geography="global",
        event_date="2027-03-15",
        stakes=3,
        breadth=3,
    )
    first_snap = _snapshot_answers(first_row, saved_at="2027-03-14T16:00:00Z")
    rev_cf = merge_review_into_claim_frame(
        None,
        {
            "flagged_unsure": True,
            "first_submission": first_snap,
            "revision_count": 1,
            "changed_fields": ["geography", "stakes"],
            "revised_at": "2027-03-15T05:00:00Z",
        },
    )
    meta = extract_review_metadata(rev_cf)
    assert meta["flagged_unsure"] is True
    assert meta["first_submission"]["geography_answer"] == "global"
    assert meta["changed_fields"] == ["geography", "stakes"]

    ag = compute_cu_fact_agreement(
        [
            {
                **first_row,
                "geography_answer": "us",
                "stakes": 2,
                "flagged_unsure": True,
                "revision_count": 1,
                "changed_fields": ["geography", "stakes"],
                "claim_frame": rev_cf,
            }
        ],
        split="sealed",
    )
    assert ag["revision_summary"]["cards_revised"] == 1
    assert ag["revision_summary"]["answers_changed"] == 2
    assert ag["revision_summary"]["flagged_unsure_count"] == 1

    # When 7 of 10 practice cards are right and 3 missed, practice queue serves ONLY the 3 missed cards again.
    practice_rows = []
    for idx, mid in enumerate(PRACTICE_CARD_IDS):
        spec = PRACTICE_CARD_BY_ID[mid]
        ed = spec["event_date"]
        mode = ed["mode"]
        practice_rows.append(
            _sample_label(
                dataset_split="practice",
                market_id=mid,
                rater="Helper Retry",
                role="helper",
                subjects_answer={"selection_kind": "not_sure", "selected": []} if idx >= 7 else spec["subjects"],
                event_date=(
                    EVENT_DATE_CANNOT_TELL
                    if mode == "cannot_tell"
                    else (EVENT_DATE_UNKNOWN if mode == "date_unknown" else ed.get("value"))
                ),
                no_single_day=(mode == "no_single_day"),
                geography=spec["geography"],
            )
        )

    async def _fake_db():
        yield AsyncMock()

    monkeypatch.setattr(admin_cu_labeling, "_check_admin_secret", lambda *args, **kwargs: None)
    monkeypatch.setattr(admin_cu_labeling, "_db_rows_for_split", AsyncMock(return_value=practice_rows))
    monkeypatch.setattr(admin_cu_labeling, "_db_venue_metadata", AsyncMock(return_value={}))
    app.dependency_overrides[get_db] = _fake_db
    try:
        client = TestClient(app)
        resp = client.get(
            "/api/admin/cu-labeling/queue",
            params={"split": "practice", "role": "helper", "rater": "Helper Retry"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["practice_status"]["needs_retry"] is True
        assert body["practice_status"]["correct"] == 7
        assert [item["market_id"] for item in body["items"]] == list(PRACTICE_CARD_IDS[7:])
        assert all(item["is_retry"] is True and item["own_label"] is None for item in body["items"])
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_730pm_eastern_evening_game_date_scoring_and_candidates():
    from app.utils.cu_eval_scorecard import score_cu_eval_run

    # 7:30 PM EST on Jan 15, 2027 = 2027-01-16T00:30:00+00:00 UTC.
    cands = extract_date_candidates(
        {
            "market_id": 8801,
            "title": "Knicks at Celtics",
            "source": "polymarket",
            "linked_start": "2027-01-16T00:30:00+00:00",
            "resolution_date": "2027-01-16T04:59:00+00:00",
            "rules_text": "",
        }
    )
    assert cands == [
        {
            "date": "2027-01-15",
            "label": "Jan 15, 2027",
            "source": "From scheduled start · Polymarket payout date",
        }
    ]
    assert score_event_date_against_key("2027-01-15", "2027-01-15") is True
    assert score_event_date_against_key("2027-01-15", "2027-01-16T00:30:00Z") is True
    assert score_event_date_against_key("2027-01-15", "2027-01-16") is False

    rows = [
        _sample_label(market_id=8801, rater="h1", role="helper", event_date="2027-01-15"),
        _sample_label(market_id=8801, rater="h2", role="helper", event_date="2027-01-15"),
    ]
    bundle = build_answer_key_bundle(
        {8801: {"market_id": 8801, "title": "Knicks at Celtics", "source": "polymarket", "category": "sports", "outcome_names": ["Knicks", "Celtics"]}},
        rows,
        split="sealed",
    )
    sc_right = score_cu_eval_run(
        bundle["rows"],
        [{"market_id": 8801, "profile": {"entities": ["Boston Celtics"], "geography": "us", "event_date": "2027-01-16T00:30:00Z", "junk_flags": [], "stakes": 3, "breadth": 3}}],
        as_of="2027-01-15",
        dataset="sealed",
    )
    sc_wrong = score_cu_eval_run(
        bundle["rows"],
        [{"market_id": 8801, "profile": {"entities": ["Boston Celtics"], "geography": "us", "event_date": "2027-01-16", "junk_flags": [], "stakes": 3, "breadth": 3}}],
        as_of="2027-01-15",
        dataset="sealed",
    )
    assert next(f for f in sc_right["fields"] if f["field"] == "event_date")["total"]["right"] == 1
    assert next(f for f in sc_wrong["fields"] if f["field"] == "event_date")["total"]["wrong"] == 1


def test_sealed_owner_primary_never_supplies_fact_key_before_helpers():
    # Today's exact state: owner labeled the 100 as role="primary", 0 helpers have started.
    owner_only_rows = [
        _sample_label(
            market_id=m,
            rater="Alex",
            role="primary",
            geography="local",
            event_date="2027-03-15",
            subjects_answer={"selection_kind": "candidate", "selected": ["Owner Choice"]},
            stakes=5,
            breadth=4,
        )
        for m in (9101, 9102)
    ]
    markets = {
        m: {"market_id": m, "title": f"Sealed market {m}", "source": "polymarket", "category": "sports", "outcome_names": ["Yes", "No"]}
        for m in (9101, 9102)
    }
    bundle0 = build_answer_key_bundle(markets, owner_only_rows, split="sealed")
    assert bundle0["agreement"]["protocol_mode"] == "two_helpers_facts_owner_taste"
    assert bundle0["agreement"]["paired_markets"] == 0
    assert bundle0["agreement"]["taste_comparison"]["owner_taste_cards"] == 2
    assert bundle0["rows"] == []

    # Adding only ONE helper still must NEVER leak owner's primary fact answers into the key.
    with_one_helper = owner_only_rows + [
        _sample_label(market_id=9101, rater="Sam", role="helper", geography="us", event_date="2027-03-16"),
    ]
    bundle1 = build_answer_key_bundle(markets, with_one_helper, split="sealed")
    assert bundle1["rows"] == []


def test_extract_helper_pair_deterministic_and_reports_extra_helpers():
    import itertools
    from app.utils.cu_fact_labeling import _extract_helper_pair, compute_cu_fact_agreement

    sam_b = _sample_label(market_id=9201, rater="Sam B", role="helper", geography="local")
    sam = _sample_label(market_id=9201, rater="Sam", role="helper", geography="us")
    jordan = _sample_label(market_id=9201, rater="Jordan", role="helper", geography="us")

    for perm in itertools.permutations([sam_b, sam, jordan]):
        pair = _extract_helper_pair(list(perm))
        assert pair is not None
        assert [pair[0]["rater"], pair[1]["rater"]] == ["Jordan", "Sam"]
        ag = compute_cu_fact_agreement(
            list(perm),
            split="sealed",
            markets_by_id={9201: {"market_id": 9201, "title": "Three helpers market"}},
        )
        geo = next(f for f in ag["fields"] if f["field"] == "geography")
        assert geo["agreed"] == 1
        assert geo["total"] == 1
        assert ag["extra_helper_markets"] == [
            {
                "market_id": 9201,
                "title": "Three helpers market",
                "helper_names": ["Jordan", "Sam", "Sam B"],
                "paired_helpers": ["Jordan", "Sam"],
                "extra_helpers": ["Sam B"],
            }
        ]


def test_practice_vermont_honest_date_unknown_and_boca_juniors_and_report_date_unknown():
    from app.utils.cu_fact_labeling import compute_cu_fact_agreement

    # Vermont House card does not show Nov 7, 2028 -> honest date_unknown counts RIGHT with full-day feedback,
    # whereas picking Kalshi's May 7, 2029 payout date still FAILS.
    honest = evaluate_practice_submission(
        70136122,
        _sample_label(
            dataset_split="practice",
            market_id=70136122,
            role="helper",
            subjects_answer={"selection_kind": "none_of_these", "selected": []},
            event_date=EVENT_DATE_UNKNOWN,
            geography="local",
        ),
    )
    assert honest is not None and honest["all_facts_matched"] is True
    day_field = next(f for f in honest["fields"] if f["field"] == "event_date")
    assert day_field["matched"] is True
    assert day_field["right_answer"] == "Right. If you are sure of it, the day is Nov 7, 2028"

    trap = evaluate_practice_submission(
        70136122,
        _sample_label(
            dataset_split="practice",
            market_id=70136122,
            role="helper",
            subjects_answer={"selection_kind": "none_of_these", "selected": []},
            event_date="2029-05-07",
            geography="local",
        ),
    )
    assert trap is not None and trap["all_facts_matched"] is False
    assert next(f for f in trap["fields"] if f["field"] == "event_date")["matched"] is False

    # Boca Juniors card explains league-country-under-Where rule clearly.
    boca = evaluate_practice_submission(
        61373121,
        _sample_label(
            dataset_split="practice",
            market_id=61373121,
            role="helper",
            subjects_answer={"selection_kind": "candidate", "selected": ["Boca Juniors", "Argentina"]},
            event_date=None,
            no_single_day=True,
            geography="country:AR",
        ),
    )
    assert boca is not None and boca["all_facts_matched"] is False
    assert "where a league or team is based goes under Where, not Names" in boca["rule_sentence"]

    # Agreement report breaks out honest date_unknown vs day disagreements separately.
    ag = compute_cu_fact_agreement(
        [
            _sample_label(market_id=9301, rater="Helper One", role="helper", event_date="2027-03-15"),
            _sample_label(market_id=9301, rater="Helper Two", role="helper", event_date=EVENT_DATE_UNKNOWN),
            _sample_label(market_id=9302, rater="Helper One", role="helper", event_date="2027-03-15"),
            _sample_label(market_id=9302, rater="Helper Two", role="helper", event_date="2027-03-16"),
        ],
        split="sealed",
    )
    assert ag["event_date_disagreements_total"] == 2
    assert ag["event_date_unknown_disagreements"] == 1


def test_practice_senators_shown_date_rejects_date_unknown_as_miss():
    # Senators vs. Predators (70885527) carries its scheduled Nov 30 start date directly on the card,
    # so answering EVENT_DATE_UNKNOWN MUST stay a miss (only cards without the date accept date_unknown).
    senators_date_unknown = evaluate_practice_submission(
        70885527,
        _sample_label(
            dataset_split="practice",
            market_id=70885527,
            role="helper",
            subjects_answer={"selection_kind": "candidate", "selected": ["Predators", "Senators"]},
            event_date=EVENT_DATE_UNKNOWN,
            geography="us",
        ),
    )
    assert senators_date_unknown is not None
    assert senators_date_unknown["all_facts_matched"] is False
    day_field = next(f for f in senators_date_unknown["fields"] if f["field"] == "event_date")
    assert day_field["matched"] is False



# ---------------------------------------------------------------------------
# One party, one partner: a missing party is always a disagreement
# ---------------------------------------------------------------------------


def _named_payload(names: list[str], *, rater: str = "helper-a", role: str = "helper") -> dict:
    """A development-set answer that differs from another only by the names picked."""
    tiebreak = role == "tiebreak"
    return _sample_label(
        dataset_split="dev",
        market_id=8101,
        rater=rater,
        role=role,
        event_date=None,
        no_single_day=True,
        subjects_answer={"selection_kind": "candidate", "selected": names},
        stakes=None if tiebreak else 3,
        breadth=None if tiebreak else 3,
        evidence_note="Both parties are in the title." if tiebreak else None,
    )


@pytest.mark.parametrize(
    ("first", "second"),
    [
        # Two names against one word both of them share.
        (["Northfield Otters", "Westfield Otters"], ["Otters"]),
        # Two names against one of them.
        (["Avaland", "Bexland"], ["Avaland"]),
        # One suggestion that joins two names, against either party alone.
        (["Avaland and Bexland"], ["Avaland"]),
        (["Avaland and Bexland"], ["Bexland"]),
        (["Dover at Salem"], ["Salem"]),
        # Every name finds a match, but the names cannot be paired one to one.
        (["Red Alpha", "Red Beta", "Gamma Delta"], ["Red", "Gamma", "Delta"]),
        (["Avaland"], ["Bexland"]),
    ],
)
def test_a_missing_party_is_a_disagreement_and_opens_the_tiebreak(first, second):
    from app.utils.cu_fact_labeling import compute_cu_fact_agreement

    for left, right in ((first, second), (second, first)):
        pair = [
            validate_label_submission(_named_payload(left, rater="helper-a")),
            validate_label_submission(_named_payload(right, rater="helper-b")),
        ]
        assert fact_disagreements(pair[0], pair[1]) == ["subjects"]
        assert compute_cu_fact_agreement(pair, split="dev")["needs_tiebreak"] == 1
        # A third look is allowed only while the two helpers disagree on a fact.
        third = _named_payload(first, rater="reviewer-c", role="tiebreak")
        assert validate_label_submission(third, existing_market_rows=pair)["role"] == "tiebreak"


@pytest.mark.parametrize(
    ("first", "second"),
    [
        # A team's long and short names, alone and in a pair, in any order.
        (["Northfield Otters"], ["Otters"]),
        (["Northfield Otters", "Westfield Bears"], ["Bears", "Otters"]),
        # The first free partner is not always the right one.
        (["Red Fox", "Red Fox Den"], ["Red Fox Den", "Fox"]),
        # One joined suggestion and the same two names picked on their own.
        (["Avaland and Bexland"], ["Bexland", "Avaland"]),
        (["Dover & Salem"], ["Salem", "Dover"]),
        # A country whose own name has an "and" in it is one party.
        (["Trinidad and Tobago"], ["Trinidad"]),
    ],
)
def test_the_same_parties_still_agree(first, second):
    for left, right in ((first, second), (second, first)):
        pair = [
            validate_label_submission(_named_payload(left, rater="helper-a")),
            validate_label_submission(_named_payload(right, rater="helper-b")),
        ]
        assert fact_disagreements(pair[0], pair[1]) == []
        third = _named_payload(first, rater="reviewer-c", role="tiebreak")
        with pytest.raises(ValueError, match="disagree on a fact field"):
            validate_label_submission(third, existing_market_rows=pair)


def test_practice_cards_accept_a_joined_name_but_not_a_missing_party():
    # The practice card about China and Taiwan (5455924) needs both.
    def _subjects_right(names: list[str]) -> bool:
        spec = PRACTICE_CARD_BY_ID[5455924]
        feedback = evaluate_practice_submission(
            5455924,
            {
                "subjects_answer": {"selection_kind": "candidate", "selected": names},
                "event_date_answer": None,
                "no_single_day": True,
                "geography_answer": spec["geography"],
            },
        )
        return next(f for f in feedback["fields"] if f["field"] == "subjects")["matched"]

    assert _subjects_right(["China", "Taiwan"])
    assert _subjects_right(["China and Taiwan"])
    assert not _subjects_right(["China"])
    assert not _subjects_right(["China", "China Sea"])


def _post_answers_in_turn(monkeypatch, answers: list[list[str]]) -> list[dict]:
    """Save one helper's answers to one made-up market, one after another."""
    from sqlalchemy.dialects import postgresql

    class _Result:
        def __init__(self, value):
            self._value = value

        def scalar_one_or_none(self):
            return self._value

        def scalar_one(self):
            return self._value

        def scalars(self):
            return self

        def all(self):
            return [self._value] if self._value is not None else []

    class _OneRowDb:
        saved: CuFactLabel | None = None

        async def execute(self, stmt, *args, **kwargs):
            if getattr(stmt, "is_insert", False):
                values = stmt.compile(dialect=postgresql.dialect()).params
                columns = {c.key for c in CuFactLabel.__table__.columns} - {"id"}
                self.saved = CuFactLabel(id=1, **{k: values[k] for k in columns if k in values})
                return _Result(self.saved)
            if "futures_markets" in str(stmt):
                return _Result("Will Avaland and Bexland sign the made-up treaty?")
            return _Result(self.saved)

        async def commit(self):
            return None

    store = _OneRowDb()

    async def _fake_rw():
        yield store

    monkeypatch.setattr(admin_cu_labeling, "_check_admin_secret", lambda *args, **kwargs: None)
    app.dependency_overrides[get_db_rw] = _fake_rw
    labels = []
    try:
        client = TestClient(app)
        for names in answers:
            resp = client.post("/api/admin/cu-labeling/label", json=_named_payload(names))
            assert resp.status_code == 200, resp.text
            labels.append(resp.json()["label"])
    finally:
        app.dependency_overrides.pop(get_db_rw, None)
    return labels


def test_dropping_a_party_is_counted_as_one_edit(monkeypatch):
    labels = _post_answers_in_turn(
        monkeypatch,
        [["Avaland", "Bexland"], ["Avaland"], ["Avaland"]],
    )
    assert [row["revision_count"] for row in labels] == [0, 1, 1]
    assert [row["changed_fields"] for row in labels] == [[], ["subjects"], ["subjects"]]


def test_every_real_edit_counts_even_through_a_shared_word(monkeypatch):
    from app.utils.cu_fact_labeling import compute_cu_fact_agreement

    long_a, shared, long_b = ["Northfield Otters"], ["Otters"], ["Westfield Otters"]
    labels = _post_answers_in_turn(monkeypatch, [long_a, long_a, shared, long_b, shared, long_a])
    assert [row["revision_count"] for row in labels] == [0, 0, 1, 2, 3, 4]
    # The answer is back where it started, so nothing differs from the first save,
    # and the card is still reported as one that was revised.
    assert labels[-1]["changed_fields"] == []
    assert labels[-1]["revised_at"] is not None
    summary = compute_cu_fact_agreement([labels[-1]], split="dev")["revision_summary"]
    assert summary["cards_revised"] == 1

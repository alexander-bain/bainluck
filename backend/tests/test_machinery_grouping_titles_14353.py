"""Class guards for #14353 grouping title and subheading rules.

Owner rules (Rules 1-4):
1. The title is simple: short, plain, no cleverness, no trailing question mark.
2. No percentage in a title: neither ``%`` nor ``<N> percent``.
3. The title says what the members have in common.
4. The subheading (``subtitle`` / ``rule.card_subtitle``) is where personality lives.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

import pytest

from app.utils.container_machinery import (
    _build_card_subtitle_from_set,
    _build_dynamic_title_from_set,
    assert_clean_grouping_title,
    clean_common_thread_title,
    contains_percentage_in_title,
    discover_machinery_candidate_paths,
    load_machinery_definition,
    produce_container_machinery,
)
from app.utils.machinery_batch_gate import check_machinery_wording
from tests.finished_cards import FINISHED_CARDS_DIR

BACKEND_ROOT = Path(__file__).resolve().parents[1]


NOW = datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc)


def test_all_candidate_definitions_follow_title_and_subtitle_rules() -> None:
    paths = sorted(discover_machinery_candidate_paths())
    assert len(paths) == 46

    for path in paths:
        raw = json.loads(path.read_text(encoding="utf-8"))
        defn = load_machinery_definition(path)
        title = str(defn["name"]).strip()
        assert title, f"{path.name}: empty title"
        assert not contains_percentage_in_title(title), f"{path.name}: percentage in title {title!r}"
        assert not title.endswith("?"), f"{path.name}: question mark in title {title!r}"
        assert len(title) <= 45, f"{path.name}: title too long ({len(title)} chars): {title!r}"

        cleaned = clean_common_thread_title(defn)
        assert cleaned == title
        assert assert_clean_grouping_title(title, slug=defn["slug"]) == title

        # `_build_dynamic_title_from_set` emits the clean common-thread title rather than a % summary.
        built_sample = [{"visual_block": {"form_id": "benchmark_strip", "items": [{"title": "X 80%", "outcomes": [{"name": "Yes", "probability": 0.8, "rendered_percent": 80}]}]}}]
        emitted = _build_dynamic_title_from_set(defn, built_sample)
        assert emitted == title
        assert not contains_percentage_in_title(emitted)

        card_subtitle = str((defn.get("rule") or {}).get("card_subtitle") or "").strip()
        assert card_subtitle, f"{path.name}: missing rule.card_subtitle"
        assert not card_subtitle.endswith("?"), f"{path.name}: question mark in card_subtitle"
        secs = (defn.get("rule") or {}).get("sections") or ()
        card_sec = secs[0] if secs else {}
        assert _build_card_subtitle_from_set(defn, card_sec) == card_subtitle
        # Also confirm original `raw` matches loaded clean fields.
        assert raw["name"] == title

        wording = check_machinery_wording(definition=defn)
        assert wording.ok, f"{path.name} failed check_machinery_wording: {wording.errors}"


@pytest.mark.parametrize(
    "bad_title",
    [
        "Houston leads at 54%",
        "Taylor Swift has a 60% chance",
        "4 candidates at 75%+ to be nominated",
        "A 60 percent chance before December",
        "Odds sit at 50.5 percent",
        "Ranged from 27% to 40%",
    ],
)
def test_percentage_in_title_rejected_by_helpers_and_wording_gate(bad_title: str) -> None:
    assert contains_percentage_in_title(bad_title) is True

    with pytest.raises(ValueError, match="percentage"):
        assert_clean_grouping_title(bad_title, slug="machinery-test")

    for target_name, kwargs in (
        ("definition.name", {"definition": {"slug": "machinery-test", "name": bad_title, "rule": {}}}),
        ("card.title", {"card": {"slug": "machinery-test", "title": bad_title, "rows": []}}),
        ("container.title", {"container": {"title": bad_title}}),
        ("container.paired_metric_set.title", {"container": {"paired_metric_set": {"title": bad_title}}}),
        ("feed_item.headline", {"feed_item": {"headline": bad_title}}),
        (
            "feed_item.paired_metric_set.title",
            {"feed_item": {"data": {"roundup": {"paired_metric_set": {"title": bad_title}}}}},
        ),
    ):
        res = check_machinery_wording(**kwargs)
        assert not res.ok, f"Expected failure for {target_name}"
        assert any(
            err.rule == "percentage_in_grouping_title" and err.location == target_name
            for err in res.errors
        ), f"Expected percentage_in_grouping_title at {target_name}, got {res.errors}"


def test_load_machinery_definition_rejects_percentage_in_name(tmp_path: Path) -> None:
    sample_path = discover_machinery_candidate_paths()[0]
    raw = json.loads(sample_path.read_text(encoding="utf-8"))
    bad_def = copy.deepcopy(raw)
    bad_def["name"] = "60% Chance Milestones"
    bad_file = tmp_path / "machinery-bad.json"
    bad_file.write_text(json.dumps(bad_def), encoding="utf-8")

    with pytest.raises(ValueError, match="percentage"):
        load_machinery_definition(bad_file)


@pytest.mark.asyncio
async def test_produce_container_machinery_emits_rule4_subtitle_and_rejects_percentage_title() -> None:
    from tests.test_fun_batch1_groupings_13097 import _sample_markets

    defn = load_machinery_definition(
        FINISHED_CARDS_DIR / "machinery-white-christmas.json"
    )
    db: dict[str, Any] = {
        "events": [],
        "markets": _sample_markets(),
        "paired_sets": {},
        "market_histories": {},
    }
    res = await produce_container_machinery(db, defn, now=NOW)
    assert res.title == "White Christmas in U.S. Cities"
    assert not contains_percentage_in_title(res.title)
    assert res.machinery_card["title"] == res.title
    assert res.machinery_card["subtitle"] == defn["rule"]["card_subtitle"]

    bad_defn = copy.deepcopy(defn)
    bad_defn["name"] = "Cities at 44% White Christmas"
    with pytest.raises(ValueError, match="percentage"):
        await produce_container_machinery(db, bad_defn, now=NOW)


@pytest.mark.asyncio
async def test_ruling_623_three_proposed_sets_preview_stage_and_bidirectional_guards() -> None:
    expected = (
        ("machinery-who-is-expecting", "Who Is Expecting"),
        ("machinery-engagements-and-weddings", "Engagements and Weddings"),
        ("machinery-splits", "Celebrity Splits"),
    )
    sample_markets = [
        {
            "id": 9101,
            "name": "Anne Hathaway baby: Boy or Girl?",
            "title": "Anne Hathaway baby: Boy or Girl?",
            "status": "open",
            "source": "polymarket",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "volume": 50_000.0,
            "event_id": None,
            "outcomes": [
                {"id": 91011, "name": "Girl", "probability": 0.52, "rendered_percent": 52},
                {"id": 91012, "name": "Boy", "probability": 0.48, "rendered_percent": 48},
            ],
        },
        {
            "id": 9102,
            "name": "Will Celebrity B be pregnant in 2026?",
            "title": "Will Celebrity B be pregnant in 2026?",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "volume": 40_000.0,
            "event_id": None,
            "outcomes": [
                {"id": 91021, "name": "Yes", "probability": 0.35, "rendered_percent": 35},
                {"id": 91022, "name": "No", "probability": 0.65, "rendered_percent": 65},
            ],
        },
        {
            "id": 9103,
            "name": "Will Celebrity C give birth before 2027?",
            "title": "Will Celebrity C give birth before 2027?",
            "status": "open",
            "source": "kalshi",
            "category": "culture",
            "llm_sport_category": "culture",
            "volume": 35_000.0,
            "event_id": None,
            "outcomes": [
                {"id": 91031, "name": "Yes", "probability": 0.42, "rendered_percent": 42},
                {"id": 91032, "name": "No", "probability": 0.58, "rendered_percent": 58},
            ],
        },
        {
            "id": 9104,
            "name": "Will Celebrity D suffer a miscarriage before 2027?",
            "title": "Will Celebrity D suffer a miscarriage before 2027?",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "volume": 80_000.0,
            "event_id": None,
            "outcomes": [
                {"id": 91041, "name": "Yes", "probability": 0.1, "rendered_percent": 10},
                {"id": 91042, "name": "No", "probability": 0.9, "rendered_percent": 90},
            ],
        },
        {
            "id": 9201,
            "name": "Bill Belichick and Jordon Hudson: Married before 2027?",
            "title": "Bill Belichick and Jordon Hudson: Married before 2027?",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "volume": 65_000.0,
            "event_id": None,
            "outcomes": [
                {"id": 92011, "name": "Yes", "probability": 0.48, "rendered_percent": 48},
                {"id": 92012, "name": "No", "probability": 0.52, "rendered_percent": 52},
            ],
        },
        {
            "id": 9202,
            "name": "Celebrity Couple E: engaged before 2027?",
            "title": "Celebrity Couple E: engaged before 2027?",
            "status": "open",
            "source": "polymarket",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "volume": 55_000.0,
            "event_id": None,
            "outcomes": [
                {"id": 92021, "name": "Yes", "probability": 0.41, "rendered_percent": 41},
                {"id": 92022, "name": "No", "probability": 0.59, "rendered_percent": 59},
            ],
        },
        {
            "id": 9203,
            "name": "Celebrity Couple F wedding in 2026?",
            "title": "Celebrity Couple F wedding in 2026?",
            "status": "open",
            "source": "kalshi",
            "category": "culture",
            "llm_sport_category": "culture",
            "volume": 45_000.0,
            "event_id": None,
            "outcomes": [
                {"id": 92031, "name": "Yes", "probability": 0.62, "rendered_percent": 62},
                {"id": 92032, "name": "No", "probability": 0.38, "rendered_percent": 38},
            ],
        },
        {
            "id": 9301,
            "name": "Justin & Hailey Bieber split in 2026?",
            "title": "Justin & Hailey Bieber split in 2026?",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "volume": 90_000.0,
            "event_id": None,
            "outcomes": [
                {"id": 93011, "name": "Yes", "probability": 0.28, "rendered_percent": 28},
                {"id": 93012, "name": "No", "probability": 0.72, "rendered_percent": 72},
            ],
        },
        {
            "id": 9302,
            "name": "Will Couple G file for divorce in 2026?",
            "title": "Will Couple G file for divorce in 2026?",
            "status": "open",
            "source": "polymarket",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "volume": 75_000.0,
            "event_id": None,
            "outcomes": [
                {"id": 93021, "name": "Yes", "probability": 0.33, "rendered_percent": 33},
                {"id": 93022, "name": "No", "probability": 0.67, "rendered_percent": 67},
            ],
        },
        {
            "id": 9303,
            "name": "Celebrity Couple H breakup before 2027?",
            "title": "Celebrity Couple H breakup before 2027?",
            "status": "open",
            "source": "kalshi",
            "category": "culture",
            "llm_sport_category": "culture",
            "volume": 60_000.0,
            "event_id": None,
            "outcomes": [
                {"id": 93031, "name": "Yes", "probability": 0.21, "rendered_percent": 21},
                {"id": 93032, "name": "No", "probability": 0.79, "rendered_percent": 79},
            ],
        },
        {
            "id": 9304,
            "name": "Will Couple I divorce after hospitalization and terminal illness?",
            "title": "Will Couple I divorce after hospitalization and terminal illness?",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "volume": 99_000.0,
            "event_id": None,
            "outcomes": [
                {"id": 93041, "name": "Yes", "probability": 0.5, "rendered_percent": 50},
                {"id": 93042, "name": "No", "probability": 0.5, "rendered_percent": 50},
            ],
        },
        {
            "id": 9305,
            "name": "Will Couple J divorce after arrest or affair?",
            "title": "Will Couple J divorce after arrest or affair?",
            "status": "open",
            "source": "kalshi",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "volume": 88_000.0,
            "event_id": None,
            "outcomes": [
                {"id": 93051, "name": "Yes", "probability": 0.44, "rendered_percent": 44},
                {"id": 93052, "name": "No", "probability": 0.56, "rendered_percent": 56},
            ],
        },
    ]
    db: dict[str, Any] = {
        "events": [],
        "markets": sample_markets,
        "paired_sets": {},
        "market_histories": {},
    }
    for slug, expected_title in expected:
        defn = load_machinery_definition(
            BACKEND_ROOT / "data" / "groupings" / "candidates" / f"{slug}.json"
        )
        assert defn["stage"] == "preview"
        res = await produce_container_machinery(db, defn, now=NOW)
        assert res.title == expected_title
        titles_text = json.dumps(res.machinery_card)
        assert "miscarriage" not in titles_text.lower()
        assert "terminal illness" not in titles_text.lower()
        if slug == "machinery-splits":
            assert "couple j" in titles_text.lower()

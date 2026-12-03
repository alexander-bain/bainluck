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

BACKEND_ROOT = Path(__file__).resolve().parents[1]


NOW = datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc)


def test_all_49_candidate_definitions_follow_title_and_subtitle_rules() -> None:
    paths = sorted(discover_machinery_candidate_paths())
    assert len(paths) == 49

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
        BACKEND_ROOT / "data" / "groupings" / "candidates" / "machinery-white-christmas.json"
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

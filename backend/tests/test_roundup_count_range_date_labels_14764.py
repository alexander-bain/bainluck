"""Regression and guard tests for #14764: count/range/date roundup rows must name their answer."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.utils.container_machinery import (
    _answer_already_named_in_title,
    _format_benchmark_row_title,
    _format_fun_lead_answer_label,
    _is_count_range_or_date_answer,
    build_container_machinery_producer,
    load_machinery_definition,
    produce_container_machinery,
)
from app.utils.discover_fun_tags import clear_fun_markets_cache

from app.utils.roundup_containers import compose_roundup_feed_item

NOW = datetime(2026, 12, 4, 23, 0, tzinfo=timezone.utc)
GROUPINGS_DIR = Path(__file__).resolve().parents[1] / "data" / "groupings"


class _FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz is not None else NOW.replace(tzinfo=None)

    @classmethod
    def utcnow(cls):
        return NOW.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.utils.container_machinery.datetime", _FrozenDateTime)


def _ai_math_sample_markets(lead_count: str = "0") -> list[dict]:
    lead_prob = 0.53
    other_prob = 0.38 if lead_count != "1" else 0.28
    alt_count = "1" if lead_count != "1" else "0"
    now_iso = NOW.isoformat()
    specs = [
        (
            60607593,
            "How many Millennium solutions will AI labs announce in 2026?",
            [(lead_count, lead_prob), (alt_count, other_prob), ("2", 0.06), ("3", 0.03)],
        ),
        (
            60626097,
            "Which Millennium Prize Problem will AI solve next?",
            [("Riemann Hypothesis", 0.44), ("P vs NP", 0.12)],
        ),
        (
            60518652,
            "AI lab announces another Millennium Prize solution by...?",
            [("December 31, 2026", 0.31), ("December 31, 2027", 0.72)],
        ),
    ]
    return [
        {
            "id": mid,
            "name": name,
            "title": name,
            "llm_sport_category": "tech",
            "category": "tech",
            "source": "polymarket",
            "status": "open",
            "volume": 95_000.0,
            "resolution_date": "2027-02-01T00:00:00+00:00",
            "newest_outcome_updated_at": now_iso,
            "outcomes": [
                {
                    "id": mid * 10 + i + 1,
                    "name": oname,
                    "probability": prob,
                    "last_updated": now_iso,
                }
                for i, (oname, prob) in enumerate(outs)
            ],
        }
        for mid, name, outs in specs
    ]


@pytest.mark.asyncio
async def test_ai_math_and_data_centers_60607593_names_zero_answer_on_discover_row() -> None:
    clear_fun_markets_cache()
    defn = load_machinery_definition(
        GROUPINGS_DIR / "candidates" / "machinery-ai-math-and-data-centers.json"
    )
    producer = build_container_machinery_producer(defn)
    db = {
        "events": [],
        "markets": _ai_math_sample_markets(lead_count="0"),
        "teams": [],
        "paired_sets": {},
        "market_histories": {},
    }
    res = await produce_container_machinery(db, defn, now=NOW)
    assert hasattr(res, "machinery_card"), res
    card = res.machinery_card
    row = next(r for r in card["rows"] if int(r["market_id"]) == 60607593)
    assert row["name"] == "0 more AI Millennium Prize solutions in 2026"
    assert row["rendered_percent"] == 53
    fi = compose_roundup_feed_item(producer, res)
    assert fi is not None
    fi_row = next(r for r in fi["data"]["roundup"]["rows"] if int(r["market_id"]) == 60607593)
    assert fi_row["label"] == "0 more AI Millennium Prize solutions in 2026"


@pytest.mark.parametrize(
    ("title", "answer", "expected"),
    [
        ("More AI Millennium Prize solutions in 2026", "0", "More AI Millennium Prize solutions in 2026: 0"),
        ("More AI Millennium Prize solutions in 2026", "2", "More AI Millennium Prize solutions in 2026: 2"),
        ("More AI Millennium Prize solutions in 2026", "6", "More AI Millennium Prize solutions in 2026: 6"),
        ("OpenAI funding rounds in 2026", "2-4", "OpenAI funding rounds in 2026: 2-4"),
        ("US CPI prints in 2026", "<5", "US CPI prints in 2026: <5"),
        ("IPO exits in 2026", ">10", "IPO exits in 2026: >10"),
        ("Top 5 searches in 2026", "1", "Top 5 searches in 2026: 1"),
        ("AI milestone in 2026", "After 2026", "AI milestone in 2026 after 2026"),
        ("AI milestone in 2026", "Before 2026", "AI milestone in 2026 before 2026"),
        ("AI milestone", "December 31, 2026", "AI milestone by Dec 31, 2026"),
        ("AI milestone", "2027", "AI milestone in 2027"),
    ],
)
def test_count_range_and_date_answers_are_never_swallowed_by_digits_in_title(
    title: str,
    answer: str,
    expected: str,
) -> None:
    assert _is_count_range_or_date_answer(answer) is True
    assert _answer_already_named_in_title(title, answer) is False
    label, _ = _format_fun_lead_answer_label(title, answer)
    assert label == expected


def test_benchmark_row_title_keeps_count_and_range_answers_with_overlapping_title_digits() -> None:
    assert (
        _format_benchmark_row_title("Solutions in 2026", "0")
        == "Solutions in 2026: 0"
    )
    assert (
        _format_benchmark_row_title("2026 valuation", "<5")
        == "2026 valuation: below 5"
    )
    assert _format_benchmark_row_title("SpaceX valuation", "SpaceX") == "SpaceX valuation"


def test_curated_grouping_sets_never_drop_count_range_or_date_answers() -> None:
    probes = [
        ("0", r"(?<!\d)0(?!\d)"),
        ("2", r"(?<!\d)2(?!\d)"),
        ("6", r"(?<!\d)6(?!\d)"),
        ("2-4", r"2-4"),
        ("<5", r"<5"),
        ("Before Dec 31, 2026", r"before\s+Dec\s+31,\s*2026"),
        ("After 2026", r"after\s+2026"),
        ("March 2027", r"in\s+Mar\s+2027"),
    ]
    batch_files = sorted(GROUPINGS_DIR.glob("batch*_curated_sets.json"))
    assert batch_files, "expected curated grouping files in backend/data/groupings"
    for path in batch_files:
        doc = json.loads(path.read_text(encoding="utf-8"))
        for tag, spec in (doc.get("sets") or {}).items():
            for entry in (spec or {}).get("entries") or ():
                short_label = str(entry.get("short_label") or "").strip()
                plain_short_label = str(entry.get("plain_short_label") or "").strip()
                if not short_label:
                    continue
                for ans, expected_re in probes:
                    rendered, _ = _format_fun_lead_answer_label(
                        short_label,
                        ans,
                        fallback_base_title=plain_short_label or None,
                    )
                    assert "{answer}" not in rendered, (path.name, tag, entry["id"], rendered)
                    if "{answer}" in short_label:
                        assert ans in rendered, (path.name, tag, entry["id"], ans, rendered)
                    elif "{rank_slot}" not in short_label and "{the_rank_slot}" not in short_label:
                        assert re.search(expected_re, rendered, re.IGNORECASE), (
                            f"{path.name} [{tag}] market {entry['id']} short_label={short_label!r} "
                            f"dropped answer {ans!r} -> {rendered!r}"
                        )

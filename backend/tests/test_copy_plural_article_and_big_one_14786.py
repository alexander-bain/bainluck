"""Regression and guard tests for #14786: plural/article agreement and The Big One section copy."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.utils.container_machinery import (
    _format_single_item_odds_note,
    _indefinite_article_for,
    _is_singular_count_answer,
    _resolve_section_heading,
    load_machinery_definition,
    produce_container_machinery,
)
from app.utils.discover_fun_tags import clear_fun_markets_cache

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


def _mk_market(
    mid: int,
    name: str,
    cat: str,
    outcomes: list[tuple[str, float]],
    *,
    source: str = "polymarket",
) -> dict:
    now_iso = NOW.isoformat()
    return {
        "id": mid,
        "name": name,
        "title": name,
        "llm_sport_category": cat,
        "category": cat,
        "source": source,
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
            for i, (oname, prob) in enumerate(outcomes)
        ],
    }


def _find_section_item(res, mid: int) -> dict:
    for sec in (res.sections or []):
        vb_items = ((sec.get("visual_block") or {}).get("items") or [])
        for it in [*vb_items, *(sec.get("items") or [])]:
            if int(it.get("market_id") or 0) == mid:
                return it
    raise AssertionError(f"Market {mid} not found in rendered sections")


@pytest.mark.parametrize(
    ("lead_count", "expected_phrase", "expected_with"),
    [
        ("2", "2 major volcanic eruptions in 2026", "2 major volcanic eruptions"),
        ("0", "0 major volcanic eruptions in 2026", "0 major volcanic eruptions"),
        ("1", "1 major volcanic eruption in 2026", "1 major volcanic eruption"),
    ],
)
@pytest.mark.asyncio
async def test_earth_114137_volcanic_eruptions_plural_agreement(
    lead_count: str,
    expected_phrase: str,
    expected_with: str,
) -> None:
    clear_fun_markets_cache()
    defn = load_machinery_definition(
        GROUPINGS_DIR / "candidates" / "machinery-earth-quakes-and-storms-2026.json"
    )
    alt = "1" if lead_count != "1" else "2"
    markets = [
        _mk_market(114137, "How many major VEI 4+ volcano eruptions in 2026?", "weather", [(lead_count, 0.56), (alt, 0.31)]),
        _mk_market(114134, "7.0+ earthquakes in 2026?", "weather", [("14-16", 0.48), ("11-13", 0.25)]),
        _mk_market(58435808, "Tropical cyclone landfalls in China in 2026?", "weather", [("8", 0.44), ("7", 0.28)]),
    ]
    res = await produce_container_machinery(
        {"events": [], "markets": markets, "teams": [], "paired_sets": {}, "market_histories": {}},
        defn,
        now=NOW,
    )
    item = _find_section_item(res, 114137)
    assert item["headline_phrase"] == expected_phrase
    assert item["headline_with_phrase"] == expected_with
    assert "{s}" not in item["headline_phrase"]
    assert "{s}" not in item["headline_with_phrase"]


@pytest.mark.parametrize(
    ("lead_count", "expected_short", "expected_phrase", "expected_with"),
    [
        (
            "0",
            "0 more AI Millennium Prize solutions in 2026",
            "AI solving 0 more Millennium Prize problems in 2026",
            "0 more AI Millennium solutions this year",
        ),
        (
            "1",
            "1 more AI Millennium Prize solution in 2026",
            "AI solving 1 more Millennium Prize problem in 2026",
            "1 more AI Millennium solution this year",
        ),
        (
            "2",
            "2 more AI Millennium Prize solutions in 2026",
            "AI solving 2 more Millennium Prize problems in 2026",
            "2 more AI Millennium solutions this year",
        ),
    ],
)
@pytest.mark.asyncio
async def test_ai_math_60607593_millennium_prize_plural_agreement(
    lead_count: str,
    expected_short: str,
    expected_phrase: str,
    expected_with: str,
) -> None:
    clear_fun_markets_cache()
    defn = load_machinery_definition(
        GROUPINGS_DIR / "candidates" / "machinery-ai-math-and-data-centers.json"
    )
    alt = "1" if lead_count != "1" else "0"
    markets = [
        _mk_market(
            60607593,
            "How many Millennium solutions will AI labs announce in 2026?",
            "tech",
            [(lead_count, 0.53), (alt, 0.34)],
        ),
        _mk_market(
            60626097,
            "Which Millennium Prize Problem will AI solve next?",
            "tech",
            [("Riemann Hypothesis", 0.44), ("P vs NP", 0.12)],
        ),
        _mk_market(
            109305,
            "OpenAI and Jony Ive's first device form factor?",
            "tech",
            [("Earbuds/Headphones", 0.41), ("Smart speaker", 0.30)],
        ),
    ]
    res = await produce_container_machinery(
        {"events": [], "markets": markets, "teams": [], "paired_sets": {}, "market_histories": {}},
        defn,
        now=NOW,
    )
    row = next(r for r in res.machinery_card["rows"] if int(r["market_id"]) == 60607593)
    assert row["name"] == expected_short
    item = _find_section_item(res, 60607593)
    assert item["headline_phrase"] == expected_phrase
    assert item["headline_with_phrase"] == expected_with
    assert "{s}" not in item["headline_phrase"]


@pytest.mark.parametrize(
    ("lead_form", "expected_phrase", "expected_with"),
    [
        (
            "Earbuds/Headphones",
            "OpenAI and Jony Ive's first device being an earbuds/headphones",
            "an earbuds/headphones OpenAI device",
        ),
        (
            "Smart speaker",
            "OpenAI and Jony Ive's first device being a smart speaker",
            "a smart speaker OpenAI device",
        ),
        (
            "AI pin",
            "OpenAI and Jony Ive's first device being an ai pin",
            "an ai pin OpenAI device",
        ),
        (
            "USB dongle",
            "OpenAI and Jony Ive's first device being a usb dongle",
            "a usb dongle OpenAI device",
        ),
    ],
)
@pytest.mark.asyncio
async def test_openai_device_109305_indefinite_article_agreement(
    lead_form: str,
    expected_phrase: str,
    expected_with: str,
) -> None:
    clear_fun_markets_cache()
    defn = load_machinery_definition(
        GROUPINGS_DIR / "candidates" / "machinery-ai-math-and-data-centers.json"
    )
    markets = [
        _mk_market(
            109305,
            "OpenAI and Jony Ive's first device form factor?",
            "tech",
            [(lead_form, 0.52), ("Wearable pin", 0.24)],
        ),
        _mk_market(
            60607593,
            "How many Millennium solutions will AI labs announce in 2026?",
            "tech",
            [("2", 0.45), ("1", 0.25)],
        ),
        _mk_market(
            60626097,
            "Which Millennium Prize Problem will AI solve next?",
            "tech",
            [("Riemann Hypothesis", 0.40), ("P vs NP", 0.15)],
        ),
    ]
    res = await produce_container_machinery(
        {"events": [], "markets": markets, "teams": [], "paired_sets": {}, "market_histories": {}},
        defn,
        now=NOW,
    )
    item = _find_section_item(res, 109305)
    assert item["headline_phrase"] == expected_phrase
    assert item["headline_with_phrase"] == expected_with


def test_indefinite_article_and_singular_helpers() -> None:
    assert _is_singular_count_answer("1") is True
    assert _is_singular_count_answer("One") is True
    assert _is_singular_count_answer("0") is False
    assert _is_singular_count_answer("2") is False

    assert _indefinite_article_for("earbuds/headphones") == "an"
    assert _indefinite_article_for("AI device") == "an"
    assert _indefinite_article_for("hourly update") == "an"
    assert _indefinite_article_for("smart speaker") == "a"
    assert _indefinite_article_for("USB hub") == "a"
    assert _indefinite_article_for("university") == "a"
    assert _indefinite_article_for("European launch") == "a"


def test_single_item_odds_note_and_big_one_fallback_sections() -> None:
    assert (
        _format_single_item_odds_note("A 5-kiloton meteor strike in 2026.")
        == "Current odds for a 5-kiloton meteor strike in 2026."
    )
    assert (
        _format_single_item_odds_note("An orbital cluster in 2026")
        == "Current odds for an orbital cluster in 2026."
    )
    assert (
        _format_single_item_odds_note("The 2028 Election")
        == "Current odds in the 2028 Election."
    )
    assert (
        _format_single_item_odds_note("2028 Presidential Election")
        == "Current odds in 2028 Presidential Election."
    )

    defn = load_machinery_definition(
        GROUPINGS_DIR / "candidates" / "machinery-the-big-one-and-cosmic-risks.json"
    )
    sections = defn["rule"]["sections"]
    moves_cfg, slate_cfg = sections[0], sections[1]
    moves_title, moves_note = _resolve_section_heading(
        moves_cfg,
        aq_kind="market_history",
        form_id="probability_ladder",
        rendered_items=[{"title": "A 5-kiloton meteor strike in 2026."}],
        visible_limit=1,
    )
    slate_title, _ = _resolve_section_heading(
        slate_cfg,
        aq_kind="markets",
        form_id="benchmark_strip",
        rendered_items=[{"title": "Major meteor strike hit Earth"}],
        visible_limit=4,
    )
    assert moves_title != slate_title
    assert moves_title == "2026 Meteor Impact Odds"
    assert slate_title == "Near-Earth Meteor Strike Risks"
    assert moves_note == "Current odds for a 5-kiloton meteor strike in 2026."


@pytest.mark.asyncio
async def test_big_one_end_to_end_fallback_sections_distinct_and_grammatical() -> None:
    clear_fun_markets_cache()
    defn = load_machinery_definition(
        GROUPINGS_DIR / "candidates" / "machinery-the-big-one-and-cosmic-risks.json"
    )
    markets = [
        _mk_market(114132, "5kt meteor strike?", "weather", [("Yes", 0.13)]),
        _mk_market(112828, "Major meteor strike hit Earth?", "weather", [("Yes", 0.43)]),
        _mk_market(114131, "Major meteor strike (10kt+)?", "weather", [("Yes", 0.05)]),
        _mk_market(114162, "1 megaton meteor strike?", "weather", [("Yes", 0.04)]),
    ]
    res = await produce_container_machinery(
        {"events": [], "markets": markets, "teams": [], "paired_sets": {}, "market_histories": {}},
        defn,
        now=NOW,
    )
    titles = [str(s.get("title") or "").strip() for s in (res.sections or [])]
    assert len(titles) == len({t.casefold() for t in titles}), f"Duplicate section titles: {titles}"
    for sec in (res.sections or []):
        note = str(sec.get("note") or "")
        assert "Current odds in A " not in note, sec
        assert "Current odds in An " not in note, sec


def test_no_candidate_section_fallback_title_collides_with_sibling_section() -> None:
    candidate_files = sorted((GROUPINGS_DIR / "candidates").glob("*.json"))
    assert candidate_files
    for path in candidate_files:
        doc = json.loads(path.read_text(encoding="utf-8"))
        sections = ((doc.get("rule") or {}).get("sections") or [])
        if len(sections) < 2:
            continue
        for i, sec in enumerate(sections):
            fb = str(sec.get("fallback_title") or "").strip()
            if not fb:
                continue
            for j, other in enumerate(sections):
                if i == j:
                    continue
                other_titles = {
                    str(other.get("title") or "").strip().casefold(),
                    str(other.get("fallback_title") or "").strip().casefold(),
                } - {""}
                assert fb.casefold() not in other_titles, (
                    f"{path.name}: section {sec.get('key')!r} fallback_title={fb!r} "
                    f"collides with sibling section {other.get('key')!r}"
                )

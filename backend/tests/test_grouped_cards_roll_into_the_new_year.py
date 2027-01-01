"""Couple, baby and AI cards fill from a new year's markets, and say a week ahead when they will empty.

Every name and number here is invented.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.utils import container_machinery as machinery
from app.utils.container_machinery import (
    _clean_section_market_label,
    _parse_iso_dt_utc,
    load_machinery_definition,
    produce_container_machinery,
)
from app.utils.discover_fun_tags import (
    clear_fun_markets_cache,
    fun_market_ids_for_sub_tag,
)
from app.utils.grouped_card_deadlines import (
    CARD_EXPIRY_WARNING_DAYS,
    card_expiry_warning,
    keep_furthest_deadline_per_group,
)
from app.utils.roundup_containers import RoundupRefusal

NOW = datetime(2025, 1, 1, 15, 0, tzinfo=timezone.utc)
YEAR_END = NOW + timedelta(days=364)
CANDIDATES = Path(__file__).resolve().parents[1] / "data" / "groupings" / "candidates"
ROLLED_CARDS = (
    "machinery-splits",
    "machinery-engagements-and-weddings",
    "machinery-who-is-expecting",
    "machinery-who-gets-engaged",
    "machinery-ai-model-leaderboard-2026",
)


def _market(
    market_id: int,
    name: str,
    rows: list[tuple[str, float]],
    *,
    group: str | None = None,
    ends: datetime | None = YEAR_END,
    category: str = "entertainment",
    volume: int = 600,
) -> dict:
    return {
        "id": market_id,
        "name": name,
        "status": "open",
        "source": "polymarket",
        "group_id": group or f"polymarket:{market_id}",
        "llm_sport_category": category,
        "volume": volume,
        "resolution_date": ends.isoformat() if ends else None,
        "outcomes": [
            {"id": market_id * 10 + i, "name": label, "probability": p}
            for i, (label, p) in enumerate(rows)
        ],
    }


def _yes(market_id: int, name: str, p: float, **kw) -> dict:
    return _market(market_id, name, [("Yes", p), ("No", 1 - p)], **kw)


async def _build(slug: str, markets: list[dict], now: datetime = NOW):
    clear_fun_markets_cache()
    machinery._card_expiry_warned_on.clear()
    definition = load_machinery_definition(CANDIDATES / f"{slug}.json")
    return await produce_container_machinery(
        {"events": [], "markets": markets, "paired_sets": {}, "market_histories": {}},
        definition,
        now=now,
    )


def _titles(result) -> list[str]:
    return [item["title"] for item in result.sections[0]["visual_block"]["items"]]


@pytest.mark.asyncio
async def test_splits_fill_from_thin_new_year_markets_with_one_row_per_couple() -> None:
    result = await _build(
        "machinery-splits",
        [
            _yes(
                11, "Will Nadia Quill and Omar Vess divorce by December 31, 2025?", 0.35
            ),
            _yes(
                12,
                "Ivo Lark divorce by March 31, 2025?",
                0.08,
                category="tech",
                ends=NOW + timedelta(days=89),
            ),
            _yes(13, "Pia & Sam divorce before 2028?", 0.09),
            # The same couple again under an earlier deadline: never a second row.
            _yes(
                14,
                "Pia & Sam divorce by June 30, 2025?",
                0.04,
                group="polymarket:13",
                ends=NOW + timedelta(days=180),
            ),
            # A market nobody has traded stays out.
            _yes(15, "Tess Moor divorce before 2028?", 0.5, volume=40),
        ],
    )
    assert _titles(result) == [
        "Nadia Quill and Omar Vess divorce by December 31, 2025",
        "Pia & Sam divorce before 2028",
        "Ivo Lark divorce by March 31, 2025",
    ]


@pytest.mark.asyncio
async def test_weddings_name_the_answer_beside_its_number() -> None:
    result = await _build(
        "machinery-engagements-and-weddings",
        [
            _market(
                21,
                "Where will Nadia Quill and Omar Vess's Wedding occur?",
                [("Oregon", 0.5), ("Ohio", 0.3)],
            ),
            _market(
                22,
                "Ivo Lark and Tess Moor: Marriage date",
                [("Before Jul 1, 2025", 0.4)],
            ),
            _yes(23, "Pia Holt and Sam Reed engaged by December 31, 2025?", 0.3),
        ],
    )
    assert _titles(result) == [
        "Nadia Quill and Omar Vess's wedding: Oregon",
        "Ivo Lark and Tess Moor marry before Jul 1, 2025",
        "Pia Holt & Sam Reed",
    ]


@pytest.mark.asyncio
async def test_expecting_needs_three_people_not_three_dates_for_one() -> None:
    one_person = [
        _yes(31, "Nadia Quill pregnant before 2028?", 0.8, group="polymarket:31"),
        _yes(
            32,
            "Nadia Quill pregnant by June 30, 2025?",
            0.7,
            group="polymarket:31",
            ends=NOW + timedelta(days=180),
        ),
        _yes(
            33,
            "Nadia Quill pregnant by March 31, 2025?",
            0.5,
            group="polymarket:31",
            ends=NOW + timedelta(days=89),
        ),
        _yes(
            34,
            "Tess Moor announced pregnant by December 31, 2025?",
            0.2,
            group="polymarket:34",
        ),
    ]
    refused = await _build("machinery-who-is-expecting", one_person)
    assert isinstance(refused, RoundupRefusal)
    assert refused.reasons == (
        ("container_machinery", "too_few_markets:expecting_markets"),
    )

    filled = await _build(
        "machinery-who-is-expecting",
        [*one_person, _yes(35, "Pia Holt pregnant before 2028?", 0.1)],
    )
    assert _titles(filled) == [
        "Nadia Quill pregnant before 2028",
        "Tess Moor announced pregnant by December 31, 2025",
        "Pia Holt pregnant before 2028",
    ]


@pytest.mark.asyncio
async def test_engagements_return_when_three_couples_are_listed() -> None:
    couples = [
        _yes(41, "Nadia Quill and Omar Vess engaged by December 31, 2025?", 0.3),
        _yes(42, "Will Ivo Lark and Tess Moor be engaged before 2028?", 0.2),
    ]
    assert isinstance(
        await _build("machinery-who-gets-engaged", couples), RoundupRefusal
    )
    couples.append(_yes(43, "Pia Holt & Sam Reed: Engaged by June 30, 2025?", 0.1))
    result = await _build("machinery-who-gets-engaged", couples)
    assert _titles(result) == [
        "Nadia Quill & Omar Vess",
        "Ivo Lark & Tess Moor",
        "Pia Holt & Sam Reed",
    ]


@pytest.mark.asyncio
async def test_ai_card_opens_on_close_rankings_not_on_near_certain_dates() -> None:
    ids = fun_market_ids_for_sub_tag("batch5-ai-model-leaderboard-2026")
    lab, coding, date_market = ids[0], ids[1], ids[5]
    result = await _build(
        "machinery-ai-model-leaderboard-2026",
        [
            _market(
                date_market, "Release date", [("Before May", 0.97)], category="tech"
            ),
            _market(
                lab, "Best lab", [("Lab A", 0.45), ("Lab B", 0.3)], category="tech"
            ),
            _market(
                coding,
                "Best coding model",
                [("Lab B", 0.35), ("Lab A", 0.3)],
                category="tech",
            ),
        ],
    )
    assert [
        item["market_id"] for item in result.sections[0]["visual_block"]["items"]
    ] == [
        lab,
        coding,
        date_market,
    ]


@pytest.mark.parametrize("slug", ROLLED_CARDS)
def test_rolled_cards_name_no_finished_year_and_no_gambling_word(slug: str) -> None:
    definition = json.loads((CANDIDATES / f"{slug}.json").read_text(encoding="utf-8"))
    rule = definition["rule"]
    words = [
        definition["name"],
        definition["kicker"],
        definition["section_title"],
        rule["card_subtitle"],
        str(rule.get("headline_predicate") or ""),
    ]
    for section in rule["sections"]:
        words += [section["title"], section["note"]]
    copy = " ".join(words)
    assert not re.search(r"\b20\d\d\b", copy), copy
    assert not re.search(r"\b(?:odds|bets?|wagers?)\b", copy, re.IGNORECASE), copy


@pytest.mark.parametrize(
    ("raw", "label"),
    [
        ("Nadia Quill pregnant before 2028?", "Nadia Quill pregnant before 2028"),
        ("Will the bridge open by 2028?", "Will the bridge open by 2028"),
        ("Democratic Field Size 2028", "Democratic Field Size"),
        (
            "Will Nadia and Omar get married by May 1, 2025?",
            "Nadia and Omar get married by May 1, 2025",
        ),
    ],
)
def test_row_labels_keep_their_deadline(raw: str, label: str) -> None:
    assert _clean_section_market_label(raw) == label


def test_furthest_deadline_wins_and_order_never_matters() -> None:
    ladder = _market(51, "By...?", [("March", 0.1), ("December", 0.3)], group="g")
    year_end = _yes(52, "By December?", 0.3, group="g")
    early = _yes(53, "By March?", 0.1, group="g", ends=NOW + timedelta(days=80))
    undated = _yes(54, "Someday?", 0.1, group="g", ends=None)
    alone = {**_yes(55, "Alone?", 0.1), "group_id": None}
    alone_too = {**_yes(56, "Alone too?", 0.1), "group_id": None}
    rows = [ladder, early, alone, undated, year_end, alone_too]
    for order in (rows, rows[::-1]):
        kept = keep_furthest_deadline_per_group(order, parse_date=_parse_iso_dt_utc)
        assert {m["id"] for m in kept} == {52, 55, 56}


WEEK = timedelta(days=CARD_EXPIRY_WARNING_DAYS)
SOON, LATER = NOW + timedelta(days=2), NOW + timedelta(days=60)


@pytest.mark.parametrize(
    ("deadlines", "runs_out_at", "still_open"),
    [
        # Healthy: enough markets outlast the week.
        ([LATER, LATER, LATER], None, None),
        ([SOON, LATER, LATER, LATER], None, None),
        # Short within the week.
        ([SOON, LATER, LATER], SOON, 2),
        ([SOON, SOON + timedelta(days=3), LATER, LATER], SOON + timedelta(days=3), 2),
        ([SOON, SOON, SOON], SOON, 0),
        # The edge: a market ending exactly a week from now is not open after the week.
        ([NOW + WEEK, LATER, LATER], NOW + WEEK, 2),
        ([NOW + WEEK + timedelta(seconds=1), LATER, LATER], None, None),
        # No date is never counted as ending.
        ([None, None, None], None, None),
        ([None, SOON, LATER], SOON, 2),
        # Already short: the builder reports that refusal itself.
        ([SOON, LATER], None, None),
        ([], None, None),
    ],
)
def test_week_ahead_warning_states(deadlines, runs_out_at, still_open) -> None:
    warning = card_expiry_warning(
        slug="machinery-example", section="rows", deadlines=deadlines, needed=3, now=NOW
    )
    if runs_out_at is None:
        assert warning is None
    else:
        assert (warning.runs_out_at, warning.still_open) == (runs_out_at, still_open)
        assert f"{runs_out_at:%Y-%m-%d}" in warning.sentence()


@pytest.mark.asyncio
async def test_builder_warns_once_a_day_and_still_serves_the_card(caplog) -> None:
    definition = load_machinery_definition(
        CANDIDATES / "machinery-who-gets-engaged.json"
    )
    markets = [
        _yes(
            61,
            "Nadia Quill and Omar Vess engaged before 2028?",
            0.3,
            ends=NOW + timedelta(days=5),
        ),
        _yes(62, "Ivo Lark and Tess Moor engaged before 2028?", 0.2),
        _yes(63, "Pia Holt and Sam Reed engaged before 2028?", 0.1),
    ]
    db = {"events": [], "markets": markets, "paired_sets": {}, "market_histories": {}}
    machinery._card_expiry_warned_on.clear()
    with caplog.at_level(logging.WARNING, logger=machinery.logger.name):
        for minutes in (0, 2, 4, 24 * 60):
            result = await produce_container_machinery(
                db, definition, now=NOW + timedelta(minutes=minutes)
            )
            assert len(result.members) == 3
    said = [r.getMessage() for r in caplog.records if "runs out on" in r.getMessage()]
    assert len(said) == 2
    assert said[0].startswith(
        "Grouped card machinery-who-gets-engaged runs out on 2025-01-06"
    )

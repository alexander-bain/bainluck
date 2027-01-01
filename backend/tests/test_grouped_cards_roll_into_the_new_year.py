"""Couple, baby and AI cards fill from a new year's markets, and say a week ahead when they will empty.

Every name and number here is invented.
"""

from __future__ import annotations

import itertools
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
    deadline_phrase,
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
        "Nadia Quill & Omar Vess before 2026",
        "Ivo Lark & Tess Moor before 2028",
        "Pia Holt & Sam Reed by June 30, 2025",
    ]


def _moved(text: str, years: int) -> str:
    """The same words with every year moved on, so "June 30, 2025" can stand for 2027's."""
    return re.sub(r"\b20\d\d\b", lambda m: str(int(m.group()) + years), text)


def _moved_markets(markets: list[dict], years: int) -> list[dict]:
    for market in markets:
        market["name"] = _moved(market["name"], years)
        market["resolution_date"] = (
            _moved(market["resolution_date"] or "", years) or None
        )
    return markets


def _two_deadlines_for_one_couple(
    groups: tuple[str | None, str | None], years: int
) -> list[dict]:
    rows = [
        _yes(
            71,
            "Nadia Quill and Omar Vess engaged by June 30, 2025?",
            0.1,
            ends=NOW + timedelta(days=180),
        ),
        _yes(72, "Nadia Quill and Omar Vess engaged by December 30, 2025?", 0.8),
        _yes(73, "Ivo Lark and Tess Moor engaged in 2025?", 0.5),
        _yes(74, "Pia Holt and Sam Reed: Engaged before 2026?", 0.3),
    ]
    rows[0]["group_id"], rows[1]["group_id"] = groups
    return _moved_markets(rows, years)


def _rows(result) -> list[tuple[str, int]]:
    return [
        (item["title"], item["outcomes"][0]["rendered_percent"])
        for item in result.sections[0]["visual_block"]["items"]
    ]


def _discover_card_rows(result) -> list[tuple[str, int]]:
    return [(row["label"], row["rendered_percent"]) for row in result.rows]


@pytest.mark.asyncio
@pytest.mark.parametrize("years", [0, 2])  # this file's year, and 2027
@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize(
    "slug", ["machinery-who-gets-engaged", "machinery-engagements-and-weddings"]
)
@pytest.mark.parametrize(
    "groups", [("polymarket:71", "polymarket:72"), (None, None), ("g", "g")]
)
async def test_two_deadlines_for_one_couple_stay_two_dated_rows(
    groups, slug, flip, years
) -> None:
    """Merging them printed June's chance or December's, by which row arrived first."""
    markets = _two_deadlines_for_one_couple(groups, years)
    result = await _build(
        slug, markets[::-1] if flip else markets, now=NOW.replace(year=NOW.year + years)
    )
    rows = [
        ("Nadia Quill & Omar Vess by December 30, 2025", 80),
        ("Ivo Lark & Tess Moor before 2026", 50),
        ("Pia Holt & Sam Reed before 2026", 30),
    ]
    members = {72, 73, 74}
    if groups != ("g", "g"):
        rows.append(("Nadia Quill & Omar Vess by June 30, 2025", 10))
        members.add(71)
    rows = [(_moved(label, years), percent) for label, percent in rows]
    assert _rows(result) == rows
    assert _discover_card_rows(result) == rows[:3]
    # Only a market with its own row counts as shown, so Discover hides no other deadline.
    assert {int(m["id"]) for m in result.members} == members
    assert result.covered_market_ids == ()
    # "See all 4 couples" would count one couple twice.
    noun = "couples" if groups == ("g", "g") else "markets"
    card = result.machinery_card
    assert (card["item_count"], card["item_noun"]) == (len(rows), noun)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("first", "second", "rows"),
    [
        (
            _yes(75, "Omar Vess and Nadia Quill: Engaged by June 30, 2025?", 0.1),
            _yes(76, "Nadia Quill and Omar Vess engaged by December 30, 2025?", 0.8),
            {
                ("Omar Vess & Nadia Quill by June 30, 2025", 10),
                ("Nadia Quill & Omar Vess by December 30, 2025", 80),
            },
        ),
        (
            _yes(77, "Nadia Quill and Omar Vess engaged before 2026?", 0.2),
            _yes(78, "Nadia Quill and Omar Vess engaged before 2027?", 0.6),
            {
                ("Nadia Quill & Omar Vess before 2026", 20),
                ("Nadia Quill & Omar Vess before 2027", 60),
            },
        ),
        (
            _yes(79, "Will Nadia Quill and Omar Vess get engaged?", 0.7, ends=None),
            _yes(80, "Nadia Quill and Omar Vess engaged in 2025?", 0.4),
            {
                ("Nadia Quill & Omar Vess", 70),
                ("Nadia Quill & Omar Vess before 2026", 40),
            },
        ),
    ],
    ids=["names swapped", "two years", "one names no date"],
)
async def test_a_couple_keeps_both_rows_in_every_order(first, second, rows) -> None:
    others = [
        _yes(73, "Ivo Lark and Tess Moor engaged in 2025?", 0.5),
        _yes(74, "Pia Holt and Sam Reed: Engaged before 2026?", 0.3),
    ]
    rows = rows | {
        ("Ivo Lark & Tess Moor before 2026", 50),
        ("Pia Holt & Sam Reed before 2026", 30),
    }
    for order in itertools.permutations([first, second, *others]):
        result = await _build("machinery-who-gets-engaged", list(order))
        assert set(_rows(result)) == rows
        assert result.covered_market_ids == ()


DATED = "Nadia Quill and Omar Vess engaged by December 31, 2025?"
SAME_PERIOD = "Omar Vess and Nadia Quill: Engaged before 2026?"
OPEN = "Will Nadia Quill and Omar Vess get engaged?"
LAST_MINUTE_OF_2025 = datetime(
    2026, 1, 1, 4, 59, tzinfo=timezone.utc
)  # 8:59 PM Pacific
NEXT_EVENING = LAST_MINUTE_OF_2025 + timedelta(days=1)  # 1 January, 8:59 PM Pacific
UTC_MIDNIGHT = datetime(2026, 1, 1, tzinfo=timezone.utc)
END_OF_JUNE = datetime(2025, 7, 1, 3, 59, tzinfo=timezone.utc)
OPEN_1_JAN = "Nadia Quill & Omar Vess, closes January 1, 2026"
OPEN_31_DEC = "Nadia Quill & Omar Vess, closes December 31, 2025"
OPEN_30_JUN = "Nadia Quill & Omar Vess, closes June 30, 2025"
BEFORE_2026 = "Nadia Quill & Omar Vess before 2026"
BY_30_JUN = "Nadia Quill & Omar Vess by June 30, 2025"
BARE = "Nadia Quill & Omar Vess"
SWAPPED = "Omar Vess & Nadia Quill"


@pytest.mark.asyncio
@pytest.mark.parametrize("years", [0, 2])  # this file's year, and 2027
@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize(
    "slug", ["machinery-who-gets-engaged", "machinery-engagements-and-weddings"]
)
async def test_a_market_that_closes_on_january_1_is_not_one_that_ends_december_31(
    slug, flip, years
) -> None:
    """One undated row used to stand for both, at 10% or 80% by which market arrived first."""
    markets = _moved_markets(
        [
            _yes(91, DATED, 0.1, ends=LAST_MINUTE_OF_2025),
            _yes(92, OPEN, 0.8, ends=NEXT_EVENING),
            _yes(73, "Ivo Lark and Tess Moor engaged in 2025?", 0.5),
            _yes(74, "Pia Holt and Sam Reed: Engaged before 2026?", 0.3),
        ],
        years,
    )
    result = await _build(
        slug,
        markets[::-1] if flip else markets,
        now=datetime(2025 + years, 1, 7, 20, 0, tzinfo=timezone.utc),
    )
    rows = [
        (_moved(label, years), percent)
        for label, percent in [
            (OPEN_1_JAN, 80),
            ("Ivo Lark & Tess Moor before 2026", 50),
            ("Pia Holt & Sam Reed before 2026", 30),
            (BEFORE_2026, 10),
        ]
    ]
    assert _rows(result) == rows
    assert _discover_card_rows(result) == rows[:3]
    assert {int(m["id"]) for m in result.members} == {91, 92, 73, 74}
    assert result.covered_market_ids == ()
    assert result.machinery_card["item_noun"] == "markets"


# Each line: two markets on one couple (10%, then 80%), the rows they make when the venue
# lists them apart, and the one row when it lists them as one group and the later one wins.
# All trade the same here, so of two that are one contract the newer listing is shown.
BOTH_DEADLINES = {
    "one period, two wordings": (
        (DATED, LAST_MINUTE_OF_2025),
        (SAME_PERIOD, LAST_MINUTE_OF_2025),
        {(SWAPPED, 80)},
        (BARE, 10),
    ),
    "one period, closing a day apart": (
        (DATED, LAST_MINUTE_OF_2025),
        (SAME_PERIOD, NEXT_EVENING),
        {(SWAPPED, 80)},
        (SWAPPED, 80),
    ),
    "one period, one closing at midnight UTC": (
        (DATED, LAST_MINUTE_OF_2025),
        (SAME_PERIOD, UTC_MIDNIGHT),
        {(SWAPPED, 80)},
        (BARE, 10),
    ),
    "dated and open, closing together": (
        (DATED, LAST_MINUTE_OF_2025),
        (OPEN, LAST_MINUTE_OF_2025),
        {(BEFORE_2026, 10), (OPEN_31_DEC, 80)},
        (BARE, 10),
    ),
    "dated and open, closing at midnight UTC": (
        (DATED, LAST_MINUTE_OF_2025),
        (OPEN, UTC_MIDNIGHT),
        {(BEFORE_2026, 10), (OPEN_31_DEC, 80)},
        (BARE, 10),
    ),
    "dated and open, closing a day later": (
        (DATED, LAST_MINUTE_OF_2025),
        (OPEN, NEXT_EVENING),
        {(BEFORE_2026, 10), (OPEN_1_JAN, 80)},
        (OPEN_1_JAN, 80),
    ),
    "dated and open, no closing day": (
        (DATED, LAST_MINUTE_OF_2025),
        (OPEN, None),
        {(BEFORE_2026, 10), (BARE, 80)},
        (BARE, 10),
    ),
    "dated and open, both in June": (
        ("Nadia Quill and Omar Vess engaged by June 30, 2025?", END_OF_JUNE),
        (OPEN, END_OF_JUNE),
        {(BY_30_JUN, 10), (OPEN_30_JUN, 80)},
        (BY_30_JUN, 10),
    ),
    "both open, closing together": (
        (OPEN, LAST_MINUTE_OF_2025),
        (OPEN, LAST_MINUTE_OF_2025),
        {(BARE, 80)},
        (BARE, 10),
    ),
    "both open, one day written two ways": (
        (OPEN, LAST_MINUTE_OF_2025),
        (OPEN, UTC_MIDNIGHT),
        {(BARE, 80)},
        (BARE, 10),
    ),
    "both open, closing a day apart": (
        (OPEN, LAST_MINUTE_OF_2025),
        (OPEN, NEXT_EVENING),
        {(OPEN_31_DEC, 10), (OPEN_1_JAN, 80)},
        (OPEN_1_JAN, 80),
    ),
    "both open, one with no closing day": (
        (OPEN, NEXT_EVENING),
        (OPEN, None),
        {(OPEN_1_JAN, 10), (BARE, 80)},
        (OPEN_1_JAN, 10),
    ),
    "both open, neither with a closing day": (
        (OPEN, None),
        (OPEN, None),
        {(BARE, 80)},
        (BARE, 10),
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize("groups", [("a", "b"), (None, None), ("g", "g")])
@pytest.mark.parametrize("cell", BOTH_DEADLINES)
async def test_which_markets_on_one_couple_share_a_row(cell, groups, flip) -> None:
    first, second, apart, together = BOTH_DEADLINES[cell]
    markets = [
        _yes(91, first[0], 0.1, ends=first[1]),
        _yes(92, second[0], 0.8, ends=second[1]),
        _yes(73, "Ivo Lark and Tess Moor engaged in 2025?", 0.5),
        _yes(74, "Pia Holt and Sam Reed: Engaged before 2026?", 0.3),
    ]
    markets[0]["group_id"], markets[1]["group_id"] = groups
    result = await _build(
        "machinery-who-gets-engaged", markets[::-1] if flip else markets
    )
    expected = {together} if groups == ("g", "g") else apart
    rows = [row for row in _rows(result) if "Nadia" in row[0]]
    assert sorted(rows) == sorted(expected)
    # A market counts as covered only when another row stands for the very same contract.
    merged = groups != ("g", "g") and len(apart) == 1
    assert result.covered_market_ids == ((91,) if merged else ())


@pytest.mark.asyncio
async def test_one_deadline_written_three_ways_is_one_row_with_one_number() -> None:
    """Venues can price one contract differently. The one that trades most is shown."""
    markets = [
        _yes(81, DATED, 0.6, volume=700),
        _yes(82, SAME_PERIOD, 0.4, volume=900),
        _yes(83, "Nadia Quill and Omar Vess engaged this year?", 0.2, volume=800),
        _yes(84, "Ivo Lark and Tess Moor engaged this year?", 0.5),
        _yes(85, "Will Pia Holt and Sam Reed get engaged?", 0.3),
    ]
    for order in itertools.permutations(markets):
        result = await _build("machinery-who-gets-engaged", list(order))
        assert _rows(result) == [
            ("Ivo Lark & Tess Moor", 50),
            ("Omar Vess & Nadia Quill", 40),
            ("Pia Holt & Sam Reed", 30),
        ]
        assert sorted(result.covered_market_ids) == [81, 83]


@pytest.mark.parametrize(
    ("name", "phrase"),
    [
        ("A and B engaged in 2025?", "before 2026"),
        ("A and B: Engaged this year?", "before 2026"),
        ("A and B engaged by end of 2025?", "before 2026"),
        ("A and B engaged by the end of 2025?", "before 2026"),
        ("A and B engaged by December 31, 2025?", "before 2026"),
        ("A and B engaged before January 1, 2026?", "before 2026"),
        ("A and B engaged before 2026?", "before 2026"),
        ("A and B engaged before 2028?", "before 2028"),
        # Next year alone is a shorter period than "any day before it ends".
        ("A and B engaged in 2026?", "in 2026"),
        ("A and B engaged by Jun 30, 2025?", "by June 30, 2025"),
        ("A and B engaged by Sept. 9 2025?", "by September 9, 2025"),
        ("A and B engaged before July 1, 2025?", "by June 30, 2025"),
        # A day that doesn't exist is not guessed at.
        ("A and B engaged by June 31, 2025?", ""),
    ],
)
def test_a_deadline_reads_one_way_however_it_was_written(name, phrase) -> None:
    assert deadline_phrase(name, resolves_at=YEAR_END, now=NOW) == phrase


@pytest.mark.parametrize(
    ("resolves_at", "phrase"),
    [
        (None, ""),
        (END_OF_JUNE, "closes June 30, 2025"),
        # The evening of 31 December in New York is already 1 January in UTC.
        (UTC_MIDNIGHT, "closes December 31, 2025"),
        (LAST_MINUTE_OF_2025, "closes December 31, 2025"),
        (datetime(2026, 1, 1, 15, 0, tzinfo=timezone.utc), "closes January 1, 2026"),
        (NEXT_EVENING, "closes January 1, 2026"),
    ],
)
def test_a_name_without_a_date_says_the_day_the_market_closes(
    resolves_at, phrase
) -> None:
    name = "Will A and B get engaged?"
    assert deadline_phrase(name, resolves_at=resolves_at, now=NOW) == phrase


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

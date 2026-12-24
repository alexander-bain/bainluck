"""#11935 — a public card does not leave Discover because one of its parts has ended.

A grouping is shown whole or not at all. Two college cards had a part that ends long
before the thing they are about, and both were gone from that day on:

- "College Football National Championship": its second part held the conference title
  races, decided in the first days of December, while the Playoff was still to come.
  That part is now about the title game.
- "March Madness 2027": its first part was the poll of Dec 7. The card is now about
  the Final Four, which its other part already was.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from app.utils import (
    container_machinery,
    machinery_auto_promote,
    roundup_containers,
)
from app.utils.container_machinery import (
    _clean_outcome_label,
    build_container_machinery_producer,
    load_machinery_definition,
    produce_container_machinery,
)
from app.utils.machinery_auto_promote import evaluate_machinery_promotion_gate
from app.utils.roundup_containers import (
    RoundupRefusal,
    compose_roundup_container,
    compose_roundup_feed_item,
)

#: The quarterfinals are still to come; every conference has its champion.
NOW = datetime(2026, 12, 24, 5, 0, tzinfo=timezone.utc)


class _ClockType(type):
    def __instancecheck__(cls, value):
        return isinstance(value, datetime)


class _Clock(datetime, metaclass=_ClockType):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _that_evening(monkeypatch):
    """The whole file plays on one evening, whatever day it runs."""
    for module in (container_machinery, machinery_auto_promote, roundup_containers):
        monkeypatch.setattr(module, "datetime", _Clock)


CANDIDATES = Path(__file__).resolve().parents[1] / "data" / "groupings" / "candidates"
SLUG = "machinery-cfp-national-championship"
MARCH_MADNESS = "machinery-march-madness-2027"

TITLE, MATCHUP, RESULT, FROM_TEXAS = 181, 77746538, 77746531, 60207890
CONFERENCES = {232: "Big Ten", 233: "SEC", 234: "Big 12", 4121125: "Pac-12"}


def _market(
    mid: int, name: str, outcomes: list[tuple[str, float]], *, status: str = "open"
) -> dict[str, Any]:
    seen = (NOW - timedelta(hours=2)).isoformat()
    return {
        "id": mid,
        "name": name,
        "status": status,
        "source": "kalshi",
        "category": "football",
        "sport": "americanfootball_ncaaf",
        "volume": 500_000,
        "updated_at": seen,
        "outcomes": [
            {
                "id": mid * 10 + n,
                "name": label,
                "probability": probability,
                "last_updated": seen,
                "is_winner": status != "open" and probability == 1.0,
            }
            for n, (label, probability) in enumerate(outcomes, start=1)
        ],
    }


EIGHT_LEFT = [("Georgia", 0.49), ("Notre Dame", 0.21), ("Texas", 0.09), ("Utah", 0.04)]


def _snapshot(
    *, closed: tuple[int, ...] = (), title: list[tuple[str, float]] = EIGHT_LEFT
) -> dict[str, Any]:
    def status(mid: int) -> str:
        return "resolved" if mid in closed else "open"

    markets = [
        _market(
            TITLE,
            "College Football National Championship Winner",
            title,
        ),
        _market(
            MATCHUP,
            "College Football National Championship Matchup",
            [("Georgia vs Notre Dame", 0.36), ("Georgia vs Utah", 0.12)],
            status=status(MATCHUP),
        ),
        _market(
            RESULT,
            "CFP National Championship Outcome",
            [("Georgia beats Notre Dame", 0.25), ("Notre Dame beats Georgia", 0.14)],
            status=status(RESULT),
        ),
        _market(
            FROM_TEXAS,
            "Will a team from Texas win the 2027 College Football National Championship?",
            [("Yes", 0.11)],
            status=status(FROM_TEXAS),
        ),
        *(
            _market(
                mid,
                f"College Football {name} Championship Winner",
                [("Champion", 1.0), ("Runner-up", 0.0)],
                status="resolved",
            )
            for mid, name in CONFERENCES.items()
        ),
    ]
    return {
        "events": [],
        "markets": markets,
        "paired_sets": {},
        "market_histories": {},
        "teams": [],
    }


async def _build(
    snapshot: dict[str, Any], slug: str = SLUG
) -> tuple[dict[str, Any], dict[str, Any]]:
    definition = load_machinery_definition(CANDIDATES / f"{slug}.json")
    producer = build_container_machinery_producer(definition)
    result = await produce_container_machinery(snapshot, definition, now=NOW)
    assert not isinstance(result, RoundupRefusal), result.reasons
    return (
        compose_roundup_feed_item(producer, result),
        compose_roundup_container(producer, result),
    )


@pytest.mark.asyncio
async def test_card_and_page_stand_after_every_conference_is_decided() -> None:
    feed_item, page = await _build(_snapshot())

    rows = feed_item["data"]["roundup"]["rows"]
    assert [(r["label"], r["rendered_percent"]) for r in rows] == [
        ("Georgia", 49),
        ("Notre Dame", 21),
        ("Texas", 9),
    ]
    assert page["state"] == "published"
    assert [s["title"] for s in page["sections"]] == [
        "National Championship Contenders",
        "The Title Game",
    ]
    assert {m["id"] for s in page["sections"] for m in s["members"]} == {
        TITLE,
        MATCHUP,
        RESULT,
        FROM_TEXAS,
    }
    # Each row names its answer: a number with no team beside it says nothing.
    title_game = page["sections"][1]["visual_block"]["items"]
    assert [
        (it["title"], it["outcomes"][0]["rendered_percent"]) for it in title_game
    ] == [
        ("Title game matchup: Georgia vs Notre Dame", 36),
        ("Title game result: Georgia beats Notre Dame", 25),
        ("A team from Texas wins the title", 11),
    ]
    assert evaluate_machinery_promotion_gate(feed_item, slug=SLUG, now=NOW).public


@pytest.mark.asyncio
@pytest.mark.parametrize("decided", [MATCHUP, RESULT, FROM_TEXAS])
async def test_card_stays_when_one_of_the_title_game_markets_is_decided(
    decided: int,
) -> None:
    """Any one of the three can end first, and the other two still make a part."""
    feed_item, page = await _build(_snapshot(closed=(decided,)))
    assert decided not in {m["id"] for s in page["sections"] for m in s["members"]}
    assert len(page["sections"]) == 2
    assert evaluate_machinery_promotion_gate(feed_item, slug=SLUG, now=NOW).public


@pytest.mark.asyncio
async def test_card_stays_when_only_the_two_finalists_have_a_chance() -> None:
    """The week before the final: the pairing is closed and every beaten team stands at 0."""
    finalists = [("Georgia", 0.55), ("Texas", 0.45), ("Notre Dame", 0.0), ("Utah", 0.0)]
    feed_item, page = await _build(_snapshot(closed=(MATCHUP,), title=finalists))
    rows = feed_item["data"]["roundup"]["rows"]
    assert [(r["label"], r["rendered_percent"]) for r in rows] == [
        ("Georgia", 55),
        ("Texas", 45),
    ]
    assert len(page["sections"]) == 2
    assert evaluate_machinery_promotion_gate(feed_item, slug=SLUG, now=NOW).public


@pytest.mark.asyncio
async def test_a_half_empty_title_game_section_still_takes_the_card_away() -> None:
    """Whole or not at all has not changed: one market left is not a section."""
    definition = load_machinery_definition(CANDIDATES / f"{SLUG}.json")
    result = await produce_container_machinery(
        _snapshot(closed=(MATCHUP, FROM_TEXAS)), definition, now=NOW
    )
    assert isinstance(result, RoundupRefusal)
    assert result.reasons == (
        ("container_machinery", "too_few_markets:cfp_title_game"),
    )


@pytest.mark.asyncio
async def test_march_madness_stands_after_the_december_poll() -> None:
    def reach(mid: int, team: str, yes: float) -> dict[str, Any]:
        market = _market(
            mid,
            f"Will {team} reach the 2027 NCAA Men's Basketball Final Four?",
            [("No", round(1 - yes, 2)), ("Yes", yes)],
        )
        return {**market, "category": "basketball", "sport": "basketball_ncaab"}

    poll = _market(
        52755955,
        "College Basketball (M): #1 Ranked Team on Dec 7 AP Poll",
        [("Houston", 1.0), ("Duke", 0.0)],
        status="resolved",
    )
    snapshot = {
        **_snapshot(),
        "markets": [
            {**poll, "category": "basketball", "sport": "basketball_ncaab"},
            reach(68954775, "Houston", 0.31),
            reach(68954772, "Duke", 0.26),
            reach(68948342, "Kansas", 0.20),
            reach(68954773, "Florida", 0.18),
        ],
    }

    feed_item, page = await _build(snapshot, MARCH_MADNESS)
    rows = feed_item["data"]["roundup"]["rows"]
    assert [(r["label"], r["rendered_percent"]) for r in rows] == [
        ("Houston reaches the 2027 Final Four", 31),
        ("Duke reaches the 2027 Final Four", 26),
        ("Kansas reaches the 2027 Final Four", 20),
    ]
    assert [s["title"] for s in page["sections"]] == ["Final Four Contenders"]
    assert len(page["sections"][0]["members"]) == 4
    assert evaluate_machinery_promotion_gate(
        feed_item, slug=MARCH_MADNESS, now=NOW
    ).public


def test_no_public_card_has_a_part_named_after_one_day_without_an_end_date() -> None:
    """A part called "Dec 7 AP Poll" ends on Dec 7 and takes the whole card with it.

    A grouping with such a part has to say until when it stands (``valid_until``).
    """
    day = re.compile(
        r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.? \d{1,2}\b"
    )
    bound_to_vanish = {}
    for path in sorted(CANDIDATES.glob("machinery-*.json")):
        definition = json.loads(path.read_text(encoding="utf-8"))
        rule = definition.get("rule") or {}
        if definition.get("stage") != "public" or rule.get("valid_until"):
            continue
        dated = [
            str(section.get("title"))
            for section in rule.get("sections") or ()
            if day.search(str(section.get("title") or ""))
        ]
        if dated:
            bound_to_vanish[definition["slug"]] = dated
    assert bound_to_vanish == {}


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("Georgia vs Notre Dame", "Georgia vs Notre Dame"),
        ("Georgia beats Notre Dame", "Georgia beats Notre Dame"),
        ("Larkmoor defeats Tern Harbor", "Larkmoor defeats Tern Harbor"),
        ("Miami beat Utah", "Miami beat Utah"),
        # A name written in small letters still gets its capital.
        ("Mara quill", "Mara Quill"),
    ],
)
def test_the_small_words_between_two_teams_stay_small(raw: str, shown: str) -> None:
    assert _clean_outcome_label(raw) == shown

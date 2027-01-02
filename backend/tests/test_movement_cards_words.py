"""What a row on Discover's movement cards says, and what opens behind the card (#9878).

A reader is told whose chance moved, from what, to what, and since when. The website's tests read
the same payload (``fixtures/movement_cards_9878.json``), so both halves keep one shape.
"""

from __future__ import annotations

import json
import os
from pathlib import Path as File
from typing import Any

import pytest

from app.models.models import FuturesOutcome
from app.utils import biggest_movers as bm
from app.utils.long_shot_movers import build_long_shot_movers_producer
from app.utils.movement_readings import says_the_same, whose_chance
from app.utils.roundup_containers import (
    ROUNDUP_PRODUCERS,
    RoundupMembers,
    clean_roundup_row_label,
    compose_roundup_feed_item,
)
from tests.lib_movement_cards import (
    DAY,
    HOUR,
    IT,
    NOW,
    Board,
    Path,
    Quote,
    another,
    board,
    company,
    game,
    graded,
    hopefuls,
    kalshi,
    movers,
    one,
    produced,
    rink,
    served,
    yes,
)

CASES = File(__file__).parent / "fixtures" / "movement_cards_9878.json"


# --- whose chance --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "answer", "said"),
    [
        # fmt: off
        # "Yes" is the title itself. Every other answer is named.
        ("Port Ellery tram opens this winter", "Yes", "Port Ellery tram opens this winter"),
        (
            "Will Port Ellery open its tram this winter?", "Yes",
            "Will Port Ellery open its tram this winter?"),
        ("2026 Pell Cup Winner", "Harbor Seals", "Harbor Seals: 2026 Pell Cup Winner"),
        ("Seals vs. Owls", "Owls", "Owls: Seals vs. Owls"),
        (
            "Who will chair the Port Ellery council?", "Dana Whitlock",
            "Who will chair the Port Ellery council? Dana Whitlock"),
        # A blank in the title takes the answer.
        (
            "Will Mara Quill release ___ in 2025?", "a live album",
            "Will Mara Quill release a live album in 2025?"),
        # The blank took it, whatever else stands in the title, and no word stands there twice.
        (
            "Will Mara Quill release ___ albums in 2025?", "2",
            "Will Mara Quill release 2 albums in 2025?"),
        (
            "Dana Whitlock approval at least ___ on November 1, 2025?", "35.0+",
            "Dana Whitlock approval at least 35.0 on November 1, 2025?"),
        (
            "Mara Quill album on the Pell chart top ___ by November 30, 2025?", "Top 10",
            "Mara Quill album on the Pell chart top 10 by November 30, 2025?"),
        # A venue's answer can be the whole title, or words of it.
        (
            "Ferry traffic returns to normal by December 31, 2025?",
            "Ferry traffic returns to normal by December 31, 2025",
            "Ferry traffic returns to normal by December 31, 2025?"),
        (
            "Will Halden annex any island by...?",
            "Will Halden annex any island by December 31, 2025",
            "Will Halden annex any island by December 31, 2025?"),
        ("Seals FC vs. Owls FC", "Draw (Seals FC vs. Owls FC)", "Draw: Seals FC vs. Owls FC"),
        ("Will the tram open before 2026?", "Before 2026", "Will the tram open before 2026?"),
        (
            "Will the ferry fare be below 4.00% of income in May?", "Below 4.00%",
            "Will the ferry fare be below 4.00% of income in May?"),
        # Another date, a number that stands there for something else, and one of two sides.
        (
            "Mayor out before December 31, 2025?", "Before 2025",
            "Mayor out before December 31, 2025? Before 2025"),
        (
            "How many ferries sail from December 28, 2024 to January 3, 2025?", "3",
            "How many ferries sail from December 28, 2024 to January 3, 2025? 3"),
        (
            "Will the tram open before or after the ferry?", "After",
            "Will the tram open before or after the ferry? After"),
        # The title can't be said for its other side.
        ("Port Ellery tram opens this winter", "No", None),
        ("Seals vs. Owls: O/U 45.5", "Under", None),
        ("Seals vs. Owls: O/U 45.5", "No", None),
        # A long dash is a pause or a range.
        (
            "Larch Open \u2014 first round leader", "Iona Vale",
            "Iona Vale: Larch Open, first round leader"),
        ("2025\u201326 Pell Cup Winner", "Harbor Seals", "Harbor Seals: 2025-26 Pell Cup Winner"),
        ("Snow in Port Ellery? \u2014 December", "Yes", "Snow in Port Ellery? December"),
        (
            "Highest tide in Port Ellery in 2025?", "8.0 \u2013 8.1",
            "Highest tide in Port Ellery in 2025? 8.0 to 8.1"),
        (
            "Port Ellery rent change in 2025", "-0.9 \u2013 -0.5%",
            "-0.9 to -0.5%: Port Ellery rent change in 2025"),
        (
            "Port Ellery population change (July 2024 \u2013 July 2026)?", "Decrease",
            "Port Ellery population change (July 2024 to July 2026)? Decrease"),
        # One name stays one name.
        (
            "2025 Pell Peace Prize Winner", "Harbor Circle \u2013 Families Forum",
            "Harbor Circle - Families Forum: 2025 Pell Peace Prize Winner"),
        # The words of a betting slip, the venues' names and "question" stay off a card.
        ("Spread: Seals (-3.5)", "Seals", None),
        ("Seals (-3.5)", "Yes", None),
        ("Seals vs. Owls", "Spread -2.5", None),
        ("Seals vs. Owls: Spread", "Seals win by over 2.5 goals", None),
        ("Seals vs. Owls: 1st Half Spreads", "Seals win by over 2.5 goals", None),
        ("Seals vs. Owls: BTTS", "Yes", None),
        ("Best bet of the week", "Seals", None),
        ("Will Polymarket list on an exchange?", "Yes", None),
        ("How many questions will the council take?", "4 to 6", None),
        ("Odds of a strike", "Yes", None),
        # The same letters inside other words are fine, and so is the one real award that has the
        # word in its name.
        ("Will the Goddard line reopen?", "Yes", "Will the Goddard line reopen?"),
        ("Will the fire spread to Port Ellery?", "Yes", "Will the fire spread to Port Ellery?"),
        ("Will measles spread?", "Yes", "Will measles spread?"),
        ("Halden alphabet mural opens", "Yes", "Halden alphabet mural opens"),
        ("BET Awards Best New Artist", "Mara Quill", "Mara Quill: BET Awards Best New Artist"),
        # A venue's second list of numbers for one market says so in a trader's words.
        ("How many ferries will sail? (Higher Strikes)", "14", "How many ferries will sail? 14"),
        ("Snow in Port Ellery? (LOWER STRIKES)", "Yes", "Snow in Port Ellery?"),
        (
            "Will the ferry talks fail? (more strikes planned)", "Yes",
            "Will the ferry talks fail? (more strikes planned)"),
        # An answer can end in a mark of its own.
        (
            "Harbor Heroes cast", "Mara Quill as the Captain?",
            "Mara Quill as the Captain? Harbor Heroes cast"),
        # fmt: on
    ],
)
def test_a_row_names_whose_chance_it_is(title, answer, said):
    assert whose_chance(title, answer) == said


@pytest.mark.parametrize(
    ("one_row", "other_row", "same"),
    [
        # fmt: off
        # A list at one venue, and a market of its own at the other.
        (
            "Next mayor of Port Ellery? Mara Quill",
            "Will Mara Quill be the next mayor of Port Ellery?", True),
        (
            "Mara Quill: Port Ellery Mayoral Election Winner",
            "Will Mara Quill win the 2026 Port Ellery mayoral election?", True),
        (
            "2026 mayoral race: who will be on the ballot? Mara Quill",
            "Will Mara Quill be on the ballot for the 2026 mayoral race?", True),
        (
            "Which cities will the Seals visit by May? Halden",
            "Will the Seals visit Halden by May?", True),
        ("How many ferries will sail? 14", "Will 14 ferries sail?", True),
        ("What will the mayor open next? Ferry", "Will the mayor open the ferry next?", True),
        ("Where will the Seals play next? Halden", "Will the Seals play in Halden next?", True),
        # The same list at both, named in two ways.
        ("Mara Quill: 2026 Mayoral Nominee", "Mara Quill: Mayoral Nominee 2026", True),
        (
            "Who will release a new song this year? Mara Quill",
            "Which artists will release a new song in 2026? Mara Quill", True),
        ("Iona Vale: Larch Trophy", "Iona Vale: Larch Trophy Winner", True),
        (
            "Who will win the Larch Trophy in 2026? Iona Vale",
            "Iona Vale: Larch Trophy Champion 2026", True),
        (
            "Iona Vale: Harbor\u2019s Player of the Year for 2026",
            "Iona Vale: Harbor Player of the Year 2026", True),
        # One word more or less, and it is another chance.
        ("Mara Quill: 2026 Mayoral Nominee", "Jo Pike: 2026 Mayoral Nominee", False),
        ("Iona Vale: Larch Trophy 2026", "Iona Vale: Larch Trophy 2025", False),
        ("Iona Vale: Larch Trophy Winner", "Iona Vale: Larch Trophy Nominee", False),
        ("Iona Vale: Women's Larch Trophy", "Iona Vale: Larch Trophy", False),
        (
            "Who will have the best ferry? Halden", "Who will have the second best ferry? Halden",
            False),
        (
            "Who will release an album this year? Mara Quill",
            "Who will announce an album this year? Mara Quill", False),
        ("Seals: teams with 90+ points", "Seals: teams with 100+ points", False),
        ("Ferry fare above $4 in May?", "Ferry fare below $4 in May?", False),
        ("Will Mara Quill visit North Halden?", "Will Mara Quill visit South Halden?", False),
        ("Will Mara Quill resign?", "Will Mara Quill not resign?", False),
        ("\u041f\u0430\u0440\u043e\u043c", "\u041c\u044d\u0440", False),
        # fmt: on
    ],
)
def test_two_rows_can_say_one_thing_in_other_words(one_row, other_row, same):
    assert says_the_same(one_row, other_row) is says_the_same(other_row, one_row) is same


def test_a_total_is_said_as_a_number_of_points():
    said = whose_chance("Seals vs. Owls: O/U 45.5", "Over", sport="americanfootball_nfl")
    assert said is not None and "46" in said and "O/U" not in said and "45.5" not in said, said


@pytest.mark.asyncio
@pytest.mark.parametrize("slug", [bm.BIGGEST_MOVERS_TODAY_PRODUCER.slug, "long shots"])
@pytest.mark.parametrize(
    ("title", "answer", "said"),
    [
        ("The Port Ellery strike is over", "Yes", "The Port Ellery strike is over"),
        ("Halden builds the bridge it voted for", "Yes", "Halden builds the bridge it voted for"),
        (
            "Will the tram open before or after the ferry?",
            "After",
            "Will the tram open before or after the ferry? After",
        ),
    ],
)
async def test_a_whole_title_keeps_its_last_word(slug, title, answer, said):
    """The card drops a last "over" or "after" from a title that was cut short. These were not."""
    longs = slug == "long shots"
    made = build_long_shot_movers_producer() if longs else ROUNDUP_PRODUCERS[slug]
    then, now = (6, 21) if longs else (45, 60)
    legs: dict[str, Path] = {answer: (then, now)}
    if answer != "Yes":
        legs["Before"] = (100 - then, 100 - now)
    card, collection, members = await served(made, board(IT, title, "Trams", legs), *hopefuls())
    assert card is not None, members
    row = next(r for r in card["data"]["roundup"]["rows"] if r["market_id"] == IT)
    assert row["label"] == (f"{said} \u00b7 +15 pts" if longs else said)
    # The collection lists the market under the same words.
    member = next(m for m in collection["sections"][0]["members"] if m["id"] == IT)
    assert said in json.dumps(member, ensure_ascii=False)


@pytest.mark.asyncio
async def test_a_total_on_a_card_counts_what_its_sport_counts():
    legs: dict[str, Path] = {"Over": (30, 60), "Under": (70, 40)}
    it = board(IT, "Seals vs. Owls: O/U 45.5", "Pell Bowl", legs, llm_sport_category="football")
    assert (await movers("today", it)).rows[IT]["label"] == "Seals vs. Owls: at least 46 points"


@pytest.mark.asyncio
async def test_a_row_has_the_name_that_we_gave_its_market(monkeypatch):
    """A few markets wear a name of ours on their own page, because the venue's says too little."""
    ours = "Port Ellery opens its second tram line"
    monkeypatch.setattr(
        "app.utils.market_display_name.FUTURES_READER_NAME_OVERRIDES", ((IT, "kalshi", ours),)
    )
    it = board(IT, "Tram line 2", "Trams", {"Yes": (20, 45)})
    assert (await movers("today", it)).rows[IT]["label"] == ours


@pytest.mark.asyncio
async def test_a_market_that_cannot_be_said_plainly_has_no_row():
    """It is left out for its words, and counted. The others stay."""
    it = board(
        IT,
        "Spread: Harbor Seals (-3.5)",
        "Pell Cup",
        {"Harbor Seals": (30, 60), "Bayview Owls": (70, 40)},
    )
    card = await movers("today", it)
    assert IT not in card.rows
    assert card.traps["words_not_for_readers"] == 1


# --- from what, to what, since when --------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("window", "since"),
    [("today", "yesterday"), ("this_week", "a week ago"), ("this_month", "a month ago")],
)
async def test_a_row_says_from_what_and_since_when(window, since):
    climbed = one((30, 64), (70, 36))
    fell = board(2, "Cedar Bay pool opens by spring", "Pools", {"Yes": (71, 40)})
    rows = (await movers(window, climbed, fell)).rows
    assert rows[IT]["label"] == rows[IT]["name"] == "Harbor Seals: 2026 Pell Cup Winner"
    assert rows[2]["label"] == rows[2]["name"] == "Cedar Bay pool opens by spring"
    assert [rows[i]["delta_label"] for i in (IT, 2)] == [
        f"Up from 30% {since}",
        f"Down from 71% {since}",
    ]
    assert [rows[i]["rendered_percent"] for i in (IT, 2)] == [64, 40]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("then", "said"), [(0.004, "Up from <1% yesterday"), (0.996, "Down from >99% yesterday")]
)
async def test_an_open_chance_never_started_at_0_or_100(then, said):
    at_the_edge = Quote(then, round(then - 0.001, 4), round(then + 0.001, 4), then)
    card = await movers("today", yes([(10_000, at_the_edge), (10, 50)], source="polymarket"))
    assert card.rows[IT]["delta_label"] == said


@pytest.mark.asyncio
async def test_the_biggest_move_stays_first():
    """Three titles about one place are one too many. The market that replaces one goes in by size."""
    moved = [
        ("Silver Harbor pier vote passes", 20, "Arts"),
        ("Silver Harbor museum opens in December", 25, "Civic"),
        ("Silver Harbor ferry route added", 30, "Arts"),
        ("Lantern parade moves indoors", 35, "Arts"),
        ("Coral Bay seawall vote passes", 50, "Coast"),
        ("Orchard strike ends by December", 52, "Labor"),
    ]
    boards = [
        board(i, title, league, {"Yes": (then, 60)})
        for i, (title, then, league) in enumerate(moved, start=1)
    ]
    card = await produced("today", *boards)
    sizes = [abs(row["delta_points"]) for row in card.built.rows]
    assert len(sizes) >= 4 and sizes == sorted(sizes, reverse=True), sizes
    # The page lists the markets in the order of the card.
    assert [m["id"] for m in card.built.members] == [row["market_id"] for row in card.built.rows]


@pytest.mark.asyncio
async def test_the_bar_of_a_share_is_as_long_as_its_percent():
    """The website draws the bar from the chance, and prints the percent beside it."""
    card = await movers("today", one((40, 75), (40, 25), (20, 50)))
    assert (card.rows[IT]["rendered_percent"], card.rows[IT]["probability"]) == (50, 0.5)


@pytest.mark.asyncio
async def test_of_equal_moves_the_one_with_the_most_trades_stands_first():
    traded = {1: 100, 2: 9_000, 3: 2_000}
    titles = {
        1: "Silver Harbor pier vote passes",
        2: "Coral Bay seawall vote passes",
        3: "Orchard strike is over",
    }
    boards = [
        board(i, titles[i], f"League {i}", {"Yes": (30, 50)}, volume_24h=n)
        for i, n in traded.items()
    ]
    card = await produced("today", *boards)
    assert [row["market_id"] for row in card.built.rows] == [2, 3, 1]


# --- why: our own results, and only those that go with the move ----------------------------

#: The Harbor Seals, whose game ended five hours ago.
SEALS = 501
_GAME = {"home_team_id": SEALS, "away_team_id": 502}


def _seals(path: Path) -> Board:
    rest = [(h, 100 - p) for h, p in path]
    return graded(one(path, rest), "Harbor Seals", team_id=SEALS)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("games", "path", "reason"),
    [
        # fmt: off
        ([game(**_GAME)], [(10_000, 30), (5, 64)], "Harbor Seals beat Meadow Hawks 4-1."),
        # They lost, and their chance went up: the game is not why.
        ([game(**_GAME, home_score=1, away_score=4)], [(10_000, 30), (5, 64)], None),
        (
            [game(**_GAME, home_score=1, away_score=4)], [(10_000, 88), (5, 60)],
            "Meadow Hawks beat Harbor Seals 4-1."),
        # Nearly all of the move came before the game.
        ([game(**_GAME)], [(10_000, 30), (20, 61), (5, 64)], None),
        # A later game went the other way.
        (
            [
                game(**_GAME, mid=1, ended=16),
                game(**_GAME, mid=2, ended=3, home_score=0, away_score=2)],
            [(10_000, 30), (16, 64)], None),
        ([game(**_GAME, ended=30)], [(10_000, 30), (10, 64)], None),
        ([game("scheduled", **_GAME)], [(10_000, 30), (5, 64)], None),
        ([game(home_team_id=777, away_team_id=502)], [(10_000, 30), (5, 64)], None),
        # fmt: on
    ],
    ids=[
        # fmt: off
        "won", "lost and rose", "lost and fell", "before the game", "a later game", "last week",
        "not played", "another team",
        # fmt: on
    ],
)
async def test_a_game_is_the_reason_only_when_it_goes_with_the_move(games, path, reason):
    card = await movers("today", _seals(path), before=(rink(), *games))
    assert card.rows[IT].get("reason") == reason


@pytest.mark.asyncio
async def test_a_game_is_the_reason_only_for_the_row_that_it_moved():
    """Two rows follow the Seals. The cup moved a day before their game, and the division with it."""
    division = graded(
        board(
            2,
            "Northern Division Winner",
            "Pell North",
            {"Harbor Seals": [(10_000, 45), (5, 65)], "Cedar Bay": [(10_000, 55), (5, 35)]},
        ),
        "Harbor Seals",
        team_id=SEALS,
    )
    card = await movers(
        "today", _seals([(10_000, 30), (20, 64)]), division, before=(rink(), game(**_GAME))
    )
    assert [card.rows[i].get("reason") for i in (IT, 2)] == [
        None,
        "Harbor Seals beat Meadow Hawks 4-1.",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("columns", "reason"),
    [
        ({"group_id": "pell-2026"}, "Related market Pell Cup Final Host settled Port Ellery."),
        ({"canonical_market_key": "pell_championship"}, None),
        ({"group_id": "pell-2026", "name": "Who hosts the Pell Cup Final?"}, None),
        ({"group_id": "pell-2026", "settled_at": NOW - 9 * DAY}, None),
        ({"group_id": "pell-2026", "winner": None}, None),
    ],
    ids=[
        "same group",
        "same bucket only",
        "a title that asks",
        "settled last week",
        "nobody won it",
    ],
)
async def test_a_settled_market_is_the_reason_only_inside_its_own_group(columns, reason):
    fields: dict[str, Any] = {
        "name": "Pell Cup Final Host",
        "settled_at": NOW - 3 * HOUR,
        "winner": True,
        **columns,
    }
    won = FuturesOutcome(
        id=7701, name="Port Ellery", external_id="leg-7701", is_winner=fields.pop("winner")
    )
    settled = another(77, fields.pop("name"), status="resolved", outcomes=[won], **fields)
    it = one((30, 64), (70, 36), group_id="pell-2026", canonical_market_key="pell_championship")
    card = await movers("today", it, before=(settled,))
    assert card.rows[IT].get("reason") == reason


# --- the payload, as the website and the iPhone read it ------------------------------------


def _lines(value: Any, pad: str = "") -> str:
    """JSON with each row of a card on one line, so that a changed row is one changed line."""
    line = json.dumps(value, sort_keys=True)
    if len(line) <= 700 or not isinstance(value, (dict, list)):
        return line
    if isinstance(value, dict):
        ends = "{}"
        made = [f"{json.dumps(k)}: {_lines(value[k], pad + ' ')}" for k in sorted(value)]
        short = ", ".join(part for part in made if len(part) < 120)
        parts = [short, *(part for part in made if len(part) >= 120)]
        parts = [part for part in parts if part]
    else:
        ends, parts = "[]", [_lines(part, pad + " ") for part in value]
    return f"{ends[0]}\n{pad} " + f",\n{pad} ".join(parts) + f"\n{pad}{ends[1]}"


@pytest.mark.asyncio
async def test_the_website_reads_the_same_cards():
    """Both cards and their collections as they are served, for the website's own test to draw."""
    made = {}
    for name, producer, boards in (
        (
            "biggest_movers",
            bm.BIGGEST_MOVERS_THIS_WEEK_PRODUCER,
            [
                one((30, 64), (70, 36)),
                board(2, "Cedar Bay pool opens by spring", "Pools", {"Yes": (71, 40)}),
                *company(),
            ],
        ),
        (
            "long_shots",
            build_long_shot_movers_producer(),
            [
                one((9, 31), (91, 69)),
                board(2, "Will Cedar Bay open its pool by spring?", "Pools", {"Yes": (7, 21)}),
                board(
                    3,
                    "Ashfern ferry sails all winter",
                    "Ferries",
                    {"Yes": [(10_000, kalshi(0.003, 0.005, 0.004)), (9, 12)]},
                ),
                *hopefuls(),
            ],
        ),
    ):
        item, container, _ = await served(producer, *boards)
        made[name] = {"feed_item": item, "container": container}
    made = json.loads(json.dumps(made))
    if os.getenv("REWRITE_MOVEMENT_CARDS"):
        CASES.write_text(_lines(made) + "\n", encoding="utf-8")
    assert json.loads(CASES.read_text(encoding="utf-8")) == made
    rows = made["biggest_movers"]["feed_item"]["data"]["roundup"]["rows"]
    listed = made["biggest_movers"]["container"]["sections"][0]["members"]
    assert [m["id"] for m in listed] == [r["market_id"] for r in rows] == [IT, 2, 91, 92, 93]
    for row, member in zip(rows, listed):
        # One market, one sentence, one number, on the card and on the page behind it.
        assert (
            member["destination"]["web"]
            == row["destination"]["web"]
            == f"/futures/{row['market_id']}"
        )
        assert member["card"]["name"] == row["label"]
        assert member["card"]["top_outcomes"][0]["rendered_percent"] == row["rendered_percent"]
        # The iPhone refuses a card when one row opens two things.
        assert "event_id" not in row


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "producer",
    [
        bm.BIGGEST_MOVERS_TODAY_PRODUCER,
        bm.BIGGEST_MOVERS_THIS_WEEK_PRODUCER,
        bm.BIGGEST_MOVERS_THIS_MONTH_PRODUCER,
        build_long_shot_movers_producer(),
    ],
    ids=lambda producer: producer.slug,
)
async def test_every_market_of_a_collection_carries_the_id_of_its_answer(producer):
    """The iPhone drops a market whose answer has none, and then the page behind the card is empty."""
    long_shots = producer.slug == "roundup-long-shot-movers"
    then, now = (9, 31) if long_shots else (30, 64)
    it = one((then, now), (100 - then, 100 - now))
    item, container, _ = await served(producer, it, *(hopefuls() if long_shots else company()))
    members = container["sections"][0]["members"]
    cards = [member["card"] for member in members]
    for card in [*cards, *(entry["data"] for entry in item["data"]["items"])]:
        (answer,) = card["top_outcomes"]
        assert isinstance(answer["id"], int), answer
        if card["id"] == IT:
            assert answer["id"] == it.legs["Harbor Seals"].id


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("The Port Ellery strike is over", "The Port Ellery strike is over"),
        # Another kind of row brings no name, or the name of a part. Its label can have been cut.
        (None, "The Port Ellery strike is"),
        ("", "The Port Ellery strike is"),
        ("Strike", "The Port Ellery strike is"),
        ("The Port Ellery strike", "The Port Ellery strike is"),
    ],
)
def test_a_label_keeps_its_last_word_when_its_row_says_that_it_is_whole(name, said):
    members = RoundupMembers(
        members=[
            {"type": "market", "id": i, "card": {"id": i, "name": f"Market {i}"}} for i in (1, 2, 3)
        ],
        rows=[
            {"market_id": i, "label": "The Port Ellery strike is over", "name": name}
            for i in (1, 2, 3)
        ],
        title="Today",
    )
    item = compose_roundup_feed_item(bm.BIGGEST_MOVERS_TODAY_PRODUCER, members)
    assert {row["label"] for row in item["data"]["roundup"]["rows"]} == {said}


@pytest.mark.parametrize(
    ("label", "said"),
    [
        ("Best song of the year, and", "Best song of the year"),
        ("Jo Pike tours With", "Jo Pike tours"),
        ("Jo Pike tours with,", "Jo Pike tours"),
        ("Over", "Over"),
    ],
)
def test_a_line_that_was_cut_short_does_not_stop_in_the_middle(label, said):
    assert clean_roundup_row_label(label) == said

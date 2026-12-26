"""A kit card in Discover says what today's card says, or today's card stays (#13551).

Behind the owner's preview switch the page sends its grouped cards and gets a
Kit v1 look back for the ones that fit. The cards in
``fixtures/kit_discover_13551.json`` are invented; the website's tests draw the
same cards with the answers stored beside them, from their own copy of the file
(``kitDiscover13551.json``), so both halves are held to one set of numbers.

To store new answers after a change to the set builder's wording, run
``python3 -m tests.test_kit_discover_cards_13551`` from ``backend/``, copy the
file over the website's, and put the printed fingerprint in both tests.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import itertools
import json
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.utils.kit_discover_cards as kit
from app.utils.graded_card import rendered_percent
from app.utils.kit_v1_spec import validate_kit_v1_card
from app.utils.roundup_containers import (
    RoundupMembers,
    RoundupProducer,
    compose_roundup_feed_item,
)

FIXTURE = Path(__file__).parent / "fixtures" / "kit_discover_13551.json"
SET = json.loads(FIXTURE.read_text(encoding="utf-8"))
CARDS = {c["case"]: c for c in SET["cards"]}
NOW = datetime.fromisoformat(SET["now"])
#: The website's test names the same one, so neither copy changes alone.
FINGERPRINT = "961a57a37d5e2e4c5748a25db3f12cc991e8a0dcb17d95e7e9da99491e5cbf08"


class InventedPictures:
    def resolve(self, name: Any, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return dict(SET["pictures"].get(str(name or "").strip().lower(), {}))


def _item(case: str) -> dict[str, Any]:
    return copy.deepcopy(CARDS[case]["item"])


def _build(item: dict[str, Any], now: datetime = NOW) -> dict[str, Any]:
    return kit.kit_card_for_discover_item(item, now=now, resolver=InventedPictures())


def _printed(answer: dict[str, Any]) -> list[int]:
    """Every percent the kit card draws, in reading order."""
    texts = kit._texts(answer["kit_card"]["body"])
    return [n for t in texts for n in sorted(kit._percents([t]))]


def _words(answer: dict[str, Any]) -> str:
    return json.dumps(answer["kit_card"], ensure_ascii=False)


def _members(item: dict[str, Any]) -> list[dict[str, Any]]:
    return [m["data"] for m in item["data"]["items"]]


def _machinery_rows(item: dict[str, Any]) -> list[dict[str, Any]]:
    return item["data"]["roundup"]["machinery_card"]["rows"]


# -- which cards fit ----------------------------------------------------------


@pytest.mark.parametrize("case", sorted(CARDS))
def test_every_invented_card_is_answered_like_the_stored_answer(case: str) -> None:
    fresh, stored = _build(_item(case)), CARDS[case]["answer"]
    for key in ("fits", "layout", "variant"):
        assert fresh[key] == stored[key]
    if not fresh["fits"]:
        assert fresh["kit_card"] is None and fresh["reason"]
        return
    assert fresh["reason"] is None
    assert _printed(fresh) == _printed(stored)
    assert validate_kit_v1_card(fresh["kit_card"]) == (True, [])


def test_the_website_draws_the_same_invented_cards() -> None:
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == FINGERPRINT


def test_the_invented_cards_reach_three_layouts_and_two_refusals() -> None:
    layouts = {c["answer"]["layout"] for c in SET["cards"]}
    assert layouts == {"stack", "grid", "axis", None}
    assert sum(not c["answer"]["fits"] for c in SET["cards"]) == 2


def test_the_sent_card_is_not_changed() -> None:
    for case in CARDS:
        item = _item(case)
        _build(item)
        assert item == CARDS[case]["item"]


# -- the numbers are the ones the page prints ---------------------------------


def test_an_award_grid_prints_the_percents_todays_rows_print() -> None:
    """The raw prices round to 57% and 100%; today's rows print 58% and 99%."""
    rows = _build(_item("grid"))["kit_card"]["body"]["rows"]
    cells = [[c["marks"][0]["center_label"] for c in row["cells"]] for row in rows]
    assert cells[:3] == [["58%", "99%"], ["34%", "94%"], ["6%", "98%"]]
    # Today's card prints three films. The fourth takes its market page's own percent.
    assert cells[3] == ["1%", "81%"]


def test_a_game_prints_the_two_chances_of_its_row() -> None:
    first = _build(_item("slate"))["kit_card"]["body"]["items"][0]["marks"]
    assert [m["display"] for m in first if m["mark"] == "number"] == ["49%", "51%"]


def test_where_a_row_and_its_market_disagree_the_printed_row_wins() -> None:
    """The feed can carry a newer price on the market than on the row the reader sees."""
    item = _item("axis")
    item["data"]["roundup"]["rows"][0].update(probability=0.361, rendered_percent=36)
    assert _printed(_build(item)) == [36, 41, 33]


def test_a_yes_or_no_market_shows_the_chance_that_it_happens() -> None:
    """These markets are served with No first."""
    assert all(
        m["top_outcomes"][0]["name"] == "No" for m in _members(_item("countdown"))
    )
    item = _item("countdown")
    assert _printed(_build(item)) == [62, 39, 15, 8]
    # The same markets on a card that prints no rows of its own.
    item["data"].update(kind="theme", roundup=None)
    assert _printed(_build(item)) == [62, 39, 15, 8]


def test_a_same_deadline_row_keeps_the_words_of_todays_row() -> None:
    """From the title the set builder makes "The Lindow tram open"."""
    item = _item("countdown")
    items = _build(item)["kit_card"]["body"]["items"]
    kit_rows = [m["text"] for i in items for m in i["marks"] if m["mark"] == "word"]
    assert kit_rows == [row["label"] for row in item["data"]["roundup"]["rows"]]


def test_a_moved_price_moves_the_kit_card_with_it() -> None:
    item = _item("stack")
    for row in (item["data"]["roundup"]["rows"][0], _machinery_rows(item)[0]):
        row.update(probability=0.61, rendered_percent=61, unfloored_percent=61)
    assert _printed(_build(item))[0] == 61


def test_an_open_chance_never_prints_0_or_100() -> None:
    item = _item("stack")
    machinery = _machinery_rows(item)
    for rows in (item["data"]["roundup"]["rows"], machinery):
        rows[0].update(probability=0.998, rendered_percent=99, unfloored_percent=100)
        rows[1].update(probability=0.002, rendered_percent=1, unfloored_percent=0)
    answer = _build(item)
    drawn = [
        m["display"]
        for i in answer["kit_card"]["body"]["items"]
        for m in i["marks"]
        if m["mark"] == "number"
    ]
    assert drawn == [">99%", "<1%", "34%"]


def test_a_percent_the_page_does_not_hold_keeps_todays_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = copy.deepcopy(CARDS["stack"]["answer"]["kit_card"])
    number = next(
        m for m in built["body"]["items"][0]["marks"] if m["mark"] == "number"
    )
    number.update(value=59, display="59%")
    monkeypatch.setattr(
        kit,
        "build_kit_card_for_real_set",
        lambda *_a, **_k: {"fits": True, "kit_card": built},
    )
    answer = _build(_item("stack"))
    assert not answer["fits"]
    assert answer["reason"] == "A percent on the kit card is not one this page holds"


def test_a_sentence_never_quotes_a_percent_the_card_does_not_draw() -> None:
    item = _item("stack")
    item["data"]["roundup"]["machinery_card"][
        "subtitle"
    ] = "Tobin Ashgrove leads at 71%."
    answer = _build(item)
    assert "71%" not in _words(answer)


# -- a result is not a chance --------------------------------------------------


@pytest.mark.parametrize(
    "result",
    [
        {"is_winner": True},
        {"probability": 1.0},
        {"status": "resolved"},
        {"probability": 0},
    ],
)
def test_a_row_with_its_result_keeps_todays_card(result: dict[str, Any]) -> None:
    item = _item("stack")
    _machinery_rows(item)[1].update(result)
    assert _build(item)["reason"] == "A row on this card already has its result"


@pytest.mark.parametrize(
    ("case", "over"),
    [
        ("stack", {"status": "resolved"}),
        ("stack", {"deadline_member": {"settlement": {"is_settled": True}}}),
        ("stack", {"deadline_member": {"settlement": {"is_trading_closed": True}}}),
        ("slate", {"completed_at": "2020-03-02T05:00:00Z"}),
    ],
)
def test_a_shown_member_that_is_over_keeps_todays_card(
    case: str, over: dict[str, Any]
) -> None:
    item = _item(case)
    _members(item)[0]["deadline_member"] = {
        "settlement": {"is_settled": False, "result": None}
    }
    assert _build(item)["fits"]
    _members(item)[0].update(over)
    assert _build(item)["reason"] == "A member of this card already has its result"


def test_a_market_that_does_not_say_how_many_can_win_ends_with_its_first_winner() -> (
    None
):
    item = _item("long_field")
    field = _members(item)[0]
    field["top_outcomes"][1]["is_winner"] = True  # an outcome that no row prints
    assert _build(item)["fits"]
    field.pop("mutually_exclusive")
    assert not _build(item)["fits"]


HAS_ENDED = "An answer on this card already has its result"


def _over(member: dict[str, Any]) -> None:
    member["status"] = "resolved"
    member["top_outcomes"][1].update(probability=0.0, rendered_percent=0)


def _says_open_but_yes_has_won(member: dict[str, Any]) -> None:
    no, yes = member["top_outcomes"]
    yes.update(is_winner=True, probability=0.99, rendered_percent=99)
    no.update(probability=0.01, rendered_percent=1)


@pytest.mark.parametrize("ends", [_over, _says_open_but_yes_has_won])
@pytest.mark.parametrize("copies", ["alone", "same id", "same name"])
def test_a_finished_member_the_kit_would_draw_keeps_todays_card(
    ends: Any, copies: str
) -> None:
    """Twelve teams, five printed today. The kit would draw a sixth, and it has its result.

    One finished copy of a market speaks for every copy, wherever it stands.
    """
    for place in (0, 12):
        item = _item("bubble")
        ended = item["data"]["items"][6]
        if copies != "alone":
            ended = copy.deepcopy(ended)
            item["data"]["items"].insert(place, ended)
        if copies == "same name":
            ended["data"]["id"] = 990_001
        ends(ended["data"])
        answer = _build(item)
        assert (answer["fits"], answer["reason"]) == (False, HAS_ENDED)


def test_a_finished_member_no_look_would_draw_changes_nothing() -> None:
    item = _item("long_shots")
    fourth = copy.deepcopy(item["data"]["items"][0])
    fourth["data"].update(id=990_002, name="Will the old mill turn again?")
    fourth["data"]["top_outcomes"][0].update(id=990_003, is_winner=True)
    fourth["data"]["top_outcomes"][1].update(id=990_004)
    item["data"]["items"].append(fourth)
    assert _build(item) == _build(_item("long_shots"))


def test_a_shown_member_that_has_ended_keeps_todays_card() -> None:
    shown = _item("countdown")
    _members(shown)[1]["top_outcomes"][1]["is_winner"] = True
    assert _build(shown)["reason"] == "A member of this card already has its result"

    one_answer = _item("axis")
    _members(one_answer)[0]["top_outcomes"][2]["is_winner"] = True
    assert not _build(one_answer)["fits"]


# -- cards of the real producer, from made-up markets ---------------------------

STALLS = ("Glass kiosk", "Paper kiosk", "Straw kiosk")
DAYS = ("Apr 5, 2020", "May 7, 2020", "Jun 9, 2020")


def _market(
    n: int, name: str, answers: dict[str, float], **more: Any
) -> dict[str, Any]:
    return {
        "id": n,
        "name": name,
        "status": "open",
        "resolution_date": "2020-08-01T12:00:00Z",
        "outcome_count": len(answers),
        "top_outcomes": [
            {"id": n * 100 + i, "name": answer, "probability": chance}
            for i, (answer, chance) in enumerate(answers.items())
        ],
        **more,
    }


def _served(
    monkeypatch: pytest.MonkeyPatch,
    markets: list[dict[str, Any]],
    query: dict[str, Any],
    histories: dict[int, list[dict[str, Any]]],
) -> dict[str, Any]:
    """The markets as the feed serves them in one round-up card."""
    from app.utils import container_machinery as machinery
    from app.utils.roundup_containers import RoundupProducer, compose_roundup_feed_item

    monkeypatch.setattr(machinery, "_default_art_resolver", InventedPictures)
    sections = [{"key": "fair", "title": "At the fair", "atom_query": query}]
    definition = {
        "slug": "fair",
        "name": "The fair",
        "title": "The fair",
        "rule": {"sections": sections, "card_rows": 3},
    }
    snapshot = {"markets": markets, "market_histories": histories}
    made = asyncio.run(
        machinery.produce_container_machinery(snapshot, definition, now=NOW)
    )
    producer = RoundupProducer(
        slug="fair", name="The fair", kicker="Fair", footer="", produce=lambda _: None
    )
    return json.loads(json.dumps(compose_roundup_feed_item(producer, made)))


@pytest.mark.parametrize("raw", [0.0051, 0.006, 0.0099, 0.01, 0.0101])
@pytest.mark.parametrize("place", range(3))
def test_a_history_row_is_judged_by_the_raw_price_of_its_own_market(
    monkeypatch: pytest.MonkeyPatch, place: int, raw: float
) -> None:
    """A history row is made again from its rounded percent: 0.6% is 0.01 there."""
    chances = [0.06, 0.08, 0.18]
    chances[place] = raw
    markets = [
        _market(n, f"{stall} opens", {"Yes": chance, "No": 1 - chance})
        for n, (stall, chance) in enumerate(zip(STALLS, chances), 1)
    ]
    histories = {}
    for outcome in (o for m in markets for o in m["top_outcomes"]):
        now = outcome["probability"]
        before = now + (0.2 if outcome["name"] == "Yes" else -0.2)
        histories[outcome["id"]] = [
            {"timestamp": (NOW - timedelta(days=1)).isoformat(), "probability": before},
            {"timestamp": NOW.isoformat(), "probability": now},
        ]
    query = {"kind": "market_history", "min_items": 3, "max_outcomes": 3}
    item = _served(monkeypatch, markets, query, histories)
    card = item["data"]["roundup"]["machinery_card"]
    assert card["form_id"] == "probability_history_chart"
    assert min(r["probability"] for r in card["rows"]) == 0.01
    answer = _build(item)
    assert answer["fits"] is (raw >= 0.01)
    assert ("1 in 100" in _words(answer)) is (raw >= 0.01)


@pytest.mark.parametrize(
    "chances", [(0.06, 0.08, 0.18), (0.78, 0.88, 0.94), (0.975, 0.986, 0.995)]
)
def test_a_decided_date_keeps_todays_card_and_is_not_quietly_left_out(
    monkeypatch: pytest.MonkeyPatch, chances: tuple[float, ...]
) -> None:
    """Three markets with three dates each: nine tiles, and one of them has its result."""
    markets = [
        _market(
            n,
            f"{stall} opens by...?",
            dict(sorted(zip(DAYS, chances), key=lambda day: -day[1])),
            mutually_exclusive=False,
        )
        for n, stall in enumerate(STALLS, 1)
    ]
    served = _served(monkeypatch, markets, {"kind": "markets", "max_outcomes": 3}, {})
    open_card = _build(served)
    assert (open_card["fits"], open_card["variant"]) == (True, "dated_tiles")
    assert len(_printed(open_card)) == 9

    won, lost = {"is_winner": True}, {"is_winner": False, "probability": 0.0}
    # Settled No by the venue, with the last price still in the row.
    settled_no = {"is_winner": False, "resolution_source": "api_settlement"}
    for n, day, result in itertools.product(
        range(3), range(3), (won, lost, settled_no)
    ):
        item = copy.deepcopy(served)
        market = _members(item)[n]
        market["top_outcomes"][day].update(result)
        answer = _build(item)
        assert not answer["fits"] and "already has its result" in answer["reason"]

        # The same result, told only by a second copy or hidden behind the market's ladder.
        told_elsewhere = copy.deepcopy(served)
        twin = {"type": "futures", "data": {**market, "id": 990_005}}
        told_elsewhere["data"]["items"].append(twin)
        assert not _build(told_elsewhere)["fits"]
        market["discover_card"] = {
            "threshold_points": [
                {"label": d, "probability": c} for d, c in zip(DAYS, chances)
            ]
        }
        assert not _build(item)["fits"]

    # The same from the start: the feed's own producer gets the settled date.
    for n, day in itertools.product(range(3), range(3)):
        for source, drawn in (("api_settlement", False), ("ungradeable_result", True)):
            sent = copy.deepcopy(markets)
            sent[n]["top_outcomes"][day].update(
                is_winner=None if drawn else False, resolution_source=source
            )
            page = _served(
                monkeypatch, sent, {"kind": "markets", "max_outcomes": 3}, {}
            )
            # A grade that was taken back is no result, so that date is still open.
            assert _build(page)["fits"] is drawn, (n, day, source)

    # An answer without a date is no tile, so its result changes nothing.
    item = copy.deepcopy(served)
    never = {"id": 990_006, "name": "Never", "probability": 0.0, "is_winner": False}
    _members(item)[0]["top_outcomes"].append(never)
    assert _build(item)["kit_card"] == open_card["kit_card"]


# -- "1 in N" -------------------------------------------------------------------


def _tried(trial: dict[str, Any]) -> dict[str, Any]:
    """The invented card with one row's chance, and maybe a result, changed as the feed would."""
    item = _item(trial["case"])
    row = _machinery_rows(item)[trial["place"]]
    outcomes = next(m for m in _members(item) if m["id"] == row["market_id"])[
        "top_outcomes"
    ]
    shown = next(o for o in outcomes if o["id"] == row["outcome_id"])
    for holder in (row, item["data"]["roundup"]["rows"][trial["place"]], shown):
        holder.update(probability=trial["raw"], rendered_percent=trial["percent"])
        holder.pop("unfloored_percent", None)
    if trial["won"] == "shown":
        shown["is_winner"] = True
    if trial["won"] == "other":
        next(o for o in outcomes if o is not shown)["is_winner"] = True
    return item


@pytest.fixture
def cards_own_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """The address reads the real clock. The invented cards live at their own time."""
    build = kit.kit_cards_for_discover

    def at_their_time(cards: Any, *, now: datetime, resolver: Any) -> Any:
        assert now.tzinfo is not None
        return build(cards, now=NOW, resolver=resolver)

    monkeypatch.setattr(kit, "kit_cards_for_discover", at_their_time)
    monkeypatch.setattr(kit, "discover_art_resolver", InventedPictures)


def test_one_in_n_is_drawn_for_open_chances_of_a_true_1_percent_and_no_others(
    cards_own_time: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Through the address's own function, one row changed at a time, in each of three places.

    0.4%, 0.6% and 0.99% all print as 1%, and none of them is "1 in 100". A row whose own
    outcome has won shows a result on today's card; another winner of its field does not count.
    """
    monkeypatch.setattr(
        "app.routes.containers.KIT_DISCOVER_MAX_CARDS", len(SET["trials"])
    )
    from app.routes.containers import _build_kit_discover_answers

    cards = [{"key": str(n), "item": _tried(t)} for n, t in enumerate(SET["trials"])]
    answers = _build_kit_discover_answers(json.dumps({"cards": cards}).encode())[
        "cards"
    ]
    for n, trial in enumerate(SET["trials"]):
        answer = answers[str(n)]
        assert ('"one_in_n"' in json.dumps(answer)) is trial["long_shot"], trial
        if trial["won"] == "shown":
            assert (
                not answer["fits"] and "already has its result" in answer["reason"]
            ), trial
        if trial["long_shot"]:
            marks = answer["kit_card"]["body"]["items"][trial["place"]]["marks"]
            shown = [m["display"] for m in marks if m["mark"] == "number"]
            assert shown == [
                f"1 in {round(100 / trial['percent'])}",
                f"{trial['percent']}%",
            ]


RACERS = ("Amber Finch", "Birch Marlow", "Cedar Quill")


def _regatta(
    prices: Sequence[float], order: Sequence[int] = (0, 1, 2)
) -> dict[str, Any]:
    """A plain round-up of one parent market and the yes-or-no contracts of its first two
    answers. It has printed rows, and no rows of a look (`machinery_card`)."""
    group = {"source": "kalshi", "group_id": "regatta"}
    cards = [
        _market(
            1,
            "Who reaches the regatta final?",
            dict(zip(RACERS, prices)),
            market_type="field",
            mutually_exclusive=False,
            **group,
        ),
        *(
            _market(
                2 + n,
                f"Will {RACERS[n]} reach the regatta final?",
                {"Yes": prices[n], "No": round(1 - prices[n], 6)},
                market_type="container_member",
                mutually_exclusive=True,
                **group,
            )
            for n in range(2)
        ),
    ]
    producer = RoundupProducer(
        slug="regatta", name="Regatta finalists", footer="", produce=lambda _: None
    )
    members = tuple(
        {"type": "market", "id": cards[n]["id"], "card": cards[n], "destination": {}}
        for n in order
    )
    item = compose_roundup_feed_item(producer, RoundupMembers(members=members))
    assert item is not None and not item["data"]["roundup"].get("machinery_card")
    return copy.deepcopy(item)


@pytest.fixture
def parents_leaders(monkeypatch: pytest.MonkeyPatch) -> None:
    """A set builder that draws a parent market's three leaders, as #16498 does. It gives
    them to the present builder as rows, so the look and its numbers are the real ones.
    """
    real = kit.build_kit_card_for_real_set

    def build(bundle: dict[str, Any], _collection: Any, **kwargs: Any) -> Any:
        parent = next(m for m in _members(bundle) if m.get("market_type") == "field")
        leaders = sorted(parent["top_outcomes"], key=lambda o: -o["probability"])[:3]
        rows = [
            {**o, "market_id": parent["id"], "outcome_id": o["id"]} for o in leaders
        ]
        look = {"form_id": "top_contenders", "title": parent["name"], "rows": rows}
        roundup = {**bundle["data"]["roundup"], "machinery_card": look}
        return real(
            {**bundle, "data": {**bundle["data"], "roundup": roundup}}, None, **kwargs
        )

    monkeypatch.setattr(kit, "build_kit_card_for_real_set", build)


@pytest.mark.parametrize("order", list(itertools.permutations(range(3))))
@pytest.mark.parametrize(
    "prices",
    [
        (0.06, 0.08, 0.18),
        *itertools.permutations((0.01, 0.06, 0.18)),
        *itertools.permutations((0.0101, 0.06, 0.18)),
        *itertools.permutations((0.25, 0.06, 0.18)),
    ],
)
def test_a_card_without_rows_draws_the_odds_of_its_parents_open_answers(
    parents_leaders: None, prices: tuple[float, ...], order: tuple[int, ...]
) -> None:
    answer = _build(_regatta(prices, order))
    assert (answer["variant"], answer["reason"]) == ("one_in_n", None)
    drawn = [
        [
            m.get("text") or m.get("display")
            for m in row["marks"]
            if m["mark"] != "picture"
        ]
        for row in answer["kit_card"]["body"]["items"]
    ]
    leaders = sorted(
        zip(RACERS, map(rendered_percent, prices)), key=lambda racer: -racer[1]
    )
    assert drawn == [
        [name, f"1 in {round(100 / percent)}", f"{percent}%"]
        for name, percent in leaders
    ]


@pytest.mark.parametrize(
    ("market", "answer", "change"),
    [
        # Under 1% before rounding, in the parent or in the contract about the same racer.
        (0, 0, {"probability": 0.0099}),
        (1, 0, {"probability": 0.0099}),
        # The contract has another number for the same thing.
        (1, 0, {"probability": 0.02}),
        (2, 0, {"probability": 0.31}),
        # No price at all.
        (1, 0, {"probability": None}),
        # A result, told by the parent or only by the contract.
        (0, 1, {"is_winner": True}),
        (0, 1, {"is_winner": False, "resolution_source": "api_settlement"}),
        (2, 0, {"is_winner": False, "resolution_source": "api_settlement"}),
        # The drawn name is on no answer of the page, or only in a contract about it.
        (0, 2, {"name": "Cedar Quill Jr."}),
        (0, 0, {"name": "Amber Finch Jr."}),
    ],
)
def test_odds_without_rows_need_the_same_open_answer_in_every_copy(
    parents_leaders: None,
    monkeypatch: pytest.MonkeyPatch,
    market: int,
    answer: int,
    change: dict[str, Any],
) -> None:
    prices = (0.01, 0.08, 0.18)
    drawn = _build(_regatta(prices))
    assert drawn["variant"] == "one_in_n"
    built = {"fits": True, "kit_card": drawn["kit_card"]}

    # The look is handed over finished, so only the page can refuse it.
    monkeypatch.setattr(
        kit, "build_kit_card_for_real_set", lambda *_a, **_k: copy.deepcopy(built)
    )
    for order in itertools.permutations(range(3)):
        item = _regatta(prices, order)
        assert _build(item)["fits"]
        card = next(m for m in _members(item) if m["id"] == market + 1)
        card["top_outcomes"][answer].update(change)
        assert not _build(item)["fits"], order


@pytest.mark.parametrize("closed", range(3))
def test_odds_are_not_drawn_beside_a_market_that_has_closed(
    parents_leaders: None, monkeypatch: pytest.MonkeyPatch, closed: int
) -> None:
    prices = (0.01, 0.08, 0.18)
    built = {"fits": True, "kit_card": _build(_regatta(prices))["kit_card"]}
    monkeypatch.setattr(
        kit, "build_kit_card_for_real_set", lambda *_a, **_k: copy.deepcopy(built)
    )
    item = _regatta(prices)
    next(m for m in _members(item) if m["id"] == closed + 1)["status"] = "closed"
    assert not _build(item)["fits"]


def test_the_trials_cover_what_was_asked() -> None:
    kinds = [
        (t["case"], t["won"], t["percent"] > 1, t["long_shot"]) for t in SET["trials"]
    ]
    assert {k: kinds.count(k) for k in kinds} == {
        ("long_field", "shown", True, False): 9,
        ("long_shots", "shown", True, False): 9,
        ("long_field", None, True, True): 9,
        ("long_shots", None, True, True): 9,
        ("long_field", "other", True, True): 3,
        ("long_shots", None, False, False): 9,
        ("long_shots", None, False, True): 6,
    }


def test_a_row_without_an_outcome_id_is_matched_by_its_name() -> None:
    """An award row names its film and no id. The film that won is a result, another film is not."""
    item = _item("grid")
    nominees = _members(item)[1]["top_outcomes"]
    assert all(o.get("id") is None for o in nominees)
    nominees[3]["is_winner"] = True  # Copper Moon, which today's card does not print
    assert _build(item)["reason"] != "A row on this card already has its result"
    nominees[0]["is_winner"] = True
    assert _build(item)["reason"] == "A row on this card already has its result"


def test_a_card_without_rows_keeps_todays_look_once_an_outcome_has_won() -> None:
    item = _item("tiles")
    _members(item)[0]["top_outcomes"][0]["is_winner"] = True
    assert _build(item)["reason"] == "A member of this card already has its result"


def test_a_decided_award_stage_keeps_todays_card() -> None:
    item = _item("grid")
    item["data"]["roundup"]["paired_metric_set"]["stage_1_settled"] = True
    assert not _build(item)["fits"]


# -- names, headings and sources ------------------------------------------------


def test_a_team_wears_its_own_short_code() -> None:
    """The set builder would write OWLS and OMF; these teams are MRB and MIL."""
    answer = _build(_item("slate"))
    codes = [
        m["text"]
        for i in answer["kit_card"]["body"]["items"]
        for m in i["marks"]
        if m["mark"] == "word"
    ]
    assert codes == ["MIL", "HAR", "TPB", "MRB", "NQY", "COP"]
    bars = [
        s["label"]
        for i in answer["kit_card"]["body"]["items"]
        for m in i["marks"]
        for s in m.get("segments") or []
    ]
    assert bars == codes


def test_a_team_without_a_known_short_code_keeps_todays_card() -> None:
    item = _item("slate")
    nameless = "https://a.espncdn.com/i/teamlogos/leagues/500/plain.png"
    for member in _members(item):
        for side in ("home", "away"):
            member[f"{side}_team_data"].update(
                abbreviation=None, logo_small=nameless, logo_large=nameless
            )
    for row in _machinery_rows(item):
        for side in ("home", "away"):
            row[f"{side}_art"]["url"] = nameless
    assert str(_build(item)["reason"]).startswith("No short name is known for ")


@pytest.mark.parametrize(
    ("case", "label"),
    [("stack", "1 source"), ("slate", "2 sources"), ("grid", "2 sources")],
)
def test_the_source_line_counts_the_sources_of_the_shown_set(
    case: str, label: str
) -> None:
    answer = _build(_item(case))
    assert answer["kit_card"]["source_mark"]["label"] == label
    assert answer["source_count_known"] is True


def test_a_member_that_does_not_say_its_source_makes_the_count_unknown() -> None:
    item = _item("stack")
    _members(item)[3].pop("source")
    answer = _build(item)
    assert answer["fits"] and answer["source_count_known"] is False


def test_a_cut_off_column_heading_keeps_todays_card() -> None:
    item = _item("grid")
    for member, name in zip(
        _members(item), ("Best Actress in a Drama", "Best Actress in a Comedy")
    ):
        member["name"] = f"Golden Lantern: {name}"
    assert _build(item)["reason"] == "A column heading is cut off"


def test_people_never_stand_under_a_heading_that_says_film() -> None:
    item = _item("grid")
    pictures = {
        name: {**art, "kind": "tmdb_headshot"} for name, art in SET["pictures"].items()
    }

    class People:
        def resolve(self, name: Any, *_a: Any, **_k: Any) -> dict[str, Any]:
            return dict(pictures.get(str(name or "").strip().lower(), {}))

    answer = kit.kit_card_for_discover_item(item, now=NOW, resolver=People())
    assert answer["reason"] == "The rows are people under a heading that says Film"


def test_one_answer_per_date_is_not_drawn_as_a_ladder_of_deadlines() -> None:
    item = _item("tiles")
    _members(item)[0]["mutually_exclusive"] = True
    assert (
        _build(item)["reason"]
        == "One set of dates is one answer each, not a deadline ladder"
    )


def test_a_deadline_that_has_passed_keeps_todays_card() -> None:
    late = datetime.fromisoformat("2020-04-02T18:00:00+00:00")
    assert not _build(_item("countdown"), now=late)["fits"]


def test_no_venue_is_named_on_a_card_face() -> None:
    item = _item("stack")
    _machinery_rows(item)[0]["name"] = "Kalshi · Tobin Ashgrove"
    answer = _build(item)
    assert not answer["fits"] or "kalshi" not in _words(answer).lower()


def test_an_invalid_card_from_the_builder_keeps_todays_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = copy.deepcopy(CARDS["stack"]["answer"]["kit_card"])
    built["layout"] = "spiral"
    monkeypatch.setattr(
        kit,
        "build_kit_card_for_real_set",
        lambda *_a, **_k: {"fits": True, "kit_card": built},
    )
    assert str(_build(_item("stack"))["reason"]).startswith("Validator: ")


# -- a page of cards ------------------------------------------------------------


def test_one_bad_card_never_costs_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    real = kit.build_kit_card_for_real_set

    def breaks_on_the_slate(
        bundle: dict[str, Any], *args: Any, **kwargs: Any
    ) -> dict[str, Any]:
        if bundle["data"]["id"] == CARDS["slate"]["item"]["data"]["id"]:
            raise RuntimeError("invented failure")
        return real(bundle, *args, **kwargs)

    monkeypatch.setattr(kit, "build_kit_card_for_real_set", breaks_on_the_slate)
    sent = [
        {"key": "a", "item": _item("stack")},
        {"key": "b", "item": _item("slate")},
        {
            "key": "c",
            "item": {"type": "bundle", "data": {"items": "not a list"}},
        },
        {"key": "d", "item": None},
        {"key": "e", "item": _item("axis")},
    ]
    answers = kit.kit_cards_for_discover(sent, now=NOW, resolver=InventedPictures())
    assert {k: a["fits"] for k, a in answers.items()} == {
        "a": True,
        "b": False,
        "c": False,
        "d": False,
        "e": True,
    }


# -- the owner's address ----------------------------------------------------------

ADDRESS = "/api/containers/preview/kit-discover"


@pytest.fixture
def owner(cards_own_time: None, monkeypatch: pytest.MonkeyPatch) -> dict[str, bool]:
    """Who is asking. Flip ``is_owner`` to ask as somebody else."""
    who = {"is_owner": True}

    async def check(*_args: Any, **_kwargs: Any) -> bool:
        return who["is_owner"]

    monkeypatch.setattr("app.routes.admin_utils._check_admin_auth", check)
    return who


@pytest.fixture
def client() -> TestClient:
    """The collection routes alone, with a database that breaks when it is read."""
    from app.routes.containers import router
    from app.services import get_db

    class NoDatabase:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"The kit preview read the database ({name})")

    app = FastAPI()
    app.include_router(router, prefix="/api/containers")
    app.dependency_overrides[get_db] = lambda: NoDatabase()
    return TestClient(app)


def test_the_owner_gets_an_answer_for_each_card(
    owner: dict[str, bool], client: TestClient
) -> None:
    sent = {"cards": [{"key": c, "item": _item(c)} for c in ("stack", "today_two")]}
    reply = client.post(ADDRESS, json=sent)
    assert reply.status_code == 200
    assert reply.headers["cache-control"] == "no-store"
    body = reply.json()
    assert (body["kit_version"], body["count"], body["fitting"]) == (1, 2, 1)
    assert body["build_ms"] >= 0
    assert body["cards"]["stack"]["kit_card"]["layout"] == "stack"
    assert body["cards"]["today_two"]["kit_card"] is None


def test_anybody_else_is_refused_and_nothing_is_built(
    owner: dict[str, bool], client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def built(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a kit card was built for somebody who is not the owner")

    monkeypatch.setattr(kit, "kit_cards_for_discover", built)
    owner["is_owner"] = False
    assert (
        client.post(
            ADDRESS, json={"cards": [{"key": "a", "item": _item("stack")}]}
        ).status_code
        == 403
    )


def test_the_real_owner_check_refuses_a_stranger(client: TestClient) -> None:
    assert client.post(ADDRESS, json={"cards": []}).status_code == 403


@pytest.mark.parametrize(
    ("body", "status"),
    [
        (b"", 400),
        (b"not json", 400),
        (b"[]", 400),
        (b'{"cards": []}', 400),
        (b'{"cards": [{"item": {}}]}', 400),
        (json.dumps({"cards": [{"key": str(n)} for n in range(25)]}).encode(), 400),
        (b" " * 2_000_001, 413),
    ],
)
def test_a_body_that_is_not_a_page_of_cards_is_refused(
    owner: dict[str, bool], client: TestClient, body: bytes, status: int
) -> None:
    assert client.post(ADDRESS, content=body).status_code == status


def test_a_slow_build_is_given_up(
    owner: dict[str, bool], client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def out_of_time(work: Any, timeout: float) -> None:
        work.close()
        raise TimeoutError

    monkeypatch.setattr("app.routes.containers.asyncio.wait_for", out_of_time)
    reply = client.post(ADDRESS, json={"cards": [{"key": "a", "item": _item("stack")}]})
    assert reply.status_code == 503


def test_the_address_is_matched_before_a_collection_of_that_name() -> None:
    from app.routes.containers import router

    paths = [r.path for r in router.routes]
    assert paths.index("/preview/kit-discover") < paths.index("/{slug}")


def _write_answers() -> None:
    SET["cards"] = [
        {**c, "answer": _build(copy.deepcopy(c["item"]))} for c in SET["cards"]
    ]
    lists = {
        key: ",\n".join(json.dumps(x, ensure_ascii=False) for x in SET[key])
        for key in ("cards", "trials")
    }
    head = json.dumps({k: v for k, v in SET.items() if k not in lists})[:-1]
    tail = ", ".join(f'"{key}": [\n{lines}\n]' for key, lines in lists.items())
    FIXTURE.write_text(f"{head}, {tail}}}\n", encoding="utf-8")
    print(hashlib.sha256(FIXTURE.read_bytes()).hexdigest())


if __name__ == "__main__":
    _write_answers()

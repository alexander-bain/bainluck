"""#16673: staged comparison cards written as a private /grade/label draft batch.

`scripts/stage_cu_partial_comparisons.py` reads staged cards and writes two files: the
import body the private drafts take, and beside it a record of every contender that was
left out and why. It opens no database, calls no route and imports nothing into the
inbox. Every card here is staged by the real builder from invented markets.
"""

import asyncio
import inspect
import json
import random
from copy import deepcopy
from datetime import timedelta

import pytest

from app.services import private_card_drafts as drafts
from app.utils.discover_cu_machinery import build_cu_comparisons
from scripts import stage_cu_partial_comparisons as exporter
from tests.test_private_card_drafts_857 import (
    ROOT,
    VALUE,
    WRITE,
    client,
    setup,  # noqa: F401 -- pytest fixture
    upload,
)
from tests.test_discover_cu_staging_16673 import (
    NOW,
    TEAMS,
    _eight,
    _eighth,
    _seven,
    _sixth_and_seventh,
    age,
    eight_with_the_eighth_stale,
    ladder,
    ladder_of_fields,
    named,
    of,
    option_of,
    podium,
    stage,
)

OLD = {"last_updated": NOW - timedelta(hours=13)}
QUOTES = ("current_yes_bid", "current_probability", "current_yes_ask")


def staged_ladder():
    """Five contenders on three rungs. Aster Vale's last quote is thirteen hours old."""
    rows = named(ladder())
    age(of(rows, 5)[2], 13)
    (card,) = stage(rows).staged
    return card


def staged_seven():
    """Seven contenders, so the card draws six rows and compares more than it draws."""
    rows = [*ladder(), *_sixth_and_seventh()]
    age(of(rows, 5)[2], 13)
    result = build_cu_comparisons(
        rows, _seven(), TEAMS, as_of=NOW, reserved_market_ids=(), stage_partial=True
    )
    (card,) = result.staged
    return card


def elsewhere(card):
    """The same card on markets of its own, so that two cards share none."""
    card = deepcopy(card)
    card["market_ids"] = [str(900 + int(m)) for m in card["market_ids"]]
    card["review"]["compared_market_ids"] = [
        str(900 + int(m)) for m in card["review"]["compared_market_ids"]
    ]
    return card


def one(cards, **more):
    out = exporter.export(cards, as_of=NOW, **more)
    assert out["batch"] is not None, out["skipped"]
    return out


# ------------------------------------------------------------------ the batch itself


def test_a_staged_card_becomes_one_draft_the_inbox_takes():
    out = one([staged_ladder()])
    batch = out["batch"]
    assert set(batch) == {"batch_id", "drafts"}
    assert batch["batch_id"].startswith("label-drafts-cu-staged-")
    # The private drafts' own schema, which forbids any field it does not know.
    parsed = drafts.Batch.model_validate(batch)
    assert not parsed.research and parsed.sealed_manifest is None
    # And the importer's parser, copy guards and order check. Nothing is saved.
    assert exporter.checked_by_the_inbox(batch) == 1

    (draft,) = batch["drafts"]
    card = draft["card"]
    assert draft["draft_id"].startswith("cu-staged:") and len(draft["draft_id"]) == 74
    assert card["source"] == "discover"
    assert card["category"] == "Comparison · staged for review"
    assert card["date_line"] == "Staged · readers do not see this card"
    assert card["prompt_text"] == "Wins · 2032"
    assert card["sub_text"] == "≥ 10 wins · ≥ 12 wins · ≥ 14 wins"
    assert [line["label"] for line in card["preview_rows"]] == [
        "Juniper Bay: 77% · 41% · 15%",
        "Lakehaven: 68% · 44% · 23%",
        "Port Marlow: 64% · 39% · 27%",
        "Eastmere: 56% · 48% · 22%",
    ]
    # A row is its words. No bar, no rank and no leader: one left out may lead.
    assert all(set(line) == {"label"} for line in card["preview_rows"])
    assert card["footer_note"] == (
        "4 of 5 contenders are compared. Left out: 1 with a quote older than twelve hours. "
        "No leader is named: one that was left out may lead."
    )


def test_the_contender_left_out_is_recorded_beside_the_batch_and_not_on_the_card():
    out = one([staged_ladder()])
    review = out["review"]
    (draft,) = out["batch"]["drafts"]
    assert review["version"] == "cu-staged-review/v1"
    assert review["batch_id"] == out["batch"]["batch_id"]
    assert review["as_of"] == NOW.isoformat() and review["exported"] == 1
    assert set(review["drafts"]) == {draft["draft_id"]}
    entry = review["drafts"][draft["draft_id"]]
    assert entry["blocked_by"] == "quote_age"
    assert (entry["compared"], entry["rows_shown"], entry["left_out"]) == (4, 4, 1)
    assert entry["left_out_by_reason"] == {"stale_quote": 1}
    assert entry["withheld"] == [
        {
            "entity_id": 5,
            "name": "Aster Vale",
            "reason": "stale_quote",
            "unsent_quotes": [],
            "market_ids": ["50", "51", "52"],
            "outcome_ids": ["5005", "5105", "5205"],
        }
    ]
    assert entry["market_ids"] == sorted(str(i * 10 + j) for i in range(1, 5) for j in range(3))
    assert entry["shown_market_ids"] == entry["market_ids"]
    assert entry["compared_entity_ids"] == ["1", "2", "3", "4"]
    assert entry["oldest_quote"] == NOW.isoformat()
    assert entry["expires_at"] == (NOW + timedelta(hours=12)).isoformat()
    # Nothing of the contender that was left out is on the card a grader reads.
    assert "Aster Vale" not in json.dumps(draft, ensure_ascii=False)
    for withheld in ("50", "51", "52"):
        assert withheld not in entry["market_ids"]


@pytest.mark.parametrize(
    "fault, reason, words",
    [
        (OLD, "stale_quote", "1 with a quote older than twelve hours"),
        ({"current_probability": None}, "missing_probability", "1 with no price"),
    ],
)
def test_each_fault_of_its_own_is_said_in_words_and_counted(fault, reason, words):
    rows = named(ladder())
    of(rows, 5)[1]["outcomes"][0].update(fault)
    out = one(stage(rows).staged)
    (entry,) = out["review"]["drafts"].values()
    assert entry["left_out_by_reason"] == {reason: 1}
    assert f"Left out: {words}." in out["batch"]["drafts"][0]["card"]["footer_note"]


def test_a_title_without_its_name_and_a_stale_quote_are_counted_apart():
    rows = named(ladder())
    for m in of(rows, 4):
        m["name"] = m["name"].removeprefix("Port Marlow ")
    extra = [*rows, *_sixth_and_seventh()]
    for m in extra[-6:]:
        m["name"] = f"{m['outcomes'][0]['name']} {m['name']}"
    age(of(extra, 5)[0], 13)
    result = build_cu_comparisons(
        extra, _seven(), TEAMS, as_of=NOW, reserved_market_ids=(), stage_partial=True
    )
    out = one(result.staged)
    (entry,) = out["review"]["drafts"].values()
    assert entry["blocked_by"] == "mixed_wording"
    assert entry["left_out_by_reason"] == {"stale_quote": 1, "inexact_name": 1}
    assert {w["name"]: w["reason"] for w in entry["withheld"]} == {
        "Aster Vale": "stale_quote",
        "Port Marlow": "inexact_name",
    }
    note = out["batch"]["drafts"][0]["card"]["footer_note"]
    assert note.startswith("5 of 7 contenders are compared. ")
    assert (
        "Left out: 1 with a quote older than twelve hours, "
        "1 whose title does not print its exact name." in note
    )


def test_a_card_that_draws_fewer_rows_than_it_compares_says_so():
    out = one([staged_seven()])
    (draft,) = out["batch"]["drafts"]
    (entry,) = out["review"]["drafts"].values()
    assert (entry["compared"], entry["rows_shown"], entry["left_out"]) == (6, 6, 1)
    # The builder's own: eight contenders, one stale, seven compared and six drawn.
    out = one([eight_with_the_eighth_stale()])
    assert out["batch"]["drafts"][0]["card"]["footer_note"] == (
        "7 of 8 contenders are compared. The card shows 6 of them. "
        "Left out: 1 with a quote older than twelve hours. "
        "No leader is named: one that was left out may lead."
    )
    (entry,) = out["review"]["drafts"].values()
    assert (entry["compared"], entry["rows_shown"], entry["left_out"]) == (7, 6, 1)
    assert len(entry["market_ids"]) == 21 and len(entry["shown_market_ids"]) == 18
    assert set(entry["shown_market_ids"]) < set(entry["market_ids"])
    # And the size of the one the frozen replay stages, written out by hand.
    card = staged_seven()
    card["review"]["compared"] = 41
    card["review"]["compared_entity_ids"] += [200 + i for i in range(35)]
    card["review"]["withheld"] = [
        {**card["review"]["withheld"][0], "entity_id": 100 + i, "name": f"Quarry {i}"}
        for i in range(10)
    ]
    out = one([card])
    assert out["batch"]["drafts"][0]["card"]["footer_note"] == (
        "41 of 51 contenders are compared. The card shows 6 of them. "
        "Left out: 10 with a quote older than twelve hours. "
        "No leader is named: one that was left out may lead."
    )
    (entry,) = out["review"]["drafts"].values()
    assert (entry["compared"], entry["rows_shown"], entry["left_out"]) == (41, 6, 10)
    assert exporter.checked_by_the_inbox(out["batch"]) == 1


@pytest.mark.parametrize("shape", [podium, ladder_of_fields])
def test_a_podium_and_a_ladder_of_fields_are_exported_too(shape):
    rows = shape()
    option_of(rows[1], 5).update(OLD)
    out = one(stage(rows).staged)
    (entry,) = out["review"]["drafts"].values()
    assert entry["left_out_by_reason"] == {"stale_quote": 1}
    assert [w["entity_id"] for w in entry["withheld"]] == [5]
    assert len(entry["columns"]) == 3 and entry["compared"] == 4
    assert exporter.checked_by_the_inbox(out["batch"]) == 1


@pytest.mark.parametrize(
    "probability, printed",
    [(0.004, "<1%"), (0.0, "0%"), (0.005, "1%"), (0.565, "57%"), (0.994, "99%"),
     (0.996, ">99%"), (1.0, "100%")],
)  # fmt: skip
def test_a_chance_is_printed_as_a_card_prints_it(probability, printed):
    """Half up, and an open market that rounds to 0 or 100 says so in words."""
    card = staged_ladder()
    card["rows"][0]["probabilities"][0] = probability
    out = one([card])
    first = out["batch"]["drafts"][0]["card"]["preview_rows"][0]["label"]
    assert first.split(": ")[1].split(" · ")[0] == printed


# ---------------------------------------------- what is not a staged card is not exported


def _spoiled(change):
    card = staged_ladder()
    change(card)
    return card


_NOT_STAGED_CARDS = {
    "not_staged": [
        lambda c: c.pop("review"),
        lambda c: c["review"].update(state="served"),
        lambda c: c.update(review=None),
    ],
    "names_a_leader": [
        lambda c: c.update(field_highs=[0.77, None, None]),
        lambda c: c.pop("field_highs"),
    ],
    "nobody_left_out": [lambda c: c["review"].update(withheld=[])],
    "unknown_reason": [lambda c: c["review"]["withheld"][0].update(reason="wide_spread")],
    "count_mismatch": [
        lambda c: c["review"].update(compared=3),
        lambda c: c["review"].update(compared="4"),
        lambda c: c["review"].pop("compared"),
        lambda c: c["review"]["compared_entity_ids"].append(9),
        lambda c: c["review"].update(compared=5, compared_entity_ids=[1, 2, 3, 4, 4]),
        lambda c: c["review"].update(compared=3, compared_entity_ids=[1, 2, 3]),
    ],
    "too_few_compared": [
        lambda c: (
            c.update(rows=c["rows"][:2]),
            c["review"].update(
                compared=2, compared_entity_ids=[r["entity_id"] for r in c["rows"]]
            ),
        )
    ],
    # A row, or a market under a row, that the comparison's own record does not hold.
    "shown_and_not_compared": [
        lambda c: c["review"]["compared_entity_ids"].__setitem__(0, 99),
        lambda c: c["market_ids"].__setitem__(-1, "99"),
        lambda c: c["review"].update(compared_market_ids=c["market_ids"][:-1]),
    ],
    "mostly_withheld": [
        lambda c: c["review"].update(
            withheld=[{**c["review"]["withheld"][0], "entity_id": 90 + i} for i in range(4)]
        )
    ],
    "left_out_and_shown": [
        lambda c: c["review"]["withheld"][0].update(entity_id=2),
        lambda c: c["review"]["withheld"][0].update(entity_id="2"),
    ],
    "expired": [
        lambda c: c.update(expires_at=NOW),
        lambda c: c.update(expires_at=(NOW - timedelta(seconds=1)).isoformat()),
    ],
    "malformed": [
        lambda c: c.update(rows="rows"),
        lambda c: c.update(rows=[None, None, None, None]),
        lambda c: c.update(columns=[]),
        lambda c: c.update(columns=["a", ""]),
        lambda c: c.update(title="  "),
        lambda c: c.update(market_ids=[]),
        lambda c: c["review"].pop("compared_entity_ids"),
        lambda c: c["review"].update(compared_market_ids="10"),
        lambda c: c["review"]["withheld"][0].pop("unsent_quotes"),
        lambda c: c["review"]["withheld"][0].update(unsent_quotes=None),
        lambda c: c["review"]["withheld"][0].update(market_ids=50),
        lambda c: c["review"]["withheld"][0].pop("outcome_ids"),
        lambda c: c["rows"][0].update(probabilities=[0.5]),
        lambda c: c["rows"][0].update(probabilities=[0.5, None, 0.1]),
        lambda c: c["rows"][0].update(probabilities=[0.5, 1.2, 0.1]),
        lambda c: c["rows"][0].update(probabilities=[0.5, True, 0.1]),
        lambda c: c["rows"][0].update(name=None),
        lambda c: c["review"].update(withheld=[None]),
        lambda c: c["review"].update(blocked_by=None),
        lambda c: c.update(expires_at="soon"),
        lambda c: c.pop("oldest_quote"),
    ],
    "row_too_long": [lambda c: c["rows"][0].update(name="Q" * 230)],
    # The inbox's own copy guard: a title with no letter or digit in it is no title.
    "refused_by_the_inbox": [lambda c: c.update(title="· · ·")],
    "repeated_row": [
        lambda c: c["rows"][1].update(
            name=c["rows"][0]["name"], probabilities=c["rows"][0]["probabilities"]
        )
    ],
    "text_too_long": [
        lambda c: c.update(title="T" * 501),
        lambda c: c.update(columns=["c" * 240] * 3),
    ],
}  # fmt: skip


@pytest.mark.parametrize(
    "reason, at",
    [(reason, at) for reason, changes in _NOT_STAGED_CARDS.items() for at in range(len(changes))],
)
def test_a_card_that_breaks_a_promise_of_staging_is_counted_and_not_exported(reason, at):
    """A readers' card must never pass for a staged one, nor a staged one that names a
    leader, compares too few or is past its twelve hours. Each is counted under its
    reason, and the good card beside it is exported all the same (gotcha #42)."""
    spoiled = _spoiled(_NOT_STAGED_CARDS[reason][at])
    alone = exporter.export([spoiled], as_of=NOW)
    assert alone == {"batch": None, "review": None, "skipped": {reason: 1}}

    good = elsewhere(staged_seven())  # no market of the other card
    for order in ([spoiled, good], [good, spoiled]):
        out = one(order)
        assert out["skipped"] == out["review"]["skipped"] == {reason: 1}
        assert [d["draft_id"] for d in out["batch"]["drafts"]] == [
            one([good])["batch"]["drafts"][0]["draft_id"]
        ]


@pytest.mark.parametrize("card", [None, 7, "card", [], {}, {"review": {"state": "staged"}}])
def test_something_that_is_not_a_card_at_all_never_raises(card):
    out = exporter.export([card, staged_ladder()], as_of=NOW)
    assert len(out["batch"]["drafts"]) == 1
    assert sum(out["skipped"].values()) == 1


def test_a_readers_card_from_the_same_pass_is_never_exported():
    """The cards the readers' pass keeps carry no review block."""
    rows = named(ladder())
    (readers_card,) = stage(rows).cards
    assert exporter.export([readers_card], as_of=NOW)["skipped"] == {"not_staged": 1}


def test_no_market_goes_out_under_two_cards_and_no_card_twice():
    card = staged_ladder()
    other = deepcopy(card)
    other["title"] = "Wins · 2033"
    out = one([card, other, deepcopy(card)])
    assert len(out["batch"]["drafts"]) == 1 and out["skipped"] == {"repeated_market": 2}
    assert len(one([card, elsewhere(staged_seven())])["batch"]["drafts"]) == 2
    # A market the second card compares and does not draw is still the first card's.
    hidden = elsewhere(eight_with_the_eighth_stale())
    undrawn = set(hidden["review"]["compared_market_ids"]) - set(hidden["market_ids"])
    assert len(undrawn) == 3
    claimed = elsewhere(staged_ladder())
    claimed["market_ids"][0] = claimed["review"]["compared_market_ids"][0] = min(undrawn)
    assert one([claimed, hidden])["skipped"] == {"repeated_market": 1}


def test_the_twelve_hours_are_asked_at_the_time_the_cards_are_read():
    card = staged_ladder()
    last = NOW + timedelta(hours=12)
    assert exporter.export([card], as_of=last - timedelta(seconds=1))["batch"] is not None
    assert exporter.export([card], as_of=last)["skipped"] == {"expired": 1}


def test_a_card_is_known_by_what_it_compares_and_not_by_a_quote_that_moves():
    card = staged_ladder()
    draft_id = one([card])["batch"]["drafts"][0]["draft_id"]
    moved = deepcopy(card)
    moved["rows"][0]["probabilities"][0] = 0.71
    again = one([moved])
    assert again["batch"]["drafts"][0]["draft_id"] == draft_id
    # The batch is the cards as written, so a quote that moves makes another batch.
    assert again["batch"]["batch_id"] != one([card])["batch"]["batch_id"]
    assert one([deepcopy(card)])["batch"] == one([card])["batch"]

    # Why a contender was left out is in the record and is not the card's name.
    other_reason = deepcopy(card)
    other_reason["review"]["withheld"][0]["reason"] = "missing_probability"
    told = one([other_reason])
    assert told["batch"]["drafts"][0]["draft_id"] == draft_id
    assert told["batch"]["batch_id"] != one([card])["batch"]["batch_id"]
    assert told["review"]["drafts"][draft_id]["withheld"][0]["reason"] == "missing_probability"
    other_left_out = deepcopy(card)
    other_left_out["review"]["withheld"][0]["entity_id"] = 9
    other_markets = deepcopy(card)
    other_markets["review"]["compared_market_ids"].append("99")
    other_contenders = deepcopy(card)
    other_contenders["review"]["compared"] = 5
    other_contenders["review"]["compared_entity_ids"].append(9)
    for different in (other_left_out, other_markets, other_contenders):
        assert one([different])["batch"]["drafts"][0]["draft_id"] != draft_id


def test_a_contender_that_moves_into_the_rows_drawn_does_not_make_a_second_card():
    """The Checker's case on #16973. Seven contenders are compared and six are drawn.
    The seventh passes the sixth: other rows, other markets under them, the same
    comparison. A review of it is asked for once, so the draft keeps its name."""
    before = eight_with_the_eighth_stale()
    (first,) = one([before])["batch"]["drafts"]
    for moved_to, crossed in ((0.54, False), (0.58, True), (0.66, True)):
        after = eight_with_the_eighth_stale(moved_to)
        assert (after["market_ids"] != before["market_ids"]) is crossed
        out = one([after])
        (again,) = out["batch"]["drafts"]
        assert again["draft_id"] == first["draft_id"], moved_to
        assert (again["card"]["preview_rows"] != first["card"]["preview_rows"]) is crossed
        (entry,) = out["review"]["drafts"].values()
        assert len(entry["market_ids"]) == 21
    # Another contender left out is another comparison.
    other = eight_with_the_eighth_stale()
    other["review"]["withheld"][0]["entity_id"] = 9
    assert one([other])["batch"]["drafts"][0]["draft_id"] != first["draft_id"]


def test_the_inbox_refuses_the_same_comparison_after_the_rows_changed(setup):  # noqa: F811
    """Across that boundary, through the inbox's own import with invented storage: the
    first batch goes in and is graded; the same comparison with other rows drawn is
    refused as already imported, and nothing of it is saved or opened unfinished."""
    _, state, _ = setup
    # Written before the loop starts: the exporter asks the inbox's parser on its own.
    first = one([eight_with_the_eighth_stale()])["batch"]
    same_rows, other_rows = (
        one([eight_with_the_eighth_stale(moved_to)])["batch"] for moved_to in (0.54, 0.58)
    )
    (draft,) = first["drafts"]
    # The undrawn row moved and passed nobody: the card reads the same and is the same batch.
    assert same_rows == first and other_rows["batch_id"] != first["batch_id"]

    async def through_the_inbox():
        assert (await upload(first)).status_code == 200
        async with client("o") as c:
            graded = await c.post(
                WRITE,
                json={
                    "batch_id": first["batch_id"],
                    "item_key": draft["draft_id"],
                    "position": 1,
                    "answer": VALUE[0],
                    "note": None,
                },
            )
            assert graded.status_code == 200, graded.text
        saved = set(state)
        again = await upload(same_rows)
        assert again.status_code == 200 and again.json()["count"] == 1
        refused = await upload(other_rows)
        assert refused.status_code == 409 and "already imported" in refused.text
        async with client("o") as c:
            missing = await c.get(ROOT + "/batch/" + other_rows["batch_id"])
            assert missing.status_code == 404
            detail = (await c.get(ROOT + "/batch/" + first["batch_id"])).json()
            assert detail["total_items"] == 1
        assert set(state) == saved

    asyncio.run(through_the_inbox())


def eight_read(minutes, old, blank=()):
    """Eight contenders, read ``minutes`` after ``NOW`` and exported then. ``old`` gives
    the age in minutes of a contender's middle quote; ``blank`` those with no middle bid."""
    as_of = NOW + timedelta(minutes=minutes)
    rows = [*ladder(), *_sixth_and_seventh(), *_eighth()]
    for contender, age_in_minutes in old.items():
        middle = of(rows, contender)[1]["outcomes"][0]
        middle["last_updated"] = as_of - timedelta(minutes=age_in_minutes)
    for contender in blank:
        of(rows, contender)[1]["outcomes"][0]["current_yes_bid"] = None
    (card,) = build_cu_comparisons(
        rows, _eight(), TEAMS, as_of=as_of, reserved_market_ids=(), stage_partial=True
    ).staged
    return exporter.export([card], as_of=as_of)


def two_left_out(minutes, seventh_age, eighth_age):
    """The seventh's and the eighth's middle bids are blank, their quotes as old as given."""
    return eight_read(minutes, {7: seventh_age, 8: eighth_age}, blank=(7, 8))


def test_a_contender_left_out_in_place_of_another_nobody_draws_is_the_same_card():
    """The table draws the six highest. The seventh and the eighth are below them: with
    one stale and the other compared, or the other way round, the card reads the same,
    word for word. One group, one name; who was compared is in the record."""
    eighth_out = eight_read(0, {8: 12 * 60 + 1})
    seventh_out = eight_read(15, {7: 12 * 60 + 1})
    assert _reasons(eighth_out) == {8: "stale_quote"}
    assert _reasons(seventh_out) == {7: "stale_quote"}
    assert seventh_out["batch"] == eighth_out["batch"]
    (a,), (b,) = eighth_out["review"]["drafts"].values(), seventh_out["review"]["drafts"].values()
    assert a["compared_entity_ids"] == ["1", "2", "3", "4", "5", "6", "7"]
    assert b["compared_entity_ids"] == ["1", "2", "3", "4", "5", "6", "8"]
    assert a["market_ids"] != b["market_ids"] and a["shown_market_ids"] == b["shown_market_ids"]
    # Both left out: fewer are compared and the note says so. Still the same group.
    both_out = eight_read(15, {7: 12 * 60 + 1, 8: 12 * 60 + 16})
    (draft,) = both_out["batch"]["drafts"]
    assert draft["draft_id"] == eighth_out["batch"]["drafts"][0]["draft_id"]
    assert draft["card"]["footer_note"].startswith("6 of 8 contenders are compared. Left out: 2 ")
    assert both_out["batch"]["batch_id"] != eighth_out["batch"]["batch_id"]


def _reasons(out):
    (entry,) = out["review"]["drafts"].values()
    return {w["entity_id"]: w["reason"] for w in entry["withheld"]}


def test_two_contenders_that_trade_reasons_do_not_make_a_second_card(setup):  # noqa: F811
    """The Checker's second case on #16973. Two contenders are left out, one for a stale
    quote and one for an incomplete one. A quarter of an hour on, the stale quote has
    been refreshed (its bid still blank) and the other has aged past twelve hours: the
    reasons have traded places and the card reads the same, word for word. It is the
    same draft in the same batch, and the inbox takes it as a retry of the first."""
    _, state, _ = setup
    first = two_left_out(0, 12 * 60 + 1, 12 * 60 - 1)
    swapped = two_left_out(15, 0, 12 * 60 + 14)
    assert _reasons(first) == {7: "stale_quote", 8: "missing_probability"}
    assert _reasons(swapped) == {7: "missing_probability", 8: "stale_quote"}
    assert swapped["batch"] == first["batch"]
    (draft,) = first["batch"]["drafts"]
    assert "Left out: 1 with a quote older than twelve hours, 1 with an incomplete quote." in (
        draft["card"]["footer_note"]
    )
    # One of the two reasons changes and the other does not: the note reads differently,
    # so it is another batch, and still the same comparison under the same name.
    both_stale = two_left_out(15, 12 * 60 + 16, 12 * 60 + 14)
    assert _reasons(both_stale) == {7: "stale_quote", 8: "stale_quote"}
    assert both_stale["batch"]["batch_id"] != first["batch"]["batch_id"]
    assert both_stale["batch"]["drafts"][0]["draft_id"] == draft["draft_id"]
    assert both_stale["batch"]["drafts"][0]["card"] != draft["card"]

    async def through_the_inbox():
        assert (await upload(first["batch"])).status_code == 200
        async with client("o") as c:
            graded = await c.post(
                WRITE,
                json={
                    "batch_id": first["batch"]["batch_id"],
                    "item_key": draft["draft_id"],
                    "position": 1,
                    "answer": VALUE[0],
                    "note": None,
                },
            )
            assert graded.status_code == 200, graded.text
        saved = set(state)
        again = await upload(swapped["batch"])
        assert again.status_code == 200 and again.json() == {
            "batch_id": first["batch"]["batch_id"],
            "count": 1,
        }
        refused = await upload(both_stale["batch"])
        assert refused.status_code == 409 and "already imported" in refused.text
        async with client("o") as c:
            missing = await c.get(ROOT + "/batch/" + both_stale["batch"]["batch_id"])
            assert missing.status_code == 404
        assert set(state) == saved

    asyncio.run(through_the_inbox())


@pytest.mark.parametrize("seed", range(4))
def test_whatever_the_quotes_do_one_group_has_one_name(seed):
    """Asked at random: every price moved, and up to three of the eight contenders left
    out for a stale quote, a blank bid, a blank ask or a blank probability, read at any
    minute of an hour. Every card staged from the group goes out under the same name,
    and two that read the same are the same batch."""
    rng = random.Random(seed)
    names, by_text = set(), {}
    for _ in range(60):
        as_of = NOW + timedelta(minutes=rng.randrange(60))
        rows = [*ladder(), *_sixth_and_seventh(), *_eighth()]
        for contender in range(1, 9):
            top = rng.randrange(50, 81) / 100
            for rung, market in enumerate(of(rows, contender)):
                p = round(top - rung * 0.17, 2)
                market["outcomes"][0].update(
                    current_probability=p, current_yes_bid=p - 0.02, current_yes_ask=p + 0.02
                )
        for contender in rng.sample(range(1, 9), rng.randrange(1, 4)):
            leg = rng.choice(of(rows, contender))["outcomes"][0]
            fault = rng.choice(("stale", *QUOTES))
            if fault == "stale":
                leg["last_updated"] = as_of - timedelta(hours=12, minutes=rng.randrange(1, 90))
            else:
                leg[fault] = None
        staged = build_cu_comparisons(
            rows, _eight(), TEAMS, as_of=as_of, reserved_market_ids=(), stage_partial=True
        ).staged
        assert len(staged) == 1
        out = exporter.export(staged, as_of=as_of)
        (draft,) = out["batch"]["drafts"]
        names.add(draft["draft_id"])
        text = json.dumps(draft["card"], sort_keys=True)
        assert by_text.setdefault(text, out["batch"]["batch_id"]) == out["batch"]["batch_id"]
    assert len(names) == 1 and len(by_text) > 30
    # Another group (the same contenders but one) is another name.
    assert one([staged_seven()])["batch"]["drafts"][0]["draft_id"] not in names


def test_a_podium_is_one_card_whichever_contender_its_fields_leave_out():
    """Shared fields: the left-out contender's markets are the fields themselves."""
    ids = set()
    for option in (2, 3):
        rows = podium()
        age(rows[1], 13, option=option)
        (card,) = stage(rows).staged
        out = one([card])
        ids.add(out["batch"]["drafts"][0]["draft_id"])
        (entry,) = out["review"]["drafts"].values()
        assert entry["left_out"] == 1 and len(entry["compared_entity_ids"]) == 4
    assert len(ids) == 1


def test_a_blank_bid_is_an_incomplete_quote_and_not_a_contender_with_no_price():
    """Staging gives one reason for any quote the venue did not send. The card says
    "no price" only when the probability itself is blank."""
    def card(*blank_by_contender):
        rows = [*ladder(), *_sixth_and_seventh()]
        for contender, quote in blank_by_contender:
            of(rows, contender)[1]["outcomes"][0][quote] = None
        (staged,) = build_cu_comparisons(
            rows, _seven(), TEAMS, as_of=NOW, reserved_market_ids=(), stage_partial=True
        ).staged
        return staged

    def note(*blank):
        out = one([card(*blank)])
        (entry,) = out["review"]["drafts"].values()
        return out["batch"]["drafts"][0]["card"]["footer_note"], entry

    said, entry = note((5, "current_yes_bid"))
    assert "Left out: 1 with an incomplete quote." in said and "no price" not in said
    assert entry["left_out_by_reason"] == {"incomplete_quote": 1}
    assert entry["withheld"][0]["reason"] == "missing_probability"
    assert entry["withheld"][0]["unsent_quotes"] == ["current_yes_bid"]
    said, entry = note((5, "current_probability"))
    assert "Left out: 1 with no price." in said and "incomplete" not in said
    said, entry = note((5, "current_yes_ask"), (7, "current_probability"))
    assert "Left out: 1 with no price, 1 with an incomplete quote." in said
    assert entry["left_out_by_reason"] == {"missing_probability": 1, "incomplete_quote": 1}


def test_the_limit_is_counted_and_an_impossible_one_is_refused():
    first, second = staged_ladder(), elsewhere(staged_seven())
    out = one([first, second], limit=1)
    assert len(out["batch"]["drafts"]) == 1 and out["skipped"] == {"over_the_limit": 1}
    for limit in (0, 501, True, "5"):
        with pytest.raises(ValueError, match="invalid_limit"):
            exporter.export([first], as_of=NOW, limit=limit)
    with pytest.raises(ValueError, match="invalid_cards"):
        exporter.export({"cards": []}, as_of=NOW)


# ----------------------------------------------------------------- the command line


def _written(directory):
    return sorted(path.name for path in directory.iterdir())


def test_the_command_reads_the_replays_file_and_writes_two_files(tmp_path, capsys):
    cards = [staged_ladder()]
    document = exporter.cards_document(cards, NOW)
    source = tmp_path / "staged.json"
    # As the offline replay writes it. A staged card is plain data: its times are text.
    source.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    out_dir = tmp_path / "out"
    assert exporter.main([str(source), "--out", str(out_dir)]) == 0

    expected = one(cards)
    batch_id = expected["batch"]["batch_id"]
    assert _written(out_dir) == [f"{batch_id}.json", f"{batch_id}.review.json"]
    assert json.loads((out_dir / f"{batch_id}.json").read_text("utf-8")) == expected["batch"]
    assert json.loads((out_dir / f"{batch_id}.review.json").read_text("utf-8")) == (
        expected["review"]
    )
    # The file a grader's inbox takes holds the batch and nothing else.
    drafts.Batch.model_validate(json.loads((out_dir / f"{batch_id}.json").read_text("utf-8")))

    printed = capsys.readouterr().out
    assert json.loads(printed) == {
        "batch_id": batch_id,
        "exported": 1,
        "left_out": 1,
        "read": 1,
        "skipped": {},
    }
    # Counts only: no title and no contender's name is printed.
    for word in ("Wins", "Lakehaven", "Juniper", "Aster"):
        assert word not in printed


def test_the_command_never_writes_over_a_file_and_writes_none_for_no_cards(tmp_path, capsys):
    source = tmp_path / "staged.json"
    # A bare list of cards is read too.
    source.write_text(json.dumps([staged_ladder()]))
    out_dir = tmp_path / "out"
    as_of = ["--as-of", NOW.isoformat()]
    assert exporter.main([str(source), "--out", str(out_dir), *as_of]) == 0
    before = {p.name: p.read_bytes() for p in out_dir.iterdir()}
    with pytest.raises(FileExistsError):
        exporter.main([str(source), "--out", str(out_dir), *as_of])
    assert {p.name: p.read_bytes() for p in out_dir.iterdir()} == before

    capsys.readouterr()
    empty = tmp_path / "empty"
    late = ["--as-of", (NOW + timedelta(days=2)).isoformat()]
    assert exporter.main([str(source), "--out", str(empty), *late]) == 0
    assert not empty.exists()
    assert json.loads(capsys.readouterr().out) == {
        "exported": 0,
        "read": 1,
        "skipped": {"expired": 1},
    }


def test_the_replay_writes_its_staged_cards_to_a_new_file_and_keeps_its_report_to_counts(
    tmp_path,
):
    from tests.fixtures.visual_comparisons_16554.cu_machinery_replay import (
        staged_report,
        write_staged,
    )

    rows = named(ladder())
    age(of(rows, 5)[2], 13)
    report = stage(rows)
    path = tmp_path / "staged.json"
    write_staged(report, NOW, path)
    document = json.loads(path.read_text("utf-8"))
    assert document["version"] == "cu-staged-cards/v1" and document["as_of"] == NOW.isoformat()
    assert len(document["cards"]) == 1
    # What the exporter makes of the file is what it makes of the builder's own cards.
    out_dir = tmp_path / "out"
    assert exporter.main([str(path), "--out", str(out_dir)]) == 0
    expected = one(report.staged)
    (batch_file,) = [p for p in out_dir.iterdir() if not p.name.endswith(".review.json")]
    assert json.loads(batch_file.read_text("utf-8")) == expected["batch"]
    # A second run never writes over the first.
    with pytest.raises(FileExistsError):
        write_staged(report, NOW, path)
    # The report is unchanged by it: counts and ids, no title and no name.
    counted = json.dumps(staged_report(report, [], NOW), default=str)
    for word in ("Wins", "Lakehaven", "Aster"):
        assert word not in counted and word in path.read_text("utf-8")


def test_a_file_that_is_not_the_replays_is_refused(tmp_path):
    source = tmp_path / "staged.json"
    source.write_text(json.dumps({"version": "something-else/v1", "cards": []}))
    with pytest.raises(ValueError, match="invalid_cards"):
        exporter.main([str(source), "--out", str(tmp_path / "out")])


# ------------------------------------------------------------ offline, and only offline


def test_the_script_opens_no_database_and_calls_no_route():
    """It reads one file and writes two. The inbox's parser is asked to check the
    batch; nothing here saves it, and no route or task knows the script exists."""
    quoted = "`build_cu_comparisons(..., stage_partial=True)`"
    source = inspect.getsource(exporter).replace(quoted, "")
    for word in (
        "import_batch",
        "save_and_verify",
        "create_async_engine",
        "AsyncSession",
        "get_db",
        "httpx",
        "requests",
        "urllib",
        "socket",
        "DATABASE_URL",
        "stage_partial=True",
    ):
        assert word not in source, word

    from pathlib import Path

    app = Path(drafts.__file__).resolve().parents[1]
    for path in app.rglob("*.py"):
        assert "stage_cu_partial_comparisons" not in path.read_text(encoding="utf-8"), path

"""Back in "Which would you guess?" (#16314): a changed answer stays one answer.

The owner's row takes the new choice, and keeps the time of the first one, the pair as
it was shown and every choice it held before. Invented data only.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.models.models import FuturesMarket, RankingGrade
from app.utils import fun_choices as fc
from tests.test_fun_choices_852 import (  # noqa: F401 - owner_db is a fixture
    COMPARE_ANSWERS,
    EXPORT,
    SUMMARY,
    URL,
    answer,
    client,
    owner_db,
)

pytestmark = pytest.mark.asyncio


def stored(db):
    db.expire_all()
    return db.query(RankingGrade).filter_by(surface=fc.SURFACE).all()


async def save(c, item, value, *, omit=None, revise=False, **more):
    body = {**answer(item, value), "comparison_omit": omit, "revise": revise, **more}
    return await c.post(COMPARE_ANSWERS, json=body)


async def test_a_change_keeps_one_row_and_what_it_held(owner_db):  # noqa: F811
    db, now = owner_db
    async with client() as c:
        items = (await c.get(URL)).json()["items"]
        assert (await save(c, items[0], "left")).status_code == 200
        first = stored(db)[0]
        at, card = first.graded_at, dict(first.served_card_json)

        now[0] += timedelta(minutes=2)
        changed = await save(c, items[0], "both", revise=True)
        assert changed.status_code == 200
        assert changed.json()["answer"] == "both"
        now[0] += timedelta(minutes=1)
        assert (await save(c, items[0], "right", revise=True)).status_code == 200

        [row] = stored(db)
        assert fc.DECODE[row.grade] == "right"
        assert row.graded_at == at
        kept = dict(row.served_card_json)
        history = kept.pop("earlier_answers")
        assert [(h["answer"], h["comparison_omit"]) for h in history] == [
            ("left", None),
            ("both", None),
        ]
        assert history[0]["until"] < history[1]["until"]
        # The pair as it was shown, and the day's deal that the first save pinned.
        assert kept == card

        # Counted once everywhere, and the rest of the day is dealt as before.
        export = (await c.get(EXPORT)).json()
        assert [r["answer"] for r in export["rows"]] == ["right"]
        assert set(export["rows"][0]) == {
            "kind",
            "left_keys",
            "right_keys",
            "repeat_of",
            "item_key",
            "answer",
            "time",
        }
        assert (await c.get(SUMMARY)).json()["done_count"] == 1
        after = (await c.get(URL)).json()
        assert after["already_completed"] == 1
        assert after["items"] == items[1:]


async def test_the_same_change_twice_is_one_change(owner_db):  # noqa: F811
    db, _ = owner_db
    async with client() as c:
        item = (await c.get(URL)).json()["items"][0]
        await save(c, item, "left")
        for _ in range(3):
            assert (await save(c, item, "neither", revise=True)).status_code == 200
    [row] = stored(db)
    assert len(row.served_card_json["earlier_answers"]) == 1


async def test_a_change_saves_when_the_first_never_arrived(owner_db):  # noqa: F811
    db, _ = owner_db
    async with client() as c:
        item = (await c.get(URL)).json()["items"][0]
        assert (await save(c, item, "right", revise=True)).status_code == 200
    [row] = stored(db)
    assert fc.DECODE[row.grade] == "right"
    assert "earlier_answers" not in row.served_card_json
    assert "comparison_deal" in row.served_card_json


def deal_a_group_of_four(db):
    for i, name in enumerate(("Golden Leaf", "Bronze Moon", "Tiny Step", "Green Lamp")):
        market = db.get(FuturesMarket, i + 1)
        market.name = f"Will {name} be delayed beyond {2027 + i}?"
        market.llm_sport_category = "entertainment"
        key = "fun:sample:" + market.external_id
        vote = db.query(RankingGrade).filter_by(item_key=key).one()
        vote.served_card_json = {"card": {"title": market.name}}
    db.commit()


async def test_the_marked_member_can_change_alone(owner_db):  # noqa: F811
    db, _ = owner_db
    deal_a_group_of_four(db)
    async with client() as c:
        items = (await c.get(URL)).json()["items"]
        group = next(
            i
            for i in items
            if max(len(i["card"][k]["titles"]) for k in ("card_a", "card_b")) == 4
        )
        assert (await save(c, group, "left")).status_code == 200
        for omit in (2, 1, None):
            res = await save(c, group, "left", omit=omit, revise=True)
            assert res.status_code == 200
            assert res.json().get("comparison_omit") == omit
        # Still only a member that is on the screen.
        assert (await save(c, group, "left", omit=5, revise=True)).status_code == 422
        await save(c, group, "both", omit=3, revise=True)
        assert (await c.get(EXPORT)).json()["rows"][0]["comparison_omit"] == 3
    [row] = stored(db)
    assert [
        (h["answer"], h["comparison_omit"])
        for h in row.served_card_json["earlier_answers"]
    ] == [("left", None), ("left", 2), ("left", 1), ("left", None)]


async def test_what_is_refused_changes_nothing(owner_db):  # noqa: F811
    db, now = owner_db
    async with client() as c:
        items = (await c.get(URL)).json()["items"]
        await save(c, items[0], "left")
        # A second answer without a step back is still refused.
        assert (await save(c, items[0], "right")).status_code == 409
        old = ["Left", "Right", "Both are great", "Neither"]
        res = await save(c, items[0], "right", revise=True, comparison_labels=old)
        assert res.status_code == 409
        assert (await save(c, items[0], "maybe", revise=True)).status_code == 422
        swapped = {**items[0], "position": items[1]["position"]}
        assert (await save(c, swapped, "right", revise=True)).status_code == 409
    for role in ("reader", "other"):
        async with client(role) as c:
            assert (await save(c, items[0], "right", revise=True)).status_code == 403
    now[0] += timedelta(days=1)
    async with client() as c:
        assert (await save(c, items[0], "right", revise=True)).status_code in (409, 422)
    [row] = stored(db)
    assert fc.DECODE[row.grade] == "left"
    assert "earlier_answers" not in row.served_card_json


async def test_a_repeat_is_compared_with_the_changed_answer(owner_db):  # noqa: F811
    async with client() as c:
        items = (await c.get(URL)).json()["items"]
        for item in items:
            assert (await save(c, item, "left")).status_code == 200
        before = (await c.get(SUMMARY)).json()["consistency"]
        # Every repeat has its sides swapped, so "left" twice is never the same market.
        assert before["compared"] == 5 and before["matched"] == 0
        by_key = {row["item_key"]: row for row in (await c.get(EXPORT)).json()["rows"]}
        again = next(row for row in by_key.values() if row["repeat_of"])
        item = next(i for i in items if i["item_key"] == again["item_key"])
        assert (await save(c, item, "right", revise=True)).status_code == 200
        assert (await c.get(SUMMARY)).json()["consistency"] == {
            "compared": 5,
            "matched": 1,
        }
        assert (await c.get(EXPORT)).json()["count"] == len(items)

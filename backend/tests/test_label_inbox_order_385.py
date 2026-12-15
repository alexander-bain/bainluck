"""Synthetic inboxes for Call 385. No deck, name or amount is needed."""

from typing import Any

import httpx
import pytest

from app.main import app
from app.utils.label_inbox_order import inbox_list
from tests.test_daily_real_card_label_set_14562 import _install_auth_and_db, _setup_db

PAIR = "label-rodeo-pair-v2"
PLAY = "label-rodeo-in-play-v1"
GAME = "label-game-cards-v1"
DAILY = "label-triage-daily-sample"
ASSIGNED = "label-cu-assigned"
DORMANT = ("containers", "containers-v2", "forms", "game-nuggets", "screens")


def sets(*ids: str, done: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    return [
        {"batch_id": key, "completed_count": int(key in done), "total_items": 1}
        for key in ids
    ]


def check(data: dict[str, Any], expected: list[str], first: str | None) -> None:
    ordered = data["inbox_order"]
    assert [row["id"] for row in ordered] == expected
    assert [row["place"] for row in ordered] == list(range(1, len(expected) + 1))
    assert [row["id"] for row in ordered if row["start_here"]] == (
        [first] if first else []
    )
    regular = [row["batch_id"] for row in data["batches"]]
    assert regular == [key for key in expected if key in regular]
    for batch in data["batches"]:
        slot = ordered[batch["place"] - 1]
        assert slot["id"] == batch["batch_id"]
        for field in ("start_here", "record_only"):
            assert batch[field] == slot[field]


@pytest.mark.parametrize(
    "done,first", [((), PAIR), ((PAIR,), PLAY), ((PAIR, PLAY), "searches")]
)
def test_owner_order_and_first_remaining(done, first):
    rows = sets(DAILY, PLAY, GAME, "older", "newer", PAIR, ASSIGNED, done=done)
    data = inbox_list(rows, "owner", waiting_links="searches,searches")
    check(
        data, [PAIR, PLAY, "searches", GAME, DAILY, ASSIGNED, "older", "newer"], first
    )
    assert "searches" not in {row["batch_id"] for row in data["batches"]}


def test_helper_column_and_access_even_with_forged_links():
    rows = sets(
        DAILY, PLAY, "older", "newer", PAIR, GAME, ASSIGNED, "search-first-200-v1"
    )
    data = inbox_list(
        rows, "labeler", waiting_links="searches,morning,forms", finished_links="pair"
    )
    check(data, [GAME, DAILY, PAIR, "older", "newer", ASSIGNED], GAME)


def test_finished_and_record_only_do_not_request_work():
    rows = sets(PAIR, DAILY, done=(PAIR, DAILY))
    data = inbox_list(
        rows, "owner", waiting_links=",".join(DORMANT), finished_links="searches"
    )
    check(data, [PAIR, "searches", DAILY, *DORMANT], None)
    assert [r["id"] for r in data["inbox_order"] if r["record_only"]] == list(DORMANT)
    check(inbox_list([], "labeler"), [], None)


def test_empty_filtered_set_and_unknown_links_cannot_steal_the_mark():
    rows = sets(GAME, DAILY)
    rows[0]["total_items"] = 0
    check(inbox_list(rows, "labeler"), [DAILY], DAILY)
    data = inbox_list([], "admin", waiting_links="forms,searches,unknown,groupings")
    check(data, ["groupings", "forms"], "groupings")


@pytest.mark.asyncio
async def test_route_checks_caller_before_listing_links(monkeypatch):
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    _install_auth_and_db(monkeypatch, db, {"one": owner, "two": helper})
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            for token in ("one", "two"):
                response = await client.get(
                    "/api/admin/ranking/label/batches",
                    params={"cu_inbox": 1, "waiting_links": "searches,containers"},
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert response.status_code == 200
                assert "no-store" in response.headers["cache-control"]
                order = response.json()["inbox_order"]
                ids = {row["id"] for row in order}
                if token == "two":
                    assert ids.isdisjoint({"searches", "containers", PLAY})
                else:
                    assert {"searches", "containers"} <= ids
                assert sum(row["start_here"] for row in order) <= 1
    finally:
        app.dependency_overrides.clear()
        db.close()

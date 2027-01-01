"""Synthetic inboxes for Call 385. No deck, name or amount is needed."""

from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest

from app.main import app
from app.routes.admin_ranking_eval import slate_date_bounds
from app.services import discover_round
from app.utils.label_inbox_order import FRESH_PREFIX, FUN_CHOICE, inbox_list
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
        for field in ("start_here", "record_only", "optional"):
            assert batch[field] == slot[field]


@pytest.mark.parametrize(
    "done,first", [((), PLAY), ((PAIR,), PLAY), ((PAIR, PLAY), None)]
)
def test_owner_order_and_first_remaining(done, first):
    rows = sets(DAILY, PLAY, GAME, "older", "newer", PAIR, ASSIGNED, done=done)
    data = inbox_list(rows, "owner", waiting_links="searches,searches")
    check(
        data, [PAIR, PLAY, "searches", GAME, DAILY, ASSIGNED, "older", "newer"], first
    )
    assert "searches" not in {row["batch_id"] for row in data["batches"]}
    by_id = {row["id"]: row for row in data["inbox_order"]}
    assert by_id[PLAY]["optional"] is False
    for opt_id in (PAIR, "searches", GAME, DAILY, ASSIGNED, "older", "newer"):
        assert by_id[opt_id]["optional"] is True


def test_owner_needs_you_now_vs_optional_classification():
    fresh_id = f"{FRESH_PREFIX}01"
    rows = [
        {"batch_id": "label-drafts-01", "completed_count": 0, "total_items": 5},
        {"batch_id": FUN_CHOICE, "completed_count": 0, "total_items": 4},
        {"batch_id": fresh_id, "completed_count": 0, "total_items": 3},
        {"batch_id": PLAY, "completed_count": 0, "total_items": 24},
        {"batch_id": GAME, "completed_count": 0, "total_items": 100},
        {"batch_id": "label-outside-test-100-v1", "completed_count": 0, "total_items": 50},
        {"batch_id": DAILY, "completed_count": 0, "total_items": 10},
        {"batch_id": PAIR, "completed_count": 0, "total_items": 8},
        {"batch_id": ASSIGNED, "completed_count": 0, "total_items": 6},
    ]
    data = inbox_list(
        rows,
        "owner",
        discover_finished=False,
        waiting_links="searches,morning,groupings",
    )
    by_id = {row["id"]: row for row in data["inbox_order"]}
    for required_id in ("label-drafts-01", FUN_CHOICE, fresh_id, PLAY):
        assert by_id[required_id]["optional"] is False
    for opt_id in (
        GAME,
        "label-outside-test-100-v1",
        DAILY,
        PAIR,
        ASSIGNED,
        "discover",
        "searches",
        "morning",
        "groupings",
    ):
        assert by_id[opt_id]["optional"] is True

    # At 25+ remaining, live Rodeo pruning folds into Optional.
    rodeo_large = [{"batch_id": PLAY, "completed_count": 0, "total_items": 25}]
    large_data = inbox_list(rodeo_large, "owner")
    assert large_data["inbox_order"][0]["optional"] is True
    assert large_data["inbox_order"][0]["start_here"] is False
    assert large_data["batches"][0]["optional"] is True

    # Helpers keep optional=False on every visible helper set.
    helper_data = inbox_list(sets(GAME, DAILY, PAIR), "labeler")
    assert all(row["optional"] is False for row in helper_data["inbox_order"])
    assert all(row["optional"] is False for row in helper_data["batches"])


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
    answer = AsyncMock(side_effect=[False, True])
    monkeypatch.setattr(discover_round, "answered_between", answer)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            for token in ("one", "two", "one"):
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
                    assert ids.isdisjoint({"searches", "containers", PLAY, "discover"})
                else:
                    assert {"searches", "containers", "discover"} <= ids
                    slot = next(r for r in order if r["id"] == "discover")
                    assert slot["title"] == "Discover cards"
                    assert slot["finished"] is (answer.await_count == 2)
                    assert answer.await_args.args[1] == owner.email
                assert sum(row["start_here"] for row in order) <= 1
            assert answer.await_count == 2
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.parametrize("done", [False, True])
def test_discover_slot_is_server_only_and_stays_openable(done):
    data = inbox_list(
        sets(GAME), "owner", discover_finished=done,
        waiting_links="discover", finished_links="searches,discover",
    )
    check(data, ["searches", "discover", GAME], None)
    assert data["inbox_order"][1]["finished"] is done
    assert data["inbox_order"][1]["optional"] is True
    assert data["inbox_order"][2]["optional"] is True
    assert [b["batch_id"] for b in data["batches"]] == [GAME]
    for access in (None, "admin", "labeler"):
        other = inbox_list(sets("discover"), access, discover_finished=done, waiting_links="discover")
        check(other, [], None)
    check(inbox_list([], "owner", waiting_links="discover"), [], None)


@pytest.mark.parametrize("day,hours", [("2024-03-10", 23), ("2024-11-03", 25)])
def test_pacific_day_can_be_short_or_long(day, hours):
    start, end = slate_date_bounds(day)
    assert (end - start).total_seconds() == hours * 3600

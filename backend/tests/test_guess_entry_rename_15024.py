"""Tests for #15024 promise 2: stateless entry rename key + PATCH nickname route."""

from __future__ import annotations

import pytest

from app.models.models import GuessGroupEntry
from tests.test_guess_daily_443a_12619 import (  # noqa: F401 - shared fixture
    _winning_answers_for_pack,
    guess_test_env,
)


@pytest.mark.asyncio
async def test_submit_returns_entry_key_and_patch_renames_without_storing_key(
    guess_test_env,  # noqa: F811
):
    client, db, _details, _sched, _clock = guess_test_env

    # Ensure no new column was added to GuessGroupEntry for entry_key.
    assert "entry_key" not in GuessGroupEntry.__table__.columns

    today_payload = (await client.get("/api/guess/today")).json()
    pack = today_payload["pack"]
    day = today_payload["day"]
    answers = _winning_answers_for_pack(pack)

    submit_res = await client.post(
        "/api/guess/groups/alpha12345/entries",
        json={
            "day": day,
            "nickname": "Player 4821",
            "answers": answers,
            "step_times": [11, 14, 19],
        },
    )
    assert submit_res.status_code == 201
    submit_body = submit_res.json()
    entry_id = submit_body["entry_id"]
    entry_key = submit_body["entry_key"]
    assert isinstance(entry_id, int) and entry_id > 0
    assert isinstance(entry_key, str) and len(entry_key) >= 32
    assert submit_body["entries"][0]["nickname"] == "Player 4821"
    orig_points = submit_body["entries"][0]["points"]

    # Idempotent replay also returns the same entry_id and entry_key.
    replay_res = await client.post(
        "/api/guess/groups/alpha12345/entries",
        json={
            "day": day,
            "nickname": "player 4821",
            "answers": answers,
            "step_times": [11, 14, 19],
        },
    )
    assert replay_res.status_code == 200
    assert replay_res.json()["entry_id"] == entry_id
    assert replay_res.json()["entry_key"] == entry_key

    # GET group board and GET public board must NEVER expose entry_key.
    group_get = await client.get(f"/api/guess/groups/alpha12345?day={day}")
    assert group_get.status_code == 200
    assert "entry_key" not in group_get.text

    public_get = await client.get(f"/api/guess/board?day={day}")
    assert public_get.status_code == 200
    assert "entry_key" not in public_get.text

    # Valid PATCH renames only the nickname; answers, step_times, points stay unchanged.
    patch_res = await client.patch(
        f"/api/guess/groups/alpha12345/entries/{entry_id}",
        json={"entry_key": entry_key, "nickname": "  Sam  "},
    )
    assert patch_res.status_code == 200
    patch_body = patch_res.json()
    assert patch_body["entry_id"] == entry_id
    assert patch_body["entry_key"] == entry_key
    assert len(patch_body["entries"]) == 1
    row = patch_body["entries"][0]
    assert row["entry_id"] == entry_id
    assert row["nickname"] == "Sam"
    assert row["answers"] == answers
    assert row["step_times"] == [11, 14, 19]
    assert row["points"] == orig_points

    # Case-change / idempotent same-entry rename succeeds cleanly.
    case_res = await client.patch(
        f"/api/guess/groups/alpha12345/entries/{entry_id}",
        json={"entry_key": entry_key, "nickname": "sam"},
    )
    assert case_res.status_code == 200
    assert case_res.json()["entries"][0]["nickname"] == "sam"

    # Public board reflects renamed entry cleanly and has no duplicate.
    public_after = (await client.get(f"/api/guess/board?day={day}")).json()
    assert [e["nickname"] for e in public_after["entries"]] == ["sam"]

    db.expire_all()


@pytest.mark.asyncio
async def test_patch_rename_enforces_key_auth_collision_and_nickname_rules(
    guess_test_env,  # noqa: F811
):
    client, _db, _details, _sched, _clock = guess_test_env
    today_payload = (await client.get("/api/guess/today")).json()
    pack = today_payload["pack"]
    day = today_payload["day"]
    answers_a = _winning_answers_for_pack(pack)
    answers_b = [0 if x != 0 else 1 for x in answers_a]

    res_a = await client.post(
        "/api/guess/groups/alpha12345/entries",
        json={
            "day": day,
            "nickname": "Alex",
            "answers": answers_a,
            "step_times": [10, 10, 10],
        },
    )
    res_b = await client.post(
        "/api/guess/groups/alpha12345/entries",
        json={
            "day": day,
            "nickname": "Player 4821",
            "answers": answers_b,
            "step_times": [12, 12, 12],
        },
    )
    assert res_a.status_code == 201 and res_b.status_code == 201
    id_a = res_a.json()["entry_id"]
    key_a = res_a.json()["entry_key"]
    id_b = res_b.json()["entry_id"]
    key_b = res_b.json()["entry_key"]

    # Wrong/tampered key -> 403.
    bad_key_res = await client.patch(
        f"/api/guess/groups/alpha12345/entries/{id_b}",
        json={"entry_key": key_a, "nickname": "Maya"},
    )
    assert bad_key_res.status_code == 403

    # Collision with existing nickname in same group & day -> 409.
    conflict_res = await client.patch(
        f"/api/guess/groups/alpha12345/entries/{id_b}",
        json={"entry_key": key_b, "nickname": "alex"},
    )
    assert conflict_res.status_code == 409

    # Reserved or invalid nickname -> 422 with nickname_refused reason.
    for bad_nick in ("The Coin", "Together", "Alex!!!"):
        refused = await client.patch(
            f"/api/guess/groups/alpha12345/entries/{id_b}",
            json={"entry_key": key_b, "nickname": bad_nick},
        )
        assert refused.status_code == 422
        assert refused.json()["reason"] == "nickname_refused"

    # Cross-group entry lookup -> 404.
    wrong_group = await client.patch(
        f"/api/guess/groups/bravo67890/entries/{id_b}",
        json={"entry_key": key_b, "nickname": "Maya"},
    )
    assert wrong_group.status_code == 404

    # Unknown entry id even with a freshly derived key -> 404.
    from app.utils.guess_daily import make_entry_rename_key

    missing_entry = await client.patch(
        "/api/guess/groups/alpha12345/entries/999999",
        json={"entry_key": make_entry_rename_key(999999), "nickname": "Maya"},
    )
    assert missing_entry.status_code == 404

    # Cross-group same nickname succeeds when different group.
    res_other_day_check = await client.post(
        "/api/guess/groups/bravo67890/entries",
        json={
            "day": day,
            "nickname": "Alex",
            "answers": answers_b,
            "step_times": [15, 15, 15],
        },
    )
    assert res_other_day_check.status_code == 201

    # B still has its original nickname and answers after rejected renames.
    board = (await client.get(f"/api/guess/groups/alpha12345?day={day}")).json()
    by_id = {e["entry_id"]: e for e in board["entries"]}
    assert by_id[id_a]["nickname"] == "Alex"
    assert by_id[id_b]["nickname"] == "Player 4821"
    assert by_id[id_b]["answers"] == answers_b

"""Tests for #15024 promise 2: stateless entry rename key + PATCH nickname route."""

from __future__ import annotations

import pytest

from app.models.models import GuessGroupEntry
from app.utils.guess_daily import make_entry_rename_key, verify_entry_rename_key
from tests.test_guess_daily_443a_12619 import (  # noqa: F401 - shared fixture
    _winning_answers_for_pack,
    guess_test_env,
)


@pytest.mark.asyncio
async def test_submit_returns_entry_key_only_on_201_and_patch_renames_without_storing_key(
    guess_test_env,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setenv("ADMIN_SECRET", "test-guess-rename-secret-15024")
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

    # Idempotent replay (200) returns the board and entry_id, NEVER entry_key.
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
    replay_body = replay_res.json()
    assert replay_body["entry_id"] == entry_id
    assert "entry_key" not in replay_body
    assert "entry_key" not in replay_res.text

    # GET group board and GET public board must NEVER expose entry_key.
    group_get = await client.get(f"/api/guess/groups/alpha12345?day={day}")
    assert group_get.status_code == 200
    assert "entry_key" not in group_get.text

    public_get = await client.get(f"/api/guess/board?day={day}")
    assert public_get.status_code == 200
    assert "entry_key" not in public_get.text

    # Third client reading the board/replay cannot build a working rename request.
    board_entry = group_get.json()["entries"][0]
    forged_no_key = await client.patch(
        f"/api/guess/groups/alpha12345/entries/{board_entry['entry_id']}",
        json={"nickname": "Hijacked"},
    )
    assert forged_no_key.status_code == 422

    forged_guess_key = await client.patch(
        f"/api/guess/groups/alpha12345/entries/{board_entry['entry_id']}",
        json={"entry_key": str(board_entry["entry_id"]) * 16, "nickname": "Hijacked"},
    )
    assert forged_guess_key.status_code == 403

    # Valid PATCH renames only the nickname; answers, step_times, points stay unchanged.
    patch_res = await client.patch(
        f"/api/guess/groups/alpha12345/entries/{entry_id}",
        json={"entry_key": entry_key, "nickname": "  Devon  "},
    )
    assert patch_res.status_code == 200
    patch_body = patch_res.json()
    assert patch_body["entry_id"] == entry_id
    assert "entry_key" not in patch_body
    assert len(patch_body["entries"]) == 1
    row = patch_body["entries"][0]
    assert row["entry_id"] == entry_id
    assert row["nickname"] == "Devon"
    assert row["answers"] == answers
    assert row["step_times"] == [11, 14, 19]
    assert row["points"] == orig_points

    # Case-change / idempotent same-entry rename succeeds cleanly.
    case_res = await client.patch(
        f"/api/guess/groups/alpha12345/entries/{entry_id}",
        json={"entry_key": entry_key, "nickname": "devon"},
    )
    assert case_res.status_code == 200
    assert case_res.json()["entries"][0]["nickname"] == "devon"

    # Public board reflects renamed entry cleanly and has no duplicate.
    public_after = (await client.get(f"/api/guess/board?day={day}")).json()
    assert [e["nickname"] for e in public_after["entries"]] == ["devon"]

    db.expire_all()


@pytest.mark.asyncio
async def test_patch_rename_enforces_key_auth_collision_and_nickname_rules(
    guess_test_env,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setenv("ADMIN_SECRET", "test-guess-rename-secret-15024")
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
            "nickname": "Maya",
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

    # Third browser replaying Maya's answers from the board gets 200 with NO key.
    board_a = (await client.get(f"/api/guess/groups/alpha12345?day={day}")).json()["entries"][0]
    replay_a = await client.post(
        "/api/guess/groups/alpha12345/entries",
        json={
            "day": day,
            "nickname": board_a["nickname"],
            "answers": board_a["answers"],
            "step_times": board_a["step_times"],
        },
    )
    assert replay_a.status_code == 200
    assert "entry_key" not in replay_a.json()

    # Wrong/tampered key -> 403.
    bad_key_res = await client.patch(
        f"/api/guess/groups/alpha12345/entries/{id_b}",
        json={"entry_key": key_a, "nickname": "Jordan"},
    )
    assert bad_key_res.status_code == 403

    # Collision with existing nickname in same group & day -> 409.
    conflict_res = await client.patch(
        f"/api/guess/groups/alpha12345/entries/{id_b}",
        json={"entry_key": key_b, "nickname": "maya"},
    )
    assert conflict_res.status_code == 409

    # Reserved or invalid nickname -> 422 with nickname_refused reason.
    for bad_nick in ("The Coin", "Together", "Maya!!!"):
        refused = await client.patch(
            f"/api/guess/groups/alpha12345/entries/{id_b}",
            json={"entry_key": key_b, "nickname": bad_nick},
        )
        assert refused.status_code == 422
        assert refused.json()["reason"] == "nickname_refused"

    # Cross-group entry lookup -> 404.
    wrong_group = await client.patch(
        f"/api/guess/groups/bravo67890/entries/{id_b}",
        json={"entry_key": key_b, "nickname": "Jordan"},
    )
    assert wrong_group.status_code == 404

    # Unknown entry id even with a freshly derived key -> 404.
    missing_entry = await client.patch(
        "/api/guess/groups/alpha12345/entries/999999",
        json={"entry_key": make_entry_rename_key(999999), "nickname": "Jordan"},
    )
    assert missing_entry.status_code == 404

    # Cross-group same nickname succeeds when different group.
    res_other_day_check = await client.post(
        "/api/guess/groups/bravo67890/entries",
        json={
            "day": day,
            "nickname": "Maya",
            "answers": answers_b,
            "step_times": [15, 15, 15],
        },
    )
    assert res_other_day_check.status_code == 201

    # Maya and B keep their original nicknames and answers after rejected renames.
    board = (await client.get(f"/api/guess/groups/alpha12345?day={day}")).json()
    by_id = {e["entry_id"]: e for e in board["entries"]}
    assert by_id[id_a]["nickname"] == "Maya"
    assert by_id[id_b]["nickname"] == "Player 4821"
    assert by_id[id_b]["answers"] == answers_b


@pytest.mark.asyncio
async def test_entry_rename_fails_closed_when_no_server_secret_is_set(
    guess_test_env,  # noqa: F811
    monkeypatch,
):
    for env_key in ("ADMIN_SECRET", "ADMIN_TOKEN", "EMAIL_HMAC_SECRET"):
        monkeypatch.delenv(env_key, raising=False)
    # Must NOT fall back to FIREBASE_SERVICE_ACCOUNT_JSON.
    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_JSON", '{"private_key":"not-an-hmac-secret"}')

    assert make_entry_rename_key(1) is None
    assert verify_entry_rename_key(1, "0" * 64) is False

    client, _db, _details, _sched, _clock = guess_test_env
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
            "step_times": [10, 10, 10],
        },
    )
    assert submit_res.status_code == 201
    submit_body = submit_res.json()
    assert "entry_key" not in submit_body
    entry_id = submit_body["entry_id"]

    patch_res = await client.patch(
        f"/api/guess/groups/alpha12345/entries/{entry_id}",
        json={"entry_key": "0" * 64, "nickname": "Devon"},
    )
    assert patch_res.status_code == 403

"""Guard tests: reserve the house opponent's name after folding case and spaces."""

from __future__ import annotations

import pytest

from app.utils.guess_daily import clean_nickname, validate_nickname
from tests.test_guess_daily_443a_12619 import (  # noqa: F401 - shared fixture
    _winning_answers_for_pack,
    guess_test_env,
)


@pytest.mark.parametrize(
    "raw",
    [
        "Pure Luck",
        "pure luck",
        "PURE LUCK",
        "PureLuck",
        "pureluck",
        "Pure  Luck",
        "  pUrE   lUcK  ",
        "The Coin",
        "TheCoin",
        "Together",
    ],
)
def test_house_and_reserved_nicknames_refused_after_folding_case_and_spaces(raw: str):
    clean, err = validate_nickname(raw)
    assert clean == ""
    assert err == "That name is taken by the house. Please pick another nickname."
    assert clean_nickname(raw) == ""


@pytest.mark.parametrize("raw", ["Maya", "Toby K", "Luckier", "Purely"])
def test_ordinary_made_up_nicknames_accepted(raw: str):
    clean, err = validate_nickname(raw)
    assert clean == raw
    assert err is None
    assert clean_nickname(raw) == raw


@pytest.mark.asyncio
async def test_group_entry_create_and_rename_refuse_pure_luck_and_allow_ordinary_names(
    guess_test_env,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setenv("ADMIN_SECRET", "test-guess-reserved-secret")
    client, *_ = guess_test_env

    today_payload = (await client.get("/api/guess/today")).json()
    pack = today_payload["pack"]
    day = today_payload["day"]
    answers = _winning_answers_for_pack(pack)

    for bad_name in ("Pure Luck", "pureluck", "PURE  LUCK"):
        refused_create = await client.post(
            "/api/guess/groups/famcode0001/entries",
            json={
                "day": day,
                "nickname": bad_name,
                "answers": answers,
                "step_times": [10, 12, 14],
            },
        )
        assert refused_create.status_code == 422, (bad_name, refused_create.text)
        assert "taken by the house" in refused_create.json()["detail"]

    ok_create = await client.post(
        "/api/guess/groups/famcode0001/entries",
        json={
            "day": day,
            "nickname": "Maya",
            "answers": answers,
            "step_times": [10, 12, 14],
        },
    )
    assert ok_create.status_code == 201, ok_create.text
    entry_id = ok_create.json()["entry_id"]
    entry_key = ok_create.json()["entry_key"]

    for bad_name in ("Pure Luck", "PURELUCK", "Pure  Luck"):
        refused_rename = await client.patch(
            f"/api/guess/groups/famcode0001/entries/{entry_id}",
            json={"entry_key": entry_key, "nickname": bad_name},
        )
        assert refused_rename.status_code == 422, (bad_name, refused_rename.text)
        assert "taken by the house" in refused_rename.json()["detail"]

    ok_rename = await client.patch(
        f"/api/guess/groups/famcode0001/entries/{entry_id}",
        json={"entry_key": entry_key, "nickname": "Toby K"},
    )
    assert ok_rename.status_code == 200, ok_rename.text
    assert ok_rename.json()["entries"][0]["nickname"] == "Toby K"

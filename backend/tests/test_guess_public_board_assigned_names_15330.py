"""Guard tests for #15330 Step 2 (744: A): assigned names on GET /api/guess/board."""

from __future__ import annotations

import json
import math
from datetime import timedelta

import pytest

from app.models.models import GuessGroupEntry
from app.utils import guess_daily as gd_mod
from tests.test_guess_public_board_446b import (  # noqa: F401 - shared fixture
    full_guess,
    public_board_env,
)


def test_public_board_name_lists_are_clean_disjoint_and_never_pure_luck():
    raw = json.loads(gd_mod.PUBLIC_BOARD_NAMES_PATH.read_text(encoding="utf-8"))
    adjectives = raw["adjectives"]
    nouns = raw["nouns"]

    assert len(adjectives) == 64
    assert len(nouns) == 64
    assert len(set(adjectives)) == len(adjectives)
    assert len(set(nouns)) == len(nouns)
    assert set(adjectives).isdisjoint(set(nouns))

    for word in [*adjectives, *nouns]:
        assert word.isascii() and word.isalpha() and word == word.title(), word
        assert word.casefold() not in {"pure", "luck", "clover"}, word

    assert "Willow" in nouns

    # Pair count stays power-of-two so odd sha256 stride is always coprime.
    assert math.gcd(3, len(adjectives) * len(nouns)) == 1


def test_assign_public_board_name_is_deterministic_day_scoped_and_collision_free(
    monkeypatch,
):
    # Determinism across repeated evaluations, day separation, and insertion order independence.
    n1 = gd_mod.assign_public_board_name("2024-06-15", 101, set())
    n1_repeat = gd_mod.assign_public_board_name("2024-06-15", 101, set())
    n1_other_day = gd_mod.assign_public_board_name("2024-06-14", 101, set())
    assert n1 == n1_repeat
    assert n1 != n1_other_day
    assert n1 != "Pure Luck"

    # Simulated hash collision: row 2 steps cleanly to a distinct second name; row 1 unchanged.
    monkeypatch.setattr(
        gd_mod.hashlib,
        "sha256",
        lambda _b: type("D", (), {"digest": lambda self: b"\x00" * 32})(),
    )
    used: set[str] = set()
    first = gd_mod.assign_public_board_name("2024-06-15", 1, used)
    second = gd_mod.assign_public_board_name("2024-06-15", 2, used)
    third = gd_mod.assign_public_board_name("2024-06-15", 3, used)
    assert len({first, second, third}) == 3

    # Full-table overflow (>4096 rows) still produces deterministic distinct suffixes.
    adjectives, nouns = gd_mod._load_public_board_name_lists()
    all_pairs = {f"{a} {n}" for a in adjectives for n in nouns}
    overflow = gd_mod.assign_public_board_name("2024-06-15", 9999, all_pairs)
    assert overflow.endswith(" 2")
    assert overflow.removesuffix(" 2") in all_pairs


@pytest.mark.asyncio
async def test_public_board_hides_typed_names_and_keeps_group_boards_and_old_days_intact(
    public_board_env,  # noqa: F811
):
    client, db_session, _, _, _, clock = public_board_env

    # Ensure no new column was added to GuessGroupEntry (nothing stored on rows).
    assert "assigned_nickname" not in GuessGroupEntry.__table__.columns
    assert "public_nickname" not in GuessGroupEntry.__table__.columns

    today_payload = (await client.get("/api/guess/today")).json()
    day = today_payload["day"]
    today_pack = today_payload["pack"]
    best = [full_guess(c) for c in today_pack["cards"]]
    alt = list(best)
    alt[14] = (best[14] + 13) % 101

    # Submit two entries on `day` in a group board.
    r1 = await client.post(
        "/api/guess/groups/namesgroup1/entries",
        headers={"x-forwarded-for": "10.9.0.1"},
        json={
            "day": day,
            "nickname": "Maya Lin",
            "answers": best,
            "step_times": [10, 12, 14],
        },
    )
    assert r1.status_code == 201, r1.text
    id1 = r1.json()["entry_id"]

    r2 = await client.post(
        "/api/guess/groups/namesgroup1/entries",
        headers={"x-forwarded-for": "10.9.0.2"},
        json={
            "day": day,
            "nickname": "Devon Patel",
            "answers": alt,
            "step_times": [11, 13, 15],
        },
    )
    assert r2.status_code == 201, r2.text
    id2 = r2.json()["entry_id"]

    # Group board keeps typed nicknames untouched.
    grp = await client.get(f"/api/guess/groups/namesgroup1?day={day}")
    assert grp.status_code == 200
    assert {e["nickname"] for e in grp.json()["entries"]} == {"Maya Lin", "Devon Patel"}

    # Public board never exposes typed nicknames, keeps Pure Luck, entry_id, points, and time,
    # and returns identical assigned names for every caller (and with ?entry_id=).
    pub_anon = await client.get(f"/api/guess/board?day={day}")
    assert pub_anon.status_code == 200
    anon_json = pub_anon.json()
    dumped_anon = json.dumps(anon_json)
    assert "Maya Lin" not in dumped_anon
    assert "Devon Patel" not in dumped_anon
    assert anon_json["pure_luck"]["nickname"] == "Pure Luck"
    assert len(anon_json["entries"]) == 2
    assert len({e["nickname"] for e in anon_json["entries"]}) == 2

    by_id_anon = {e["entry_id"]: e for e in anon_json["entries"]}
    assert by_id_anon[id1]["total_time_seconds"] == 36
    assert by_id_anon[id2]["total_time_seconds"] == 39

    pub_me = await client.get(f"/api/guess/board?day={day}&entry_id={id2}")
    assert pub_me.status_code == 200
    me_json = pub_me.json()
    assert me_json["me"]["entry_id"] == id2
    assert me_json["me"]["nickname"] == by_id_anon[id2]["nickname"]
    assert "Devon Patel" not in json.dumps(me_json)
    assert "Maya Lin" not in json.dumps(me_json)

    # Adding a third entry never renames existing rows, and all three stay distinct.
    alt2 = list(best)
    alt2[14] = (best[14] + 27) % 101
    r3 = await client.post(
        "/api/guess/groups/namesgroup2/entries",
        headers={"x-forwarded-for": "10.9.0.3"},
        json={
            "day": day,
            "nickname": "Jordan Park",
            "answers": alt2,
            "step_times": [12, 14, 16],
        },
    )
    assert r3.status_code == 201, r3.text
    pub_after = (await client.get(f"/api/guess/board?day={day}")).json()
    by_id_after = {e["entry_id"]: e for e in pub_after["entries"]}
    assert by_id_after[id1]["nickname"] == by_id_anon[id1]["nickname"]
    assert by_id_after[id2]["nickname"] == by_id_anon[id2]["nickname"]
    assert len({e["nickname"] for e in pub_after["entries"]}) == 3
    assert "Jordan Park" not in json.dumps(pub_after)

    # Advance to a later day ("old days included"): `day` still serves identical assigned names.
    clock["now"] = clock["now"] + timedelta(days=1)
    pub_old = (await client.get(f"/api/guess/board?day={day}")).json()
    by_id_old = {e["entry_id"]: e for e in pub_old["entries"]}
    assert by_id_old[id1]["nickname"] == by_id_anon[id1]["nickname"]
    assert by_id_old[id2]["nickname"] == by_id_anon[id2]["nickname"]
    assert "Maya Lin" not in json.dumps(pub_old)
    db_session.expire_all()


@pytest.mark.asyncio
async def test_call376_typed_names_requires_marker_and_switch_day_and_excludes_hidden(monkeypatch):
    """Call 376: typed_names marker + switch day gate typed names; hidden rows stay out."""
    from datetime import date
    from types import SimpleNamespace

    from app.utils.guess_daily import (
        TYPED_NAMES_SWITCH_DAY,
        build_public_board_snapshot,
        slice_public_board_page,
    )

    assert (TYPED_NAMES_SWITCH_DAY.year, TYPED_NAMES_SWITCH_DAY.month, TYPED_NAMES_SWITCH_DAY.day) == (2026, 12, 15)
    monkeypatch.setattr(gd_mod, "TYPED_NAMES_SWITCH_DAY", date(2025, 1, 15))
    monkeypatch.setattr(gd_mod, "today_pt", lambda: date(2025, 1, 15))

    class _FakeDB:
        def __init__(self, rows):
            self.rows = rows
            self.calls = 0

        async def scalars(self, *_args, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                return SimpleNamespace(all=lambda: list(self.rows))
            return SimpleNamespace(all=lambda: [])

        async def execute(self, *_args, **_kwargs):
            return SimpleNamespace(all=lambda: [])

    pack = {
        "steps": [{"name": "Easy"}, {"name": "Medium"}, {"name": "Hard"}],
        "cards": [
            {"id": f"c{i}", "kind": "side", "answer": 60} for i in range(1, 6)
        ]
        + [
            {"id": f"c{i}", "kind": "side", "answer": 60} for i in range(6, 11)
        ]
        + [
            {"id": f"c{i}", "kind": "chance", "answer": 50} for i in range(11, 16)
        ],
    }

    r_typed = SimpleNamespace(
        id=101,
        nickname="Maya Lin",
        answers=[1] * 5 + [0] * 5 + [50] * 5,
        step_times=[10, 11, 12],
    )
    r_blank = SimpleNamespace(
        id=102,
        nickname="   ",
        answers=[1] * 5 + [0] * 5 + [40] * 5,
        step_times=[13, 14, 15],
    )

    # 1. Day before switch (2025-01-14): typed_names=True still serves assigned names
    ed_before = SimpleNamespace(
        day_pt=date(2025, 1, 14),
        edition_code="pre1",
        pack_json=pack,
    )
    snap_before = await build_public_board_snapshot(_FakeDB([r_typed, r_blank]), ed_before)
    page_before = slice_public_board_page(snap_before, include_typed_names=True)
    assert all(e["nickname"] != "Maya Lin" for e in page_before["entries"])
    assert all("_typed_nickname" not in e for e in page_before["entries"])

    # 2. Switch day (2025-01-15): without marker -> assigned names; with marker -> typed + Player XXXX
    ed_on = SimpleNamespace(
        day_pt=date(2025, 1, 15),
        edition_code="sw15",
        pack_json=pack,
    )
    snap_on = await build_public_board_snapshot(_FakeDB([r_typed, r_blank]), ed_on)
    page_no_marker = slice_public_board_page(snap_on, include_typed_names=False)
    assert all(e["nickname"] != "Maya Lin" for e in page_no_marker["entries"])
    assert all("_typed_nickname" not in e for e in page_no_marker["entries"])

    page_with_marker = slice_public_board_page(snap_on, include_typed_names=True)
    by_id = {e["entry_id"]: e["nickname"] for e in page_with_marker["entries"]}
    assert by_id[101] == "Maya Lin"
    assert by_id[102] == "Player 0102"
    assert all("_typed_nickname" not in e for e in page_with_marker["entries"])

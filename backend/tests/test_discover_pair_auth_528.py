"""Call 528: authenticated grader binding and verified completion on Discover pair routes.

Covers:
* account mode binds GET /pair, POST /pair-picks, and GET /pair-picks strictly to ``user:<id>``,
  ignoring spoofed/stale ``body.grader`` and ``X-Grader-Name``;
* account mode prevents cross-account writes (two accounts each pick independently);
* account mode accepts empty ``body.grader`` (``""``) and refuses missing user id (403);
* legacy secret mode preserves ``body.grader`` and refuses empty ``body.grader`` (422);
* both orientations (``candidate_on_left`` True and False), ``left``, ``right``, and ``none`` (tie)
  map accurately and keep the first pick on changed retry (409 ``"already picked"``);
* ``RANKING_SNAPSHOTS`` off returns 409 ``"RANKING_SNAPSHOTS is off"`` with zero rows inserted.
"""

from __future__ import annotations

import asyncio
import json
import urllib.parse
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

import app.routes.admin_ranking_eval as admin
from app.models.models import RankingGrade
from app.routes import admin_utils
from app.utils.ranking_eval import RANKING_SNAPSHOTS_ENV

SLATE_ID = "call528-slate-01"
SERVED = [f"futures:{i}" for i in range(1, 21)]
CANDIDATE = [SERVED[i] for i in (4, 0, 11, 2, 13, 1, 6, 15, 3, 9)]


def _cand(key: str, pos: int) -> dict:
    return {
        "item_key": key,
        "title": f"Harbor card {pos}",
        "served_position": pos,
        "score": 100 - pos,
        "card": {"type": "futures", "data": {"key": key}},
    }


SLATE = {
    "id": "row-call528",
    "surface": "discover",
    "slate_id": SLATE_ID,
    "captured_at": "2026-12-20T15:15:00+00:00",
    "ranker_version": "frozen-test",
    "served_order": list(SERVED),
    "candidates": [_cand(k, n) for n, k in enumerate(SERVED, 1)],
    "summary": {},
}


def _request(
    *,
    account_level: str | None = None,
    account_uid: int | None = None,
    header_grader: str | None = None,
) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if header_grader is not None:
        headers.append((b"x-grader-name", urllib.parse.quote(header_grader).encode("ascii")))
    req = Request({"type": "http", "method": "POST", "path": "/", "headers": headers, "query_string": b""})
    if account_level is not None:
        setattr(req.state, admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, account_level)
    if account_uid is not None:
        setattr(req.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, account_uid)
    return req


class MemoryPairDB:
    """In-memory store that evaluates exact surface/slate_id/item_key/grader predicates."""

    def __init__(self) -> None:
        self.rows: list[RankingGrade] = []
        self._next_id = 1

    async def execute(self, stmt):
        compiled = stmt.compile()
        params = dict(compiled.params)
        matched = list(self.rows)
        if "surface_1" in params:
            matched = [r for r in matched if r.surface == params["surface_1"]]
        if "slate_id_1" in params:
            matched = [r for r in matched if r.slate_id == params["slate_id_1"]]
        if "item_key_1" in params:
            matched = [r for r in matched if r.item_key == params["item_key_1"]]
        if "grader_1" in params:
            matched = [r for r in matched if r.grader == params["grader_1"]]
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: matched))

    def add(self, row: RankingGrade) -> None:
        if row.id is None:
            row.id = self._next_id
            self._next_id += 1
        if row.graded_at is None:
            row.graded_at = datetime(2026, 12, 20, 16, 0, self._next_id, tzinfo=timezone.utc)
        self.rows.append(row)

    async def commit(self) -> None:
        pass


@pytest.fixture
def wired(monkeypatch):
    monkeypatch.setattr(admin, "_check_admin_secret", lambda *a, **k: True)

    async def _slate_row(db, ref, surface):
        return SimpleNamespace(**SLATE)

    monkeypatch.setattr(admin, "_slate_row", _slate_row)
    monkeypatch.setattr(admin, "slate_row_dict", lambda row: json.loads(json.dumps(SLATE)))
    monkeypatch.setenv(RANKING_SNAPSHOTS_ENV, "1")
    monkeypatch.setenv("ADMIN_TOKEN", "test-only")
    pairs = {SLATE_ID: {f"p{i}": CANDIDATE for i in range(1, 9)}}
    monkeypatch.setattr(admin, "load_pairs", lambda path=None: pairs)


def _pair_name_for_left(want_candidate_on_left: bool) -> str:
    for i in range(1, 9):
        name = f"p{i}"
        if admin.candidate_on_left(SLATE_ID, name) is want_candidate_on_left:
            return name
    raise AssertionError("Could not find test pair with requested orientation")


async def test_account_mode_ignores_stale_or_spoofed_name_and_isolates_accounts(wired):
    db = MemoryPairDB()
    pair = "p3"
    maya_req = _request(account_level="owner", account_uid=101, header_grader="Old Local Name")
    devon_req = _request(account_level="admin", account_uid=202, header_grader="user:101")

    # Before Maya picks, GET /pair reports already_picked=False even if Old Local Name picked.
    db.add(
        admin.build_ranking_grade(
            slate_id=SLATE_ID,
            surface=admin.SURFACE_PAIR,
            grader="Old Local Name",
            expert=True,
            position=1,
            item_key=f"pair:{pair}",
            grade=admin._PAIR_TO_DB_GRADE["served"],
            note="opened_discover_today=no",
            served_card={"pair": pair},
            missing_reason="card_unavailable",
        )
    )
    maya_before = await admin.get_pair(maya_req, slate=SLATE_ID, pair=pair, surface="discover", secret=None, db=db)
    assert maya_before["already_picked"] is False

    # Maya saves with a stale/spoofed body.grader: server stores strictly under user:101.
    body_maya = admin.PairPickIn(
        slate_id=SLATE_ID,
        pair=pair,
        grader="Old Local Name",
        choice="left",
        opened_discover_today=False,
    )
    assert await admin.post_pair_pick(body_maya, maya_req, secret=None, db=db) == {"status": "ok"}
    assert [r.grader for r in db.rows] == ["Old Local Name", "user:101"]

    # Reopen for Maya -> already_picked=True; Devon -> still False.
    maya_after = await admin.get_pair(maya_req, slate=SLATE_ID, pair=pair, surface="discover", secret=None, db=db)
    devon_before = await admin.get_pair(devon_req, slate=SLATE_ID, pair=pair, surface="discover", secret=None, db=db)
    assert maya_after["already_picked"] is True
    assert devon_before["already_picked"] is False

    # GET /pair-picks returns current_grader for the authenticated caller.
    picks_maya = await admin.get_pair_picks(maya_req, slate_id=SLATE_ID, days=7, secret=None, db=db)
    assert picks_maya["current_grader"] == "user:101"

    # Devon sends empty grader and tries to spoof user:101 via header: server saves under user:202.
    body_devon = admin.PairPickIn(
        slate_id=SLATE_ID,
        pair=pair,
        grader="",
        choice="none",
        opened_discover_today=True,
    )
    assert await admin.post_pair_pick(body_devon, devon_req, secret=None, db=db) == {"status": "ok"}
    assert [r.grader for r in db.rows] == ["Old Local Name", "user:101", "user:202"]

    # Changed retry by Maya is refused with 409 "already picked"; original row stands.
    with pytest.raises(HTTPException) as exc:
        await admin.post_pair_pick(
            admin.PairPickIn(slate_id=SLATE_ID, pair=pair, grader="", choice="right", opened_discover_today=True),
            maya_req,
            secret=None,
            db=db,
        )
    assert exc.value.status_code == 409
    assert exc.value.detail == "already picked"
    assert len(db.rows) == 3


async def test_account_mode_missing_user_id_raises_403(wired):
    db = MemoryPairDB()
    bad_req = _request(account_level="owner", account_uid=None)
    body = admin.PairPickIn(slate_id=SLATE_ID, pair="p3", grader="Maya", choice="left", opened_discover_today=False)
    with pytest.raises(HTTPException) as exc:
        await admin.post_pair_pick(body, bad_req, secret=None, db=db)
    assert exc.value.status_code == 403
    assert db.rows == []


async def test_legacy_secret_mode_requires_name_and_preserves_it(wired):
    db = MemoryPairDB()
    req = _request()
    with pytest.raises(HTTPException) as exc:
        await admin.post_pair_pick(
            admin.PairPickIn(slate_id=SLATE_ID, pair="p3", grader="   ", choice="left", opened_discover_today=False),
            req,
            secret=None,
            db=db,
        )
    assert exc.value.status_code == 422
    assert db.rows == []

    assert await admin.post_pair_pick(
        admin.PairPickIn(slate_id=SLATE_ID, pair="p3", grader="Maya", choice="right", opened_discover_today=False),
        req,
        secret=None,
        db=db,
    ) == {"status": "ok"}
    assert [r.grader for r in db.rows] == ["Maya"]
    picks = await admin.get_pair_picks(req, slate_id=SLATE_ID, days=7, secret=None, db=db)
    assert picks["current_grader"] is None

    # GET /pair with X-Grader-Name reports already_picked accurately for legacy caller.
    maya_deck = await admin.get_pair(
        _request(header_grader="Maya"), slate=SLATE_ID, pair="p3", surface="discover", secret=None, db=db
    )
    devon_deck = await admin.get_pair(
        _request(header_grader="Devon"), slate=SLATE_ID, pair="p3", surface="discover", secret=None, db=db
    )
    assert maya_deck["already_picked"] is True
    assert devon_deck["already_picked"] is False


async def test_both_orientations_and_tie_map_correctly_in_account_mode(wired):
    db = MemoryPairDB()
    p_cand_left = _pair_name_for_left(True)
    p_served_left = _pair_name_for_left(False)
    req_a = _request(account_level="owner", account_uid=10)
    req_b = _request(account_level="owner", account_uid=20)
    req_c = _request(account_level="owner", account_uid=30)

    await admin.post_pair_pick(
        admin.PairPickIn(slate_id=SLATE_ID, pair=p_cand_left, grader="", choice="left", opened_discover_today=False),
        req_a,
        secret=None,
        db=db,
    )
    await admin.post_pair_pick(
        admin.PairPickIn(slate_id=SLATE_ID, pair=p_served_left, grader="", choice="left", opened_discover_today=False),
        req_b,
        secret=None,
        db=db,
    )
    await admin.post_pair_pick(
        admin.PairPickIn(slate_id=SLATE_ID, pair=p_cand_left, grader="", choice="none", opened_discover_today=True),
        req_c,
        secret=None,
        db=db,
    )

    by_grader = {r.grader: admin._DB_TO_PAIR_PICK[r.grade] for r in db.rows}
    assert by_grader == {"user:10": "candidate", "user:20": "served", "user:30": "none"}


async def test_snapshots_off_returns_distinct_409_with_zero_rows(wired, monkeypatch):
    monkeypatch.setenv(RANKING_SNAPSHOTS_ENV, "0")
    db = MemoryPairDB()
    req = _request(account_level="owner", account_uid=42)
    with pytest.raises(HTTPException) as exc:
        await admin.post_pair_pick(
            admin.PairPickIn(slate_id=SLATE_ID, pair="p3", grader="", choice="left", opened_discover_today=False),
            req,
            secret=None,
            db=db,
        )
    assert exc.value.status_code == 409
    assert exc.value.detail == "RANKING_SNAPSHOTS is off"
    assert db.rows == []


async def test_concurrent_same_account_saves_insert_exactly_one_row(wired):
    """Checker 7891190166 finding 3: two overlapping POSTs for one account serialize cleanly."""

    class YieldingMemoryPairDB(MemoryPairDB):
        async def execute(self, stmt):
            res = await super().execute(stmt)
            await asyncio.sleep(0.01)
            return res

    for second_choice in ("left", "right"):  # identical and conflicting
        db = YieldingMemoryPairDB()
        req = _request(account_level="owner", account_uid=77)
        body1 = admin.PairPickIn(slate_id=SLATE_ID, pair="p3", grader="", choice="left", opened_discover_today=False)
        body2 = admin.PairPickIn(slate_id=SLATE_ID, pair="p3", grader="", choice=second_choice, opened_discover_today=True)
        outcomes = await asyncio.gather(
            admin.post_pair_pick(body1, req, secret=None, db=db),
            admin.post_pair_pick(body2, req, secret=None, db=db),
            return_exceptions=True,
        )
        oks = [o for o in outcomes if o == {"status": "ok"}]
        conflicts = [o for o in outcomes if isinstance(o, HTTPException) and o.status_code == 409 and o.detail == "already picked"]
        assert len(oks) == 1
        assert len(conflicts) == 1
        assert len(db.rows) == 1

    # Different accounts concurrently still each save their own row.
    db_diff = YieldingMemoryPairDB()
    req_a = _request(account_level="owner", account_uid=78)
    req_b = _request(account_level="admin", account_uid=79)
    res_diff = await asyncio.gather(
        admin.post_pair_pick(
            admin.PairPickIn(slate_id=SLATE_ID, pair="p3", grader="", choice="left", opened_discover_today=False),
            req_a,
            secret=None,
            db=db_diff,
        ),
        admin.post_pair_pick(
            admin.PairPickIn(slate_id=SLATE_ID, pair="p3", grader="", choice="right", opened_discover_today=False),
            req_b,
            secret=None,
            db=db_diff,
        ),
    )
    assert res_diff == [{"status": "ok"}, {"status": "ok"}]
    assert {r.grader for r in db_diff.rows} == {"user:78", "user:79"}

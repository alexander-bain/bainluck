"""Fictional, account-scoped inbox exercises."""

import hashlib
import json
import re
from unittest.mock import AsyncMock

import httpx
import pytest
from app.main import app
from app.models.models import FuturesMarket, RankingGrade
from app.routes import admin_ranking_eval as routes
from app.services import cu_label_inbox as inbox, guess_ideas as ideas
from app.utils import fun_label_batch as fun
from tests.test_daily_real_card_label_set_14562 import _install_auth_and_db, _setup_db

ROOT = "/api/admin/ranking/label"
SET = fun.IDEAS_PREFIX + "01"


def test_disjoint_identifiers_and_practice_boundary():
    groups = ideas.groups()
    assert len(groups) == 16 and all(len(rows) == 40 for rows in groups.values())
    old, pairs = fun.fun_manifest()
    previous = set(old).union(*pairs)
    previous.update(
        tuple(row[:2])
        for path in (fun.ROUND_TWO_MANIFEST, fun.BASELINE_MANIFEST)
        for row in json.loads(path.read_text())
    )
    deleted = set()
    ids = set()
    for bid, rows in groups.items():
        assert bid not in fun.FUN_BATCHES and not bid.startswith("label-fun-")
        for venue, key, mid in rows:
            assert type(mid) is int and mid > 0 and mid not in ids
            assert re.fullmatch("[a-zA-Z0-9_.:-]+", key)
            assert venue in {"kalshi", "polymarket", "odds_api"}
            assert (venue, key) not in previous
            previous.add((venue, key))
            ids.add(mid)
            k = fun.fun_item_key((venue, key))
            assert len(k) <= 120 and fun.fun_reserved(bid, k) == fun.fun_reserved(
                fun.FUN_SINGLES, k
            )
            deleted.add(fun.fun_reserved(bid, k))
    assert deleted == {True, False}


@pytest.fixture
def store(monkeypatch):
    db, owner, first, other = _setup_db()
    _install_auth_and_db(monkeypatch, db, {"o": owner, "f": first, "x": other})
    groups = {}
    for i in range(1, 5):
        rows = []
        for j in range(6):
            mid = 10 * i + j
            key = f"grove-{mid}"
            db.add(
                FuturesMarket(
                    id=mid,
                    source="kalshi",
                    external_id=key,
                    name=f"Will grove {mid} bloom?",
                    llm_sport_category="tech" if j else "sports",
                )
            )
            rows.append(("kalshi", key, mid))
        groups[fun.IDEAS_PREFIX + f"{i:02d}"] = rows
    groups[SET].extend([("kalshi", "wrong-key", 21), ("kalshi", "missing", 987)])
    db.add(
        FuturesMarket(
            id=90,
            source="kalshi",
            external_id="percent",
            name="At 30%?",
            llm_sport_category="tech",
        )
    )
    groups[SET].append(("kalshi", "percent", 90))
    db.commit()
    monkeypatch.setattr(ideas, "groups", lambda: groups)
    books = {}

    async def load(_, uid):
        return books.get(uid, (inbox.inbox.new_book(), None))

    async def save(_, uid, b, v, now, *, helper_only=False):
        assert helper_only and v == books.get(uid, (None, None))[1]
        books[uid] = (b, (v or 0) + 1)

    monkeypatch.setattr(inbox, "load", load)
    monkeypatch.setattr(inbox, "save", save)
    monkeypatch.setattr(
        routes.discover_round, "answered_between", AsyncMock(return_value=True)
    )
    routes._reset_label_l1_caches_for_tests()
    try:
        yield db, first, books
    finally:
        app.dependency_overrides.clear()
        routes._reset_label_l1_caches_for_tests()
        db.close()


def auth(token):
    return {"Authorization": "Bearer " + token}


@pytest.mark.asyncio
async def test_personal_assignment_and_refill(store, monkeypatch):
    db, first, books = store
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:

        async def waiting(token):
            res = await c.get(ROOT + "/batches?cu_inbox=1", headers=auth(token))
            assert res.status_code == 200
            return [
                r["batch_id"]
                for r in res.json()["batches"]
                if r["batch_id"].startswith(fun.IDEAS_PREFIX)
                and r["completed_count"] < r["total_items"]
            ]

        url = ROOT + "/batch/" + SET
        assert await waiting("o") == list(ideas.groups())[:2]
        assert await waiting("f") == []
        assert (await c.get(url, headers=auth("f"))).status_code == 404
        report = (await c.get(ROOT + "/progress", headers=auth("o"))).json()
        editor = report["helpers"][0]["guess_ideas"]
        assert not editor["active"]
        change = {**editor, "active": True}
        assert (
            await c.post(ROOT + "/guess-ideas", headers=auth("f"), json=change)
        ).status_code == 403
        assert (
            await c.post(ROOT + "/guess-ideas", headers=auth("o"), json=change)
        ).status_code == 200
        assert (
            await c.post(ROOT + "/guess-ideas", headers=auth("o"), json=change)
        ).status_code == 409
        assert await waiting("x") == []
        assert await waiting("f") == list(ideas.groups())[:2]
        assert (
            await c.get(ROOT + "/batch/" + fun.FUN_SINGLES, headers=auth("f"))
        ).status_code == 403
        rows = (await c.get(url, headers=auth("o"))).json()["items"]
        assert len(rows) == 6
        assert all(
            not r["card"]["probability_text"] and r["card"]["footer_note"] for r in rows
        )
        for r in rows:
            vote = dict(
                batch_id=SET,
                position=r["position"],
                item_key=r["item_key"],
                answer="keep",
            )
            assert (
                await c.post(ROOT + "/answers", headers=auth("o"), json=vote)
            ).status_code == 200
        assert await waiting("o") == list(ideas.groups())[1:3]
        assert len((await c.get(url, headers=auth("f"))).json()["items"]) == 6
        assert (
            await c.post(ROOT + "/answers", headers=auth("x"), json=vote)
        ).status_code == 404
        assert (
            await c.post(
                ROOT + "/answers", headers=auth("f"), json={**vote, "answer": "great"}
            )
        ).status_code == 200
        assert len((await c.get(url, headers=auth("f"))).json()["items"]) == 5
        saved = db.query(RankingGrade).filter_by(slate_id=SET).all()
        assert len(saved) == 7 and len({r.grader for r in saved}) == 2
        export = (
            await c.get(
                ROOT + "/answers-export", params={"batch_id": SET}, headers=auth("o")
            )
        ).json()["rows"]
        assert len(export) == sum(not fun.fun_reserved(SET, r.item_key) for r in saved)
        assert all(not fun.fun_reserved(SET, r["item_key"]) for r in export)
        assert (
            await c.get(ROOT + "/answers-export", headers=auth("f"))
        ).status_code == 403
        assert (await c.get(ROOT + "/progress", headers=auth("f"))).json()[
            "helpers"
        ] == []
        monkeypatch.setattr(
            routes, "_caller_allowed_categories", AsyncMock(return_value=["sports"])
        )
        limited = (await c.get(url, headers=auth("f"))).json()["items"]
        assert len(limited) == 1 and limited[0]["card"]["category"] == "sports"
        assert (
            await c.post(ROOT + "/answers", headers=auth("f"), json=vote)
        ).status_code == 422
        report = (await c.get(ROOT + "/progress", headers=auth("o"))).json()
        off = {**report["helpers"][0]["guess_ideas"], "active": False}
        assert (
            await c.post(ROOT + "/guess-ideas", headers=auth("o"), json=off)
        ).status_code == 200
        assert (await c.get(url, headers=auth("f"))).status_code == 404
        assert db.query(RankingGrade).filter_by(slate_id=SET).count() == 7


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["reader", "admin"])
async def test_former_labeler_keeps_history_without_assignment_control(store, role):
    db, first, books = store
    books[first.id] = ({**inbox.inbox.new_book(), "guess_ideas": True}, 1)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:
        key = fun.fun_item_key(ideas.groups()[SET][0][:2])
        vote = dict(batch_id=SET, position=1, item_key=key, answer="keep")
        assert (
            await c.post(ROOT + "/answers", headers=auth("f"), json=vote)
        ).status_code == 200

        async def roster():
            r = await c.get(ROOT + "/progress", headers=auth("o"))
            assert r.status_code == 200
            return r.json()["helpers"]

        former, current = await roster()
        editor = former.pop("guess_ideas")
        assert editor["active"]
        first.access_level = role
        db.commit()

        assert await roster() == [former, current]
        stale = {**editor, "active": False}
        assert (
            await c.post(ROOT + "/guess-ideas", headers=auth("o"), json=stale)
        ).status_code == 409
        assert await roster() == [former, current]
        assert db.query(RankingGrade).filter_by(slate_id=SET).count() == 1
        active = {**current["guess_ideas"], "active": True}
        assert (
            await c.post(ROOT + "/guess-ideas", headers=auth("o"), json=active)
        ).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["unassigned", "revoked", "admin"])
async def test_no_access_on_any_surface(store, case):
    db, first, books = store
    if case != "unassigned":
        books[first.id] = (
            {**inbox.inbox.new_book(), "guess_ideas": case == "admin"},
            5,
        )
    if case == "admin":
        # Even a once-active assignment must not follow a role change.
        first.access_level = "admin"
        db.commit()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers=auth("f"),
    ) as c:
        res = await c.get(ROOT + "/batches?cu_inbox=1")
        assert res.status_code == 200
        assert all(
            not r["batch_id"].startswith(fun.IDEAS_PREFIX)
            for r in res.json()["batches"]
        )
        assert all(
            not r["id"].startswith(fun.IDEAS_PREFIX) for r in res.json()["inbox_order"]
        )
        assert (await c.get(ROOT + "/batch/" + SET)).status_code == 404
        assert (
            await c.get(ROOT + "/summary", params={"batch_id": SET})
        ).status_code == 404
        key = fun.fun_item_key(ideas.groups()[SET][0][:2])
        vote = dict(batch_id=SET, position=1, item_key=key, answer="great")
        assert (await c.post(ROOT + "/answers", json=vote)).status_code == 404
        assert not db.query(RankingGrade).filter_by(slate_id=SET).count()


@pytest.mark.asyncio
async def test_summary_excludes_all_other_votes_even_on_shared_items(store):
    _, first, books = store
    books[first.id] = ({**inbox.inbox.new_book(), "guess_ideas": True}, 1)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:

        async def summary(token):
            r = await c.get(
                ROOT + "/summary",
                params={"batch_id": SET, "grader": "user:999"},
                headers=auth(token),
            )
            assert r.status_code == 200
            data = r.json()
            assert (
                data["other_labeler_count"]
                == data["peer_overlap_items"]
                == data["peer_matched_items"]
                == 0
            )
            assert data["peer_agreement_rate"] is None
            assert all(row["grader"] == data["grader"] for row in data["labelers"])
            return data

        key = fun.fun_item_key(ideas.groups()[SET][0][:2])
        vote = dict(batch_id=SET, position=1, item_key=key)
        for token, answer in (("o", "great"), ("f", "dull")):
            assert (await summary(token))["done_count"] == 0
            assert (
                await c.post(
                    ROOT + "/answers",
                    json={**vote, "answer": answer},
                    headers=auth(token),
                )
            ).status_code == 200
        for token in ("o", "f"):
            data = await summary(token)
            assert data["done_count"] == len(data["labelers"]) == 1
            assert (
                data["great_count"] == data["expert_labeler_count"] == int(token == "o")
            )
            # The existing Keep counter includes Great.
            assert data["keep_count"] == int(token == "o")
            assert (
                data["answer_counts"]["dull"]
                == data["helper_labeler_count"]
                == int(token == "f")
            )


def test_extra_sample_preserves_the_numbered_sets_and_their_order():
    original = json.loads(ideas.PATH.read_text())
    groups = ideas.groups()
    number = [f"{fun.IDEAS_PREFIX}{i:02d}" for i in range(1, 16)]
    assert list(groups) == number[:5] + [ideas.EXTRA] + number[5:]
    assert [list(map(list, groups[k])) for k in number] == original
    assert all(
        not fun.fun_reserved(ideas.EXTRA, fun.fun_item_key(i[:2]))
        for i in groups[ideas.EXTRA]
    )
    options = [
        dict(batch_id=k, completed_count=(40 if k in number[:5] else 0), total_items=40)
        for k in groups
    ]
    assert [
        o["batch_id"] for o in ideas.window(options) if not o["completed_count"]
    ] == [ideas.EXTRA, number[5]]


@pytest.mark.asyncio
async def test_extra_uses_same_access_and_requires_every_identity(store, monkeypatch):
    from hashlib import sha256

    db, first, books = store
    rows = list(ideas.groups()[SET][:6])
    monkeypatch.setattr(ideas, "groups", lambda: {ideas.EXTRA: tuple(rows)})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:
        url = ROOT + "/batch/" + ideas.EXTRA
        assert (await c.get(url, headers=auth("f"))).status_code == 404
        assigned = (await c.get(url, headers=auth("o"))).json()
        assert (
            len(assigned["items"]) == 6
            and assigned["title"] == "Would you play? · Extra set"
        )
        assert all(not r["card"]["probability_text"] for r in assigned["items"])
        books[first.id] = ({**inbox.inbox.new_book(), "guess_ideas": True}, 1)
        assert (await c.get(url, headers=auth("f"))).status_code == 200
        item = assigned["items"][0]
        vote = dict(
            batch_id=ideas.EXTRA,
            position=1,
            item_key=item["item_key"],
            answer="keep",
            displayed_title_sha256=sha256(
                item["card"]["title"].strip().encode("utf-8")
            ).hexdigest(),
        )
        assert (
            await c.post(ROOT + "/answers", headers=auth("o"), json=vote)
        ).status_code == 200
        assert len((await c.get(url, headers=auth("o"))).json()["items"]) == 5
        assert len((await c.get(url, headers=auth("f"))).json()["items"]) == 6
        # The entire draw must be visible. A category restriction can
        # never turn the experiment into a shorter, different sample.
        with monkeypatch.context() as restrictions:
            restrictions.setattr(
                routes, "_caller_allowed_categories", AsyncMock(return_value=["sports"])
            )
            assert (await c.get(url, headers=auth("f"))).status_code == 404
            visible = (
                await c.get(ROOT + "/batches?cu_inbox=1", headers=auth("f"))
            ).json()
            assert all(r["batch_id"] != ideas.EXTRA for r in visible["batches"])
            assert all(r["id"] != ideas.EXTRA for r in visible["inbox_order"])
            denied = await c.post(ROOT + "/answers", headers=auth("f"), json=vote)
            assert denied.status_code == 404
        assert len((await c.get(url, headers=auth("f"))).json()["items"]) == 6
        db.get(FuturesMarket, 15).external_id = "changed-source"
        db.commit()
        assert (await c.get(url, headers=auth("o"))).status_code == 404
        assert db.query(RankingGrade).filter_by(slate_id=ideas.EXTRA).count() == 1


def test_comparison_then_ideas_precede_earlier_sets():
    from app.utils.label_inbox_order import PAIR, FUN_CHOICE, inbox_list

    batches = [
        dict(batch_id=k, total_items=2, completed_count=0)
        for k in (PAIR, SET, FUN_CHOICE)
    ]
    opts = inbox_list(batches, "owner")["inbox_order"]
    assert [r["id"] for r in opts] == [FUN_CHOICE, SET, PAIR]
    assert opts[0]["start_here"]


@pytest.mark.asyncio
@pytest.mark.parametrize("batch", [SET, fun.FUN_BASELINE])
async def test_practice_export_checks_saved_wording_without_exposing_the_card(
    store, batch, monkeypatch, tmp_path
):
    db, _, _ = store
    if batch == fun.FUN_BASELINE:
        manifest = tmp_path / "picks.json"
        manifest.write_text(json.dumps(ideas.groups()[SET][:6]))
        monkeypatch.setattr(fun, "BASELINE_MANIFEST", manifest)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:

        async def exported():
            r = await c.get(
                ROOT + "/answers-export", params={"batch_id": batch}, headers=auth("o")
            )
            assert r.status_code == 200
            return r.json()["rows"]

        rows = (await c.get(ROOT + "/batch/" + batch, headers=auth("o"))).json()[
            "items"
        ]
        expected = {}
        for row in rows:
            key = row["item_key"]
            body = dict(
                batch_id=batch, item_key=key, position=row["position"], answer="keep"
            )
            assert (
                await c.post(ROOT + "/answers", headers=auth("o"), json=body)
            ).status_code == 200
            if not fun.fun_reserved(batch, key):
                expected[key] = hashlib.sha256(
                    row["card"]["title"].encode()
                ).hexdigest()
        assert 0 < len(expected) < len(rows)
        for mid in range(10, 16):
            db.get(FuturesMarket, mid).name = "Changed after the draw"
        db.commit()
        votes = await exported()
        assert {v["item_key"]: v["saved_title_sha256"] for v in votes} == expected
        assert "grove " not in json.dumps(votes) and "Changed after" not in json.dumps(
            votes
        )
        general = (await c.get(ROOT + "/answers-export", headers=auth("o"))).json()[
            "rows"
        ]
        assert {v["item_key"] for v in general} == set(expected)
        assert all("saved_title_sha256" not in v for v in general)
        grade = (
            db.query(RankingGrade)
            .filter_by(slate_id=batch, item_key=votes[0]["item_key"])
            .one()
        )
        snapshot = grade.served_card_json
        for change in [
            {"snapshot": "missing"},
            {"snapshot": "rebuilt_at_answer"},
            {"item_key": "not-the-same"},
            {"position": 0},
            {"kind": "compare_pair"},
            {"card": None},
            {"card": {"title": " "}},
        ]:
            grade.served_card_json = {**snapshot, **change}
            db.commit()
            again = await exported()
            assert len(again) == len(expected)
            assert (
                next(v for v in again if v["item_key"] == grade.item_key)[
                    "saved_title_sha256"
                ]
                is None
            )

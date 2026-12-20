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
    assert len(groups) == 15 and all(len(rows) == 40 for rows in groups.values())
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
            res = await c.get(ROOT + "/batches?cu_inbox=1&ideas_wording_digest=1", headers=auth(token))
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
                displayed_title_sha256=ideas.title_sha256(r["card"]["title"]),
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
        item0 = (await c.get(ROOT + "/batch/" + SET, headers=auth("f"))).json()["items"][0]
        vote = dict(
            batch_id=SET,
            position=1,
            item_key=item0["item_key"],
            displayed_title_sha256=ideas.title_sha256(item0["card"]["title"]),
            answer="keep",
        )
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
        key = (await c.get(ROOT + "/batch/" + SET, headers=auth("o"))).json()["items"][0]["item_key"]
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

        item0 = (await c.get(ROOT + "/batch/" + SET, headers=auth("o"))).json()["items"][0]
        vote = dict(
            batch_id=SET,
            position=1,
            item_key=item0["item_key"],
            displayed_title_sha256=ideas.title_sha256(item0["card"]["title"]),
        )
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
            if batch.startswith(fun.IDEAS_PREFIX):
                body["displayed_title_sha256"] = ideas.title_sha256(row["card"]["title"])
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


def _setup_40_card_set(db, monkeypatch, titles: list[str], *, batch_id: str | None = None):
    target_set = batch_id or (fun.IDEAS_PREFIX + "99")
    rows = []
    for idx, title in enumerate(titles, 1):
        mid = 9000 + idx
        ext = f"paper-{idx}"
        db.add(
            FuturesMarket(
                id=mid,
                source="kalshi",
                external_id=ext,
                name=title,
                llm_sport_category="weather",
            )
        )
        rows.append(("kalshi", ext, mid))
    db.commit()
    monkeypatch.setattr(ideas, "groups", lambda: {target_set: rows})
    return target_set, rows


@pytest.mark.asyncio
async def test_stale_title_edit_between_open_and_submit_refused_and_export_matches_displayed(
    store, monkeypatch
):
    """Call 475 Option 2: canonical keys accepted 40/40 by both readers; missing/stale -> 409."""
    from app.utils.fun_choices import practice_key
    from app.utils import fun_rank

    db, first, books = store
    books[first.id] = ({**inbox.inbox.new_book(), "guess_ideas": True}, 1)

    # Pick 40 eligible invented keys that pass both practice_key and fun_rank.practice
    target_set = fun.IDEAS_PREFIX + "99"
    rows = []
    idx = 1
    while len(rows) < 40:
        ext = f"elig-{idx}"
        key = fun.fun_item_key(("kalshi", ext))
        if practice_key(key) and fun_rank.practice(key) and not fun.fun_reserved(target_set, key):
            mid = 9000 + len(rows) + 1
            db.add(
                FuturesMarket(
                    id=mid,
                    source="kalshi",
                    external_id=ext,
                    name=f"Will it snow at Paperport {len(rows) + 1}?",
                    llm_sport_category="weather",
                )
            )
            rows.append(("kalshi", ext, mid))
        idx += 1
    db.commit()
    monkeypatch.setattr(ideas, "groups", lambda: {target_set: rows})
    expected_canonical = [fun.fun_item_key(row[:2]) for row in rows]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:
        r_get = await c.get(ROOT + "/batch/" + target_set, headers=auth("o"))
        assert r_get.status_code == 200
        displayed = r_get.json()["items"]
        assert len(displayed) == 40
        assert [it["item_key"] for it in displayed] == expected_canonical
        assert all(practice_key(it["item_key"]) and fun_rank.practice(it["item_key"]) for it in displayed)

        # Missing displayed_title_sha256 is refused with 409 and 0 writes
        r_missing = await c.post(
            ROOT + "/answers",
            headers=auth("o"),
            json={
                "batch_id": target_set,
                "position": displayed[0]["position"],
                "item_key": displayed[0]["item_key"],
                "answer": "keep",
            },
        )
        assert r_missing.status_code == 409
        assert db.query(RankingGrade).filter_by(slate_id=target_set).count() == 0

        # Rewrite all 20 even-position titles in DB without reopening
        replacement_titles: dict[int, str] = {}
        for idx in range(1, 40, 2):
            mid = rows[idx][2]
            new_title = f"Will it rain at Paperport {idx + 1} rewritten?"
            db.get(FuturesMarket, mid).name = new_title
            replacement_titles[idx + 1] = new_title
        db.commit()

        displayed_sha_by_key: dict[str, str] = {}
        replacement_shas = {
            ideas.title_sha256(t) for t in replacement_titles.values()
        }
        for idx, it in enumerate(displayed):
            answer = "great" if (idx // 2) % 2 == 0 else "keep"
            sha = ideas.title_sha256(it["card"]["title"])
            r_post = await c.post(
                ROOT + "/answers",
                headers=auth("o"),
                json={
                    "batch_id": target_set,
                    "position": it["position"],
                    "item_key": it["item_key"],
                    "displayed_title_sha256": sha,
                    "answer": answer,
                },
            )
            if it["position"] in replacement_titles:
                assert r_post.status_code == 409
            else:
                assert r_post.status_code == 200
                displayed_sha_by_key[it["item_key"]] = sha

        assert db.query(RankingGrade).filter_by(slate_id=target_set).count() == 20

        # Reopen and save the remaining 20 with their updated displayed titles
        reopened = (await c.get(ROOT + "/batch/" + target_set, headers=auth("o"))).json()["items"]
        assert len(reopened) == 20
        for it in reopened:
            sha = ideas.title_sha256(it["card"]["title"])
            assert (
                await c.post(
                    ROOT + "/answers",
                    headers=auth("o"),
                    json={
                        "batch_id": target_set,
                        "position": it["position"],
                        "item_key": it["item_key"],
                        "displayed_title_sha256": sha,
                        "answer": "keep",
                    },
                )
            ).status_code == 200
            displayed_sha_by_key[it["item_key"]] = sha

        # Export has all 40 canonical keys and BOTH readers accept 40/40
        export_rows = (
            await c.get(
                ROOT + "/answers-export",
                params={"batch_id": target_set},
                headers=auth("o"),
            )
        ).json()["rows"]
        assert len(export_rows) == 40
        assert sum(practice_key(r["item_key"]) for r in export_rows) == 40
        assert sum(fun_rank.practice(r["item_key"]) for r in export_rows) == 40
        for row in export_rows:
            assert row["saved_title_sha256"] == displayed_sha_by_key[row["item_key"]]
        # None of the 20 stale-blocked even items matched the pre-edit title sha
        assert sum(r["saved_title_sha256"] in replacement_shas for r in export_rows) == 20

        # Second grader (first) saves its own isolated answers on all 40 cards (26 great, 14 keep)
        first_items = (await c.get(ROOT + "/batch/" + target_set, headers=auth("f"))).json()["items"]
        assert len(first_items) == 40
        for idx, it in enumerate(first_items):
            ans = "great" if idx < 26 else "keep"
            assert (
                await c.post(
                    ROOT + "/answers",
                    headers=auth("f"),
                    json={
                        "batch_id": target_set,
                        "position": it["position"],
                        "item_key": it["item_key"],
                        "displayed_title_sha256": ideas.title_sha256(it["card"]["title"]),
                        "answer": ans,
                    },
                )
            ).status_code == 200

        o_sum = (await c.get(ROOT + "/summary", params={"batch_id": target_set}, headers=auth("o"))).json()["ideas_summary"]
        f_sum = (await c.get(ROOT + "/summary", params={"batch_id": target_set}, headers=auth("f"))).json()["ideas_summary"]
        assert o_sum["counts"] == {"great": 10, "plain_keep": 30, "fix": 0, "dull": 0, "drop": 0}
        assert f_sum["counts"] == {"great": 26, "plain_keep": 14, "fix": 0, "dull": 0, "drop": 0}

        # Editing the 40 saved titles AFTER save leaves exported hashes unchanged
        for _, _, mid in rows:
            db.get(FuturesMarket, mid).name = f"Edited post-save {mid}"
        db.commit()
        export_after = (
            await c.get(
                ROOT + "/answers-export",
                params={"batch_id": target_set},
                headers=auth("o"),
            )
        ).json()["rows"]
        owner_after = [r for r in export_after if r["grader"] == "user:1"]
        assert {r["item_key"]: r["saved_title_sha256"] for r in owner_after} == displayed_sha_by_key


@pytest.mark.asyncio
@pytest.mark.parametrize("dup_count", [2, 3, 4, 5])
async def test_repeated_titles_preserve_full_40_order_on_load_and_partial_resume(
    store, monkeypatch, dup_count: int
):
    """Checker 7874110383 / Coordinator 7874639393: 2/3/4/5 identical titles keep exact 1..40 order."""
    db, _, _ = store
    titles = [
        "Will it snow at Paperport 0?" if i < dup_count else f"Will it snow at Paperport {i}?"
        for i in range(40)
    ]
    target_set, rows = _setup_40_card_set(db, monkeypatch, titles)
    expected_keys = [fun.fun_item_key(row[:2]) for row in rows]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:
        r_init = await c.get(ROOT + "/batch/" + target_set, headers=auth("o"))
        assert r_init.status_code == 200
        init_body = r_init.json()
        assert init_body["total_items"] == 40
        assert init_body["already_completed"] == 0
        items = init_body["items"]
        assert len(items) == 40
        assert [it["item_key"] for it in items] == expected_keys
        assert [it["position"] for it in items] == list(range(1, 41))

        for it in items[:7]:
            assert (
                await c.post(
                    ROOT + "/answers",
                    headers=auth("o"),
                    json={
                        "batch_id": target_set,
                        "position": it["position"],
                        "item_key": it["item_key"],
                        "displayed_title_sha256": ideas.title_sha256(it["card"]["title"]),
                        "answer": "keep",
                    },
                )
            ).status_code == 200

        r_resume = await c.get(ROOT + "/batch/" + target_set, headers=auth("o"))
        assert r_resume.status_code == 200
        resume_body = r_resume.json()
        assert resume_body["total_items"] == 40
        assert resume_body["already_completed"] == 7
        resume_items = resume_body["items"]
        assert len(resume_items) == 33
        assert [it["item_key"] for it in resume_items] == expected_keys[7:]
        assert [it["position"] for it in resume_items] == list(range(8, 41))


@pytest.mark.asyncio
async def test_prior_legacy_answers_preserved_and_two_accounts_report_great_apart_from_plain_keep(
    store,
):
    from datetime import datetime, timezone
    from app.utils.ranking_grade_card import build_ranking_grade
    from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE, encode_label_grade

    db, first, books = store
    books[first.id] = ({**inbox.inbox.new_book(), "guess_ideas": True}, 1)

    # Pre-insert a legacy RankingGrade row for owner on item 1 of SET
    legacy_ident = ideas.groups()[SET][0]
    legacy_key = fun.fun_item_key(legacy_ident[:2])
    legacy_title = db.get(FuturesMarket, legacy_ident[2]).name
    legacy_expected_sha = ideas.title_sha256(legacy_title)
    owner_grader = "user:1"
    db.add(
        build_ranking_grade(
            slate_id=SET,
            surface=SURFACE_LABEL_TRIAGE,
            grader=owner_grader,
            expert=True,
            position=1,
            item_key=legacy_key,
            grade=encode_label_grade(SURFACE_LABEL_TRIAGE, "keep"),
            served_card={
                "item_key": legacy_key,
                "position": 1,
                "kind": "keep_fix_drop",
                "card": {"title": legacy_title},
            },
            graded_at=datetime(2025, 3, 10, 12, 0, tzinfo=timezone.utc),
        )
    )
    db.commit()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:
        r_list = await c.get(ROOT + "/batches?cu_inbox=1&ideas_wording_digest=1", headers=auth("o"))
        assert r_list.status_code == 200
        set_row = next(b for b in r_list.json()["batches"] if b["batch_id"] == SET)
        assert set_row["completed_count"] == 1
        assert set_row["total_items"] == 6

        r_owner_batch = await c.get(ROOT + "/batch/" + SET, headers=auth("o"))
        assert r_owner_batch.status_code == 200
        owner_body = r_owner_batch.json()
        assert owner_body["already_completed"] == 1
        assert len(owner_body["items"]) == 5

        r_first_batch = await c.get(ROOT + "/batch/" + SET, headers=auth("f"))
        assert r_first_batch.status_code == 200
        first_items = r_first_batch.json()["items"]
        assert len(first_items) == 6

        export_rows = (
            await c.get(ROOT + "/answers-export", params={"batch_id": SET}, headers=auth("o"))
        ).json()["rows"]
        if not fun.fun_reserved(SET, legacy_key):
            legacy_export = next(r for r in export_rows if r["item_key"] == legacy_key)
            assert legacy_export["saved_title_sha256"] == legacy_expected_sha

        for it, ans in zip(owner_body["items"][:2], ("great", "dull")):
            assert (
                await c.post(
                    ROOT + "/answers",
                    headers=auth("o"),
                    json={
                        "batch_id": SET,
                        "position": it["position"],
                        "item_key": it["item_key"],
                        "displayed_title_sha256": ideas.title_sha256(it["card"]["title"]),
                        "answer": ans,
                    },
                )
            ).status_code == 200
        for it, ans in zip(first_items[:3], ("keep", "keep", "great")):
            assert (
                await c.post(
                    ROOT + "/answers",
                    headers=auth("f"),
                    json={
                        "batch_id": SET,
                        "position": it["position"],
                        "item_key": it["item_key"],
                        "displayed_title_sha256": ideas.title_sha256(it["card"]["title"]),
                        "answer": ans,
                    },
                )
            ).status_code == 200

        r_owner_sum = await c.get(ROOT + "/summary", params={"batch_id": SET}, headers=auth("o"))
        r_first_sum = await c.get(ROOT + "/summary", params={"batch_id": SET}, headers=auth("f"))
        assert r_owner_sum.status_code == 200
        assert r_first_sum.status_code == 200
        owner_is = r_owner_sum.json()["ideas_summary"]
        first_is = r_first_sum.json()["ideas_summary"]
        assert owner_is["counts"] == {"great": 1, "plain_keep": 1, "fix": 0, "dull": 1, "drop": 0}
        assert owner_is["answered_items"] == 3
        assert first_is["counts"] == {"great": 1, "plain_keep": 2, "fix": 0, "dull": 0, "drop": 0}
        assert first_is["answered_items"] == 3


def _window_rows(
    *,
    completed: set[str] = frozenset(),
    partial: dict[str, int] | None = None,
    extra: tuple[int, int] | None = (0, 40),
    include_archive_closed: bool = False,
) -> list[dict]:
    partial = partial or {}
    ids = [f"{fun.IDEAS_PREFIX}{i:02d}" for i in range(1, 6)]
    if extra is not None:
        ids.append(ideas.EXTRA_BATCH_ID)
    ids.extend(f"{fun.IDEAS_PREFIX}{i:02d}" for i in range(6, 16 if include_archive_closed else 11))
    rows = []
    for bid in ids:
        if bid == ideas.EXTRA_BATCH_ID and extra is not None:
            done, total = extra
        elif bid in completed:
            done, total = 40, 40
        else:
            done, total = partial.get(bid, 0), 40
        rows.append({"batch_id": bid, "completed_count": done, "total_items": total})
    return rows


def test_window_gives_extra_slot_when_zero_older_complete():
    rows = _window_rows()
    vis = [r["batch_id"] for r in ideas.window(rows, owner=True)]
    assert vis == [f"{fun.IDEAS_PREFIX}01", ideas.EXTRA_BATCH_ID]


def test_window_gives_extra_slot_when_five_older_complete():
    completed = {f"{fun.IDEAS_PREFIX}{i:02d}" for i in range(1, 6)}
    rows = _window_rows(completed=completed)
    vis = [r["batch_id"] for r in ideas.window(rows, owner=True)]
    assert vis == [
        *(f"{fun.IDEAS_PREFIX}{i:02d}" for i in range(1, 6)),
        ideas.EXTRA_BATCH_ID,
        f"{fun.IDEAS_PREFIX}06",
    ]


def test_window_preserves_one_in_progress_older_set_alongside_extra():
    in_prog = f"{fun.IDEAS_PREFIX}03"
    rows = _window_rows(partial={in_prog: 1})
    vis = [r["batch_id"] for r in ideas.window(rows, owner=True)]
    assert vis == [in_prog, ideas.EXTRA_BATCH_ID]


def test_window_preserves_two_in_progress_older_sets_without_evicting():
    p1, p2 = f"{fun.IDEAS_PREFIX}01", f"{fun.IDEAS_PREFIX}02"
    rows = _window_rows(partial={p1: 2, p2: 3})
    vis = [r["batch_id"] for r in ideas.window(rows, owner=True)]
    assert vis == [p1, p2]


def test_window_keeps_paused_extra_visible_on_resume():
    rows = _window_rows(extra=(1, 40))
    vis = [r["batch_id"] for r in ideas.window(rows, owner=True)]
    assert vis == [f"{fun.IDEAS_PREFIX}01", ideas.EXTRA_BATCH_ID]


@pytest.mark.parametrize("extra", [None, (0, 0), (40, 40)])
def test_window_normal_when_extra_absent_empty_or_complete(extra):
    rows = _window_rows(extra=extra)
    vis = [r["batch_id"] for r in ideas.window(rows, owner=True)]
    if extra == (40, 40):
        assert vis == [
            f"{fun.IDEAS_PREFIX}01",
            f"{fun.IDEAS_PREFIX}02",
            ideas.EXTRA_BATCH_ID,
        ]
    else:
        assert vis == [f"{fun.IDEAS_PREFIX}01", f"{fun.IDEAS_PREFIX}02"]


def test_window_still_filters_archive_closed_for_owner():
    closed = f"{fun.IDEAS_PREFIX}11"
    rows = _window_rows(partial={closed: 5}, include_archive_closed=True)
    vis_owner = [r["batch_id"] for r in ideas.window(rows, owner=True)]
    assert closed not in vis_owner
    assert ideas.EXTRA_BATCH_ID in vis_owner
    vis_other = [r["batch_id"] for r in ideas.window(rows, owner=False)]
    assert vis_other == [ideas.EXTRA_BATCH_ID, closed]


@pytest.mark.parametrize("extra", [None, (0, 0), (40, 40)])
def test_window_preserves_legacy_order_for_partial_later_set_without_extra_waiting(extra):
    # Sets 01 and 02 untouched, Set 03 partly answered -> must stay [01, 02] (plus extra if complete).
    later = f"{fun.IDEAS_PREFIX}03"
    rows = _window_rows(partial={later: 1}, extra=extra)
    vis = [r["batch_id"] for r in ideas.window(rows, owner=True)]
    expected = [f"{fun.IDEAS_PREFIX}01", f"{fun.IDEAS_PREFIX}02"]
    if extra == (40, 40):
        expected.append(ideas.EXTRA_BATCH_ID)
    assert vis == expected


@pytest.mark.parametrize("extra", [None, (0, 0), (40, 40)])
def test_window_matches_legacy_first_two_across_all_243_patterns_without_extra_waiting(extra):
    import itertools

    for counts in itertools.product((0, 1, 40), repeat=5):
        rows = [
            {
                "batch_id": f"{fun.IDEAS_PREFIX}{i:02d}",
                "completed_count": c,
                "total_items": 40,
            }
            for i, c in enumerate(counts, 1)
        ]
        if extra is not None:
            rows.append(
                {
                    "batch_id": ideas.EXTRA_BATCH_ID,
                    "completed_count": extra[0],
                    "total_items": extra[1],
                }
            )
        legacy_incomplete = [
            r["batch_id"]
            for r in rows
            if r["total_items"] and r["completed_count"] < r["total_items"]
        ][:2]
        got_incomplete = [
            r["batch_id"]
            for r in ideas.window(rows, owner=True)
            if r["completed_count"] < r["total_items"]
        ]
        assert got_incomplete == legacy_incomplete, (
            f"extra={extra} counts={counts}: got {got_incomplete}, expected {legacy_incomplete}"
        )


@pytest.mark.asyncio
async def test_lost_reply_retry_idempotent_same_answer_and_409_conflicting_answer(store):
    db, first, books = store
    books[first.id] = ({**inbox.inbox.new_book(), "guess_ideas": True}, 1)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:
        detail = (await c.get(ROOT + "/batch/" + SET, headers=auth("f"))).json()
        item0 = detail["items"][0]
        assert detail["counted_answers"] == {}
        vote = dict(
            batch_id=SET,
            position=item0["position"],
            item_key=item0["item_key"],
            displayed_title_sha256=ideas.title_sha256(item0["card"]["title"]),
            answer="great",
        )
        r1 = await c.post(ROOT + "/answers", headers=auth("f"), json=vote)
        assert r1.status_code == 200
        assert r1.json()["answer"] == "great"

        # Same-answer retry is idempotent 200 with no duplicate row.
        r_same = await c.post(ROOT + "/answers", headers=auth("f"), json=vote)
        assert r_same.status_code == 200
        assert r_same.json()["answer"] == "great"

        # Conflicting retry returns 409 naming what counted and writes no duplicate row.
        r_conflict = await c.post(
            ROOT + "/answers", headers=auth("f"), json={**vote, "answer": "keep"}
        )
        assert r_conflict.status_code == 409
        assert "Already saved as great." in r_conflict.json()["detail"]

        saved = db.query(RankingGrade).filter_by(slate_id=SET, item_key=item0["item_key"]).all()
        assert len(saved) == 1

        # Owner (separate account) is unaffected and sees empty counted_answers.
        owner_det = (await c.get(ROOT + "/batch/" + SET, headers=auth("o"))).json()
        assert owner_det["counted_answers"] == {}
        r_owner = await c.post(
            ROOT + "/answers", headers=auth("o"), json={**vote, "answer": "keep"}
        )
        assert r_owner.status_code == 200
        assert r_owner.json()["answer"] == "keep"


@pytest.mark.asyncio
@pytest.mark.parametrize("tied_timestamps", [False, True])
async def test_seeded_two_row_history_preserves_rows_and_uses_first_valid_everywhere(
    store, tied_timestamps
):
    from datetime import datetime, timedelta, timezone

    db, first, books = store
    books[first.id] = ({**inbox.inbox.new_book(), "guess_ideas": True}, 1)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:
        detail = (await c.get(ROOT + "/batch/" + SET, headers=auth("f"))).json()
        item0 = detail["items"][0]
        t0 = datetime(2025, 1, 15, 12, 0, 0, tzinfo=timezone.utc)
        t1 = t0 if tied_timestamps else t0 + timedelta(seconds=1)
        g1 = routes.build_ranking_grade(
            slate_id=SET,
            surface=ideas.SURFACE_LABEL_TRIAGE,
            grader=f"user:{first.id}",
            expert=False,
            position=item0["position"],
            item_key=item0["item_key"],
            grade=routes.encode_label_grade(ideas.SURFACE_LABEL_TRIAGE, "great"),
            note=None,
            served_card=item0,
        )
        g1.graded_at = t0
        g2 = routes.build_ranking_grade(
            slate_id=SET,
            surface=ideas.SURFACE_LABEL_TRIAGE,
            grader=f"user:{first.id}",
            expert=False,
            position=item0["position"],
            item_key=item0["item_key"],
            grade=routes.encode_label_grade(ideas.SURFACE_LABEL_TRIAGE, "keep"),
            note=None,
            served_card=item0,
        )
        g2.graded_at = t1
        db.add(g1)
        db.flush()
        db.add(g2)
        db.commit()

        # Both historical rows stay preserved in DB.
        assert (
            db.query(RankingGrade)
            .filter_by(slate_id=SET, grader=f"user:{first.id}", item_key=item0["item_key"])
            .count()
            == 2
        )

        # GET /batch/{id} reports first-valid counted_answers.
        det_after = (await c.get(ROOT + "/batch/" + SET, headers=auth("f"))).json()
        assert det_after["counted_answers"][item0["item_key"]] == "great"

        # GET /summary reports first-valid across top-level and ideas_summary.
        summ = (
            await c.get(
                ROOT + "/summary", params={"batch_id": SET}, headers=auth("f")
            )
        ).json()
        assert summ["done_count"] == 1
        assert summ["great_count"] == 1
        assert summ["keep_count"] == 1
        assert summ["ideas_summary"]["answered_items"] == 1
        assert summ["ideas_summary"]["counts"]["great"] == 1
        assert summ["ideas_summary"]["counts"]["plain_keep"] == 0


@pytest.mark.asyncio
async def test_pre_save_409_wording_refusal_inserts_zero_rows_and_allows_retry(store):
    db, first, books = store
    books[first.id] = ({**inbox.inbox.new_book(), "guess_ideas": True}, 1)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:
        detail = (await c.get(ROOT + "/batch/" + SET, headers=auth("f"))).json()
        item0 = detail["items"][0]
        stale_vote = dict(
            batch_id=SET,
            position=item0["position"],
            item_key=item0["item_key"],
            displayed_title_sha256="0" * 64,
            answer="keep",
        )
        r_409 = await c.post(ROOT + "/answers", headers=auth("f"), json=stale_vote)
        assert r_409.status_code == 409
        assert "changed" in r_409.json()["detail"].lower()
        assert db.query(RankingGrade).filter_by(slate_id=SET).count() == 0

        det_after = (await c.get(ROOT + "/batch/" + SET, headers=auth("f"))).json()
        assert det_after["counted_answers"] == {}
        ok_vote = {
            **stale_vote,
            "displayed_title_sha256": ideas.title_sha256(item0["card"]["title"]),
        }
        assert (
            await c.post(ROOT + "/answers", headers=auth("f"), json=ok_vote)
        ).status_code == 200
        assert db.query(RankingGrade).filter_by(slate_id=SET).count() == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "first_ans,second_ans",
    [("great", "great"), ("keep", "keep"), ("great", "keep"), ("keep", "great")],
)
async def test_overlapping_ideas_post_retains_single_winner_on_file_sqlite(
    tmp_path, monkeypatch, first_ans, second_ans
):
    """Two concurrent POSTs after empty reads must leave exactly one stored row."""
    import asyncio
    from sqlalchemy import create_engine, event, select
    from sqlalchemy.orm import sessionmaker
    from app.services.database import get_db, get_db_rw

    db_path = tmp_path / "ideas_race.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 5},
    )

    @event.listens_for(engine, "connect")
    def _wal(conn, _rec):
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()

    RankingGrade.__table__.create(engine)
    factory = sessionmaker(engine, expire_on_commit=False)

    entered_a = asyncio.Event()
    b_read_zero = asyncio.Event()
    a_committed = asyncio.Event()
    empty_reads = 0

    class _RaceSessionAdapter:
        def __init__(self, s, req_tag: str):
            self._s = s
            self._req_tag = req_tag

        def get_bind(self):
            return self._s.get_bind()

        async def execute(self, stmt, params=None):
            nonlocal empty_reads
            res = self._s.execute(stmt, params or {})
            text_sql = str(stmt)
            if "ranking_grades" in text_sql and "item_key" in text_sql and "ORDER BY" in text_sql:
                # Pause A right after its initial empty read; let B also read 0
                peek = list(res.scalars().all())
                if not peek and self._req_tag == "A" and empty_reads == 0:
                    empty_reads += 1
                    entered_a.set()
                    await b_read_zero.wait()
                elif not peek and self._req_tag == "B" and empty_reads == 1:
                    empty_reads += 1
                    b_read_zero.set()
                    await a_committed.wait()
                class _Res:
                    def scalars(self_inner):
                        return self_inner
                    def all(self_inner):
                        return peek
                return _Res()
            return res

        def add(self, obj):
            self._s.add(obj)

        async def flush(self):
            self._s.flush()

        async def commit(self):
            self._s.commit()
            if self._req_tag == "A":
                a_committed.set()

        async def rollback(self):
            self._s.rollback()

    tags = iter(["A", "B"])

    async def _override_db():
        tag = next(tags, "other")
        s = factory()
        try:
            yield _RaceSessionAdapter(s, tag)
        finally:
            s.close()

    prev_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    monkeypatch.setattr(routes, "_resolve_label_grader", lambda _req, _g=None: "user:901")
    monkeypatch.setattr(routes, "_check_admin_secret", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        "app.routes.admin_utils.account_access_level",
        lambda _req: "labeler",
    )

    async def _none(*_a, **_kw):
        return None

    async def _empty_set(*_a, **_kw):
        return set()

    async def _zero(*_a, **_kw):
        return 0

    async def _empty_dict(*_a, **_kw):
        return {}

    async def _spec_pair(*_a, **_kw):
        return spec, None

    monkeypatch.setattr(routes, "_caller_allowed_categories", _none)
    monkeypatch.setattr(routes, "_load_owner_kept_triage_cards", _empty_set)
    monkeypatch.setattr(routes, "_resolve_label_batch_spec", _spec_pair)
    monkeypatch.setattr(routes, "_compute_helper_daily_streak", _zero)
    monkeypatch.setattr(routes.cu_inbox_service, "ordinary_credit", _empty_dict)

    item_title = "Will the Harbor ferry arrive on time?"
    spec = {
        "batch_id": SET,
        "surface": ideas.SURFACE_LABEL_TRIAGE,
        "question_kind": "keep_fix_drop",
        "title": "Race ideas set",
        "short_label": "Race ideas",
        "intro": "",
        "instructions": [],
        "total_items": 1,
        "items": [
            {
                "item_key": "fun:kalshi:race-1",
                "position": 1,
                "kind": "keep_fix_drop",
                "prompt": "Would you want to guess the chance?",
                "card": {
                    "title": item_title,
                    "category": "weather",
                    "date_line": "",
                    "layout": "bare",
                    "preview_rows": [],
                    "what_to_check": [],
                    "footer_note": "",
                },
            }
        ],
    }
    monkeypatch.setattr(routes, "get_mixed_batch_items", lambda *_a, **_kw: list(spec["items"]))

    body_a = {
        "batch_id": SET,
        "item_key": "fun:kalshi:race-1",
        "position": 1,
        "answer": first_ans,
        "displayed_title_sha256": ideas.title_sha256(item_title),
    }
    body_b = {**body_a, "answer": second_ans}

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as c:
            task_a = asyncio.create_task(c.post(ROOT + "/answers", json=body_a))
            await asyncio.wait_for(entered_a.wait(), timeout=5)
            task_b = asyncio.create_task(c.post(ROOT + "/answers", json=body_b))
            res_a, res_b = await asyncio.wait_for(
                asyncio.gather(task_a, task_b), timeout=5
            )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prev_overrides)
        engine.dispose()

    statuses = sorted([res_a.status_code, res_b.status_code])
    if first_ans == second_ans:
        assert statuses == [200, 200], (res_a.status_code, res_a.text, res_b.status_code, res_b.text)
        assert res_a.json()["answer"] == first_ans
        assert res_b.json()["answer"] == first_ans
    else:
        assert statuses == [200, 409], (res_a.status_code, res_a.text, res_b.status_code, res_b.text)
        winner_res = res_a if res_a.status_code == 200 else res_b
        loser_res = res_b if res_a.status_code == 200 else res_a
        assert "Already saved as" in loser_res.json()["detail"]
        assert winner_res.json()["answer"] == first_ans

    verify_engine = create_engine(f"sqlite:///{db_path}")
    with sessionmaker(verify_engine)() as vs:
        rows = list(vs.execute(select(RankingGrade)).scalars().all())
    verify_engine.dispose()
    assert len(rows) == 1
    assert rows[0].grade == routes.encode_label_grade(ideas.SURFACE_LABEL_TRIAGE, first_ans)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "first_ans,retry_ans,saved_title_mode",
    [
        ("keep", "keep", "renamed"),
        ("great", "great", "renamed"),
        ("keep", "great", "renamed"),
        ("great", "keep", "renamed"),
        ("keep", "keep", "missing"),
    ],
)
async def test_interrupted_save_after_title_rename_refuses_retry(
    store, monkeypatch, first_ans, retry_ans, saved_title_mode
):
    """Coordinator 7880179010 / Checker 7880132687: saved wording must match on retry."""
    db, first, books = store
    books[first.id] = ({**inbox.inbox.new_book(), "guess_ideas": True}, 1)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:
        detail = (await c.get(ROOT + "/batch/" + SET, headers=auth("f"))).json()
        item0 = detail["items"][0]
        old_title = item0["card"]["title"]
        new_title = f"{old_title} (Updated)"

        r_first = await c.post(
            ROOT + "/answers",
            headers=auth("f"),
            json={
                "batch_id": SET,
                "position": item0["position"],
                "item_key": item0["item_key"],
                "displayed_title_sha256": ideas.title_sha256(old_title),
                "answer": first_ans,
            },
        )
        assert r_first.status_code == 200, r_first.text

        if saved_title_mode == "missing":
            saved_row = db.query(RankingGrade).filter_by(slate_id=SET).first()
            saved_row.served_card_json = {**saved_row.served_card_json, "card": {}}
            db.commit()

        # Simulate catalog rename to new_title
        orig_get_mixed = routes.get_mixed_batch_items

        def _renamed_mixed(bid, **kw):
            items = orig_get_mixed(bid, **kw)
            out = []
            for it in items:
                if it["item_key"] == item0["item_key"]:
                    it = {**it, "card": {**it["card"], "title": new_title}}
                out.append(it)
            return out

        monkeypatch.setattr(routes, "get_mixed_batch_items", _renamed_mixed)

        # Retry with the new catalog title's valid digest must still return 409 mentioning "changed"
        r_retry = await c.post(
            ROOT + "/answers",
            headers=auth("f"),
            json={
                "batch_id": SET,
                "position": item0["position"],
                "item_key": item0["item_key"],
                "displayed_title_sha256": ideas.title_sha256(new_title),
                "answer": retry_ans,
            },
        )
        assert r_retry.status_code == 409, (r_retry.status_code, r_retry.text)
        assert "changed" in r_retry.json()["detail"].lower()
        assert db.query(RankingGrade).filter_by(slate_id=SET).count() == 1

        # GET /batch exposes grader + counted_title_sha256 matching old title (or omitted when missing)
        det_after = (await c.get(ROOT + "/batch/" + SET, headers=auth("f"))).json()
        assert det_after["grader"] == f"user:{first.id}"
        if saved_title_mode == "renamed":
            assert det_after["counted_title_sha256"][item0["item_key"]] == ideas.title_sha256(old_title)
        else:
            assert item0["item_key"] not in det_after["counted_title_sha256"]


@pytest.mark.asyncio
@pytest.mark.parametrize("tied_ts", [False, True])
async def test_first_row_missing_snapshot_never_borrows_later_rows_wording_digest(
    store, tied_ts
):
    """Builder B 7880388327: counted_title_sha256 must come from the exact first row only."""
    from datetime import datetime, timedelta

    db, first, books = store
    books[first.id] = ({**inbox.inbox.new_book(), "guess_ideas": True}, 1)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:
        detail = (await c.get(ROOT + "/batch/" + SET, headers=auth("f"))).json()
        item0 = detail["items"][0]
        title = item0["card"]["title"]
        t0 = datetime(2025, 1, 15, 12, 0, 0)
        t1 = t0 if tied_ts else t0 + timedelta(seconds=1)

        # First row has missing card snapshot; later row has valid snapshot.
        r1 = routes.build_ranking_grade(
            slate_id=SET,
            surface=ideas.SURFACE_LABEL_TRIAGE,
            grader=f"user:{first.id}",
            expert=False,
            position=item0["position"],
            item_key=item0["item_key"],
            grade=routes.encode_label_grade(ideas.SURFACE_LABEL_TRIAGE, "great"),
            note=None,
            served_card={**item0, "card": {}},
        )
        r1.graded_at = t0
        r2 = routes.build_ranking_grade(
            slate_id=SET,
            surface=ideas.SURFACE_LABEL_TRIAGE,
            grader=f"user:{first.id}",
            expert=False,
            position=item0["position"],
            item_key=item0["item_key"],
            grade=routes.encode_label_grade(ideas.SURFACE_LABEL_TRIAGE, "keep"),
            note=None,
            served_card=item0,
        )
        r2.graded_at = t1
        db.add_all([r1, r2])
        db.commit()

        det_after = (await c.get(ROOT + "/batch/" + SET, headers=auth("f"))).json()
        assert det_after["counted_answers"][item0["item_key"]] == "great"
        assert item0["item_key"] not in det_after["counted_title_sha256"]

        # Retry with valid title must still return 409 mentioning "changed".
        r_retry = await c.post(
            ROOT + "/answers",
            headers=auth("f"),
            json={
                "batch_id": SET,
                "position": item0["position"],
                "item_key": item0["item_key"],
                "displayed_title_sha256": ideas.title_sha256(title),
                "answer": "great",
            },
        )
        assert r_retry.status_code == 409
        assert "changed" in r_retry.json()["detail"].lower()


@pytest.mark.asyncio
async def test_listing_requires_ideas_wording_digest_opt_in_and_post_stays_strict(store):
    """Call 502: withhold ideas/nightly sets unless ideas_wording_digest=1; keep POST 409 strict."""
    db, first, books = store
    books[first.id] = ({**inbox.inbox.new_book(), "guess_ideas": True}, 1)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:
        # 1. Old client (no capability flag) does not see ideas sets.
        r_old = await c.get(ROOT + "/batches?cu_inbox=1", headers=auth("f"))
        assert r_old.status_code == 200
        assert all(
            not b["batch_id"].startswith(fun.IDEAS_PREFIX)
            for b in r_old.json()["batches"]
        )
        # 2. Partial client (retro flag only) still does not see ideas sets.
        r_partial = await c.get(
            ROOT + "/batches?cu_inbox=1&retro_assignment_digest=1", headers=auth("f")
        )
        assert r_partial.status_code == 200
        assert all(
            not b["batch_id"].startswith(fun.IDEAS_PREFIX)
            for b in r_partial.json()["batches"]
        )
        # 3. Capable client (ideas_wording_digest=1) sees ideas sets and can resume.
        r_new = await c.get(
            ROOT + "/batches?cu_inbox=1&ideas_wording_digest=1", headers=auth("f")
        )
        assert r_new.status_code == 200
        ideas_ids = [
            b["batch_id"]
            for b in r_new.json()["batches"]
            if b["batch_id"].startswith(fun.IDEAS_PREFIX)
        ]
        assert ideas_ids
        # 4. Cached/direct POST without displayed_title_sha256 is still rejected 409 (0 writes).
        detail = (await c.get(ROOT + "/batch/" + SET, headers=auth("f"))).json()
        item0 = detail["items"][0]
        r_stale = await c.post(
            ROOT + "/answers",
            headers=auth("f"),
            json={
                "batch_id": SET,
                "position": item0["position"],
                "item_key": item0["item_key"],
                "answer": "keep",
            },
        )
        assert r_stale.status_code == 409
        assert len(db.query(RankingGrade).all()) == 0


@pytest.mark.asyncio
async def test_ideas_existing_answer_marks_already_saved_only_on_retry(store):
    """Idempotent matching retry returns already_saved=True; fresh save does not."""
    db, first, books = store
    books[first.id] = ({**inbox.inbox.new_book(), "guess_ideas": True}, 1)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:
        detail = (await c.get(ROOT + "/batch/" + SET, headers=auth("f"))).json()
        item0 = detail["items"][0]
        payload = {
            "batch_id": SET,
            "position": item0["position"],
            "item_key": item0["item_key"],
            "answer": "keep",
            "displayed_title_sha256": ideas.title_sha256(item0["card"]["title"]),
        }
        r_first = await c.post(ROOT + "/answers", headers=auth("f"), json=payload)
        assert r_first.status_code == 200
        assert r_first.json().get("already_saved") is not True

        r_retry = await c.post(ROOT + "/answers", headers=auth("f"), json=payload)
        assert r_retry.status_code == 200
        assert r_retry.json().get("already_saved") is True
        assert r_retry.json().get("note_not_saved") is not True
        assert db.query(RankingGrade).filter_by(slate_id=SET).count() == 1

        # Revised note on an already-saved card preserves the original row and flags note_not_saved.
        r_new_note = await c.post(
            ROOT + "/answers",
            headers=auth("f"),
            json={**payload, "note": "Revised reason"},
        )
        assert r_new_note.status_code == 200
        assert r_new_note.json().get("already_saved") is True
        assert r_new_note.json().get("note_not_saved") is True
        saved_rows = db.query(RankingGrade).filter_by(slate_id=SET).all()
        assert len(saved_rows) == 1
        assert (saved_rows[0].note or "") == ""

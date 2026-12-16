"""Exercise the labeling route with an isolated catalog, local accounts and no network."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from starlette.datastructures import State

from app.main import app
from app.models.models import RankingGrade
from app.services import cu_label_inbox as service
from app.services import cu_label_search_local as local
from app.utils import cu_label_inbox as inbox
from app.utils import cu_label_learning as learn
from app.utils.durable_state import EnvelopeRead
from tests.test_cu_label_inbox import START, ROOT, task
from tests.test_daily_real_card_label_set_14562 import (
    _setup_db,
    _install_auth_and_db,
    _AsyncSessionAdapter,
)

TITLES = (
    local.Title(101, "weather", "Is a downpour due on the coast?", ("coast",)),
    local.Title(102, "weather", "Will the island have snow tomorrow?"),
    local.Title(103, "tech", "Satellite launch date"),
)
WORDS = "tomorrow island snow"
RESERVED = frozenset({"m108", "other-subject"})


@pytest.mark.parametrize("title", ["\u200b", "...", "<empty><missing>"])
def test_local_result_must_have_a_readable_title(title):
    with pytest.raises(ValueError):
        local.LocalCatalog((local.Title(15, "weather", title),), reserved=RESERVED)


@pytest.fixture
async def session(monkeypatch):
    db, _, one, two = _setup_db()
    prior = dict(app.dependency_overrides)
    _install_auth_and_db(monkeypatch, db, {"one": one, "two": two})
    store = {}
    clock = [START]

    async def read(_db, identity, **kwargs):
        env = deepcopy(store.get(identity))
        return EnvelopeRead("ok" if env else "missing", "durable", envelope=env)

    async def write(_db, env, expected_generation):
        current = store.get(env.identity)
        if expected_generation != (current.generation if current else None):
            return {"status": "cas-miss"}
        store[env.identity] = deepcopy(env)
        return {"status": "ok"}

    monkeypatch.setattr(service, "read_snapshot", read)
    monkeypatch.setattr(service, "publish_cas_snapshot_in_txn", write)
    monkeypatch.setattr(service, "utc_now", lambda: clock[0])
    catalog = local.LocalCatalog(TITLES, reserved=RESERVED)
    # State stores attributes in a mapping. Patching a dynamic attribute twice
    # makes pytest try to delete it twice on teardown. Swap the container once.
    state = State({"local_label_search": catalog})
    monkeypatch.setattr(app, "state", state)
    adapter = _AsyncSessionAdapter(db)
    try:
        batches = []
        for user in (one, two):
            batch = await service.enqueue(
                adapter,
                user.id,
                [task(101, "lookup"), task(102, "lookup"), task(104, "group")],
                reserved={108},
            )
            batches.append(batch)
        clock[0] += timedelta(seconds=5)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1" + ROOT + "/",
            headers={"Authorization": "Bearer one"},
        ) as client:
            yield SimpleNamespace(
                state=state,
                db=db,
                adapter=adapter,
                uid=one.id,
                user=one,
                client=client,
                batch=batches[0],
                second=batches[1],
                catalog=catalog,
                store=store,
                clock=clock,
            )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)
        db.close()


async def request_for(s, *, second=False, position=1, query=WORDS):
    batch = s.second if second else s.batch
    headers = {"Authorization": "Bearer two"} if second else {}
    response = await s.client.get("batch/" + batch, headers=headers)
    assert response.status_code == 200, response.text
    assert all(t.title not in response.text for t in TITLES)
    row = next(i for i in response.json()["items"] if i["position"] == position)
    if position <= 2:
        assert [c["value"] for c in row["choices"]] == ["preview", "skip"]
    return dict(
        batch_id=batch, item_key=row["item_key"], position=position, query=query
    )


def answer(req, vote="fits", receipt=None):
    return {
        **{k: v for k, v in req.items() if k != "query"},
        "answer": vote,
        "elapsed_ms": 3000,
        "note": None,
        "preview_receipt": receipt,
    }


async def show(s, req):
    response = await s.client.post("search-preview", json=req)
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["cache-control"]
    fields = response.json()
    assert set(fields) == {"batch_id", "position", "item_key", "first_title", "receipt"}
    assert len(fields["receipt"]) == 64
    assert {k: fields[k] for k in req if k != "query"} == {
        k: v for k, v in req.items() if k != "query"
    }
    return fields


async def test_rehearsal_returns_only_assigned_tasks(session, monkeypatch):
    from app.routes import admin_ranking_eval

    async def unrelated(*args, **kwargs):
        pytest.fail("Unrelated review source accessed")

    monkeypatch.setattr(admin_ranking_eval, "load_game_cards_triage_spec", unrelated)
    monkeypatch.setattr(admin_ranking_eval, "_load_owner_kept_triage_cards", unrelated)
    response = await session.client.get("batches?cu_inbox=1")
    assert [r["batch_id"] for r in response.json()["batches"]] == [session.batch]
    assert all(t.title not in response.text for t in TITLES)
    assert "no-store" in response.headers["cache-control"]


async def test_reveal_once_no_query_saved_or_replayed(session):
    s = session
    req = await request_for(s)
    before = repr(s.store)
    for value in ["preview", "fits", "nothing", "miss", "typed", "a"]:
        r = await s.client.post("answers", json=answer(req, value))
        assert r.status_code in {409, 422}
    result = await show(s, req)
    assert result["first_title"] == TITLES[1].title  # actual first, not the task target
    assert await show(s, req) == result
    assert (
        await s.client.post("search-preview", json=dict(req, query="changed"))
    ).status_code == 409
    token = result["receipt"]
    for wrong in [
        answer(req, receipt="0" * 64),
        dict(answer(req, receipt=token), note=WORDS),
        answer(req, "skip", token),
        answer(req, "preview", token),
    ]:
        res = await s.client.post("answers", json=wrong)
        assert res.status_code in {409, 422} and WORDS not in res.text
    assert repr(s.store) == before and s.db.query(RankingGrade).count() == 0
    body = answer(req, receipt=token)
    for _ in range(2):
        res = await s.client.post("answers", json=body)
        assert res.status_code == 200 and res.json()["answer"] == "fits"
    assert (
        await s.client.post("answers", json=dict(body, answer="miss"))
    ).status_code == 422
    assert (await s.client.post("search-preview", json=req)).status_code == 409
    assert not s.catalog._pending
    assert s.db.query(RankingGrade).one().note is None
    book, _ = await service.load(s.adapter, s.uid)
    assert (
        len(book["signals"]) == 1
        and WORDS not in repr(s.store)
        and token not in repr(s.store)
    )
    signal = next(iter(book["signals"].values()))
    assert signal["lookup"]["first_id"] == 102 and signal["status"] == "pending"
    assert not any(learn.lookup_counts(book).values())
    signal["status"] = "reviewed"
    assert learn.lookup_counts(book)["fits"] == 1
    assert not learn.work(book) and not learn.propose(book, START.date())


@pytest.mark.parametrize("vote,expected", [("nothing", "should_be_empty"), ("miss", "expected_another")])
async def test_rejected_first_result_is_distinct_from_expecting_no_results(session, vote, expected):
    req = await request_for(session)
    result = await show(session, req)
    assert result["first_title"]
    response = await session.client.post("answers", json=answer(req, vote, result["receipt"]))
    assert response.status_code == 200
    book, _ = await service.load(session.adapter, session.uid)
    next(iter(book["signals"].values()))["status"] = "reviewed"
    counts = learn.lookup_counts(book)
    assert counts[expected] == 1
    assert sum(counts.values()) == 1


@pytest.mark.parametrize("vote", ["nothing", "miss"])
async def test_empty_result_can_be_correct_or_missed_never_a_hit(session, vote):
    s = session
    req = await request_for(s, query="zzzzxxyy")
    result = await show(s, req)
    assert result["first_title"] is None
    token = result["receipt"]
    assert (
        await s.client.post("answers", json=answer(req, "fits", token))
    ).status_code == 422
    assert (
        await s.client.post("answers", json=answer(req, vote, token))
    ).status_code == 200
    assert s.db.query(RankingGrade).one().note is None
    book, _ = await service.load(s.adapter, s.uid)
    next(iter(book["signals"].values()))["status"] = "reviewed"
    expected = "correct_empty" if vote == "nothing" else "expected_result"
    assert learn.lookup_counts(book)[expected] == 1


async def test_skip_either_stage_mixed_batch_no_credit(session):
    s = session
    req = await request_for(s)
    future = await request_for(s, position=2)
    assert (await s.client.post("search-preview", json=future)).status_code == 409
    assert (await s.client.post("answers", json=answer(req, "skip"))).status_code == 200
    token = (await show(s, future))["receipt"]
    assert (
        await s.client.post("answers", json=answer(future, "skip"))
    ).status_code == 200
    assert not s.catalog._pending
    group = await request_for(s, position=3)
    assert (await s.client.post("search-preview", json=group)).status_code == 422
    assert (
        await s.client.post("answers", json=answer(group, "keep", token))
    ).status_code == 422
    assert (
        await s.client.post("answers", json=answer(group, "keep"))
    ).status_code == 200
    book, _ = await service.load(s.adapter, s.uid)
    assert [r["purpose"] for r in book["signals"].values()] == ["group"]
    assert not book["credits"]


async def test_local_only_and_request_privacy(session):
    s = session
    req = await request_for(s)
    other = await request_for(s, second=True)
    for attempt in (
        dict(req, query=" "),
        dict(req, query=WORDS * 30),
        dict(req, query=WORDS + "\ntext"),
        dict(req, query=[WORDS]),
        dict(req, role=WORDS),
        dict(req, position=True),
    ):
        res = await s.client.post("search-preview", json=attempt)
        assert res.status_code == 422 and WORDS not in res.text
    assert (await s.client.post("search-preview", json=other)).status_code == 404
    for headers in ({"Host": "example.invalid"}, {"X-Forwarded-For": "127.0.0.1"}):
        assert (
            await s.client.post("search-preview", json=req, headers=headers)
        ).status_code == 404
    token = (await show(s, req))["receipt"]
    assert (
        await s.client.post(
            "answers",
            json=answer(other, receipt=token),
            headers={"Authorization": "Bearer two"},
        )
    ).status_code == 409
    assert (
        await s.client.post(
            "answers",
            json=answer(req, receipt=token),
            headers={"X-Forwarded-Host": "localhost"},
        )
    ).status_code == 404
    s.state.local_label_search = None
    assert (await s.client.get("batch/" + s.batch)).status_code == 404
    assert (await s.client.post("search-preview", json=req)).status_code == 404
    assert (
        await s.client.post("answers", json=answer(req, receipt=token))
    ).status_code == 404
    assert not s.db.query(RankingGrade).count()


async def test_permissions_and_expiry_are_rechecked(session):
    s = session
    req = await request_for(s)
    token = (await show(s, req))["receipt"]
    s.user.label_allowed_categories = ["tech"]
    s.db.commit()
    assert (await s.client.post("search-preview", json=req)).status_code == 404
    assert (
        await s.client.post("answers", json=answer(req, receipt=token))
    ).status_code == 404
    s.user.label_allowed_categories = None
    s.db.commit()
    s.clock[0] += timedelta(minutes=10)
    assert (
        await s.client.post("answers", json=answer(req, receipt=token))
    ).status_code == 409
    fresh = (await show(s, req))["receipt"]
    assert fresh != token
    s.clock[0] += timedelta(hours=48)
    assert (await s.client.post("search-preview", json=req)).status_code == 404
    assert (
        await s.client.post("answers", json=answer(req, receipt=fresh))
    ).status_code == 404


def test_reserved_sources_and_answer_leaks():
    for forbidden in ({"m101"}, {"coast"}):
        with pytest.raises(ValueError):
            local.LocalCatalog(TITLES, reserved=frozenset(forbidden))
    b = inbox.new_book()
    t = task(101, "lookup")
    t.aliases = ["m108"]
    assert not inbox.followup(b, [t], START, reserved={108})
    with pytest.raises(ValueError):
        inbox.assign(b, 1, [t], START, reserved={108})
    t.aliases = ["other-subject"]
    inbox.assign(b, 1, [t], START, reserved=set())
    assert not local.LocalCatalog(TITLES, reserved=RESERVED).accepts(b)
    original = b["active"]["items"][0]["task"]
    original["aliases"] = []
    original["prompt"] = TITLES[1].title
    assert not local.LocalCatalog(TITLES, reserved=RESERVED).accepts(b)
    with pytest.raises(ValueError):
        inbox.Exercise.model_validate(
            dict(t.model_dump(), panels=[dict(title="Scenario", foot="Result")])
        )


@pytest.mark.parametrize("rushed", [True, False])
def test_ranking_replays_never_create_a_balance(rushed):
    # Fast replies and normal replies never produce a payment decision.
    book = inbox.new_book()
    inbox.assign(
        book, 1, [task(101, "lookup"), task(104, "group")], START, reserved=set()
    )
    book["period"] = [
        dict(role=r, correct=True, rushed=False)
        for r in ("check", "repeat")
        for _ in range(5)
    ]
    args = dict(
        position=1,
        key=book["active"]["items"][0]["key"],
        value="miss",
        note=None,
        elapsed_ms=200 if rushed else 3000,
        now=START + timedelta(seconds=3),
        preview_receipt="a" * 64,
        preview=dict(first_id=None, catalog="b" * 64),
    )
    assert inbox.answer(book, **args)
    assert inbox.answer(book, **args) is None
    inbox.answer(
        book,
        position=2,
        key=book["active"]["items"][1]["key"],
        value="keep",
        note=None,
        elapsed_ms=3000,
        now=START + timedelta(seconds=6),
    )
    assert not book["credits"]
    assert all(row["action"] == "weekly_review" for row in learn.work(book))
    assert len(book["signals"]) == 2

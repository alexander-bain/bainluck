"""Phone inbox contracts with invented drafts only (857 A)."""

from copy import deepcopy
from unittest.mock import AsyncMock

import httpx
import pytest

from app.main import app
from app.models.models import RankingGrade
from app.routes import admin_ranking_eval as routes, admin_utils
from app.services import private_card_drafts as drafts
from app.utils.durable_state import EnvelopeRead
from tests.test_daily_real_card_label_set_14562 import _install_auth_and_db, _setup_db

BASE = "/api/admin/ranking"
ROOT = BASE + "/label"
IMPORT = ROOT + "/drafts/import"
BATCH = "label-drafts-garden"
DETAIL = ROOT + "/batch/" + BATCH
LIST = ROOT + "/batches?cu_inbox=1&fun_compare=1"
SUMMARY = ROOT + "/summary?batch_id=" + BATCH
EXPORT = ROOT + "/answers-export?batch_id=" + BATCH
WRITE = ROOT + "/answers"
ADMIN = "invented-write-" + "x" * 32
READ = "invented-read-" + "a" * 32
VALUE = ["great", "keep", "fix", "dull", "drop"]


def invented(n=88):
    return {
        "batch_id": BATCH,
        "drafts": [
            {
                "draft_id": f"tree-{i}",
                "card": {
                    "prompt_text": f"Will the imaginary pear tree {i} blossom?",
                    "sub_text": "In the glass garden this spring.",
                    "category": "Garden",
                    "preview_rows": [
                        {"label": "Yellow", "percent": 40},
                        {"label": "Pink", "display_value": "First"},
                    ],
                    "footer_note": "A fictional reveal.",
                },
            }
            for i in range(n)
        ],
    }


def client(role):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Authorization": "Bearer " + role},
    )


def vote(i=0):
    return {
        "batch_id": BATCH,
        "item_key": f"tree-{i}",
        "position": i + 1,
        "answer": VALUE[i % 5],
        "note": "fictional note" if i % 5 == 2 else None,
    }


@pytest.fixture
def setup(monkeypatch):
    db, owner, ordinary, other = _setup_db()
    other.access_level = "admin"
    db.commit()
    _install_auth_and_db(monkeypatch, db, {"o": owner, "h": ordinary, "a": other})
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", READ)
    monkeypatch.setattr(admin_utils, "DEFAULT_ADMIN_USER_IDS", {owner.id})
    monkeypatch.setattr(
        routes.discover_round, "answered_between", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(
        routes.choice_service,
        "read_snapshot",
        AsyncMock(return_value=EnvelopeRead("missing", "durable")),
    )
    state = {}

    async def get(_, identity, **kw):
        if identity not in state:
            return EnvelopeRead("missing", "durable")
        return EnvelopeRead("ok", "durable", envelope=state[identity])

    async def save(_, env, *, expected_generation):
        assert env.source == "labeling"
        assert expected_generation == (
            state[env.identity].generation if env.identity in state else None
        )
        state[env.identity] = env
        return {"status": "ok"}

    monkeypatch.setattr(drafts.inbox, "read_snapshot", get)
    monkeypatch.setattr(drafts.inbox, "publish_cas_snapshot_in_txn", save)
    routes._reset_label_l1_caches_for_tests()
    try:
        yield db, state, other
    finally:
        routes._reset_label_l1_caches_for_tests()
        app.dependency_overrides.clear()
        db.close()


async def upload(data):
    async with client(ADMIN) as c:
        return await c.post(IMPORT, json=data)


@pytest.mark.asyncio
async def test_owner_sees_repeat_notice_before_grading_versions_in_supplied_order(
    setup,
):
    data = invented(2)
    data["drafts"][1]["card"]["prompt_text"] = "Will imaginary pear tree 0 flower?"
    assert (await upload(data)).status_code == 200
    async with client("o") as c:
        listed = (await c.get(LIST)).json()["batches"][0]
        guide = (await c.get(DETAIL)).json()
        for page in (listed, guide):
            assert "same market more than once" in page["intro"]
            assert "Grade each version on its own" in page["intro"]
        assert guide["instructions"] == []
        assert len(guide["choices"]) == 5 and all(x["hint"] for x in guide["choices"])
        assert [item["item_key"] for item in guide["items"]] == ["tree-0", "tree-1"]
        assert (await c.post(WRITE, json=vote())).status_code == 200
        resumed = (await c.get(DETAIL)).json()
        assert resumed["intro"] == guide["intro"]
        assert resumed["items"] == guide["items"][1:]


@pytest.mark.asyncio
async def test_import_to_all_88_answers_and_private_join(setup):
    db, state, _ = setup
    data = invented()
    posted = await upload(data)
    assert posted.status_code == 200, posted.text
    assert posted.json() == {"batch_id": BATCH, "count": 88}
    assert "no-store" in posted.headers["cache-control"]
    assert len(state) == 1
    async with client("o") as c:
        listed = await c.get(LIST)
        assert listed.json()["inbox_order"][0]["id"] == BATCH
        assert listed.json()["batches"][0]["total_items"] == 88
        assert "pear tree" not in listed.text
        detail = await c.get(DETAIL)
        assert "no-store" in detail.headers["cache-control"]
        body = detail.json()
        assert body["choices"] == list(drafts.game.GAME_CARDS_CHOICES)
        assert {x["value"] for x in body["choices"]} == set(VALUE)
        assert body["total_items"] == len(body["items"]) == 88
        assert body["examples"] == []
        assert (await c.post(WRITE, json=dict(vote(), position=4))).status_code == 422
        assert (
            await c.post(WRITE, json=dict(vote(), answer="other"))
        ).status_code == 422
        for i, item in enumerate(body["items"]):
            d = data["drafts"][i]
            assert item["position"] == i + 1 and item["item_key"] == d["draft_id"]
            assert item["card"]["headline"] == d["card"]["prompt_text"]
            assert item["card"]["title"] == d["card"]["sub_text"]
            r = await c.post(WRITE, json=dict(vote(i), grader="forged"))
            assert r.status_code == 200, r.text
            if i == 0:
                assert (await c.post(WRITE, json=vote())).status_code == 200
                assert (
                    await c.post(WRITE, json=dict(vote(), answer="drop"))
                ).status_code == 409
                assert (await c.get(DETAIL)).json()["items"] == body["items"][1:]
                assert (await c.get(SUMMARY)).json()["done_count"] == 1
                assert (await upload(data)).json() == posted.json()
        assert (await c.get(DETAIL)).json()["items"] == []
        assert (await c.get(SUMMARY)).json()["done_count"] == 88
        assert (await c.get(LIST)).json()["batches"][0]["completed_count"] == 88
        assert (await c.get(EXPORT)).json()["count"] == 88
    saved = db.query(RankingGrade).order_by(RankingGrade.position).all()
    assert len(saved) == 88
    for row, item in zip(saved, body["items"], strict=True):
        assert row.surface == drafts.SURFACE and row.grader == "user:1" and row.expert
        assert row.served_card_json["card"] == item["card"]
    async with client(READ) as c:
        res = await c.get(EXPORT)
        assert res.status_code == 200 and "no-store" in res.headers["cache-control"]
        assert res.json()["rows"] == [
            dict(
                set=BATCH,
                draft_id=f"tree-{i}",
                item_key=f"tree-{i}",
                answer=VALUE[i % 5],
            )
            for i in range(88)
        ]
        assert BATCH not in (await c.get(ROOT + "/answers-export")).text


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["h", "a", "another_owner", ADMIN, READ, "unknown"])
async def test_no_nonowner_card_or_grade_paths(setup, role):
    db, _, other = setup
    assert (await upload(invented(2))).status_code == 200
    async with client("o") as c:
        assert (await c.post(WRITE, json=vote())).status_code == 200
    other_owner = role == "another_owner"
    if other_owner:
        other.access_level = "owner"
        db.commit()
        role = "a"
    async with client(role) as c:
        listed = await c.get(LIST + "&grader=user:1")
        if other_owner:
            assert listed.status_code == 200
            assert "batches" in listed.json()
        assert BATCH not in listed.text
        for url in (DETAIL + "?include_completed=1", SUMMARY):
            assert (await c.get(url)).status_code == 403
        assert (await c.post(WRITE, json=vote(1))).status_code == 403
        if role != READ:
            assert (await c.get(EXPORT)).status_code == 403
        if role != ADMIN:
            assert (await c.post(IMPORT, json=invented(2))).status_code == 403
        for url in (
            BASE + "/grades?include_served_card=true&slate_id=" + BATCH,
            BASE + "/grades?include_served_card=true",
            ROOT + "/answers-export",
        ):
            r = await c.get(url)
            assert "pear tree" not in r.text and "tree-0" not in r.text
    assert db.query(RankingGrade).count() == 1


@pytest.mark.asyncio
async def test_import_is_private_immutable_and_all_or_nothing(setup):
    _, state, _ = setup
    data = invented(2)
    async with client("o") as c:
        assert (await c.post(IMPORT, json=data)).status_code == 403
    bad = deepcopy(data)
    bad["drafts"][1]["card"]["secret_field"] = "not displayed"
    placeholder = invented(3)
    placeholder["drafts"][1]["card"]["prompt_text"] = "<prompt>"
    duplicate = invented(3)
    preview = duplicate["drafts"][1]["card"]["preview_rows"]
    preview[1]["label"] = preview[0]["label"]
    for invalid in (
        bad,
        placeholder,
        duplicate,
        dict(data, drafts=[]),
        dict(data, drafts=data["drafts"] * 2),
        dict(data, batch_id="label-game-cards-v1"),
    ):
        res = await upload(invalid)
        assert res.status_code == 422 and "pear tree" not in res.text
        assert not state
    assert (await upload(data)).status_code == 200
    changed = deepcopy(data)
    changed["drafts"][0]["card"]["prompt_text"] = "A different prompt"
    assert (await upload(changed)).status_code == 409
    changed["batch_id"] = BATCH + "-2"
    assert (await upload(changed)).status_code == 409
    for row in changed["drafts"]:
        row["draft_id"] += "-new"
    assert (await upload(changed)).status_code == 200
    async with client("o") as c:
        assert "pear tree" in (await c.get(DETAIL)).text
        assert "A different prompt" in (await c.get(DETAIL + "-2")).text
        assert (await c.get(DETAIL + "-unknown")).status_code == 404


@pytest.mark.asyncio
async def test_import_cas_failure_does_not_claim_success(setup, monkeypatch):
    _, state, _ = setup
    for result, status in (("cas-miss", 409), ("error", 503)):
        monkeypatch.setattr(
            drafts.inbox,
            "publish_cas_snapshot_in_txn",
            AsyncMock(return_value={"status": result}),
        )
        assert (await upload(invented(2))).status_code == status
        assert not state


@pytest.mark.asyncio
async def test_exact_ids_and_no_partial_or_echoed_inputs(setup):
    db, state, _ = setup
    for key in (" tree-1", "tree-1 ", "", "z" * 121, "x/y"):
        data = invented(1)
        data["drafts"][0]["draft_id"] = key
        assert (await upload(data)).status_code == 422
    async with client(ADMIN) as c:
        r = await c.post(
            IMPORT, content=b'{"batch_id":"label-drafts-abc","batch_id":"bad"}'
        )
        assert r.status_code == 422
        assert (
            await c.post(IMPORT, content=b"x" * (drafts.MAX_BYTES + 1))
        ).status_code == 413
    assert not state
    assert db.query(RankingGrade).count() == 0


@pytest.mark.asyncio
async def test_explicit_owner_account_and_independent_batch_history(setup, monkeypatch):
    db, state, _ = setup
    data = invented(3)
    assert (await upload(data)).status_code == 200
    async with client("o") as c:
        assert (await c.post(WRITE, json=vote())).status_code == 200
        second = invented(1)
        second["batch_id"] = BATCH + "-again"
        second["drafts"][0]["draft_id"] = "new-id"
        assert (await upload(second)).status_code == 200
        assert (await c.get(DETAIL)).json()["already_completed"] == 1
        assert (await c.get(DETAIL + "-again")).json()["already_completed"] == 0
        assert (await c.get(EXPORT + "-again")).json()["count"] == 0
        assert (await c.get(EXPORT)).json()["count"] == 1
        monkeypatch.setattr(admin_utils, "DEFAULT_ADMIN_USER_IDS", {1, 501})
        assert (await c.get(DETAIL)).status_code == 403
        assert (await c.get(EXPORT)).status_code == 403
        assert (await c.post(WRITE, json=vote(1))).status_code == 403
    assert (await upload(invented(2))).status_code == 503
    assert db.query(RankingGrade).count() == 1


@pytest.mark.asyncio
async def test_native_cu_inbox_lists_plain_singles_without_fun_compare(setup, monkeypatch):
    """Decision 880 (B 7891399573 / Checker 7891436471): iOS ?cu_inbox=1 sees plain-singles
    draft batches identically to web, withholds multi-row group layouts, and keeps
    fresh_picks/fun_choices gated behind fun_compare=1."""
    db, _, _ = setup
    plain_batch_id = "label-drafts-plain-singles"
    plain_batch = {
        "batch_id": plain_batch_id,
        "drafts": [
            {
                "draft_id": f"plain-{i}",
                "card": {
                    "prompt_text": f"Will Harbor City open pier {i} this spring?",
                    "sub_text": "",
                    "category": "culture",
                    "preview_rows": [],
                },
            }
            for i in range(4)
        ],
    }
    group_batch = invented(2)
    assert (await upload(plain_batch)).status_code == 200
    assert (await upload(group_batch)).status_code == 200

    picks_mock = AsyncMock(wraps=routes.fresh_picks.load)
    choices_mock = AsyncMock(wraps=routes.choice_service.load)
    monkeypatch.setattr(routes.fresh_picks, "load", picks_mock)
    monkeypatch.setattr(routes.choice_service, "load", choices_mock)

    native_url = ROOT + "/batches?cu_inbox=1"
    async with client("o") as c:
        for completed_count in (0, 2, 4):
            if completed_count > 0:
                start = completed_count - 2
                for i in range(start, completed_count):
                    assert (
                        await c.post(
                            WRITE,
                            json={
                                "batch_id": plain_batch_id,
                                "item_key": f"plain-{i}",
                                "position": i + 1,
                                "answer": VALUE[i % 5],
                            },
                        )
                    ).status_code == 200

            picks_mock.reset_mock()
            choices_mock.reset_mock()
            native_res = await c.get(native_url)
            assert native_res.status_code == 200
            assert picks_mock.call_count == 0
            assert choices_mock.call_count == 0
            native_batches = native_res.json()["batches"]
            native_order_ids = [o["id"] for o in native_res.json()["inbox_order"]]
            native_plain = [b for b in native_batches if b["batch_id"] == plain_batch_id]
            assert len(native_plain) == 1
            assert native_order_ids.count(plain_batch_id) == 1
            assert BATCH not in native_order_ids
            assert native_plain[0]["completed_count"] == completed_count
            assert native_plain[0]["total_items"] == 4
            assert not [b for b in native_batches if b["batch_id"] == BATCH]

            web_res = await c.get(LIST)
            assert web_res.status_code == 200
            assert picks_mock.call_count == 1
            assert choices_mock.call_count == 1
            web_batches = web_res.json()["batches"]
            web_plain = [b for b in web_batches if b["batch_id"] == plain_batch_id]
            assert len(web_plain) == 1
            assert web_plain[0]["completed_count"] == native_plain[0]["completed_count"]
            assert web_plain[0]["total_items"] == native_plain[0]["total_items"]
            assert web_plain[0]["title"] == native_plain[0]["title"]
            assert len([b for b in web_batches if b["batch_id"] == BATCH]) == 1

    # Non-owner roles still see zero drafts on native and web list queries.
    for role in ("h", "a"):
        async with client(role) as c:
            for url in (native_url, LIST):
                res = await c.get(url)
                ids = [b["batch_id"] for b in res.json().get("batches", [])] if res.status_code == 200 else []
                assert plain_batch_id not in ids
                assert BATCH not in ids
    assert db.query(RankingGrade).count() == 4

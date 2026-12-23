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
    assert len(state) == 2
    assert drafts._first_shown_identity(1, BATCH) in state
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
        assert [
            {k: row[k] for k in ("set", "draft_id", "item_key", "answer")}
            for row in res.json()["rows"]
        ] == [
            dict(
                set=BATCH,
                draft_id=f"tree-{i}",
                item_key=f"tree-{i}",
                answer=VALUE[i % 5],
            )
            for i in range(88)
        ]
        for row in res.json()["rows"]:
            assert row["answered_at"] and row["first_answered_at"]
            assert row["first_shown_at"]
            assert row["grader_hash"].startswith("grader:") and len(row["grader_hash"]) == 19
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


def _fifty_drafts(batch_id: str, prefix: str, *, layout=None, source=None, rows=None):
    return {
        "batch_id": batch_id,
        "drafts": [
            {
                "draft_id": f"{prefix}-{i}",
                "card": {
                    "prompt_text": f"Will imaginary lantern {prefix}-{i} glow tonight?",
                    "sub_text": "In the quiet courtyard.",
                    "category": "Garden",
                    "preview_rows": (
                        list(rows)
                        if rows is not None
                        else [
                            {"label": "Yes", "percent": 55},
                            {"label": "No", "percent": 45},
                        ]
                    ),
                    **({"layout": layout} if layout is not None else {}),
                    **({"source": source} if source is not None else {}),
                },
            }
            for i in range(50)
        ],
    }


@pytest.mark.asyncio
async def test_native_and_web_cu_inbox_parity_and_card_types(setup, monkeypatch):
    """Call 556 / Rulings 885-886: designated owner sees identical plain, rows, and binary
    private-drafts/v1 batches on ?cu_inbox=1 and ?cu_inbox=1&fun_compare=1 while keeping
    fresh_picks/fun_choices gated behind fun_compare=1 and supporting narrow layout/source."""
    db, _, other = setup
    plain_id = "label-drafts-plain-singles"
    rows_id = "label-drafts-multi-rows"
    binary_id = "label-drafts-binary-discover"
    plain_batch = {
        "batch_id": plain_id,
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
            for i in range(3)
        ],
    }
    rows_batch = {
        "batch_id": rows_id,
        "drafts": [
            {
                "draft_id": f"rows-{i}",
                "card": {
                    "prompt_text": f"Which lantern color leads round {i}?",
                    "sub_text": "Courtyard poll.",
                    "category": "Garden",
                    "preview_rows": [
                        {"label": f"Color {j}", "percent": 20 + j}
                        for j in range(2 + (i % 4))
                    ],
                    "layout": "rows",
                    "source": "guess",
                },
            }
            for i in range(4)
        ],
    }
    binary_batch = {
        "batch_id": binary_id,
        "drafts": [
            {
                "draft_id": f"bin-{i}",
                "card": {
                    "prompt_text": f"Will imaginary ferry {i} depart on time?",
                    "sub_text": "Morning crossing.",
                    "category": "Transit",
                    "preview_rows": [
                        {"label": "Yes", "percent": 62},
                        {"label": "No", "percent": 38},
                    ],
                    "layout": "binary",
                    "source": "discover",
                },
            }
            for i in range(2)
        ],
    }
    default_batch = invented(2)
    for payload in (plain_batch, rows_batch, binary_batch, default_batch):
        assert (await upload(payload)).status_code == 200

    # Invalid layout / source values, binary != 2 rows, and mixed binary representations
    # are rejected without echoing inputs.
    for bad_card in (
        {"layout": "carousel", "preview_rows": []},
        {"source": "unknown", "preview_rows": []},
        {"layout": "binary", "preview_rows": [{"label": "Only", "percent": 50}]},
        {
            "layout": "binary",
            "preview_rows": [
                {"label": "A", "percent": 30},
                {"label": "B", "percent": 30},
                {"label": "C", "percent": 40},
            ],
        },
        {
            "layout": "binary",
            "preview_rows": [
                {"label": "Yes", "percent": 60},
                {"label": "No", "display_value": "40%"},
            ],
        },
        {
            "layout": "binary",
            "preview_rows": [
                {"label": "Yes", "display_value": "60%"},
                {"label": "No", "percent": 40},
            ],
        },
    ):
        bad = invented(1)
        bad["batch_id"] = "label-drafts-bad-shape"
        bad["drafts"][0]["draft_id"] = "bad-shape-0"
        bad["drafts"][0]["card"].update(bad_card)
        res = await upload(bad)
        assert res.status_code == 422 and "pear tree" not in res.text

    # Consistent text+text and bare+bare binary rows are accepted.
    for suffix, bin_rows in (
        (
            "text",
            [
                {"label": "Yes", "display_value": "High"},
                {"label": "No", "display_value": "Low"},
            ],
        ),
        (
            "bare",
            [
                {"label": "Yes"},
                {"label": "No"},
            ],
        ),
    ):
        ok_bin = invented(1)
        ok_bin["batch_id"] = f"label-drafts-bin-{suffix}"
        ok_bin["drafts"][0]["draft_id"] = f"ok-bin-{suffix}-0"
        ok_bin["drafts"][0]["card"].update({"layout": "binary", "source": "discover", "preview_rows": bin_rows})
        assert (await upload(ok_bin)).status_code == 200

    # Mixed Discover + Guess batch uses neutral wording without game-only intro.
    mixed_id = "label-drafts-mixed-src"
    mixed_batch = {
        "batch_id": mixed_id,
        "drafts": [
            {
                "draft_id": "mix-disc-0",
                "card": {
                    "prompt_text": "Will imaginary bridge 0 open?",
                    "sub_text": "Harbor notice.",
                    "category": "Transit",
                    "preview_rows": [{"label": "Yes", "percent": 50}, {"label": "No", "percent": 50}],
                    "layout": "binary",
                    "source": "discover",
                },
            },
            {
                "draft_id": "mix-game-1",
                "card": {
                    "prompt_text": "Which imaginary pier 1 opens first?",
                    "sub_text": "Weekend poll.",
                    "category": "Culture",
                    "preview_rows": [{"label": "North", "percent": 55}, {"label": "South", "percent": 45}],
                    "layout": "rows",
                    "source": "guess",
                },
            },
        ],
    }
    assert (await upload(mixed_batch)).status_code == 200

    picks_mock = AsyncMock(wraps=routes.fresh_picks.load)
    choices_mock = AsyncMock(wraps=routes.choice_service.load)
    monkeypatch.setattr(routes.fresh_picks, "load", picks_mock)
    monkeypatch.setattr(routes.choice_service, "load", choices_mock)

    native_url = ROOT + "/batches?cu_inbox=1"
    all_ids = [BATCH, "label-drafts-bin-bare", "label-drafts-bin-text", binary_id, mixed_id, rows_id, plain_id]
    async with client("o") as c:
        # Verify returned card types, prompts, sources, and option order in detail payloads.
        default_detail_payload = (await c.get(DETAIL)).json()
        assert default_detail_payload["title"].startswith("Daily drafts")
        assert "play this card" in default_detail_payload["intro"]
        default_detail = default_detail_payload["items"][0]
        assert default_detail["card"]["layout"] == "rows"
        assert default_detail["card"]["source"] == "guess"
        assert default_detail["prompt"] == "Great, keep, fix, dull, or drop this game card?"
        assert "guess" in default_detail["card"]["what_to_check"][0].lower()

        rows_detail = (await c.get(ROOT + "/batch/" + rows_id)).json()["items"]
        assert rows_detail[2]["card"]["layout"] == "rows"
        assert rows_detail[2]["card"]["source"] == "guess"
        assert rows_detail[2]["prompt"] == "Great, keep, fix, dull, or drop this game card?"
        assert [r["label"] for r in rows_detail[2]["card"]["preview_rows"]] == [
            "Color 0",
            "Color 1",
            "Color 2",
            "Color 3",
        ]

        binary_payload = (await c.get(ROOT + "/batch/" + binary_id)).json()
        assert binary_payload["title"].startswith("Discover drafts")
        assert "play this card" not in binary_payload["intro"].lower()
        assert "Discover" in binary_payload["intro"]
        binary_detail = binary_payload["items"][0]
        assert binary_detail["card"]["layout"] == "binary"
        assert binary_detail["card"]["source"] == "discover"
        assert binary_detail["prompt"] == "Great, keep, fix, dull, or drop this card?"
        assert "guess" not in binary_detail["card"]["what_to_check"][0].lower()
        assert "reveal line" not in binary_detail["card"]["what_to_check"][0].lower()
        assert "Discover" in binary_detail["card"]["what_to_check"][0]
        assert [r["label"] for r in binary_detail["card"]["preview_rows"]] == ["Yes", "No"]

        mixed_payload = (await c.get(ROOT + "/batch/" + mixed_id)).json()
        assert mixed_payload["title"].startswith("Card drafts")
        assert "see or play this card" in mixed_payload["intro"]
        assert mixed_payload["items"][0]["card"]["source"] == "discover"
        assert mixed_payload["items"][1]["card"]["source"] == "guess"

        # Parity across 0, partial, and complete progress.
        for step in (0, 1, 2):
            if step == 1:
                assert (
                    await c.post(
                        WRITE,
                        json={"batch_id": rows_id, "item_key": "rows-0", "position": 1, "answer": "keep"},
                    )
                ).status_code == 200
            elif step == 2:
                for i in range(2):
                    assert (
                        await c.post(
                            WRITE,
                            json={"batch_id": binary_id, "item_key": f"bin-{i}", "position": i + 1, "answer": "great"},
                        )
                    ).status_code == 200

            picks_mock.reset_mock()
            choices_mock.reset_mock()
            native_res = await c.get(native_url)
            assert native_res.status_code == 200
            assert picks_mock.call_count == 0
            assert choices_mock.call_count == 0

            web_res = await c.get(LIST)
            assert web_res.status_code == 200
            assert picks_mock.call_count == 1
            assert choices_mock.call_count == 1

            native_drafts = [b for b in native_res.json()["batches"] if b["batch_id"].startswith(drafts.PREFIX)]
            web_drafts = [b for b in web_res.json()["batches"] if b["batch_id"].startswith(drafts.PREFIX)]
            assert [b["batch_id"] for b in native_drafts] == sorted(all_ids)
            assert [b["batch_id"] for b in web_drafts] == sorted(all_ids)
            assert [
                (b["batch_id"], b["title"], b["completed_count"], b["total_items"])
                for b in native_drafts
            ] == [
                (b["batch_id"], b["title"], b["completed_count"], b["total_items"])
                for b in web_drafts
            ]
            native_order = [o["id"] for o in native_res.json()["inbox_order"] if o["id"].startswith(drafts.PREFIX)]
            web_order = [o["id"] for o in web_res.json()["inbox_order"] if o["id"].startswith(drafts.PREFIX)]
            assert native_order == web_order == sorted(all_ids)

    # Non-owner roles (including another owner) still see zero drafts on both queries.
    other.access_level = "owner"
    db.commit()
    for role in ("h", "a"):
        async with client(role) as c:
            for url in (native_url, LIST):
                res = await c.get(url)
                ids = [b["batch_id"] for b in res.json().get("batches", [])] if res.status_code == 200 else []
                for bid in all_ids:
                    assert bid not in ids
    assert db.query(RankingGrade).count() == 3


@pytest.mark.asyncio
async def test_owner_archive_unanswered_50_draft_batch_and_guards(setup, monkeypatch):
    """Owner-only archive hides superseded unanswered 0/50 batches while preserving records,
    preventing stale submits, and refusing non-50 or answered batches."""
    db, state, other = setup
    batch_a = "label-drafts-superseded-50"
    batch_b = "label-drafts-answered-50"
    batch_47 = "label-drafts-open-47"
    data_a = _fifty_drafts(batch_a, "sup", layout="rows", source="guess")
    data_b = _fifty_drafts(batch_b, "ans", layout="binary", source="discover")
    data_47 = invented(47)
    data_47["batch_id"] = batch_47
    for payload in (data_a, data_b, data_47):
        assert (await upload(payload)).status_code == 200

    archive_a = f"{ROOT}/drafts/{batch_a}/archive"
    archive_b = f"{ROOT}/drafts/{batch_b}/archive"
    archive_47 = f"{ROOT}/drafts/{batch_47}/archive"

    # Non-owners and machine tokens are rejected.
    other.access_level = "owner"
    db.commit()
    for role in ("h", "a", ADMIN, READ, "unknown"):
        async with client(role) as c:
            assert (await c.post(archive_a)).status_code == 403

    async with client("o") as c:
        # Unknown batch or wrong prefix -> 404.
        assert (await c.post(f"{ROOT}/drafts/label-drafts-missing/archive")).status_code == 404
        assert (await c.post(f"{ROOT}/drafts/label-game-cards-v1/archive")).status_code == 404
        # Non-50 batch -> 409.
        assert (await c.post(archive_47)).status_code == 409

        # CAS miss / error do not record archive.
        for result, status in (("cas-miss", 409), ("error", 503)):
            orig_save = drafts.inbox.publish_cas_snapshot_in_txn
            monkeypatch.setattr(
                drafts.inbox,
                "publish_cas_snapshot_in_txn",
                AsyncMock(return_value={"status": result}),
            )
            assert (await c.post(archive_a)).status_code == status
            monkeypatch.setattr(drafts.inbox, "publish_cas_snapshot_in_txn", orig_save)

        # Order 1: archive first -> succeeds, removed from both listings, submit refused 409.
        res = await c.post(archive_a)
        assert res.status_code == 200
        assert "no-store" in res.headers["cache-control"]
        assert res.json() == {
            "batch_id": batch_a,
            "archived": True,
            "count": 50,
            "saved_answers": 0,
        }
        # Idempotent archive retry.
        retry = await c.post(archive_a)
        assert retry.status_code == 200 and retry.json()["already_archived"] is True

        for list_url in (ROOT + "/batches?cu_inbox=1", LIST):
            listed = (await c.get(list_url)).json()
            assert batch_a not in [b["batch_id"] for b in listed["batches"]]
            assert batch_a not in [o["id"] for o in listed["inbox_order"]]
            assert batch_b in [b["batch_id"] for b in listed["batches"]]
            assert batch_47 in [b["batch_id"] for b in listed["batches"]]

        # Detail marks archived; export stays 0; stale submit refused 409.
        assert (await c.get(f"{ROOT}/batch/{batch_a}")).json()["archived"] is True
        assert (await c.get(f"{ROOT}/answers-export?batch_id={batch_a}")).json()["count"] == 0
        assert (
            await c.post(
                WRITE,
                json={"batch_id": batch_a, "item_key": "sup-0", "position": 1, "answer": "keep"},
            )
        ).status_code == 409

        # Original records and draft_ids remain preserved for duplicate/exclusion checks.
        assert batch_a in state["label-drafts:1"].payload
        assert (await upload(data_a)).status_code == 200
        dup = _fifty_drafts("label-drafts-reuses-sup", "unused")
        dup["drafts"][0]["draft_id"] = "sup-0"
        assert (await upload(dup)).status_code == 409

        # Order 2: first answer committed first -> archive refused 409, batch stays listed.
        assert (
            await c.post(
                WRITE,
                json={"batch_id": batch_b, "item_key": "ans-0", "position": 1, "answer": "great"},
            )
        ).status_code == 200
        assert (await c.post(archive_b)).status_code == 409
        for list_url in (ROOT + "/batches?cu_inbox=1", LIST):
            assert batch_b in [b["batch_id"] for b in (await c.get(list_url)).json()["batches"]]

    assert db.query(RankingGrade).count() == 1


@pytest.mark.asyncio
async def test_revise_private_draft_grade_updates_in_place_and_keeps_guards(setup):
    """#16314: revise=True updates an existing draft grade in place without duplicating rows
    or altering graded_at / served_card_json; revise=False conflicts and archived batches still 409."""
    db, _, _ = setup
    batch = "label-drafts-revise-16314"
    payload = invented(2)
    payload["batch_id"] = batch
    assert (await upload(payload)).status_code == 200
    first_key = payload["drafts"][0]["draft_id"]

    batch_arch = "label-drafts-revise-arch-50"
    arch_payload = _fifty_drafts(batch_arch, "ra", layout="rows", source="guess")
    assert (await upload(arch_payload)).status_code == 200

    async with client("o") as c:
        # revise=True with no prior row is refused (409).
        missing_prior = await c.post(
            WRITE,
            json={
                "batch_id": batch,
                "item_key": first_key,
                "position": 1,
                "answer": "great",
                "revise": True,
            },
        )
        assert missing_prior.status_code == 409
        assert "no previous grade" in missing_prior.json()["detail"].lower()
        assert db.query(RankingGrade).count() == 0

        # Initial submit inserts cleanly (count == 1).
        first = await c.post(
            WRITE,
            json={
                "batch_id": batch,
                "item_key": first_key,
                "position": 1,
                "answer": "great",
                "note": "initial note",
            },
        )
        assert first.status_code == 200, first.text
        assert first.json()["answer"] == "great"
        assert db.query(RankingGrade).count() == 1
        row_before = db.query(RankingGrade).filter_by(slate_id=batch, item_key=first_key).one()
        orig_id = row_before.id
        orig_graded_at = row_before.graded_at
        orig_served_card = row_before.served_card_json

        # Conflicting resubmit without revise=True still returns 409.
        conflict = await c.post(
            WRITE,
            json={
                "batch_id": batch,
                "item_key": first_key,
                "position": 1,
                "answer": "drop",
            },
        )
        assert conflict.status_code == 409
        assert "already graded" in conflict.json()["detail"].lower()

        # Revising with revise=True updates in place, preserving id, graded_at, served_card_json.
        revised = await c.post(
            WRITE,
            json={
                "batch_id": batch,
                "item_key": first_key,
                "position": 1,
                "answer": "drop",
                "note": "revised note",
                "revise": True,
            },
        )
        assert revised.status_code == 200, revised.text
        assert revised.json()["answer"] == "drop"

        db.expire_all()
        assert db.query(RankingGrade).count() == 1
        row_after = db.query(RankingGrade).filter_by(slate_id=batch, item_key=first_key).one()
        assert row_after.id == orig_id
        assert row_after.graded_at == orig_graded_at
        assert row_after.served_card_json == orig_served_card
        assert row_after.note == "revised note"

        # Export returns exactly 1 row with the revised grade.
        exported = (await c.get(f"{ROOT}/answers-export?batch_id={batch}")).json()
        assert exported["count"] == 1
        assert exported["rows"][0]["item_key"] == first_key
        assert exported["rows"][0]["answer"] == "drop"

        # Summary reflects the revised grade count without double counting.
        summary = (await c.get(f"{ROOT}/summary?batch_id={batch}")).json()
        assert summary["done_count"] == 1
        assert summary["answer_counts"].get("drop") == 1
        assert summary["answer_counts"].get("great", 0) == 0

        # Detail with include_completed reflects the revised grade.
        detail = (await c.get(f"{ROOT}/batch/{batch}?include_completed=1")).json()
        d0 = next(it for it in detail["items"] if it["item_key"] == first_key)
        assert d0.get("saved_answer") in (None, "drop")

        # Archived batch still refuses revise=True with 409.
        assert (await c.post(f"{ROOT}/drafts/{batch_arch}/archive")).status_code == 200
        arch_rev = await c.post(
            WRITE,
            json={
                "batch_id": batch_arch,
                "item_key": "ra-0",
                "position": 1,
                "answer": "keep",
                "revise": True,
            },
        )
        assert arch_rev.status_code == 409
        assert "archived" in arch_rev.json()["detail"].lower()


@pytest.mark.asyncio
async def test_ordinary_batch_retry_dedupe_revise_and_export_guards(setup, monkeypatch):
    """#16314: ordinary batches reject revise=True without a prior answer (409),
    dedupe lost-response retries, refuse delayed conflicting non-revise POSTs (409),
    refuse revising check cards (422), append revision rows while keeping earlier
    rows intact (including triage: keys) with no extra credit, and deduplicate
    answers-export rows across batch, grader, and unfiltered queries."""
    from datetime import datetime, timedelta, timezone

    db, _, _ = setup
    from app.routes import admin_ranking_eval as are

    fake_batch = "label-ord-test-16314"
    fake_items = [
        {"position": 1, "item_key": "ord-1", "kind": "keep_fix_drop"},
        {"position": 2, "item_key": "triage:ord-2", "kind": "keep_fix_drop"},
        {
            "position": 3,
            "item_key": "ord-chk",
            "kind": "keep_fix_drop",
            "check_kind": "planted",
        },
    ]

    credit_calls: list[tuple[str, str]] = []

    async def fake_resolve(*args, **kwargs):
        return (
            {"surface": "label_game_cards", "question_kind": "keep_fix_drop", "title": "Ord"},
            None,
        )

    async def fake_credit(db_arg, req_arg, body_arg, *args, **kwargs):
        credit_calls.append((body_arg.item_key, body_arg.answer))
        return {}

    async def fake_streak(*args, **kwargs):
        return 0

    enc_map = {"great": "great", "keep": "interesting", "drop": "dull"}
    dec_map = {v: k for k, v in enc_map.items()}
    monkeypatch.setattr(are, "_resolve_label_batch_spec", fake_resolve)
    monkeypatch.setattr(are, "get_mixed_batch_items", lambda *a, **kw: fake_items)
    monkeypatch.setattr(are, "encode_label_grade", lambda surface, answer, item_kind=None: enc_map.get(answer))
    monkeypatch.setattr(are, "decode_label_grade", lambda surface, code, item_kind=None: dec_map.get(code, code))
    monkeypatch.setattr(are, "first_grades", lambda rows, item_kinds_by_key=None: [{"item_key": r.item_key, "grade": r.grade} for r in rows])
    monkeypatch.setattr(are, "evaluate_single_check_answer", lambda item, ans: {"is_check": bool(item.get("check_kind"))})
    monkeypatch.setattr(are, "compute_check_score", lambda *a, **kw: {"checks_total": 0, "checks_correct": 0})
    monkeypatch.setattr(are, "score_labeler_checks", lambda *a, **kw: {})
    monkeypatch.setattr(are, "_compute_helper_daily_streak", fake_streak)
    monkeypatch.setattr(are, "_load_owner_kept_triage_cards", AsyncMock(return_value={}))
    monkeypatch.setattr(are, "_caller_allowed_categories", AsyncMock(return_value=None))
    monkeypatch.setattr(are.cu_inbox_service, "ordinary_credit", fake_credit)
    monkeypatch.setattr(are, "LABEL_SURFACES", ("label_game_cards",))

    async with client("o") as c:
        # revise=True with no prior row -> 409.
        r_missing = await c.post(
            WRITE,
            json={"batch_id": fake_batch, "item_key": "ord-1", "position": 1, "answer": "keep", "revise": True},
        )
        assert r_missing.status_code == 409

        # First save -> 200, count 1, 1 credit call.
        r1 = await c.post(
            WRITE,
            json={"batch_id": fake_batch, "item_key": "ord-1", "position": 1, "answer": "great", "note": "n1"},
        )
        assert r1.status_code == 200
        assert db.query(RankingGrade).filter_by(slate_id=fake_batch, item_key="ord-1").count() == 1
        assert len(credit_calls) == 1

        # Lost-response identical retry without revise -> 200, still 1 row.
        r_retry = await c.post(
            WRITE,
            json={"batch_id": fake_batch, "item_key": "ord-1", "position": 1, "answer": "great", "note": "n1"},
        )
        assert r_retry.status_code == 200
        assert db.query(RankingGrade).filter_by(slate_id=fake_batch, item_key="ord-1").count() == 1
        credits_before_revise = list(credit_calls)

        # Revision with revise=True -> 200, appends new row leaving first intact, no extra credit.
        r_rev = await c.post(
            WRITE,
            json={"batch_id": fake_batch, "item_key": "ord-1", "position": 1, "answer": "drop", "note": "n2", "revise": True},
        )
        assert r_rev.status_code == 200
        ord1_rows = (
            db.query(RankingGrade)
            .filter_by(slate_id=fake_batch, item_key="ord-1")
            .order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
            .all()
        )
        assert len(ord1_rows) == 2
        assert (ord1_rows[0].grade, ord1_rows[0].note) == ("great", "n1")
        assert (ord1_rows[1].grade, ord1_rows[1].note) == ("dull", "n2")
        assert credit_calls == credits_before_revise

        # Identical revise=True retry adds nothing and calls no extra credit.
        r_rev_dup = await c.post(
            WRITE,
            json={"batch_id": fake_batch, "item_key": "ord-1", "position": 1, "answer": "drop", "note": "n2", "revise": True},
        )
        assert r_rev_dup.status_code == 200
        assert db.query(RankingGrade).filter_by(slate_id=fake_batch, item_key="ord-1").count() == 2
        assert credit_calls == credits_before_revise

        # Delayed conflicting non-revise POST after revision -> 409, does not revert or append.
        r_stale = await c.post(
            WRITE,
            json={"batch_id": fake_batch, "item_key": "ord-1", "position": 1, "answer": "great", "note": "n1"},
        )
        assert r_stale.status_code == 409
        assert db.query(RankingGrade).filter_by(slate_id=fake_batch, item_key="ord-1").count() == 2

        # Check card refuses revise=True with 422.
        r_chk = await c.post(
            WRITE,
            json={"batch_id": fake_batch, "item_key": "ord-chk", "position": 3, "answer": "keep", "revise": True},
        )
        assert r_chk.status_code == 422

        # Legacy duplicates with reversed (graded_at, id) on a triage: key:
        # higher ID has older timestamp. revise=True preserves both older rows
        # and appends a new row so scoring summary (grades_for_label_scoring)
        # and answers-export agree on the latest edit without extra credit.
        t_newer = datetime(2026, 1, 2, tzinfo=timezone.utc)
        t_older = t_newer - timedelta(minutes=5)
        db.add(
            RankingGrade(
                slate_id=fake_batch,
                surface="label_game_cards",
                grader="user:1",
                expert=True,
                position=2,
                item_key="triage:ord-2",
                grade="great",
                note="first",
                graded_at=t_newer,
            )
        )
        db.add(
            RankingGrade(
                slate_id=fake_batch,
                surface="label_game_cards",
                grader="user:1",
                expert=True,
                position=2,
                item_key="triage:ord-2",
                grade="interesting",
                note="dup-older-ts",
                graded_at=t_older,
            )
        )
        db.commit()

        r_tri_rev = await c.post(
            WRITE,
            json={"batch_id": fake_batch, "item_key": "triage:ord-2", "position": 2, "answer": "drop", "note": "final", "revise": True},
        )
        assert r_tri_rev.status_code == 200
        assert credit_calls == credits_before_revise
        db.expire_all()
        tri_rows = (
            db.query(RankingGrade)
            .filter_by(slate_id=fake_batch, item_key="triage:ord-2")
            .order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
            .all()
        )
        assert len(tri_rows) == 3
        assert (tri_rows[0].grade, tri_rows[0].note) == ("interesting", "dup-older-ts")
        assert (tri_rows[1].grade, tri_rows[1].note) == ("great", "first")
        assert (tri_rows[2].grade, tri_rows[2].note) == ("dull", "final")
        scored = are.grades_for_label_scoring(tri_rows, ())
        assert len(scored) == 1 and scored[0]["grade"] == "drop"

        # Export deduplicates to 1 row per item with the revised grade across all filters.
        for query in (
            f"{ROOT}/answers-export?batch_id={fake_batch}",
            f"{ROOT}/answers-export?grader=user:1",
            f"{ROOT}/answers-export",
        ):
            exported = (await c.get(query)).json()
            by_key = {row["item_key"]: row for row in exported["rows"]}
            assert exported["count"] == 2, f"{query}: {exported}"
            assert by_key["ord-1"]["answer"] == "drop"
            assert by_key["triage:ord-2"]["answer"] == "drop"

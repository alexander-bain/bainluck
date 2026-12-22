"""Owner-only force=true partial draft batch archive guards (#16316, Call 560).

Uses strictly invented data only; never touches live batches or rows.
"""

from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select

from app.main import app
from app.models.models import RankingGrade
from app.routes import admin_ranking_eval as routes, admin_utils
from app.services import private_card_drafts as drafts
from app.utils.durable_state import EnvelopeRead
from tests.test_daily_real_card_label_set_14562 import _install_auth_and_db, _setup_db

ROOT = "/api/admin/ranking/label"
IMPORT = ROOT + "/drafts/import"
BATCH = "label-drafts-archive-test"
DETAIL = ROOT + "/batch/" + BATCH
LIST_WEB = ROOT + "/batches?cu_inbox=1&fun_compare=1"
LIST_IOS = ROOT + "/batches?cu_inbox=1&fun_compare=1&plain_singles=1"
SUMMARY = ROOT + "/summary?batch_id=" + BATCH
EXPORT = ROOT + "/answers-export?batch_id=" + BATCH
WRITE = ROOT + "/answers"
ARCHIVE = ROOT + "/drafts/" + BATCH + "/archive"
ADMIN = "invented-write-" + "x" * 32
READ = "invented-read-" + "a" * 32
ANSWERS = ["great", "keep", "fix", "dull", "drop"]


def _invented_plain_singles(
    n: int = 50,
    batch_id: str = BATCH,
    prefix: str = "orchard",
) -> dict:
    return {
        "batch_id": batch_id,
        "drafts": [
            {
                "draft_id": f"{prefix}-{i}",
                "card": {
                    "prompt_text": f"Will the invented orchard gate {i} open early?",
                    "sub_text": "From the fictional meadow schedule.",
                    "category": "Garden",
                    "footer_note": "Invented reveal note.",
                },
            }
            for i in range(n)
        ],
    }


def _client(token: str | None) -> httpx.AsyncClient:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers=headers,
    )


def _vote(i: int, batch_id: str = BATCH, answer: str | None = None, note: str | None = None) -> dict:
    return {
        "batch_id": batch_id,
        "item_key": f"orchard-{i}",
        "position": i + 1,
        "answer": answer or ANSWERS[i % 5],
        "note": note,
    }


@pytest.fixture
def setup(monkeypatch):
    db, owner, ordinary, other_admin = _setup_db()
    other_admin.access_level = "admin"
    db.commit()
    _install_auth_and_db(monkeypatch, db, {"o": owner, "h": ordinary, "a": other_admin})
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
        yield db, owner, state
    finally:
        routes._reset_label_l1_caches_for_tests()
        app.dependency_overrides.clear()
        db.close()


async def _upload(data: dict) -> httpx.Response:
    async with _client(ADMIN) as c:
        return await c.post(IMPORT, json=data)


def _batch_ids(resp: httpx.Response) -> list[str]:
    assert resp.status_code == 200
    return [row["batch_id"] for row in resp.json()["batches"]]


@pytest.mark.asyncio
async def test_unanswered_batch_archives_with_default_and_disappears_from_both_lists(setup):
    assert (await _upload(_invented_plain_singles(50))).status_code == 200
    async with _client("o") as c:
        assert BATCH in _batch_ids(await c.get(LIST_WEB))
        assert BATCH in _batch_ids(await c.get(LIST_IOS))

        r_arch = await c.post(ARCHIVE)
        assert r_arch.status_code == 200
        assert r_arch.headers.get("cache-control") == "private, no-store"
        assert r_arch.json() == {
            "batch_id": BATCH,
            "archived": True,
            "count": 50,
            "saved_answers": 0,
        }
        assert BATCH not in _batch_ids(await c.get(LIST_WEB))
        assert BATCH not in _batch_ids(await c.get(LIST_IOS))

        r_repeat = await c.post(f"{ARCHIVE}?force=true")
        assert r_repeat.status_code == 200
        assert r_repeat.json() == {
            "batch_id": BATCH,
            "archived": True,
            "already_archived": True,
            "count": 50,
            "saved_answers": 0,
        }


@pytest.mark.asyncio
async def test_partial_batch_refuses_default_409_and_archives_with_force_preserving_rows(setup):
    db, owner, state = setup
    assert (await _upload(_invented_plain_singles(50))).status_code == 200

    async with _client("o") as c:
        # 1/50 answered -> default force=false refuses with 409 and stays listed on both clients.
        assert (await c.post(WRITE, json=_vote(0, note="keep note"))).status_code == 200
        r_refused = await c.post(ARCHIVE)
        assert r_refused.status_code == 409
        assert r_refused.headers.get("cache-control") == "private, no-store"
        assert BATCH in _batch_ids(await c.get(LIST_WEB))
        assert BATCH in _batch_ids(await c.get(LIST_IOS))

        # Add two more saved rows -> 3/50 answered.
        assert (await c.post(WRITE, json=_vote(1))).status_code == 200
        assert (await c.post(WRITE, json=_vote(2, note="fix note"))).status_code == 200
        r_refused_3 = await c.post(f"{ARCHIVE}?force=false")
        assert r_refused_3.status_code == 409

        rows_before = (
            db.execute(
                select(RankingGrade)
                .where(
                    RankingGrade.surface == drafts.SURFACE,
                    RankingGrade.slate_id == BATCH,
                )
                .order_by(RankingGrade.id)
            )
            .scalars()
            .all()
        )
        assert len(rows_before) == 3
        before_snapshot = [
            (r.id, r.item_key, r.grade, r.note, r.graded_at, r.grader)
            for r in rows_before
        ]

        # Explicit force=true archives the partial batch and preserves every row and history.
        r_force = await c.post(f"{ARCHIVE}?force=true")
        assert r_force.status_code == 200
        assert r_force.headers.get("cache-control") == "private, no-store"
        assert r_force.json() == {
            "batch_id": BATCH,
            "archived": True,
            "count": 50,
            "saved_answers": 3,
            "forced": True,
        }

        # Disappears from both web and iOS lists.
        assert BATCH not in _batch_ids(await c.get(LIST_WEB))
        assert BATCH not in _batch_ids(await c.get(LIST_IOS))

        # Archive envelope records forced metadata.
        arch_env = state[drafts._archive_identity(owner.id)]
        assert arch_env.payload["archived"][BATCH]["forced"] is True
        assert arch_env.payload["archived"][BATCH]["saved_answers_at_archive"] == 3

        # Every saved RankingGrade row is preserved byte-for-byte.
        rows_after = (
            db.execute(
                select(RankingGrade)
                .where(
                    RankingGrade.surface == drafts.SURFACE,
                    RankingGrade.slate_id == BATCH,
                )
                .order_by(RankingGrade.id)
            )
            .scalars()
            .all()
        )
        assert [
            (r.id, r.item_key, r.grade, r.note, r.graded_at, r.grader)
            for r in rows_after
        ] == before_snapshot

        # Summary and export remain intact and marked archived.
        r_summary = await c.get(SUMMARY)
        assert r_summary.status_code == 200
        assert r_summary.json()["done_count"] == 3
        assert r_summary.json()["archived"] is True

        r_export = await c.get(EXPORT)
        assert r_export.status_code == 200
        assert r_export.json()["count"] == 3
        assert [row["item_key"] for row in r_export.json()["rows"]] == [
            "orchard-0",
            "orchard-1",
            "orchard-2",
        ]

        # Repeat requests report already_archived, true saved_answers, and forced=true.
        for suffix in ("?force=true", "?force=false", ""):
            r_rep = await c.post(f"{ARCHIVE}{suffix}")
            assert r_rep.status_code == 200
            assert r_rep.json() == {
                "batch_id": BATCH,
                "archived": True,
                "already_archived": True,
                "count": 50,
                "saved_answers": 3,
                "forced": True,
            }

        # Submit after archive is rejected with 409 and inserts zero rows.
        r_post_after = await c.post(WRITE, json=_vote(3))
        assert r_post_after.status_code == 409
        assert "archived" in r_post_after.json()["detail"].lower()
        assert len(
            db.execute(
                select(RankingGrade.id).where(
                    RankingGrade.surface == drafts.SURFACE,
                    RankingGrade.slate_id == BATCH,
                )
            ).all()
        ) == 3


@pytest.mark.asyncio
async def test_completed_batch_and_non_50_batch_refuse_even_with_force(setup):
    assert (await _upload(_invented_plain_singles(50))).status_code == 200
    async with _client("o") as c:
        for i in range(50):
            assert (await c.post(WRITE, json=_vote(i))).status_code == 200
        r_full = await c.post(f"{ARCHIVE}?force=true")
        assert r_full.status_code == 409
        assert "completed" in r_full.json()["detail"].lower()
        assert BATCH in _batch_ids(await c.get(LIST_WEB))
        assert BATCH in _batch_ids(await c.get(LIST_IOS))

    short_batch = "label-drafts-short"
    assert (
        await _upload(_invented_plain_singles(10, batch_id=short_batch, prefix="short"))
    ).status_code == 200
    async with _client("o") as c:
        r_short = await c.post(f"{ROOT}/drafts/{short_batch}/archive?force=true")
        assert r_short.status_code == 409


@pytest.mark.asyncio
async def test_unauthorized_callers_cannot_archive_with_or_without_force(setup):
    db, owner, state = setup
    assert (await _upload(_invented_plain_singles(50))).status_code == 200
    async with _client("o") as c:
        assert (await c.post(WRITE, json=_vote(0))).status_code == 200

    for token in (None, "h", "a", READ):
        for suffix in ("", "?force=true"):
            async with _client(token) as c:
                r = await c.post(f"{ARCHIVE}{suffix}")
                assert r.status_code in (401, 403), (token, suffix, r.status_code)

    # Zero archive envelope written and batch remains visible.
    assert drafts._archive_identity(owner.id) not in state
    async with _client("o") as c:
        assert BATCH in _batch_ids(await c.get(LIST_WEB))
        assert BATCH in _batch_ids(await c.get(LIST_IOS))
    assert len(
        db.execute(
            select(RankingGrade.id).where(
                RankingGrade.surface == drafts.SURFACE,
                RankingGrade.slate_id == BATCH,
            )
        ).all()
    ) == 1


@pytest.mark.asyncio
async def test_concurrent_save_before_archive_blocks_default_and_is_preserved_by_force(setup):
    db, _owner, _state = setup
    assert (await _upload(_invented_plain_singles(50))).status_code == 200

    # Simulate a save committed right before the archive call runs.
    async with _client("o") as c:
        assert (await c.post(WRITE, json=_vote(4, note="just saved"))).status_code == 200
        assert (await c.post(ARCHIVE)).status_code == 409
        r_force = await c.post(f"{ARCHIVE}?force=true")
        assert r_force.status_code == 200
        assert r_force.json() == {
            "batch_id": BATCH,
            "archived": True,
            "count": 50,
            "saved_answers": 1,
            "forced": True,
        }

    saved_rows = (
        db.execute(
            select(RankingGrade).where(
                RankingGrade.surface == drafts.SURFACE,
                RankingGrade.slate_id == BATCH,
            )
        )
        .scalars()
        .all()
    )
    assert len(saved_rows) == 1
    assert saved_rows[0].item_key == "orchard-4"
    assert saved_rows[0].note == "just saved"

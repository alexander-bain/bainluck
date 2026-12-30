"""Owner, privacy, presentation and repeat guards for #14083. Invented data only."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from importlib.util import module_from_spec, spec_from_file_location
import inspect
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.main import app
from app.models.models import FuturesMarket, RankingGrade
from app.routes import admin_ranking_eval as routes
from app.services import fun_choices as service, get_db
from app.utils import daily_label_set, fun_choices as fc
from app.utils.fun_label_batch import FUN_SINGLES
from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE, encode_label_grade
from tests.test_daily_real_card_label_set_14562 import (
    _install_auth_and_db,
    _setup_db,
)

ROOT = "/api/admin/ranking/label"
COMPARE_ANSWERS = f"{ROOT}/comparison-answers"
URL = f"{ROOT}/batch/{fc.BATCH}"
EXPORT = f"{ROOT}/comparisons-export"
SUMMARY = f"{ROOT}/summary?batch_id={fc.BATCH}"
LIST = f"{ROOT}/batches?cu_inbox=1"
WEB = LIST + "&fun_compare=1"


def fixture_keys(n):
    keys = []
    for i in count():
        key = f"fun:sample:choice-{i}"
        if fc.practice_key(key):
            keys.append(key)
        if len(keys) == n:
            return keys


def reserved_key():
    return next(
        f"fun:sample:hidden-{i}"
        for i in count()
        if not fc.practice_key(f"fun:sample:hidden-{i}")
    )


def test_no_guessing_and_uncertainty_has_priority():
    keys = fixture_keys(10)
    a, b, c, d, e, f, g, h, i, j = keys
    values = [
        (a, "Will Junipers take the crown?", "great"),
        (b, "Junipers take the crown this spring", "keep"),
        (c, "Will a kite land?", "dull"),
        (d, "A silver medal for Quartz?", "fix"),
        (e, "<blank>", "great"),
        (f, "Will that take 75%?", "great"),
        (g, "Odds of a ribbon", "keep"),
        (h, "Windy plains", "keep"),
        (i, "Unknown", "keep"),
        (j, "Quiet afternoon", "keep"),
        (reserved_key(), "Junipers take the crown?", "keep"),
    ]
    records = [fc.Market(k, t, "", v) for k, t, v in values]
    pairs = fc.deck("sample", records, set(), [(c, d), (h, j), (a, b)])
    assert {pairs[0].left.keys()[0], pairs[0].right.keys()[0]} == {a, b}
    assert {pairs[1].left.keys()[0], pairs[1].right.keys()[0]} == {c, d}
    assert {pairs[2].left.keys()[0], pairs[2].right.keys()[0]} == {h, j}
    for pair in pairs:
        assert pair.kind == "market"
        assert not (
            set(pair.left.keys() + pair.right.keys()) & {e, f, g, reserved_key()}
        )
    assert (
        fc.deck("sample", list(reversed(records)), set(), [(c, d), (h, j), (a, b)])
        == pairs
    )
    assert not fc.deck("sample", records[:1], set(), [])


def test_deal_rotates_and_holds_apart_swapped_repeats():
    keys = fixture_keys(180)
    records = [
        fc.Market(
            key,
            f"Will planet {i} gain a moon?",
            str(i % 5),
            "great" if i % 5 == 0 else "keep",
        )
        for i, key in enumerate(keys)
    ]
    seen = set()
    for day in range(10):
        deal = fc.deck(str(day), records, seen, [])
        assert len(deal) == 50
        assert len([t for t in deal if t.repeat_of]) == 5
        assert (
            len([t for t in deal if not t.repeat_of and t.kind == "presentation"]) == 10
        )
        positions = {}
        for pos, card in enumerate(deal, 1):
            token = card.item(str(day), pos)["item_key"]
            assert token not in positions
            positions[token] = pos
            if card.repeat_of:
                before = positions[card.repeat_of]
                assert pos - before >= 12
                assert card == deal[before - 1].swap(card.repeat_of)
                continue
            first, last = sorted(set(card.left.keys() + card.right.keys()))
            assert (card.kind, first, last) not in seen
            seen.add((card.kind, first, last))
            if card.kind == "presentation":
                single, pair = sorted(
                    [card.left, card.right], key=lambda side: len(side.keys())
                )
                assert single.markets[0] == pair.markets[0]
                assert pair.markets[0].topic != pair.markets[1].topic


@pytest.fixture
def owner_db(monkeypatch):
    db, owner, reader, other = _setup_db()
    other.access_level = "admin"
    now = [datetime(2025, 3, 9, 9, tzinfo=timezone.utc)]
    monkeypatch.setattr(daily_label_set, "utc_now", lambda: now[0])
    keys = fixture_keys(180)
    for i, key in enumerate([*keys, reserved_key()]):
        title = f"Will Orchard reach {i}?"
        db.add(
            FuturesMarket(
                id=i + 1,
                source="sample",
                external_id=key.split(":")[-1],
                name=title,
                llm_sport_category="culture" if i % 2 else "sports",
            )
        )
        db.add(
            RankingGrade(
                slate_id=FUN_SINGLES,
                surface=SURFACE_LABEL_TRIAGE,
                grader="user:1",
                expert=True,
                position=i + 1,
                item_key=key,
                grade=encode_label_grade(
                    SURFACE_LABEL_TRIAGE, "great" if i % 5 == 0 else "keep"
                ),
                graded_at=now[0] - timedelta(days=2),
                served_card_json={"card": {"title": title}} if i % 2 else None,
            )
        )
    db.commit()
    _install_auth_and_db(
        monkeypatch, db, {"owner": owner, "reader": reader, "other": other}
    )
    monkeypatch.setattr(
        routes.discover_round, "answered_between", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(
        service, "read_snapshot", AsyncMock(return_value=SimpleNamespace(missing=True))
    )
    try:
        yield db, now
    finally:
        app.dependency_overrides.clear()
        db.close()


def client(role="owner"):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Authorization": "Bearer " + role},
    )


def answer(item, value, *, labels=True):
    body = {
        "batch_id": fc.BATCH,
        "position": item["position"],
        "item_key": item["item_key"],
        "answer": value,
    }
    if labels is True:
        body["comparison_labels"] = [c["label"] for c in fc.CHOICES]
    elif labels is not False and labels is not None:
        body["comparison_labels"] = labels
    return body


@pytest.mark.asyncio
async def test_web_opt_in_and_owner_gates(owner_db):
    async with client() as c:
        assert fc.BATCH not in (await c.get(LIST)).text
        listed = (await c.get(WEB)).json()
        assert [
            b["total_items"] for b in listed["batches"] if b["batch_id"] == fc.BATCH
        ] == [50]
        assert any(b["id"] == fc.BATCH for b in listed["inbox_order"])
        view = await c.get(URL)
        assert "no-store" in view.headers["cache-control"]
        data = view.json()
        assert data["examples"] == []
        assert data["choices"] == fc.CHOICES
        assert [c["label"] for c in data["choices"]] == [
            "Left",
            "Right",
            "Both are good",
            "Neither",
        ]
        assert [c["value"] for c in data["choices"]] == [
            "left",
            "right",
            "both",
            "neither",
        ]
        for word in (
            "fun:",
            "repeat_of",
            "left_keys",
            "expert",
            "reserved",
            "probability",
            "percent",
        ):
            assert word not in view.text
        for row in data["items"]:
            assert row["kind"] == "compare_pair" and row["prompt"] == fc.QUESTION
            assert row["card"]["layout"] == "fun_choice"
            for field, label in (("card_a", "Left"), ("card_b", "Right")):
                assert row["card"][field]["label"] == label
                assert not row["card"][field]["preview_rows"]
    for role in ("reader", "other"):
        async with client(role) as c:
            assert fc.BATCH not in (await c.get(WEB)).text
            for path in (URL, SUMMARY, EXPORT):
                assert (await c.get(path)).status_code == 403
            r = await c.post(f"{ROOT}/answers", json=answer(data["items"][0], "left"))
            assert r.status_code == 403


@pytest.mark.asyncio
async def test_answer_snapshot_idempotence_and_export(owner_db):
    db, now = owner_db
    async with client() as c:
        data = (await c.get(URL)).json()
        answers = ("left", "right", "both", "neither")
        for i, item in enumerate(data["items"]):
            body = answer(item, answers[i % 4])
            result = await c.post(f"{ROOT}/answers", json=body)
            assert result.status_code == 200, result.text
            assert result.json()["answer"] == body["answer"]
            saved = db.query(RankingGrade).filter_by(item_key=item["item_key"]).one()
            assert (
                saved.surface == fc.SURFACE
                and saved.expert
                and saved.grader == "user:1"
            )
            assert saved.grade != "great"
            assert all(saved.served_card_json[k] == v for k, v in item.items())
            assert saved.served_card_json["choices"] == data["choices"]
            if i == 0:
                assert (await c.post(f"{ROOT}/answers", json=body)).status_code == 200
                assert (
                    await c.post(f"{ROOT}/answers", json={**body, "answer": "right"})
                ).status_code == 409
                assert (await c.get(URL)).json()["items"] == data["items"][1:]
                assert (await c.get(URL + "?include_completed=1")).json()[
                    "items"
                ] == data["items"]
        assert (await c.get(URL)).json()["items"] == []
        assert db.query(RankingGrade).filter_by(surface=fc.SURFACE).count() == 50
        assert fc.BATCH not in (await c.get(ROOT + "/answers-export")).text
        result = await c.get(EXPORT)
        assert "no-store" in result.headers["cache-control"]
        assert "Orchard" not in result.text and "user:" not in result.text
        assert reserved_key() not in result.text
        exported = result.json()
        assert exported["count"] == 50
        assert exported["consistency"]["compared"] == 5
        summary = (await c.get(SUMMARY)).json()
        assert summary["done_count"] == 50
        assert summary["consistency"] == exported["consistency"]
        assert sorted({x["kind"] for x in exported["rows"]}) == [
            "market",
            "presentation",
        ]
        assert {x["answer"] for x in exported["rows"]} == set(answers)
        for row in exported["rows"]:
            assert all(fc.practice_key(k) for k in row["left_keys"] + row["right_keys"])
        now[0] += timedelta(days=1)
        tomorrow = (await c.get(URL)).json()
        assert len(tomorrow["items"]) == 50 and tomorrow["already_completed"] == 0
        assert (await c.post(ROOT + "/answers", json=body)).status_code == 409


@pytest.mark.asyncio
async def test_changed_copy_rejected_and_no_client_supplied_answer_fields(owner_db):
    db, _ = owner_db
    async with client() as c:
        row = (await c.get(URL)).json()["items"][0]
        body = answer(row, "left")
        for invalid in (
            {"answer": "great"},
            {"note": "Bad"},
            {"position": 501},
            {"played_reason": "bad"},
        ):
            result = await c.post(ROOT + "/answers", json={**body, **invalid})
            assert result.status_code == 422
        for market in db.query(FuturesMarket):
            market.name = "Changed " + market.name
        for grade in db.query(RankingGrade):
            grade.served_card_json = None
        db.commit()
        assert (await c.post(ROOT + "/answers", json=body)).status_code == 409
        assert db.query(RankingGrade).filter_by(surface=fc.SURFACE).count() == 0


def test_one_read_only_address():
    p = Path(__file__).resolve().parents[2] / "tools/admin/readonly_read.py"
    spec = spec_from_file_location("readonly_read", p)
    reader = module_from_spec(spec)
    spec.loader.exec_module(reader)
    assert reader.validate_request(EXPORT) == (EXPORT, "")
    with pytest.raises(reader.ReadOnlyRefusedError):
        reader.validate_request(EXPORT, method="POST")
    assert (
        inspect.signature(routes.export_fun_comparisons)
        .parameters["db"]
        .default.dependency
        is get_db
    )


@pytest.mark.asyncio
async def test_fresh_ranker_order_and_invalid_pairs_filtered(owner_db):
    from tests.test_daily_real_card_label_set_14562 import _AsyncSessionAdapter

    db, _ = owner_db
    today = daily_label_set.today_daily_date_str()
    a, b, c, d = fixture_keys(4)
    snapshot = SimpleNamespace(
        identity="fun-choice-rank:1",
        payload={
            "day": today,
            "pairs": [[a, reserved_key()], [a, b], [c, d], [], [None, a]],
        },
    )
    service.read_snapshot.return_value = SimpleNamespace(
        missing=False, ok=True, envelope=snapshot
    )
    loaded = await service.load(_AsyncSessionAdapter(db), 1)
    for pair, keys in zip(loaded.choices[:2], ({a, b}, {c, d}), strict=True):
        assert set(pair.left.keys() + pair.right.keys()) == keys
    assert await service._uncertain(_AsyncSessionAdapter(db), 2, today) == []
    assert await service._uncertain(_AsyncSessionAdapter(db), 1, "yesterday") == []


@pytest.mark.asyncio
async def test_export_access_and_no_row_spill(owner_db, monkeypatch):
    db, _ = owner_db
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", "r" * 40)
    monkeypatch.setenv("ADMIN_TOKEN", "w" * 40)
    async with client("r" * 40) as c:
        assert (await c.get(EXPORT)).json()["rows"] == []
        assert (await c.get(URL)).status_code == 403
    async with client("w" * 40) as c:
        assert (await c.get(EXPORT)).status_code == 403
    async with client() as c:
        item = (await c.get(URL)).json()["items"][0]
        assert (
            await c.post(ROOT + "/answers", json=answer(item, "both"))
        ).status_code == 200
        assert (
            fc.BATCH
            not in (
                await c.get("/api/admin/ranking/grades", params={"slate_id": fc.BATCH})
            ).text
        )
    async with client("r" * 40) as c:
        data = (await c.get(EXPORT)).json()
        assert data["count"] == 1
        assert data["rows"][0]["answer"] == "both"


@pytest.mark.parametrize(
    "answer,swapped",
    [("left", "right"), ("right", "left"), ("both", "both"), ("neither", "neither")],
)
def test_consistency_uses_identity_not_screen_side(answer, swapped):
    first = {
        "item_key": "one",
        "kind": "market",
        "left_keys": ["a"],
        "right_keys": ["b"],
        "repeat_of": None,
        "answer": answer,
    }
    replay = {
        "item_key": "two",
        "kind": "market",
        "left_keys": ["b"],
        "right_keys": ["a"],
        "repeat_of": "one",
        "answer": swapped,
    }
    assert service.consistency([first, replay]) == {"matched": 1, "compared": 1}
    assert service.consistency(
        [first, {**replay, "answer": next(k for k in fc.ENCODE if k != swapped)}]
    ) == {"matched": 0, "compared": 1}
    assert service.consistency([replay, first]) == {"matched": 0, "compared": 0}


def test_answer_evidence_keeps_only_valid_practice_identities():
    a, b = fixture_keys(2)
    evidence = {
        "kind": "market",
        "left_keys": [a],
        "right_keys": [b],
        "repeat_of": None,
    }
    assert service._evidence(dict(evidence, private="fiction")) == evidence
    for overrides in (
        dict(left_keys=[reserved_key()]),
        dict(left_keys=[a, b]),
        dict(left_keys=[b]),
        dict(kind="presentation"),
        dict(repeat_of="bad"),
    ):
        assert service._evidence({**evidence, **overrides}) is None
    for sides in (([a], [a, b]), ([a, b], [b])):
        assert service._evidence(
            dict(kind="presentation", left_keys=sides[0], right_keys=sides[1])
        )


@pytest.mark.parametrize(
    "title",
    [
        "Who wins the Lantern prize?",
        "Will Plum or Rose win?",
        "Which troupe wins?",
        "Will Bloom win? Or Rook?",
    ],
)
def test_open_fields_have_no_single_probability(title):
    assert not fc.Market("key", title, "stage", "keep").proposition()


def test_practice_identifier_can_include_colons():
    import hashlib

    keys = [f"fun:sample:orchard:{n}" for n in range(50)]
    assert [k for k in keys if fc.practice_key(k)] == [
        k for k in keys if hashlib.sha256(k.encode()).hexdigest()[0] not in "0123"
    ]


def test_different_terms_same_idea_and_new_lineups():
    from app.utils.fun_presentations import family, lineups

    keys = fixture_keys(10)
    movies = [
        fc.Market(
            keys[i], f"Will {name} be delayed beyond {2027+i}?", "entertainment", "keep"
        )
        for i, name in enumerate(
            ("Golden Leaf", "Bronze Moon", "Tiny Step", "Green Lamp")
        )
    ]
    extra = fc.Market(keys[4], "Will Lake be delayed beyond June?", "politics", "keep")
    game = lineups("day", movies + [extra], set())
    assert len(game) == 1
    used = tuple(sorted(m.key for m in game[0]))
    assert used == tuple(sorted(k.key for k in movies))
    assert not lineups("later", movies, {used})
    assert not family(extra)
    assert (
        family(
            fc.Market(
                keys[5], "Will AI prove the Wing theorem by June?", "tech", "keep"
            )
        )
        == "ai_math"
    )
    assert (
        family(
            fc.Market(
                keys[6], "Will the Hat theorem be solved this year?", "tech", "keep"
            )
        )
        == "math"
    )
    assert (
        family(
            fc.Market(
                keys[7], "Will Birch and Leaf get engaged in 2027?", "culture", "keep"
            )
        )
        == "engagements"
    )
    # A novel action across multiple subjects needs no hand-written family.
    books = [
        fc.Market(k, f"Will {name} release a picture book?", "arts", "keep")
        for k, name in zip(keys, ("Otter", "Fox", "Lark"))
    ]
    assert len(lineups("later", books, set())[0]) == 3


@pytest.mark.asyncio
async def test_preference_and_one_optional_member_omit_bound_to_saved_shape(owner_db):
    db, now = owner_db
    for i, name in enumerate(("Golden Leaf", "Bronze Moon", "Tiny Step", "Green Lamp")):
        row = db.get(FuturesMarket, i + 1)
        row.name = f"Will {name} be delayed beyond {2027+i}?"
        row.llm_sport_category = "entertainment"
        grade = (
            db.query(RankingGrade)
            .filter_by(item_key="fun:sample:" + row.external_id)
            .one()
        )
        grade.served_card_json = {"card": {"title": row.name}}
    db.commit()
    async with client() as c:
        rows = (await c.get(URL)).json()["items"]
        assert len(rows) == 50

        def width(r):
            return max(len(r["card"][x]["titles"]) for x in ("card_a", "card_b"))

        group = next(r for r in rows if width(r) == 4)
        single = next(r for r in rows if width(r) == 1)
        for r, n in ((single, 1), (group, 5), (group, 0), (group, False)):
            body = {**answer(r, "left"), "comparison_omit": n}
            assert (await c.post(ROOT + "/answers", json=body)).status_code == 422
        body = {**answer(group, "right"), "comparison_omit": 2}
        receipt = await c.post(ROOT + "/answers", json=body)
        assert receipt.status_code == 200 and receipt.json()["comparison_omit"] == 2
        assert (await c.post(ROOT + "/answers", json=body)).status_code == 200
        assert (
            await c.post(ROOT + "/answers", json={**body, "comparison_omit": 1})
        ).status_code == 409
        stored = (
            db.query(RankingGrade).filter_by(surface=fc.SURFACE).one().served_card_json
        )
        assert stored["card"] == group["card"]
        large = (
            "left_keys" if len(group["card"]["card_a"]["titles"]) == 4 else "right_keys"
        )
        first = (await c.get(EXPORT)).json()["rows"][0]
        assert (
            first["comparison_omit"] == 2
            and first[large] == stored["comparison"][large]
        )
        assert "Tiny Step" not in str(first)
        now[0] += timedelta(days=1)
        assert not any(width(r) == 4 for r in (await c.get(URL)).json()["items"])


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [38, 160])
@pytest.mark.parametrize("legacy", [False, True])
async def test_started_day_survives_new_order_and_group_rollout(
    owner_db, monkeypatch, size, legacy
):
    db, now = owner_db
    keys = fixture_keys(size)
    names = ["Topaz", "Fern", "Birch", "Spruce"]
    candidates = [
        fc.Market(
            k,
            (
                f"Will {names[i]} be delayed until June?"
                if i < 4
                else f"Will ship {i} arrive?"
            ),
            "movies" if i < 4 else str(i % 3),
            "dull",
        )
        for i, k in enumerate(keys)
    ]
    ordering = AsyncMock(return_value=[])
    monkeypatch.setattr(service, "_markets", AsyncMock(return_value=candidates))
    monkeypatch.setattr(service, "_uncertain", ordering)
    with monkeypatch.context() as old:
        old.setattr(fc, "lineups", lambda *args: [])
        if legacy:
            # Generate the original unspaced order exactly as it was served.
            old.setattr(fc, "_spaced", lambda day, rows, proposed, used: proposed)
        async with client() as c:
            first = (await c.get(URL)).json()["items"]
            assert len(first) == 50
            assert not db.query(RankingGrade).filter_by(surface=fc.SURFACE).count()
            for item in first[:4]:
                assert (
                    await c.post(ROOT + "/answers", json=answer(item, "left"))
                ).status_code == 200
    # The old server has no day plan. Remove it from the synthetic snapshots.
    if legacy:
        for row in db.query(RankingGrade).filter_by(surface=fc.SURFACE):
            row.served_card_json = {
                k: v for k, v in row.served_card_json.items() if k != "comparison_deal"
            }
        db.commit()
    ordering.return_value = [(keys[-1], keys[4]), (keys[-2], keys[5])]
    async with client() as c:
        reopened = await c.get(URL)
        assert reopened.status_code == 200
        payload = reopened.json()
        assert payload["already_completed"] == 4
        assert payload["items"] == first[4:]
        assert (
            await c.post(ROOT + "/answers", json=answer(first[4], "right"))
        ).status_code == 200
        # A started deal must not depend on the ranker's availability.
        ordering.side_effect = AssertionError("re-dealt a started batch")
        assert (await c.get(URL)).json()["items"] == first[5:]
        assert "comparison_deal" not in (await c.get(EXPORT)).text
        assert "comparison_deal" not in (await c.get(URL)).text
        snapshots = [
            r.served_card_json
            for r in db.query(RankingGrade).filter_by(surface=fc.SURFACE)
        ]
        assert sum("comparison_deal" in r for r in snapshots) == 1
        ordering.side_effect = None
        now[0] += timedelta(days=1)
        tomorrow = (await c.get(URL)).json()
        assert tomorrow["already_completed"] == 0 and len(tomorrow["items"]) == 50
        assert any(
            len(row["card"][side]["titles"]) == 4
            for side in ("card_a", "card_b")
            for row in tomorrow["items"]
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("damage", ["manifest", "evidence"])
async def test_corrupt_deal_never_restarts_the_day_or_blocks_other_sets(
    owner_db, damage
):
    db, _ = owner_db
    async with client() as c:
        card = (await c.get(URL)).json()["items"][0]
        assert (
            await c.post(ROOT + "/answers", json=answer(card, "left"))
        ).status_code == 200
        saved = db.query(RankingGrade).filter_by(surface=fc.SURFACE).one()
        if damage == "manifest":
            saved.served_card_json = dict(
                saved.served_card_json, comparison_deal={"day": "invalid"}
            )
        else:
            saved.served_card_json = dict(saved.served_card_json, comparison={})
        db.commit()
        assert (await c.get(URL)).status_code == 409
        assert (await c.get(SUMMARY)).status_code == 409
        listed = (await c.get(WEB)).json()
        option = next(b for b in listed["batches"] if b["batch_id"] == fc.BATCH)
        assert "restore" in option["unavailable_reason"]
        assert option["total_items"] == 0 and not option["start_here"]
        assert any(slot["id"] == fc.BATCH for slot in listed["inbox_order"])
        assert "comparison_deal" not in str(listed)
        assert (await c.get(EXPORT)).json()["count"] == (
            1 if damage == "manifest" else 0
        )
        assert (
            await c.post(ROOT + "/answers", json=answer(card, "left"))
        ).status_code == 409
        assert db.query(RankingGrade).filter_by(surface=fc.SURFACE).count() == 1


@pytest.mark.asyncio
async def test_deal_keeps_original_words_after_market_rename(owner_db):
    db, now = owner_db
    for vote in db.query(RankingGrade).all():
        vote.served_card_json = None
    db.commit()
    async with client() as c:
        original = (await c.get(URL)).json()["items"]
        assert len(original) == 50
        for card in original[:3]:
            assert (
                await c.post(ROOT + "/answers", json=answer(card, "left"))
            ).status_code == 200
        for market in db.query(FuturesMarket).all():
            market.name = "Updated " + market.name
        db.commit()
        resumed = (await c.get(URL)).json()
        assert resumed["already_completed"] == 3
        assert resumed["items"] == original[3:]
        listed = (await c.get(WEB)).json()
        option = next(b for b in listed["batches"] if b["batch_id"] == fc.BATCH)
        assert option["completed_count"] == 3
        assert "unavailable_reason" not in option
        assert (
            await c.post(ROOT + "/answers", json=answer(original[3], "both"))
        ).status_code == 200
        assert "Orchard" not in (await c.get(EXPORT)).text
        now[0] += timedelta(days=1)
        tomorrow = (await c.get(URL)).json()
        assert tomorrow["already_completed"] == 0
        assert "Updated" in str(tomorrow["items"])


def test_deal_cannot_change_words_positions_or_training_scope():
    roster = [
        fc.Market(k, f"Will vessel {i} cross?", "", "keep")
        for i, k in enumerate(fixture_keys(110))
    ]
    cards = fc.deck("today", roster, set(), [])
    batch = service.DailyDeck("today", {}, cards, [])
    assert service._restore("today", roster, batch.manifest()) == cards
    assert service._restore("tomorrow", roster, batch.manifest()) == []
    assert service._restore("today", [], batch.manifest()) == []
    for change in ("short", "order", "title", "id", "prompt"):
        plan = batch.manifest()
        rows = plan["rows"]
        candidates = list(roster)
        if change == "short":
            rows.pop()
        elif change == "order":
            rows.reverse()
        elif change == "title":
            plan["titles"][rows[0]["left_keys"][0]] = "Will Elm take the prize?"
        elif change == "id":
            rows[0]["left_keys"] = [reserved_key()]
        else:
            rows[0]["prompts"][0] = "Changed"
        assert service._restore("today", candidates, plan) == []


@pytest.mark.asyncio
async def test_effective_owner_can_save_and_resume_comparisons(owner_db, monkeypatch):
    from app.models.models import User
    from app.routes import admin_utils

    db, _ = owner_db
    user = db.get(User, 1)
    user.access_level = "reader"
    db.commit()
    monkeypatch.setattr(admin_utils, "_admin_user_ids", lambda: {user.id})
    monkeypatch.setattr(admin_utils, "_admin_user_emails", set)

    async def identity(request, db=None):
        return user.id, user.email, admin_utils.effective_access_level(user), ""

    monkeypatch.setattr(admin_utils, "_resolve_account_identity", identity)
    async with client() as c:
        data = (await c.get(URL)).json()
        first, second = data["items"][:2]
        for item in (first, first, second):
            res = await c.post(ROOT + "/answers", json=answer(item, "right"))
            assert res.status_code == 200, res.text
            assert res.json()["item_key"] == item["item_key"]
        assert (await c.get(URL)).json()["items"] == data["items"][2:]
        assert (await c.get(EXPORT)).json()["count"] == 2
    assert db.query(RankingGrade).filter_by(surface=fc.SURFACE).count() == 2
    assert user.access_level == "reader"


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["lost_owner", "pending_deletion", "email_admin"])
async def test_stale_owner_stamp_cannot_save_a_comparison(
    owner_db, monkeypatch, change
):
    from app.models.models import User
    from app.routes import admin_utils

    db, now = owner_db
    user = db.get(User, 1)
    monkeypatch.setattr(admin_utils, "_admin_user_ids", set)
    monkeypatch.setattr(admin_utils, "_admin_user_emails", set)
    async with client() as c:
        first = (await c.get(URL)).json()["items"][0]

        async def stale(request, db=None):
            return user.id, user.email, "owner", ""

        monkeypatch.setattr(admin_utils, "_resolve_account_identity", stale)
        if change == "pending_deletion":
            user.deletion_retry_at = now[0]
            monkeypatch.setattr(admin_utils, "_admin_user_ids", lambda: {user.id})
        else:
            user.access_level = "reader"
            if change == "email_admin":
                monkeypatch.setattr(
                    admin_utils, "_admin_user_emails", lambda: {user.email}
                )
        db.commit()
        res = await c.post(ROOT + "/answers", json=answer(first, "left"))
        assert res.status_code == 403
    assert not db.query(RankingGrade).filter_by(surface=fc.SURFACE).count()


@pytest.mark.asyncio
@pytest.mark.parametrize("groups", [True, False])
async def test_no_plan_never_chooses_between_different_matching_orders(
    owner_db, monkeypatch, groups
):
    """A late ranking can change the tail even if all seven leading keys match."""
    db, now = owner_db
    keys = fixture_keys(160)
    plants = ("Juniper", "Fern", "Birch", "Spruce", "Pine", "Palm", "Elm")
    films = ("Jade", "Onyx", "Flint", "Marble")
    markets = []
    for i, k in enumerate(keys):
        if i < 14:
            title = f"Will {plants[i // 2]} bloom in garden {i}?"
        elif i < 18 and groups:
            title = f"Will {films[i - 14]} be delayed until June?"
        else:
            title = f"Will ship {i} arrive?"
        grade = ("great", "keep")[i % 2] if i < 14 else "dull"
        markets.append(fc.Market(k, title, "movies", grade))
    ordering = AsyncMock(return_value=[])
    monkeypatch.setattr(service, "_markets", AsyncMock(return_value=markets))
    monkeypatch.setattr(service, "_uncertain", ordering)
    async with client() as c:
        with monkeypatch.context() as old:
            old.setattr(fc, "lineups", lambda *args: [])
            old.setattr(fc, "_spaced", lambda day, rows, proposed, used: proposed)
            first = (await c.get(URL)).json()["items"]
            for item in first[:4]:
                assert (
                    await c.post(ROOT + "/answers", json=answer(item, "left"))
                ).status_code == 200
        saved = db.query(RankingGrade).filter_by(surface=fc.SURFACE)
        assert saved.count() == 4
        for vote in saved:
            vote.served_card_json = {
                k: v for k, v in vote.served_card_json.items() if k != "comparison_deal"
            }
        db.commit()

        # Recovery must compare only schedules available before plans existed.
        def unexpected_spacing(*args):
            raise AssertionError("reconstructed an old day with the new scheduler")

        monkeypatch.setattr(fc, "_spaced", unexpected_spacing)
        ordering.return_value = [(keys[i], keys[i + 1]) for i in range(30, 54, 2)]
        day = daily_label_set.today_daily_date_str()
        alternate = fc.deck(
            day,
            markets,
            set(),
            ordering.return_value,
            include_groups=False,
            legacy=True,
        )
        other = [
            choice.item(day, j)["item_key"] for j, choice in enumerate(alternate, 1)
        ]
        original = [row["item_key"] for row in first]
        assert other[:7] == original[:7] and other[7] != original[7]
        for url in [URL, SUMMARY]:
            assert (await c.get(url)).status_code == 409
        listed = (await c.get(WEB)).json()
        option = next(x for x in listed["batches"] if x["batch_id"] == fc.BATCH)
        assert "restore" in option["unavailable_reason"] and not option["start_here"]
        assert (
            await c.post(ROOT + "/answers", json=answer(first[4], "left"))
        ).status_code == 409
        assert saved.count() == 4 and (await c.get(EXPORT)).json()["count"] == 4
        # Equivalent reconstructions are safe. A successful next save pins the order.
        ordering.return_value = []
        recovered = (await c.get(URL)).json()
        assert recovered["already_completed"] == 4 and recovered["items"] == first[4:]
        assert (
            await c.post(ROOT + "/answers", json=answer(first[4], "right"))
        ).status_code == 200
        assert saved.count() == 5
        ordering.side_effect = AssertionError(
            "pinned day must not ask for another order"
        )
        assert (await c.get(URL)).json()["items"] == first[5:]


@pytest.fixture
def new_picks(owner_db, tmp_path, monkeypatch):
    """A separate set with exactly the saved shape the normal inbox uses."""
    import json
    from app.utils import fun_label_batch

    db, now = owner_db
    keys = fixture_keys(201)[180:]
    # Include a reserved identity distinct from the original fixture.
    keys.append(
        next(
            f"fun:sample:extra-{i}"
            for i in count()
            if not fc.practice_key(f"fun:sample:extra-{i}")
        )
    )
    source = [[*key.split(":", 2)[1:], i] for i, key in enumerate(keys, 1001)]
    manifest = tmp_path / "new.json"
    manifest.write_text(json.dumps(source))
    monkeypatch.setattr(service, "BASELINE_MANIFEST", manifest)
    monkeypatch.setattr(fun_label_batch, "BASELINE_MANIFEST", manifest)
    for venue, ext, mid in source:
        db.add(
            FuturesMarket(
                id=mid,
                source=venue,
                external_id=ext,
                name=f"Will Orchard reach new target {mid}?",
                status="open",
                llm_sport_category="culture",
                resolution_date=now[0] + timedelta(days=7),
            )
        )
    db.commit()
    return db, now, keys


@pytest.mark.asyncio
async def test_new_picks_flow_to_later_comparisons_and_restore_the_deal(new_picks):
    from app.utils.fun_label_batch import FUN_BASELINE

    db, now, keys = new_picks
    async with client() as c:
        original = (await c.get(URL)).json()["items"]
        items = (await c.get(f"{ROOT}/batch/{FUN_BASELINE}")).json()["items"]
        assert {item["item_key"] for item in items} == set(keys)
        for i, item in enumerate(items):
            body = dict(
                answer(item, "great" if i % 2 else "keep", labels=False),
                batch_id=FUN_BASELINE,
            )
            if i == 0:
                bad_body = {
                    **body,
                    "comparison_labels": [c["label"] for c in fc.CHOICES],
                }
                assert (await c.post(ROOT + "/answers", json=bad_body)).status_code == 422
            r = await c.post(ROOT + "/answers", json=body)
            assert r.status_code == 200, r.text
        # Ordinary grades use the database clock. Align the fixture with
        # the frozen Pacific inbox clock before advancing it.
        for grade in db.query(RankingGrade).filter_by(slate_id=FUN_BASELINE):
            grade.graded_at = now[0]
        db.commit()
        assert (await c.get(URL)).json()["items"] == original
        now[0] += timedelta(days=1)
        deck = (await c.get(URL)).json()["items"]
        assert len(deck) == 50 and "new target" in str(deck)
        assert "new target 1022" not in str(deck)
        assert (
            await c.post(ROOT + "/answers", json=answer(deck[0], "both"))
        ).status_code == 200
        for row in db.query(FuturesMarket).filter(FuturesMarket.id >= 1001):
            row.name = "Changed after first save"
            row.status = "closed"
        db.commit()
        assert (await c.get(URL)).json()["items"] == deck[1:]
        now[0] += timedelta(days=1)
        assert "new target" not in str((await c.get(URL)).json()["items"])


@pytest.mark.asyncio
async def test_new_practice_needs_exact_source_vote_card_and_open_day(new_picks):
    from tests.test_daily_real_card_label_set_14562 import _AsyncSessionAdapter

    db, now, keys = new_picks
    cutoff = datetime(2025, 3, 9, 8, tzinfo=timezone.utc)
    # The spring clock change gives this day only 23 hours.
    end = cutoff + timedelta(hours=23)
    for i, key in enumerate(keys):
        market = db.get(FuturesMarket, 1001 + i)
        snap = {
            "item_key": key,
            "position": i + 1,
            "kind": "keep_fix_drop",
            "card": {"title": market.name},
        }
        vote = RankingGrade(
            slate_id=service.FUN_BASELINE,
            surface=SURFACE_LABEL_TRIAGE,
            grader="user:1",
            expert=True,
            position=i + 1,
            item_key=key,
            grade="shareable",
            graded_at=cutoff - timedelta(seconds=1),
            served_card_json=snap,
        )
        if i == 0:
            market.resolution_date = end
        if i == 1:
            vote.grader = "user:2"
        if i == 2:
            vote.expert = False
        if i == 3:
            vote.graded_at = cutoff
        if i == 4:
            vote.served_card_json = None
        if i == 5:
            snap["snapshot"] = "rebuilt_at_answer"
        if i == 6:
            snap["card"]["title"] = "Different words"
        if i == 7:
            snap["item_key"] = keys[0]
        if i == 8:
            snap["position"] = 1
        if i == 9:
            snap["kind"] = "other"
        if i == 10:
            market.resolution_date = end - timedelta(seconds=1)
        if i == 11:
            market.resolution_date = None
        if i == 12:
            market.status = "closed"
        if i == 13:
            market.settled_at = cutoff
        if i == 14:
            market.external_id = "changed"
        if i == 15:
            market.source = "elsewhere"
        if i == 16:
            vote.slate_id = "unknown"
        if i == 17:
            vote.surface = "other"
        if i == 18:
            market.name = snap["card"]["title"] = "Odds of a ribbon"
        if i == 19:
            snap["card"] = None
        if i == 20:
            vote.grade = "great"
        db.add(vote)
    db.commit()
    actual = await service._new_picks(
        _AsyncSessionAdapter(db), "user:1", cutoff, restoring=False
    )
    assert {m.key: m.grade for m in actual} == {keys[0]: "keep", keys[20]: "great"}


def prior_pick(db, now, key, mid, answer="keep", *, invalid=False, position=1, saved=1):
    title = db.get(FuturesMarket, mid).name
    item = dict(
        item_key=key, position=saved, kind="keep_fix_drop", card={"title": title}
    )
    db.add(
        RankingGrade(
            slate_id=service.FUN_BASELINE,
            surface=SURFACE_LABEL_TRIAGE,
            grader="user:1",
            expert=True,
            position=position,
            item_key=key,
            grade=encode_label_grade(SURFACE_LABEL_TRIAGE, answer),
            graded_at=now[0] - timedelta(days=1),
            served_card_json={"snapshot": "missing"} if invalid else item,
        )
    )
    db.flush()


@pytest.mark.asyncio
async def test_new_picks_position_bounds_for_dealing_resuming_and_export(new_picks):
    import hashlib
    from tests.test_daily_real_card_label_set_14562 import _AsyncSessionAdapter

    db, now, keys = new_picks
    cases = [
        (1, 1),
        (500, 500),
        (1, True),
        (1, 1.0),
        (0, 0),
        (-1, -1),
        (501, 501),
        (1, 2),
    ]
    expected = {}
    for i, (position, saved) in enumerate(cases):
        key = keys[i]
        title = db.get(FuturesMarket, 1001 + i).name
        prior_pick(db, now, key, 1001 + i, position=position, saved=saved)
        expected[key] = hashlib.sha256(title.encode()).hexdigest() if i < 2 else None
    db.commit()
    async with client() as c:
        response = await c.get(
            ROOT + "/answers-export", params={"batch_id": service.FUN_BASELINE}
        )
        assert response.status_code == 200
        rows = response.json()["rows"]
        assert {r["item_key"]: r["saved_title_sha256"] for r in rows} == expected
    for restoring in (False, True):
        markets = await service._new_picks(
            _AsyncSessionAdapter(db), "user:1", now[0], restoring=restoring
        )
        assert {m.key for m in markets} == set(keys[:2])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "position,saved", [(True, 1), (1.0, 1), ("1", "1"), (None, None)]
)
async def test_bad_new_pick_row_position_before_database_coercion(
    new_picks, position, saved
):
    from app.utils.fun_label_batch import saved_title_sha256

    db, now, keys = new_picks
    key = keys[0]
    m = db.get(FuturesMarket, 1001)
    item = dict(
        item_key=key, position=saved, kind="keep_fix_drop", card={"title": m.name}
    )
    # SQLite stores True and 1.0 as integers. Inject the original types directly.
    votes = SimpleNamespace(all=lambda: [(key, "great", position, item)])
    records = SimpleNamespace(
        all=lambda: [(m.source, m.external_id, m.id, m.name, m.llm_sport_category)]
    )
    adapter = SimpleNamespace(execute=AsyncMock(side_effect=[votes, records]))
    assert not await service._new_picks(adapter, "user:1", now[0], restoring=False)
    grade = RankingGrade(
        surface=SURFACE_LABEL_TRIAGE,
        item_key=key,
        position=position,
        served_card_json=item,
    )
    assert saved_title_sha256(grade) is None


@pytest.mark.asyncio
async def test_latest_vote_including_broken_snapshot_wins(new_picks):
    from tests.test_daily_real_card_label_set_14562 import _AsyncSessionAdapter

    db, now, keys = new_picks
    for i, key in enumerate(keys[:2]):
        prior_pick(db, now, key, 1001 + i)
        prior_pick(db, now, key, 1001 + i, "great", invalid=bool(i))
    db.commit()
    rows = await service._new_picks(
        _AsyncSessionAdapter(db), "user:1", now[0], restoring=True
    )
    assert [(m.key, m.grade) for m in rows] == [(keys[0], "great")]


@pytest.mark.asyncio
async def test_old_day_without_a_plan_cannot_use_an_additional_source(new_picks):
    db, now, keys = new_picks
    async with client() as c:
        deck = (await c.get(URL)).json()["items"]
        assert (
            await c.post(ROOT + "/answers", json=answer(deck[0], "left"))
        ).status_code == 200
        saved = db.query(RankingGrade).filter_by(surface=fc.SURFACE).one()
        saved.served_card_json = {
            k: v for k, v in saved.served_card_json.items() if k != "comparison_deal"
        }
        db.commit()
        expected = (await c.get(URL)).json()["items"]
        assert expected == deck[1:]
        for i, key in enumerate(keys[:-1]):
            prior_pick(db, now, key, 1001 + i, "great" if i % 2 else "keep")
        db.commit()
        assert (await c.get(URL)).json()["items"] == expected


@pytest.mark.asyncio
async def test_restoring_does_not_accept_a_pair_of_swapped_catalog_ids(new_picks):
    from tests.test_daily_real_card_label_set_14562 import _AsyncSessionAdapter

    db, now, keys = new_picks
    for i, key in enumerate(keys[:3]):
        prior_pick(db, now, key, 1001 + i)
    db.commit()
    first, second = [db.get(FuturesMarket, mid) for mid in (1001, 1002)]
    # Both external IDs are valid and both have practice votes.
    first.external_id = "temporary"
    db.flush()
    second.external_id = keys[0].split(":", 2)[2]
    db.flush()
    first.external_id = keys[1].split(":", 2)[2]
    db.commit()
    rows = await service._new_picks(
        _AsyncSessionAdapter(db), "user:1", now[0], restoring=True
    )
    assert [m.key for m in rows] == [keys[2]]


@pytest.mark.asyncio
async def test_saved_both_answer_from_prior_label_stays_valid_on_export_and_consistency(
    owner_db,
):
    """Saved 'both' grades remain valid even when older snapshots carry the prior label."""
    db, now = owner_db
    legacy_choices = [
        {"value": "left", "label": "Left", "hint": ""},
        {"value": "right", "label": "Right", "hint": ""},
        {"value": "both", "label": "Both are great", "hint": ""},
        {"value": "neither", "label": "Neither", "hint": ""},
    ]
    a, b = fixture_keys(2)
    orig_key = "choice-" + "a" * 64
    repeat_key = "choice-" + "b" * 64
    prior_time = now[0] - timedelta(days=1)
    db.add(
        RankingGrade(
            slate_id=fc.BATCH,
            surface=fc.SURFACE,
            grader="user:1",
            expert=True,
            position=1,
            item_key=orig_key,
            grade=fc.ENCODE["both"],
            graded_at=prior_time,
            served_card_json={
                "comparison": {
                    "kind": "market",
                    "left_keys": [a],
                    "right_keys": [b],
                    "repeat_of": None,
                },
                "choices": legacy_choices,
            },
        )
    )
    db.add(
        RankingGrade(
            slate_id=fc.BATCH,
            surface=fc.SURFACE,
            grader="user:1",
            expert=True,
            position=2,
            item_key=repeat_key,
            grade=fc.ENCODE["both"],
            graded_at=prior_time + timedelta(minutes=5),
            served_card_json={
                "comparison": {
                    "kind": "market",
                    "left_keys": [b],
                    "right_keys": [a],
                    "repeat_of": orig_key,
                },
                "choices": legacy_choices,
            },
        )
    )
    db.commit()

    async with client() as c:
        exported = (await c.get(EXPORT)).json()
        assert exported["count"] == 2
        assert [row["answer"] for row in exported["rows"]] == ["both", "both"]
        assert exported["consistency"] == {"compared": 1, "matched": 1}

        data = (await c.get(URL)).json()
        assert [choice["label"] for choice in data["choices"]] == [
            "Left",
            "Right",
            "Both are good",
            "Neither",
        ]
        res = await c.post(f"{ROOT}/answers", json=answer(data["items"][0], "both"))
        assert res.status_code == 200
        assert res.json()["answer"] == "both"
        saved = (
            db.query(RankingGrade)
            .filter_by(item_key=data["items"][0]["item_key"])
            .one()
        )
        assert saved.grade == fc.ENCODE["both"]
        assert saved.served_card_json["choices"] == fc.CHOICES


@pytest.mark.asyncio
@pytest.mark.parametrize("first_answer", ["both", "left"])
async def test_in_progress_same_day_deal_survives_label_transition(
    owner_db, monkeypatch, first_answer
):
    """A same-day deal created before the label rename resumes, retries, and saves cleanly."""
    db, _ = owner_db
    # Simulate base revision serving the prior display label when the deal started.
    with monkeypatch.context() as mp:
        mp.setattr(fc, "CHOICES", fc._KEY_CHOICES)
        async with client() as c:
            before = (await c.get(URL)).json()
            assert len(before["items"]) == 50
            first_item = before["items"][0]
            second_item = before["items"][1]
            save_first = await c.post(
                f"{ROOT}/answers", json=answer(first_item, first_answer)
            )
            assert save_first.status_code == 200
            assert (
                db.query(RankingGrade)
                .filter_by(surface=fc.SURFACE, item_key=first_item["item_key"])
                .one()
                .served_card_json["choices"]
                == fc._KEY_CHOICES
            )

    new_choices = fc.CHOICES
    assert [x["label"] for x in new_choices] == [
        "Left",
        "Right",
        "Both are good",
        "Neither",
    ]

    async with client() as c:
        reopened = await c.get(URL)
        assert reopened.status_code == 200
        data = reopened.json()
        assert data["already_completed"] == 1
        assert len(data["items"]) == 49
        assert [x["label"] for x in data["choices"]] == [
            "Left",
            "Right",
            "Both are good",
            "Neither",
        ]
        assert data["items"][0]["item_key"] == second_item["item_key"]

        # Summary remains available.
        summary = await c.get(SUMMARY)
        assert summary.status_code == 200
        assert summary.json()["done_count"] == 1

        # Idempotent retry of the already-saved first answer from a stale tab
        # (omitting comparison_labels, matching 58bb2a1046) succeeds without
        # mutating the saved prior-label snapshot.
        retry_stale = await c.post(
            f"{ROOT}/answers", json=answer(first_item, first_answer, labels=False)
        )
        assert retry_stale.status_code == 200
        assert (
            db.query(RankingGrade)
            .filter_by(surface=fc.SURFACE, item_key=first_item["item_key"])
            .one()
            .served_card_json["choices"]
            == fc._KEY_CHOICES
        )

        # Submitting card 2 from a stale tab (omitting comparison_labels or sending
        # the retired label list) requires refresh instead of storing mismatched wording.
        for stale_labels in (False, [x["label"] for x in fc._KEY_CHOICES]):
            stale_next = await c.post(
                f"{ROOT}/answers",
                json=answer(second_item, "both", labels=stale_labels),
            )
            assert stale_next.status_code == 409
            assert (
                db.query(RankingGrade)
                .filter_by(surface=fc.SURFACE, item_key=second_item["item_key"])
                .one_or_none()
                is None
            )

        # Conflicting answer for the same item_key is still rejected.
        conflict_ans = "right" if first_answer != "right" else "left"
        assert (
            await c.post(f"{ROOT}/answers", json=answer(first_item, conflict_ans))
        ).status_code == 409

        # Saving the next comparison after refresh succeeds and records the new CHOICES snapshot.
        next_save = await c.post(f"{ROOT}/answers", json=answer(second_item, "both"))
        assert next_save.status_code == 200
        saved_second = (
            db.query(RankingGrade)
            .filter_by(surface=fc.SURFACE, item_key=second_item["item_key"])
            .one()
        )
        assert saved_second.served_card_json["choices"] == new_choices

        # Genuinely changed card / stale item_key is still rejected with 409.
        tampered = {**data["items"][1], "item_key": "choice-" + "f" * 64}
        assert (
            await c.post(f"{ROOT}/answers", json=answer(tampered, "left"))
        ).status_code == 409


@pytest.mark.asyncio
async def test_stale_tab_card_one_without_labels_requires_refresh(owner_db):
    """A stale tab on card 1 (zero prior saves) cannot silently store new wording."""
    db, _ = owner_db
    async with client() as c:
        first_item = (await c.get(URL)).json()["items"][0]
        for stale_labels in (False, [x["label"] for x in fc._KEY_CHOICES]):
            res = await c.post(
                f"{ROOT}/answers",
                json=answer(first_item, "both", labels=stale_labels),
            )
            assert res.status_code == 409
            assert db.query(RankingGrade).filter_by(surface=fc.SURFACE).count() == 0

        ok = await c.post(f"{ROOT}/answers", json=answer(first_item, "both"))
        assert ok.status_code == 200
        saved = (
            db.query(RankingGrade)
            .filter_by(surface=fc.SURFACE, item_key=first_item["item_key"])
            .one()
        )
        assert saved.served_card_json["choices"] == fc.CHOICES


def test_format_trial_presentation_receipt_survives_label_transition(monkeypatch):
    """An offline presentation receipt captured with the prior label replays cleanly."""
    import importlib

    tools_dir = str(Path(__file__).resolve().parents[2] / "tools" / "exceptional")
    monkeypatch.syspath_prepend(tools_dir)
    format_trial = importlib.import_module("format_trial")

    keys = fixture_keys(4)
    markets = [
        fc.Market(keys[i], f"Will vessel {i} cross the strait?", f"topic-{i % 3}", "keep")
        for i in range(4)
    ]
    catalog = {m.key: m for m in markets}
    pair = fc.Choice(
        "presentation",
        fc.Side("How likely is this?", (markets[0],)),
        fc.Side("Which is more likely?", (markets[0], markets[1])),
    )
    now_dt = datetime(2025, 3, 9, 9, tzinfo=timezone.utc)
    # Build receipt using prior label hash (identical to 58bb2a1046).
    captured_offers = format_trial.offers("2025-03-09", [pair], captured=now_dt)
    replayed = format_trial._verify_offers(captured_offers, catalog, now_dt)
    assert replayed[0]["item_key"] == captured_offers[0]["item_key"]

    # Mutating a card title must still be rejected by _verify_offers.
    mutated_catalog = {
        **catalog,
        markets[1].key: fc.Market(
            markets[1].key, "Will vessel 1 dock somewhere else?", "topic-1", "keep"
        ),
    }
    with pytest.raises(ValueError, match="Presentation titles or dealer receipt changed"):
        format_trial._verify_offers(captured_offers, mutated_catalog, now_dt)


@pytest.mark.asyncio
async def test_comparison_answers_endpoint_and_guards(owner_db):
    """Dedicated /comparison-answers endpoint enforces labels, owner auth, and batch scope."""
    db, _ = owner_db
    async with client() as c:
        items = (await c.get(URL)).json()["items"]
        first_item = items[0]
        body = answer(first_item, "both")

        # Stale or missing labels are rejected with 409 and write nothing.
        for bad_labels in (False, [x["label"] for x in fc._KEY_CHOICES]):
            res = await c.post(
                COMPARE_ANSWERS, json=answer(first_item, "both", labels=bad_labels)
            )
            assert res.status_code == 409
            assert db.query(RankingGrade).filter_by(surface=fc.SURFACE).count() == 0

        # A batch that holds no comparisons is rejected with 422.
        assert (
            await c.post(
                COMPARE_ANSWERS, json={**body, "batch_id": "label-triage-daily-dated"}
            )
        ).status_code == 422

        # Owner save with matching labels succeeds and stores current wording.
        ok = await c.post(COMPARE_ANSWERS, json=body)
        assert ok.status_code == 200
        assert ok.json()["answer"] == "both"
        saved = (
            db.query(RankingGrade)
            .filter_by(surface=fc.SURFACE, item_key=first_item["item_key"])
            .one()
        )
        assert saved.served_card_json["choices"] == fc.CHOICES

        # Idempotent retry succeeds; conflicting retry returns 409.
        assert (await c.post(COMPARE_ANSWERS, json=body)).status_code == 200
        assert (
            await c.post(COMPARE_ANSWERS, json=answer(first_item, "left"))
        ).status_code == 409

    for role in ("reader", "other"):
        async with client(role) as c:
            assert (await c.post(COMPARE_ANSWERS, json=body)).status_code == 403


def test_grade_sorting_handles_mixed_naive_and_utc_timestamps():
    """Mixed offset-naive and UTC-aware graded_at rows sort cleanly by UTC instant."""
    early_naive = datetime(2025, 3, 9, 9, 0, 0)  # naive -> treated as 09:00Z
    late_aware = datetime(2025, 3, 9, 9, 5, 0, tzinfo=timezone.utc)
    mid_aware = datetime(2025, 3, 9, 9, 2, 0, tzinfo=timezone.utc)

    def _row(rid: int, item_key: str, grade: str, graded_at: datetime, *, is_check: bool = False):
        return SimpleNamespace(
            id=rid,
            slate_id="slate-mixed-ts",
            surface=SURFACE_LABEL_TRIAGE,
            grader="user:1",
            expert=True,
            position=1,
            item_key=item_key,
            grade=grade,
            note=None,
            graded_at=graded_at,
            served_card_json={"is_check": True, "check_kind": "planted"} if is_check else None,
        )

    real_rows = [
        _row(1, "item-1", "great", late_aware),
        _row(2, "item-1", "interesting", early_naive),
    ]
    check_rows = [
        _row(3, "chk-1", "dull", mid_aware, is_check=True),
        _row(4, "chk-1", "shareable", early_naive, is_check=True),
    ]

    # _decode_grade_row decodes SURFACE_LABEL_TRIAGE DB codes:
    # "interesting" -> "fix", "shareable" -> "keep".
    assert [r["grade"] for r in routes.first_grades(real_rows)] == ["fix"]
    assert [r["grade"] for r in routes.latest_grades(real_rows)] == ["great"]
    scored = {
        r["item_key"]: r["grade"]
        for r in routes.grades_for_label_scoring(real_rows + check_rows)
    }
    assert scored == {"item-1": "great", "chk-1": "keep"}

"""Owner-only fun labels. Only fictional catalogs and answers in serving tests."""

import hashlib
import json
import re

import httpx
import pytest

from app.main import app
from app.models.models import FuturesMarket, RankingGrade
from app.routes import admin_ranking_eval as routes
from app.utils import fun_label_batch as fun
from app.utils.unified_labeling import build_batch_payload, encode_label_grade
from tests.test_daily_real_card_label_set_14562 import (
    _AsyncSessionAdapter,
    _install_auth_and_db,
    _setup_db,
)

ROOT = "/api/admin/ranking/label"


def test_manifest_is_ids_only_and_fits_the_existing_inbox():
    data = json.loads(fun.MANIFEST.read_text())
    assert set(data) == {"S", "D", "pairs"}
    assert len(data["S"]) == 200
    singles, pairs = fun.fun_manifest()
    assert len(data["D"]) == 110
    assert len(singles) == 276 and len(pairs) == 85
    assert sum(len(finders) == 2 for finders in singles.values()) == 34
    assert len({fun.fun_item_key(k) for k in singles}) == len(singles)
    assert len({fun.fun_item_key(*pair) for pair in pairs}) == len(pairs)
    for venue, key in set(singles).union(*pairs):
        assert len(fun.fun_item_key((venue, key))) <= 120
        assert venue in {"kalshi", "polymarket"}
        assert re.fullmatch(r"[a-zA-Z0-9_.-]+", key)
    assert all(re.fullmatch(r"[a-zA-Z _-]{1,50}", cls) for cls in pairs.values())


def test_round_two_is_one_unattributed_list_of_new_market_ids():
    entries = json.loads(fun.ROUND_TWO_MANIFEST.read_text())
    assert isinstance(entries, list)
    assert len(entries) == len(set(map(tuple, entries))) == 243
    singles, pairs = fun.fun_manifest()
    previous = set(singles).union(*pairs)
    for venue, key in entries:
        assert venue in {"kalshi", "polymarket", "odds_api"}
        assert re.fullmatch(r"[a-zA-Z0-9_.:-]+", key)
        assert len(fun.fun_item_key((venue, key))) <= 120
        assert (venue, key) not in previous


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    db, owner, helper, admin = _setup_db()
    admin.access_level = "admin"
    FuturesMarket.__table__.create(db.bind, checkfirst=True)
    left = ["kalshi", "orchard"]
    right = ["polymarket", "orchard"]
    missing = ["kalshi", "missing"]
    placeholder = ["kalshi", "empty"]
    rows = [left, right] + [["kalshi", f"orchard-{i}"] for i in range(10)]
    for i, (venue, key) in enumerate(rows):
        db.add(
            FuturesMarket(id=i + 1, source=venue, external_id=key, name=f"Orchard {i}")
        )
    db.add(FuturesMarket(id=30, source="kalshi", external_id="empty", name="<blank>"))
    db.commit()
    path = tmp_path / "fake.json"
    path.write_text(
        json.dumps(
            {
                "S": [left, missing, placeholder],
                "D": rows,
                "pairs": [
                    ["Rivals", left, right],
                    ["Rivals", right, left],
                    ["Rivals", missing, left],
                    ["Rivals", right, placeholder],
                ],
            }
        )
    )
    monkeypatch.setattr(fun, "MANIFEST", path)
    new = [["kalshi", f"meadow-{i}"] for i in range(12)]
    for i, (venue, key) in enumerate(new):
        db.add(
            FuturesMarket(id=40 + i, source=venue, external_id=key, name=f"Meadow {i}")
        )
    db.commit()
    next_path = tmp_path / "second.json"
    next_path.write_text(json.dumps([*new, new[0], left, missing, placeholder]))
    monkeypatch.setattr(fun, "ROUND_TWO_MANIFEST", next_path)
    routes._reset_label_l1_caches_for_tests()
    _install_auth_and_db(monkeypatch, db, {"o": owner, "h": helper, "a": admin})
    try:
        yield db
    finally:
        app.dependency_overrides.clear()
        routes._reset_label_l1_caches_for_tests()
        db.close()


@pytest.mark.asyncio
async def test_stable_identity_and_blind_title_only_cards(catalog):
    db = _AsyncSessionAdapter(catalog)
    singles, pairs = fun.fun_manifest()
    assert singles[("kalshi", "orchard")] == {"S", "D"}
    assert len(pairs) == 3
    a, b = next(iter(pairs))
    assert fun.FUN_SINGLES == "label-fun-or-not-v1"
    assert not fun.FUN_PAIRS.startswith("label-fun-or-not")
    assert fun.fun_item_key(a) == "fun:kalshi:orchard"
    assert fun.fun_item_key(a, b) == fun.fun_item_key(b, a)
    specs = await fun.load_fun_specs(db)
    for bid, n in zip(fun.FUN_BATCHES, (12, 1, 12), strict=True):
        payload = build_batch_payload(bid, spec_override=specs[bid])
        assert payload["total_items"] == n
        assert payload["examples"] == []
        assert [c["value"] for c in payload["choices"]] == [
            "great",
            "keep",
            "fix",
            "dull",
            "drop",
        ]
        assert all(
            encode_label_grade(payload["surface"], c["value"])
            for c in payload["choices"]
        )
        assert not re.search(
            "finder|reserved|holdout|held_back|percent|attribution",
            json.dumps(payload),
        )
        for row in payload["items"]:
            card = row["card"]
            if bid == fun.FUN_PAIRS:
                assert card["context_line"] == "Rivals" and card["layout"] == "fun_pair"
                assert {card[s]["title"] for s in ("card_a", "card_b")} == {
                    "Orchard 0",
                    "Orchard 1",
                }
            else:
                assert not card["preview_rows"] and not card["probability_text"]
                assert not row.get("source") and not card.get("source")
    second = specs[fun.FUN_ROUND_TWO]
    assert second["title"] == second["short_label"] == "Fun or not · round 2"
    for field in ("intro", "choices", "surface", "question_kind", "instructions"):
        assert second[field] == specs[fun.FUN_SINGLES][field]
    expected = {f"fun:kalshi:meadow-{i}" for i in range(12)}
    assert [item["item_key"] for item in second["real_items"]] == sorted(
        expected, key=lambda key: hashlib.sha256(("order:" + key).encode()).digest()
    )
    assert all(
        item["card"]["title"].startswith("Meadow ") for item in second["real_items"]
    )
    assert all(
        item["prompt"] == "Would this be fun to play?" for item in second["real_items"]
    )
    catalog.get(FuturesMarket, 1).name = "New orchard"
    catalog.commit()
    updated = (await fun.load_fun_specs(db))[fun.FUN_SINGLES]["real_items"]
    assert (
        next(r for r in updated if r["item_key"] == fun.fun_item_key(a))["card"][
            "title"
        ]
        == "New orchard"
    )


@pytest.mark.asyncio
async def test_round_two_choices_round_trip_and_resume_by_key(catalog):
    batch = fun.FUN_ROUND_TWO
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Authorization": "Bearer o"},
    ) as client:
        url = ROOT + "/batch/" + batch
        payload = (await client.get(url)).json()
        choices = [choice["value"] for choice in payload["choices"]]
        practice = [
            row
            for row in payload["items"]
            if not fun.fun_reserved(batch, row["item_key"])
        ]
        assert len(practice) >= len(choices)
        answered = {}
        for row, answer in zip(practice, choices):
            key = row["item_key"]
            response = await client.post(
                ROOT + "/answers",
                json={
                    "batch_id": batch,
                    "position": row["position"],
                    "item_key": key,
                    "answer": answer,
                },
            )
            assert response.status_code == 200
            answered[key] = answer
        remaining = (await client.get(url)).json()["items"]
        assert [row["item_key"] for row in remaining] == [
            row["item_key"]
            for row in payload["items"]
            if row["item_key"] not in answered
        ]
        export = await client.get(ROOT + "/answers-export", params={"batch_id": batch})
        assert {
            row["item_key"]: row["answer"] for row in export.json()["rows"]
        } == answered


@pytest.mark.asyncio
async def test_owner_only_resume_and_training_export(catalog):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        for role in ("h", "a", "o"):
            client.headers["Authorization"] = "Bearer " + role
            listed = await client.get(ROOT + "/batches")
            assert listed.status_code == 200
            visible = {b["batch_id"] for b in listed.json()["batches"]}
            for bid in fun.FUN_BATCHES:
                assert (bid in visible) == (role == "o")
                detail = await client.get(ROOT + "/batch/" + bid)
                summary = await client.get(ROOT + "/summary", params={"batch_id": bid})
                base = {
                    "batch_id": bid,
                    "position": 1,
                    "item_key": "unknown",
                    "answer": "great",
                }
                if role != "o":
                    refused = await client.post(ROOT + "/answers", json=base)
                    assert (
                        detail.status_code
                        == summary.status_code
                        == refused.status_code
                        == 403
                    )
                    continue
                assert detail.status_code == summary.status_code == 200
                rows = detail.json()["items"]
                if bid == fun.FUN_ROUND_TWO:
                    assert len(rows) == 12
                for row in rows:
                    base.update(item_key=row["item_key"], position=row["position"])
                    result = await client.post(ROOT + "/answers", json=base)
                    assert result.status_code == 200, result.text
                assert (await client.get(ROOT + "/batch/" + bid)).json()["items"] == []
                assert catalog.query(RankingGrade).filter_by(
                    slate_id=bid, surface="label_triage", expert=True, grade="great"
                ).count() == len(rows)
                practice = {
                    r["item_key"]
                    for r in rows
                    if hashlib.sha256(r["item_key"].encode()).hexdigest()[0]
                    not in "0123"
                }
                if bid in (fun.FUN_SINGLES, fun.FUN_ROUND_TWO):
                    assert 0 < len(practice) < len(rows)
                for params in ({}, {"batch_id": bid}):
                    exported = await client.get(ROOT + "/answers-export", params=params)
                    assert {
                        r["item_key"]
                        for r in exported.json()["rows"]
                        if r["set"] == bid
                    } == practice

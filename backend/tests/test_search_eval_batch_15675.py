"""Guards for the owner-only 200-search eval loader & routes (#15675, Call 363).

All queries and catalog items in this file are strictly synthetic.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.routes import admin_ranking_eval, admin_utils
from app.tasks.load_search_eval_batch import build_search_eval_snapshot_payload, main as loader_main
from app.utils.search_eval_batch import (
    SEARCH_EVAL_SEED,
    SEARCH_EVAL_SLATE_ID,
    SEARCH_EVAL_SURFACE,
    draw_first_200_searches,
    load_catalog_snapshot_items,
    passes_search_pii_screen,
    score_offline_candidates,
    score_search_eval_grades,
)


def _synthetic_pool() -> list[dict]:
    rows: list[dict] = [
        # 3 PII entries that must be screened out
        {"query": "reader@example.com", "count": 99, "returned_anything": True},
        {"query": "https://example.com/private-page", "count": 50, "returned_anything": True},
        {"query": "order 12345678", "count": 40, "returned_anything": False},
    ]
    # 20 top-searched + 90 repeated hits (mixed holdout/non-holdout)
    for i in range(110):
        rows.append(
            {
                "query": f"made up repeated hit {i:03d}",
                "count": 200 - i if i < 20 else 5 + (i % 4),
                "returned_anything": True,
            }
        )
    # 180 single-occurrence hits
    for i in range(180):
        rows.append(
            {
                "query": f"synthetic single hit {i:03d}",
                "count": 1,
                "returned_anything": True,
            }
        )
    # 60 repeated zero-result + 100 single zero-result
    for i in range(60):
        rows.append(
            {
                "query": f"missing repeated query {i:03d}",
                "count": 3,
                "returned_anything": False,
            }
        )
    for i in range(100):
        rows.append(
            {
                "query": f"missing single query {i:03d}",
                "count": 1,
                "returned_anything": False,
            }
        )
    return rows


def test_pii_screen_and_stratified_200_draw():
    assert passes_search_pii_screen("synthetic team championship") is True
    assert passes_search_pii_screen("user@example.org") is False
    assert passes_search_pii_screen("visit www.example.com today") is False
    assert passes_search_pii_screen("ref 9876543") is False

    drawn, stats = draw_first_200_searches(_synthetic_pool())
    assert stats["seed"] == SEARCH_EVAL_SEED
    assert stats["pii_skipped"] == 3
    assert stats["drawn_total"] == 200
    assert stats["group_counts"] == {
        "top_20": 20,
        "repeated_hit": 40,
        "single_hit": 80,
        "zero_result_repeated": 20,
        "zero_result_single": 40,
    }

    # Verify top 20 most-searched are included with certainty
    top20_queries = {d["query"] for d in drawn if d["group"] == "top_20"}
    assert top20_queries == {f"made up repeated hit {i:03d}" for i in range(20)}

    # Verify 1-in-4 holdout split in each drawn group
    for grp, expected_held in [
        ("repeated_hit", 10),
        ("single_hit", 20),
        ("zero_result_repeated", 5),
        ("zero_result_single", 10),
    ]:
        held_in_grp = sum(1 for d in drawn if d["group"] == grp and d["holdout"])
        assert held_in_grp == expected_held

    # Verify manifest has zero query text and zero hashes of query text
    manifest_json = json.dumps(stats["manifest"])
    for d in drawn:
        assert d["query"] not in manifest_json
        q_hash = hashlib.sha256(d["query"].encode("utf-8")).hexdigest()
        assert q_hash[:12] not in manifest_json
    assert set(stats["manifest"][0].keys()) == {"draw_index", "group", "holdout", "count_band"}


def test_offline_catalog_and_unlabelled_six_card_mixer(tmp_path: Path):
    catalog_dir = tmp_path / "catalog"
    catalog_dir.mkdir()
    (catalog_dir / "events-faceted-page-0001.json").write_text(
        json.dumps(
            {
                "events": [
                    {
                        "event_id": 1001,
                        "home_team": "Alpha Hawks",
                        "away_team": "Beta Wolves",
                        "sport_key": "synthetic_league",
                        "volume": 5000,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (catalog_dir / "futures-browse-page-0001.json").write_text(
        json.dumps(
            {
                "futures": [
                    {
                        "market_id": 2001 + i,
                        "title": f"Alpha Hawks win synthetic trophy {i}",
                        "category": "sports",
                        "outcomes": [{"name": "Yes"}, {"name": "No"}],
                        "volume": 1000 + i,
                    }
                    for i in range(8)
                ]
            }
        ),
        encoding="utf-8",
    )
    items = load_catalog_snapshot_items(catalog_dir)
    assert len(items) == 9

    cards = score_offline_candidates("Alpha Hawks", items, limit=6)
    assert len(cards) == 6
    for c in cards:
        assert "source_ranker" not in c
        assert set(c.keys()) == {"card_id", "kind", "id", "title", "subtitle", "category", "outcomes"}


def test_loader_dry_run_never_prints_query_text(tmp_path: Path, capsys):
    log_path = tmp_path / "log.json"
    log_path.write_text(json.dumps({"queries": _synthetic_pool()}), encoding="utf-8")
    catalog_dir = tmp_path / "catalog"
    catalog_dir.mkdir()
    (catalog_dir / "futures-browse-page-0001.json").write_text(
        json.dumps({"futures": [{"market_id": 3001, "title": "Made up repeated hit 000", "outcomes": ["Yes"]}]}),
        encoding="utf-8",
    )
    manifest_out = tmp_path / "manifest.json"
    rc = loader_main(
        [
            "--search-log",
            str(log_path),
            "--catalog",
            str(catalog_dir),
            "--manifest-out",
            str(manifest_out),
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "made up repeated hit" not in out
    assert "missing single query" not in out
    parsed = json.loads(out)
    assert parsed["mode"] == "dry_run"
    assert parsed["drawn_total"] == 200
    assert parsed["pii_skipped"] == 3
    assert manifest_out.is_file()

    snapshot_payload, _ = build_search_eval_snapshot_payload(
        search_log_path=log_path, catalog_dir=catalog_dir
    )
    assert snapshot_payload["surface"] == SEARCH_EVAL_SURFACE
    assert snapshot_payload["slate_id"] == SEARCH_EVAL_SLATE_ID


def test_scoring_outputs_per_group_and_weighted_headline():
    items = [
        {"item_key": "1", "group": "top_20", "holdout": False, "count": 100},
        {"item_key": "2", "group": "zero_result_single", "holdout": True, "count": 1},
    ]
    grades = [
        {"item_key": "1", "verdict": "right_first"},
        {"item_key": "2", "verdict": "nothing_shown"},
    ]
    res = score_search_eval_grades(items, grades, include_held_back=True)
    assert res["per_group"]["top_20"]["right_first"] == 1
    assert res["per_group"]["zero_result_single"]["nothing_shown"] == 1
    assert res["weighted_headline"]["right_first"] == 100
    assert res["weighted_headline"]["nothing_shown"] == 1
    assert res["weighted_headline"]["total_weight"] == 101

    res_no_hold = score_search_eval_grades(items, grades, include_held_back=False)
    assert "zero_result_single" not in res_no_hold["per_group"]
    assert res_no_hold["weighted_headline"]["total_weight"] == 100


@pytest.mark.asyncio
async def test_search_eval_routes_enforce_owner_only(monkeypatch):
    def _make_request(bearer: str) -> Request:
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/admin/ranking/search-eval",
            "headers": [(b"authorization", f"Bearer {bearer}".encode("latin-1"))],
        }
        return Request(scope)

    monkeypatch.setenv("ADMIN_TOKEN", "machine-secret-12345678901234567890")
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", "readonly-secret-12345678901234567890")
    monkeypatch.setattr(admin_utils, "account_access_level", lambda req: "reader")

    fake_db = MagicMock()
    fake_db.execute = AsyncMock(
        return_value=SimpleNamespace(scalar_one_or_none=lambda: None, scalars=lambda: SimpleNamespace(all=lambda: []))
    )

    # Machine token and readonly token must both be rejected (403)
    for bad_token in ("machine-secret-12345678901234567890", "readonly-secret-12345678901234567890"):
        req = _make_request(bad_token)
        with pytest.raises(HTTPException) as exc:
            await admin_ranking_eval.get_owner_search_eval_batch(request=req, db=fake_db)
        assert exc.value.status_code == 403

        with pytest.raises(HTTPException) as exc2:
            await admin_ranking_eval.list_ranking_slates(
                request=req, surface=SEARCH_EVAL_SURFACE, db=fake_db
            )
        assert exc2.value.status_code == 403

        with pytest.raises(HTTPException) as exc3:
            await admin_ranking_eval.get_unified_label_batch(
                batch_id=SEARCH_EVAL_SLATE_ID, request=req, db=fake_db
            )
        assert exc3.value.status_code == 403

    # Labeler and admin accounts must also be rejected (403)
    for non_owner_role in ("labeler", "admin"):
        monkeypatch.setattr(admin_utils, "account_access_level", lambda req, r=non_owner_role: r)
        with pytest.raises(HTTPException) as exc4:
            await admin_ranking_eval.get_owner_search_eval_batch(
                request=_make_request("non-owner-jwt"), db=fake_db
            )
        assert exc4.value.status_code == 403

    # Owner session succeeds
    monkeypatch.setattr(admin_utils, "account_access_level", lambda req: "owner")
    res = await admin_ranking_eval.get_owner_search_eval_batch(
        request=_make_request("owner-jwt"), db=fake_db
    )
    assert res["slate_id"] == SEARCH_EVAL_SLATE_ID
    assert res["total"] == 0

    # Legacy POST /grades refuses label_search
    with pytest.raises(HTTPException) as exc_legacy:
        await admin_ranking_eval.post_grade(
            body=admin_ranking_eval.GradeIn(
                slate_id=SEARCH_EVAL_SLATE_ID,
                surface=SEARCH_EVAL_SURFACE,
                grader="owner",
                position=1,
                item_key="1",
                grade="shareable",
            ),
            request=_make_request("owner-jwt"),
            db=fake_db,
        )
    assert exc_legacy.value.status_code == 403


def test_retention_delete_excludes_label_search_surface():
    import inspect
    from app.utils import ranking_slate_capture

    src = inspect.getsource(ranking_slate_capture.snapshot_ranking_slate)
    assert 'surface != "label_search"' in src


@pytest.mark.asyncio
async def test_search_eval_scores_refuses_when_grades_exist_without_snapshot(monkeypatch):
    monkeypatch.setattr(admin_utils, "account_access_level", lambda req: "owner")
    req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/admin/ranking/search-eval/scores",
            "headers": [(b"authorization", b"Bearer owner-jwt")],
        }
    )
    fake_db = MagicMock()
    fake_db.execute = AsyncMock(
        side_effect=[
            SimpleNamespace(scalar_one_or_none=lambda: None),
            SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [SimpleNamespace(id=1, item_key="1", note=None)])),
        ]
    )
    with pytest.raises(HTTPException) as exc:
        await admin_ranking_eval.get_owner_search_eval_scores(request=req, db=fake_db)
    assert exc.value.status_code == 409

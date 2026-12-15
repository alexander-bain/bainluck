"""Guards for the owner-only 200-search eval loader & routes (#15675, Call 363).

All queries and catalog items in this file are strictly synthetic.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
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
    extract_served_cards,
    fetch_served_search_pass,
    is_incomplete_served_response,
    load_catalog_snapshot_items,
    mix_served_and_wide_cards,
    ordered_served_cards,
    passes_search_pii_screen,
    score_search_eval_grades,
    wide_lookup_candidates,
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


def test_offline_catalog_served_pass_retry_and_unlabelled_six_card_mixer(tmp_path: Path):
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
    (catalog_dir / "corrupt-page.json").write_text("{bad json", encoding="utf-8")
    items, skipped = load_catalog_snapshot_items(catalog_dir)
    assert len(items) == 9
    assert skipped == 1

    # Mock HTTP opener: item "1" succeeds; item "2" is degraded first then succeeds on retry;
    # item "3" is stale-fallback twice and stays served_incomplete=True.
    seen_requests = []
    calls_by_q = {}

    class _FakeResp:
        def __init__(self, body, headers=None):
            self._body = json.dumps(body).encode("utf-8")
            self.headers = headers or {}

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_opener(req, timeout=25.0):
        seen_requests.append((req.full_url, dict(req.header_items())))
        q_val = req.full_url.split("q=")[1].split("&")[0]
        calls_by_q[q_val] = calls_by_q.get(q_val, 0) + 1
        if q_val == "q1":
            return _FakeResp({"results": [{"id": 1001, "title": "Beta Wolves @ Alpha Hawks"}], "futures": []})
        if q_val == "q2":
            if calls_by_q[q_val] == 1:
                return _FakeResp({"degraded": ["futures"], "results": []})
            return _FakeResp({"results": [], "futures": [{"id": 2001, "title": "Alpha Hawks win synthetic trophy 0"}]})
        return _FakeResp({"results": []}, headers={"X-Search-Cache": "stale-fallback"})

    sleeps = []
    served_map = fetch_served_search_pass(
        [
            {"item_key": "1", "query": "q1"},
            {"item_key": "2", "query": "q2"},
            {"item_key": "3", "query": "q3"},
        ],
        min_interval_seconds=6.0,
        sleep_fn=sleeps.append,
        opener=_fake_opener,
    )
    # 3 initial + 2 retries = 5 requests, paced at 6.0s
    assert len(seen_requests) == 5
    assert all("debug_timing=true" in u for u, _h in seen_requests)
    assert all(h.get("X-bainluck-origin") == "eval" for _u, h in seen_requests)
    assert len(sleeps) == 4 and all(s == 6.0 for s in sleeps)

    assert served_map["1"]["served_first_card_id"] == "event:1001"
    assert served_map["1"]["served_incomplete"] is False
    assert served_map["2"]["served_first_card_id"] == "market:2001"
    assert served_map["2"]["served_incomplete"] is False
    assert served_map["3"]["served_incomplete"] is True
    assert is_incomplete_served_response({"debug_timing": {"futures_outcome_arm": "shed"}}) is True

    wide_cards = wide_lookup_candidates("Alpha Hawks", items, limit=5)
    # Wide-lookup game card carries Rule 4 fields and no raw sport key
    wide_event = next(c for c in wide_cards if c["kind"] == "event")
    assert "synthetic_league" not in wide_event["subtitle"]
    assert wide_event["outcomes"] == []

    cards = mix_served_and_wide_cards(
        "Alpha Hawks", served_map["1"]["cards"], wide_cards, served_first_card_id="event:1001", limit=6
    )
    assert 5 <= len(cards) <= 6
    for c in cards:
        assert "source_ranker" not in c
        assert set(c.keys()) == {"card_id", "kind", "id", "title", "subtitle", "category", "outcomes"}


def test_loader_dry_run_never_prints_query_text_and_refuses_apply_on_skipped(tmp_path: Path, capsys):
    log_path = tmp_path / "log.json"
    log_path.write_text(json.dumps({"queries": _synthetic_pool()}), encoding="utf-8")
    catalog_dir = tmp_path / "catalog"
    catalog_dir.mkdir()
    (catalog_dir / "futures-browse-page-0001.json").write_text(
        json.dumps({"futures": [{"market_id": 3001, "title": "Made up repeated hit 000", "outcomes": ["Yes"]}]}),
        encoding="utf-8",
    )
    (catalog_dir / "broken.json").write_text("{not valid json", encoding="utf-8")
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
    assert parsed["catalog_files_skipped"] == 1
    assert manifest_out.is_file()

    # --apply must refuse when any snapshot file was skipped
    rc_apply = loader_main(
        [
            "--search-log",
            str(log_path),
            "--catalog",
            str(catalog_dir),
            "--apply",
        ]
    )
    assert rc_apply == 2

    (catalog_dir / "broken.json").unlink()
    snapshot_payload, _ = build_search_eval_snapshot_payload(
        search_log_path=log_path, catalog_dir=catalog_dir
    )
    assert snapshot_payload["surface"] == SEARCH_EVAL_SURFACE
    assert snapshot_payload["slate_id"] == SEARCH_EVAL_SLATE_ID
    assert snapshot_payload["summary"]["catalog_files_skipped"] == 0


def test_scoring_derives_verdicts_from_owner_picks_for_any_search():
    items = [
        {
            "item_key": "1",
            "group": "top_20",
            "holdout": False,
            "count": 100,
            "served_first_card_id": "market:10",
            "served_incomplete": False,
            "cards": [{"card_id": "market:10"}],
        },
        {
            "item_key": "2",
            "group": "repeated_hit",
            "holdout": False,
            "count": 5,
            "served_first_card_id": "market:99",
            "served_incomplete": False,
            "cards": [{"card_id": "market:99"}, {"card_id": "market:20"}],
        },
        {
            "item_key": "3",
            "group": "zero_result_single",
            "holdout": True,
            "count": 1,
            "served_first_card_id": None,
            "served_incomplete": False,
            "cards": [],
        },
        {
            "item_key": "4",
            "group": "single_hit",
            "holdout": False,
            "count": 1,
            "served_first_card_id": None,
            "served_incomplete": True,
            "cards": [],
        },
    ]
    grades = [
        {"item_key": "1", "answer": "pick", "chosen_card_id": "market:10"},
        {"item_key": "2", "answer": "pick", "chosen_card_id": "market:20"},
        {"item_key": "3", "answer": "nothing_fits", "chosen_card_id": None},
        {"item_key": "4", "answer": "pick", "chosen_card_id": "market:40"},
    ]
    # Score today's served search (item 4 skipped because served_incomplete=True;
    # item 3 is held-back so excluded by default under Call 368 Rule 8)
    res_default = score_search_eval_grades(items, grades)
    assert res_default["per_group"]["top_20"]["right_first"] == 1
    assert res_default["per_group"]["repeated_hit"]["wrong_first"] == 1
    assert "zero_result_single" not in res_default["per_group"]
    assert res_default["weighted_headline"]["right_first"] == 100
    assert res_default["weighted_headline"]["wrong_first"] == 5
    assert res_default["weighted_headline"]["total_weight"] == 105

    # Including held-back splits nothing_shown_nothing_fit
    res = score_search_eval_grades(items, grades, include_held_back=True)
    assert res["per_group"]["zero_result_single"]["nothing_shown_nothing_fit"] == 1
    assert "single_hit" not in res["per_group"]
    assert res["weighted_headline"]["nothing_shown_nothing_fit"] == 1
    assert res["weighted_headline"]["total_weight"] == 106

    # Same 200 answers score a challenger search differently, and an unseen card scores not_judged
    challenger_first = {"1": "market:10", "2": "market:unseen-999", "3": "market:30"}
    items_with_cards = [
        {**items[0], "cards": [{"card_id": "market:10"}]},
        {**items[1], "cards": [{"card_id": "market:20"}]},
        items[2],
    ]
    res_chal = score_search_eval_grades(
        items_with_cards, grades, first_card_by_item=challenger_first, include_held_back=False
    )
    assert res_chal["per_group"]["top_20"]["right_first"] == 1
    assert res_chal["per_group"]["repeated_hit"]["not_judged"] == 1
    assert res_chal["per_group"]["repeated_hit"]["wrong_first"] == 0
    assert res_chal["weighted_headline"]["not_judged"] == 5
    assert res_chal["weighted_headline"]["right_first"] == 100


def test_mix_always_keeps_served_first_card_and_positions_unbiased():
    served = [
        {"kind": "market", "id": f"s{i}", "title": f"Served {i}"}
        for i in range(5)
    ]
    wide = [
        {"kind": "market", "id": f"w{i}", "title": f"Wide {i}"}
        for i in range(5)
    ]
    pos_counts = [0] * 6
    for i in range(200):
        q = f"synthetic probe {i}"
        cards = mix_served_and_wide_cards(
            q, served, wide, served_first_card_id="market:s0", limit=6
        )
        assert len(cards) == 6
        idx = next(j for j, c in enumerate(cards) if c["card_id"] == "market:s0")
        pos_counts[idx] += 1
    # Separate display salt keeps slot 5 near ~1/6 (not ~50% as with shared salt)
    assert pos_counts[5] < 60 and pos_counts[0] > 15


def test_ordered_served_cards_matches_web_search_page_section_order():
    payload_team_query = {
        "sports": [
            {"key": "soccer_epl", "name": "Premier League"},
            {"key": "basketball_nba", "name": "NBA"},
        ],
        "teams": [
            {
                "id": 10,
                "name": "Alpha Hawks",
                "sport_key": "soccer_epl",
                "league": "Eng.1",
                "query_names_team": True,
            }
        ],
        "collections": [{"slug": "nba-awards", "title": "NBA Awards", "game_count": 0, "question_count": 4}],
        "event_concepts": [{"key": "nba-playoffs-2027", "name": "NBA Playoffs", "domain": "sports"}],
        "results": [
            {
                "id": 1001,
                "title": "Beta Wolves @ Alpha Hawks",
                "sport_key": "basketball_nba",
                "status": "postponed",
                "commence_time": f"{date.today().isoformat()}T23:00:00Z",
            }
        ],
        "futures_families": [
            {
                "family_key": "mvp",
                "label": "MVP",
                "headline": {"id": 2001, "title": "MVP Winner", "status": "open"},
                "members": [{"id": 2002, "title": "MVP Runner-Up"}],
            }
        ],
        "futures": [
            {"id": 2001, "title": "MVP Winner"},
            {"id": 2003, "title": "Sixth Man Winner", "status": "withdrawn"},
        ],
    }
    ordered = ordered_served_cards(payload_team_query)
    assert [f"{c['kind']}:{c['id']}" for c in ordered] == [
        "team:10",
        "collection:nba-awards",
        "event_concept:nba-playoffs-2027",
        "event:1001",
        "market:2001",
        "market:2003",
    ]
    # Rule 4 + Fable items 5-7: sports list overrides Eng.1, 0 games omitted, non-standard states preserved
    assert ordered[0]["subtitle"] == "Premier League"
    assert ordered[1]["subtitle"] == "4 markets"
    assert ordered[3]["outcomes"] == []
    assert "postponed" in ordered[3]["subtitle"] and "NBA" in ordered[3]["subtitle"]
    assert "PT" in ordered[3]["subtitle"]
    assert ordered[4]["subtitle"] == "MVP · open"
    assert ordered[5]["subtitle"] == "withdrawn"

    # Rule 3: wide lookup returning market 2001 deduplicates to one card
    wide_dup = [{"kind": "market", "id": "2001", "title": "MVP Winner", "subtitle": "open"}]
    mixed = mix_served_and_wide_cards(
        "alpha hawks", ordered[:5], wide_dup, served_first_card_id="team:10", limit=6
    )
    assert sum(1 for c in mixed if c["card_id"] == "market:2001") == 1

    top5, first_id = extract_served_cards(payload_team_query, limit=5)
    assert len(top5) == 5
    assert first_id == "team:10"

    # When query_names_team is False, Teams drops below Collections and Event Concepts
    payload_non_team = dict(payload_team_query)
    payload_non_team["teams"] = [{"id": 10, "name": "Alpha Hawks", "league": "NBA", "query_names_team": False}]
    ordered_non = ordered_served_cards(payload_non_team)
    assert [f"{c['kind']}:{c['id']}" for c in ordered_non] == [
        "collection:nba-awards",
        "event_concept:nba-playoffs-2027",
        "team:10",
        "event:1001",
        "market:2001",
        "market:2003",
    ]
    _top5_non, first_non = extract_served_cards(payload_non_team, limit=5)
    assert first_non == "collection:nba-awards"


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

        with pytest.raises(HTTPException) as exc_deck:
            await admin_ranking_eval.get_grade_deck(
                request=req, surface=SEARCH_EVAL_SURFACE, db=fake_db
            )
        assert exc_deck.value.status_code == 403

        with pytest.raises(HTTPException) as exc_pair:
            await admin_ranking_eval.get_pair(
                request=req, surface=SEARCH_EVAL_SURFACE, db=fake_db
            )
        assert exc_pair.value.status_code == 403

    # Labeler and admin accounts must also be rejected (403)
    for non_owner_role in ("labeler", "admin"):
        monkeypatch.setattr(admin_utils, "account_access_level", lambda req, r=non_owner_role: r)
        with pytest.raises(HTTPException) as exc4:
            await admin_ranking_eval.get_owner_search_eval_batch(
                request=_make_request("non-owner-jwt"), db=fake_db
            )
        assert exc4.value.status_code == 403

    # Owner session succeeds and GET /search-eval strips served_first_card_id & served_incomplete
    expected_day = date.today().isoformat()
    snap_with_items = SimpleNamespace(
        summary={"pass_day_pt": expected_day},
        candidates=[
            {
                "item_key": "1",
                "query": "synthetic query",
                "served_first_card_id": "market:10",
                "served_incomplete": False,
                "cards": [],
            }
        ],
    )
    fake_db_with_snap = MagicMock()
    fake_db_with_snap.execute = AsyncMock(
        side_effect=[
            SimpleNamespace(scalar_one_or_none=lambda: snap_with_items),
            SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [])),
        ]
    )
    monkeypatch.setattr(admin_utils, "account_access_level", lambda req: "owner")
    res = await admin_ranking_eval.get_owner_search_eval_batch(
        request=_make_request("owner-jwt"), db=fake_db_with_snap
    )
    assert res["slate_id"] == SEARCH_EVAL_SLATE_ID
    assert res["pass_day_pt"] == expected_day
    assert res["total"] == 1
    assert "served_first_card_id" not in res["items"][0]
    assert "served_incomplete" not in res["items"][0]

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


@pytest.mark.asyncio
async def test_apply_refuses_when_grades_already_exist(monkeypatch):
    from app.tasks import load_search_eval_batch

    class _FakeSess:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def execute(self, stmt):
            return SimpleNamespace(scalar_one_or_none=lambda: 123)

    monkeypatch.setattr(load_search_eval_batch, "get_task_session", lambda: _FakeSess())
    with pytest.raises(RuntimeError, match="grades already exist"):
        await load_search_eval_batch.upsert_search_eval_snapshot(
            {
                "surface": SEARCH_EVAL_SURFACE,
                "slate_id": SEARCH_EVAL_SLATE_ID,
                "ranker_version": SEARCH_EVAL_SEED,
                "served_order": [],
                "candidates": [],
                "summary": {},
            }
        )


def test_game_and_team_cards_map_sport_key_when_stored_under_sport(tmp_path: Path):
    from app.utils.search_eval_batch import load_catalog_snapshot_items

    # Served game and team rows carry their key under "sport" with no "sport_name".
    payload = {
        "teams": [{"id": 7, "name": "Alpha Hawks", "sport": "basketball_nba"}],
        "results": [
            {
                "id": 2001,
                "title": "Beta Wolves @ Alpha Hawks",
                "sport": "basketball_nba",
                "status": "scheduled",
                "commence_time": f"{date.today().isoformat()}T23:00:00Z",
            }
        ],
    }
    ordered = ordered_served_cards(payload)
    assert ordered[0]["subtitle"] == "NBA"
    assert "basketball_nba" not in ordered[0]["subtitle"]
    assert "NBA" in ordered[1]["subtitle"]
    assert "basketball_nba" not in ordered[1]["subtitle"]

    # Wide catalog game row carries its key under "sport" with no "sport_name".
    cat_dir = tmp_path / "cat"
    cat_dir.mkdir()
    (cat_dir / "events-page-0001.json").write_text(
        json.dumps(
            {
                "events": [
                    {
                        "id": 2001,
                        "title": "Beta Wolves @ Alpha Hawks",
                        "home_team": "Alpha Hawks",
                        "away_team": "Beta Wolves",
                        "sport": "basketball_nba",
                        "status": "scheduled",
                        "commence_time": f"{date.today().isoformat()}T23:00:00Z",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    items, skipped = load_catalog_snapshot_items(cat_dir)
    assert skipped == 0 and len(items) == 1
    assert "NBA" in items[0]["subtitle"]
    assert "basketball_nba" not in items[0]["subtitle"]

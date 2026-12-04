"""Tests for #14562 Item 3: daily helper Drop & Fix list and fixed-card helper banner."""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text

from app.main import app
from app.models.models import RankingGrade
from app.utils.label_flagged_list import (
    build_daily_flagged_list,
    count_helper_resolved_flags,
)
from tests.test_daily_label_feedback_and_checks_14562 import (
    _make_rich_cand,
    _seed_slate,
)
from tests.test_daily_real_card_label_set_14562 import (
    _freeze_clock,
    _install_auth_and_db,
    _setup_db,
)


def test_build_daily_flagged_list_and_resolved_banner_pure():
    mon_day = "2025-03-10"
    tue_day = "2025-03-11"
    c5001 = _make_rich_cand(1, cat="sports")
    c5002 = _make_rich_cand(2, cat="politics")
    c5003 = _make_rich_cand(3, cat="economics")
    c5004 = _make_rich_cand(4, cat="weather")

    mon_slate = {
        "surface": "discover",
        "slate_id": f"slate-{mon_day}",
        "captured_at": datetime(2025, 3, 10, 15, 0, tzinfo=timezone.utc),
        "served_order": [c["item_key"] for c in (c5001, c5002, c5003, c5004)],
        "candidates": [c5001, c5002, c5003, c5004],
    }

    # On Tuesday, c5001 left Discover, c5002's headline was edited, c5004 stayed identical.
    c5002_fixed = _make_rich_cand(2, cat="politics")
    c5002_fixed["card"]["headline"] = "Updated candidate probability at 62% after review"
    tue_slate = {
        "surface": "discover",
        "slate_id": f"slate-{tue_day}",
        "captured_at": datetime(2025, 3, 11, 15, 0, tzinfo=timezone.utc),
        "served_order": [c5002_fixed["item_key"], c5003["item_key"], c5004["item_key"]],
        "candidates": [c5002_fixed, c5003, c5004],
    }

    decoded_mon = [
        {
            "grader": "user:501",
            "expert": False,
            "item_key": c5001["item_key"],
            "grade": "drop",
            "note": "Wrong matchup details",
            "graded_at": "2025-03-10T18:01:00+00:00",
        },
        {
            "grader": "user:502",
            "expert": False,
            "item_key": c5001["item_key"],
            "grade": "drop",
            "note": "",
            "graded_at": "2025-03-10T18:02:00+00:00",
        },
        {
            "grader": "user:503",
            "expert": False,
            "item_key": c5001["item_key"],
            "grade": "keep",
            "note": "",
            "graded_at": "2025-03-10T18:03:00+00:00",
        },
        {
            "grader": "user:501",
            "expert": False,
            "item_key": c5002["item_key"],
            "grade": "fix",
            "note": "Headline number missing %",
            "graded_at": "2025-03-10T18:04:00+00:00",
        },
        {
            "grader": "user:502",
            "expert": False,
            "item_key": c5003["item_key"],
            "grade": "keep",
            "note": "",
            "graded_at": "2025-03-10T18:05:00+00:00",
        },
        {
            "grader": "user:502",
            "expert": False,
            "item_key": c5004["item_key"],
            "grade": "fix",
            "note": "Check wording",
            "graded_at": "2025-03-10T18:06:00+00:00",
        },
        # Planted/static checks and owner gold rows must never enter helper worklist.
        {
            "grader": "user:501",
            "expert": False,
            "item_key": "triage:2025-03-10:deadbeef1234",
            "grade": "fix",
            "note": "Planted check note",
            "graded_at": "2025-03-10T18:07:00+00:00",
        },
        {
            "grader": "user:501",
            "expert": False,
            "item_key": "chk-daily-1",
            "grade": "drop",
            "note": "",
            "graded_at": "2025-03-10T18:08:00+00:00",
        },
        {
            "grader": "user:999",
            "expert": True,
            "item_key": c5003["item_key"],
            "grade": "drop",
            "note": "Owner note",
            "graded_at": "2025-03-10T18:09:00+00:00",
        },
    ]

    worklist = build_daily_flagged_list(
        mon_day,
        decoded_mon,
        mon_slate,
        tue_slate,
        latest_day=tue_day,
        user_labels={
            "user:501": "Casey Rivera",
            "user:502": "helper2@example.com",
            "user:503": "Jordan Lee",
        },
    )
    assert worklist["day"] == mon_day
    assert worklist["flagged_count"] == 3
    by_key = {row["item_key"]: row for row in worklist["items"]}
    assert set(by_key.keys()) == {c5001["item_key"], c5002["item_key"], c5004["item_key"]}

    assert by_key[c5001["item_key"]]["drop_count"] == 2
    assert by_key[c5001["item_key"]]["keep_count"] == 1
    assert by_key[c5001["item_key"]]["helpers_agreed"] == 2
    assert by_key[c5001["item_key"]]["status"] == "left_discover"
    assert by_key[c5001["item_key"]]["status_label"] == "Left Discover"

    assert by_key[c5002["item_key"]]["fix_count"] == 1
    assert by_key[c5002["item_key"]]["status"] == "updated"
    assert by_key[c5002["item_key"]]["status_label"] == "Card updated on Discover"

    assert by_key[c5004["item_key"]]["status"] == "still_live"
    assert by_key[c5004["item_key"]]["status_label"] == "Still on Discover"

    md = worklist["issue_markdown"]
    assert "Wrong matchup details" in md
    assert "Headline number missing %" in md
    # Display names and emails belong to the owner page only, never GitHub issue markdown.
    assert "Casey Rivera" not in md
    assert "helper2@example.com" not in md
    assert "Jordan Lee" not in md
    assert "Planted check note" not in md
    assert "Note (Drop · Helper 1): Wrong matchup details" in md
    assert "Note (Fix · Helper 1): Headline number missing %" in md
    assert "Note (Fix · Helper 2): Check wording" in md
    # Owner API notes still keep Casey Rivera for internal owner review.
    assert by_key[c5001["item_key"]]["notes"][0]["display_name"] == "Casey Rivera"

    # Left Discover alone never counts as fixed/changed; only wording/shape changes count.
    resolved_501 = count_helper_resolved_flags(
        {mon_day: [g for g in decoded_mon if g["grader"] == "user:501"]},
        {mon_day: mon_slate},
        tue_slate,
        latest_day=tue_day,
    )
    assert resolved_501["resolved_count"] == 1
    assert resolved_501["fixed_count"] == 1
    assert resolved_501["removed_count"] == 1
    assert resolved_501["banner_message"] == "1 card you flagged was changed this week"

    # Only flagged c5004 (identical on Tuesday) -> 0 fixed.
    resolved_502 = count_helper_resolved_flags(
        {mon_day: [g for g in decoded_mon if g["grader"] == "user:502"]},
        {mon_day: mon_slate},
        tue_slate,
        latest_day=tue_day,
    )
    assert resolved_502["resolved_count"] == 0
    assert resolved_502["banner_message"] is None


def test_number_move_and_left_discover_do_not_count_as_fixed():
    mon_day = "2025-03-10"
    tue_day = "2025-03-11"
    c_num = _make_rich_cand(10, cat="politics")
    c_left = _make_rich_cand(11, cat="sports")
    c_plural_a = _make_rich_cand(12, cat="economics")
    c_plural_b = _make_rich_cand(13, cat="weather")

    mon_slate = {
        "surface": "discover",
        "slate_id": f"slate-{mon_day}",
        "captured_at": datetime(2025, 3, 10, 15, 0, tzinfo=timezone.utc),
        "served_order": [c["item_key"] for c in (c_num, c_left, c_plural_a, c_plural_b)],
        "candidates": [c_num, c_left, c_plural_a, c_plural_b],
    }

    # c_num only moved probability (62% -> 64%) and resolution date: must stay Still on Discover.
    c_num_moved = _make_rich_cand(10, cat="politics")
    c_num_moved["card"]["headline"] = c_num_moved["card"]["headline"].replace("62", "64")
    c_num_moved["card"]["data"]["resolution_date"] = "2025-07-15"
    c_num_moved["card"]["data"]["top_outcomes"][0]["probability"] = 0.64
    c_num_moved["card"]["data"]["top_outcomes"][0]["rendered_percent"] = 64
    c_num_moved["card"]["data"]["top_outcomes"][1]["probability"] = 0.36
    c_num_moved["card"]["data"]["top_outcomes"][1]["rendered_percent"] = 36

    tue_only_move_slate = {
        "surface": "discover",
        "slate_id": f"slate-{tue_day}",
        "captured_at": datetime(2025, 3, 11, 15, 0, tzinfo=timezone.utc),
        "served_order": [c_num_moved["item_key"]],
        "candidates": [c_num_moved],
    }

    decoded_only_move_and_left = [
        {"grader": "user:701", "expert": False, "item_key": c_num["item_key"], "grade": "fix", "note": "Check odds"},
        {"grader": "user:701", "expert": False, "item_key": c_left["item_key"], "grade": "drop", "note": "Settled game"},
    ]
    wl_move = build_daily_flagged_list(
        mon_day,
        decoded_only_move_and_left,
        mon_slate,
        tue_only_move_slate,
        latest_day=tue_day,
        user_labels={"user:701": "Sam Taylor"},
    )
    wl_by_key = {row["item_key"]: row for row in wl_move["items"]}
    assert wl_by_key[c_num["item_key"]]["status"] == "still_live"
    assert wl_by_key[c_num["item_key"]]["status_label"] == "Still on Discover"
    assert wl_by_key[c_left["item_key"]]["status"] == "left_discover"
    assert "Sam Taylor" not in wl_move["issue_markdown"]
    assert "Helper 1" in wl_move["issue_markdown"]

    res_none = count_helper_resolved_flags(
        {mon_day: decoded_only_move_and_left},
        {mon_day: mon_slate},
        tue_only_move_slate,
        latest_day=tue_day,
    )
    assert res_none["fixed_count"] == 0
    assert res_none["removed_count"] == 1
    assert res_none["resolved_count"] == 0
    assert res_none["banner_message"] is None

    # Plural wording: two real cards with wording/shape edits -> "2 cards you flagged were changed this week".
    c_plural_a_edit = _make_rich_cand(12, cat="economics")
    c_plural_a_edit["title"] = "Edited clean title A"
    c_plural_a_edit["card"]["data"]["name"] = "Edited clean title A"
    c_plural_b_edit = _make_rich_cand(13, cat="weather")
    c_plural_b_edit["title"] = "Edited clean title B"
    c_plural_b_edit["card"]["data"]["name"] = "Edited clean title B"
    tue_two_edits = {
        "surface": "discover",
        "slate_id": f"slate-{tue_day}",
        "captured_at": datetime(2025, 3, 11, 15, 0, tzinfo=timezone.utc),
        "served_order": [c_plural_a_edit["item_key"], c_plural_b_edit["item_key"]],
        "candidates": [c_plural_a_edit, c_plural_b_edit],
    }
    res_two = count_helper_resolved_flags(
        {
            mon_day: [
                {"grader": "user:701", "expert": False, "item_key": c_plural_a["item_key"], "grade": "fix", "note": ""},
                {"grader": "user:701", "expert": False, "item_key": c_plural_b["item_key"], "grade": "fix", "note": ""},
            ]
        },
        {mon_day: mon_slate},
        tue_two_edits,
        latest_day=tue_day,
    )
    assert res_two["resolved_count"] == 2
    assert res_two["fixed_count"] == 2
    assert res_two["banner_message"] == "2 cards you flagged were changed this week"


@pytest.mark.asyncio
async def test_monday_flagged_cards_on_tuesday_list_and_helper_banner_http(monkeypatch):
    sync_db, owner, helper_a, _helper_b = _setup_db(add_categories_column=True)
    mon_day = "2025-03-10"
    tue_day = "2025-03-11"
    _freeze_clock(monkeypatch, datetime(2025, 3, 10, 18, 0, tzinfo=timezone.utc))

    mon_cands = [_make_rich_cand(i, cat="sports") for i in range(1, 20)]
    c_drop = mon_cands[0]
    c_fix = mon_cands[1]
    tue_c_fix = _make_rich_cand(2, cat="sports")
    tue_c_fix["card"]["headline"] = "Contender 2 fixed headline holds at 62%"
    tue_cands = [tue_c_fix, *mon_cands[2:], _make_rich_cand(25, cat="sports")]

    sync_db.add_all([
        _seed_slate(mon_day, mon_cands),
        _seed_slate(tue_day, tue_cands),
        RankingGrade(
            slate_id=f"label-triage-daily-{mon_day}",
            surface="label_triage",
            grader=f"user:{owner.id}",
            expert=True,
            position=1,
            item_key=mon_cands[-1]["item_key"],
            grade="shareable",
        ),
    ])
    sync_db.execute(
        text("UPDATE users SET label_allowed_categories = :cats WHERE id = :uid"),
        {"cats": None, "uid": helper_a.id},
    )
    sync_db.commit()

    _install_auth_and_db(
        monkeypatch, sync_db, {"tok-owner": owner, "tok-helper": helper_a}
    )
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r_mon = await client.get(
                f"/api/admin/ranking/label/batch/label-triage-daily-{mon_day}",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_mon.status_code == 200
            mon_items = r_mon.json()["items"]
            drop_item = next(it for it in mon_items if it["item_key"] == c_drop["item_key"])
            fix_item = next(it for it in mon_items if it["item_key"] == c_fix["item_key"])

            r_ans1 = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer tok-helper"},
                json={
                    "batch_id": f"label-triage-daily-{mon_day}",
                    "position": drop_item["position"],
                    "item_key": drop_item["item_key"],
                    "answer": "drop",
                    "note": "Duplicate matchup card",
                },
            )
            assert r_ans1.status_code == 200

            r_ans2 = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer tok-helper"},
                json={
                    "batch_id": f"label-triage-daily-{mon_day}",
                    "position": fix_item["position"],
                    "item_key": fix_item["item_key"],
                    "answer": "fix",
                    "note": "Needs % sign in headline",
                },
            )
            assert r_ans2.status_code == 200

            # Also flag one synthetic check on Monday — must stay off owner Drop/Fix worklist.
            planted = next(it for it in mon_items if it["item_key"].startswith("triage:"))
            r_ans3 = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer tok-helper"},
                json={
                    "batch_id": f"label-triage-daily-{mon_day}",
                    "position": planted["position"],
                    "item_key": planted["item_key"],
                    "answer": "fix",
                },
            )
            assert r_ans3.status_code == 200

            # Advance to Tuesday: owner sees Monday's flagged list; helper sees fixed banner; non-owner rejected.
            _freeze_clock(monkeypatch, datetime(2025, 3, 11, 18, 0, tzinfo=timezone.utc))

            r_forbidden = await client.get(
                "/api/admin/ranking/label/flagged",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_forbidden.status_code == 403

            r_unauth = await client.get("/api/admin/ranking/label/flagged")
            assert r_unauth.status_code in (401, 403)

            r_batches_tue = await client.get(
                "/api/admin/ranking/label/batches",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_batches_tue.status_code == 200
            assert r_batches_tue.json()["flagged_resolved_count"] == 1
            assert r_batches_tue.json()["flagged_resolved_message"] == "1 card you flagged was changed this week"

            r_batch_tue = await client.get(
                f"/api/admin/ranking/label/batch/label-triage-daily-{tue_day}",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_batch_tue.status_code == 200
            assert r_batch_tue.json()["flagged_resolved_message"] == "1 card you flagged was changed this week"

            r_flagged = await client.get(
                f"/api/admin/ranking/label/flagged?day={mon_day}",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert r_flagged.status_code == 200
            selected = r_flagged.json()["selected"]
            assert selected["day"] == mon_day
            assert selected["flagged_count"] == 2
            flagged_by_key = {row["item_key"]: row for row in selected["items"]}
            assert set(flagged_by_key.keys()) == {c_drop["item_key"], c_fix["item_key"]}
            assert flagged_by_key[c_drop["item_key"]]["status_label"] == "Left Discover"
            assert flagged_by_key[c_fix["item_key"]]["status_label"] == "Card updated on Discover"
            assert "Duplicate matchup card" in selected["issue_markdown"]
            assert "Needs % sign in headline" in selected["issue_markdown"]
            assert helper_a.email not in selected["issue_markdown"]
            if helper_a.display_name:
                assert helper_a.display_name not in selected["issue_markdown"]

            r_results = await client.get(
                "/api/admin/ranking/label/results",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert r_results.status_code == 200
            assert len(r_results.json()["flagged_lists"]) == 1
            assert r_results.json()["flagged_lists"][0]["day"] == mon_day
    finally:
        app.dependency_overrides.clear()
        sync_db.close()


@pytest.mark.asyncio
async def test_helper_banner_and_owner_flagged_lookbacks_are_bounded(monkeypatch):
    sync_db, owner, helper_a, _helper_b = _setup_db(add_categories_column=True)
    # Current day = 2025-03-30.
    # - 10 days old (2025-03-20): outside 7-day helper banner window, inside 14-day owner window.
    # - 20 days old (2025-03-10): outside both windows (unless explicitly requested via ?day=).
    old_20_day = "2025-03-10"
    mid_10_day = "2025-03-20"
    rec_3_day = "2025-03-27"
    today_day = "2025-03-30"
    _freeze_clock(monkeypatch, datetime(2025, 3, 30, 18, 0, tzinfo=timezone.utc))

    c_old = _make_rich_cand(31, cat="sports")
    c_mid = _make_rich_cand(32, cat="politics")
    c_rec = _make_rich_cand(33, cat="economics")
    c_rec_edited = _make_rich_cand(33, cat="economics")
    c_rec_edited["title"] = "Recent card clarified title"
    c_rec_edited["card"]["data"]["name"] = "Recent card clarified title"

    sync_db.add_all([
        _seed_slate(old_20_day, [c_old]),
        _seed_slate(mid_10_day, [c_mid]),
        _seed_slate(rec_3_day, [c_rec]),
        _seed_slate(today_day, [c_rec_edited]),
        RankingGrade(
            slate_id=f"label-triage-daily-{old_20_day}",
            surface="label_triage",
            grader=f"user:{helper_a.id}",
            expert=False,
            position=1,
            item_key=c_old["item_key"],
            grade="interesting",
            note="Old fix note",
        ),
        RankingGrade(
            slate_id=f"label-triage-daily-{mid_10_day}",
            surface="label_triage",
            grader=f"user:{helper_a.id}",
            expert=False,
            position=1,
            item_key=c_mid["item_key"],
            grade="interesting",
            note="10-day fix note",
        ),
        RankingGrade(
            slate_id=f"label-triage-daily-{rec_3_day}",
            surface="label_triage",
            grader=f"user:{helper_a.id}",
            expert=False,
            position=1,
            item_key=c_rec["item_key"],
            grade="interesting",
            note="Recent fix note",
        ),
    ])
    sync_db.execute(
        text("UPDATE users SET label_allowed_categories = :cats WHERE id = :uid"),
        {"cats": None, "uid": helper_a.id},
    )
    sync_db.commit()

    _install_auth_and_db(
        monkeypatch, sync_db, {"tok-owner": owner, "tok-helper": helper_a}
    )
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Helper banner counts only the 3-day-old changed card (10-day and 20-day excluded by 7-day bound).
            r_batches = await client.get(
                "/api/admin/ranking/label/batches",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_batches.status_code == 200
            assert r_batches.json()["flagged_resolved_count"] == 1
            assert r_batches.json()["flagged_resolved_message"] == "1 card you flagged was changed this week"

            # Owner default flagged list bounds to 14 days (excludes 2025-03-10, includes 2025-03-20 & 2025-03-27).
            r_flagged_default = await client.get(
                "/api/admin/ranking/label/flagged",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert r_flagged_default.status_code == 200
            days = [row["day"] for row in r_flagged_default.json()["flagged_lists"]]
            assert days == [rec_3_day, mid_10_day]
            assert old_20_day not in days
    finally:
        app.dependency_overrides.clear()
        sync_db.close()

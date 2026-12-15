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

            # SQLite fills graded_at with the real wall clock independently
            # of the fake slate clock. Put the votes between the captures.
            sync_db.query(RankingGrade).filter_by(grader=f"user:{helper_a.id}").update(
                {RankingGrade.graded_at: datetime(2025, 3, 10, 18, tzinfo=timezone.utc)}
            )
            sync_db.commit()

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

            summary = await client.get(
                "/api/admin/ranking/label/summary",
                params={"batch_id": f"label-triage-daily-{tue_day}"},
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert summary.status_code == 200
            for response in (r_batches_tue, r_batch_tue, summary):
                assert response.headers["cache-control"] == "private, no-store"
                changes = response.json()["flagged_changes"]
                assert len(changes) == 2
                assert {row["action"]: row for row in changes} == {
                    "drop": {
                        "title": c_drop["title"],
                        "day": mon_day,
                        "action": "drop",
                        "change": "removed",
                    },
                    "fix": {
                        "title": c_fix["title"],
                        "day": mon_day,
                        "action": "fix",
                        "change": "changed",
                    },
                }

            # A legacy caller supplying an account label gets the banner only.
            monkeypatch.setenv("ADMIN_TOKEN", "local-fixture")
            legacy = await client.get(
                "/api/admin/ranking/label/batches",
                headers={
                    "Authorization": "Bearer local-fixture",
                    "X-Grader-Name": f"user:{helper_a.id}",
                },
            )
            assert legacy.status_code == 200
            assert legacy.json()["flagged_resolved_count"] == 1
            assert legacy.json()["flagged_changes"] == []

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
            graded_at=datetime(2025, 3, 27, 18, tzinfo=timezone.utc),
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


@pytest.mark.parametrize("empty_title", [" <empty> ", "\u200b", "...", "<bad><missing>"])
def test_flag_feedback_reports_only_own_visible_edits_or_departures(empty_title):
    earlier, later, today = "2025-03-10", "2025-03-11", "2025-03-12"
    grader = "user:501"

    def flag(card, grade, who=grader, day=earlier):
        return {
            "grader": who,
            "graded_at": f"{day}T18:00:00Z",
            "item_key": card["item_key"],
            "grade": grade,
            "note": "This stays private",
        }

    edited = _make_rich_cand(1, cat="sports")
    departed = _make_rich_cand(2, cat="sports")
    other = _make_rich_cand(3, cat="sports")
    restricted = _make_rich_cand(4, cat="politics")
    skipped = _make_rich_cand(5, cat="sports")
    dull = _make_rich_cand(6, cat="sports")
    planted = _make_rich_cand(7, cat="sports")
    placeholder = _make_rich_cand(8, cat="sports")
    placeholder["card"]["data"]["name"] = empty_title
    price_only = _make_rich_cand(9, cat="sports")
    missing = _make_rich_cand(10, cat="sports")
    cards = [
        edited,
        departed,
        other,
        restricted,
        skipped,
        dull,
        planted,
        placeholder,
        price_only,
    ]
    prior = {
        earlier: {"candidates": cards, "captured_at": f"{earlier}T15:00:00Z"},
        later: {"candidates": [edited], "captured_at": f"{later}T15:00:00Z"},
    }
    grades = {
        earlier: [
            flag(edited, "drop"),
            flag(departed, "neither"),
            flag(other, "drop", "user:502"),
            flag(restricted, "fix"),
            flag(skipped, "skip"),
            flag(dull, "dull"),
            flag(planted, "drop"),
            flag(placeholder, "fix"),
            flag(price_only, "fix"),
            flag(missing, "drop"),
        ],
        later: [flag(edited, "interesting", day=later)],
    }
    corrected = _make_rich_cand(1, cat="sports")
    corrected["card"]["data"]["name"] = "Corrected tournament title"
    moved = _make_rich_cand(9, cat="sports")
    moved["card"]["headline"] = moved["card"]["headline"].replace("62", "64")
    current = {"candidates": [corrected, moved], "captured_at": f"{today}T15:00:00Z"}
    result = count_helper_resolved_flags(
        grades,
        prior,
        current,
        latest_day=today,
        grader=grader,
        check_keys=[planted["item_key"]],
        allowed_categories=["sports"],
    )
    assert result["resolved_count"] == result["fixed_count"] == 1
    assert result["removed_count"] == 1
    assert result["flagged_changes"] == [
        {"title": edited["title"], "day": later, "action": "fix", "change": "changed"},
        {
            "title": departed["title"],
            "day": earlier,
            "action": "drop",
            "change": "removed",
        },
    ]
    # Count-only callers do not get titles, even when grades are mixed.
    summary = count_helper_resolved_flags(grades, prior, current, latest_day=today)
    assert summary["flagged_changes"] == []


def test_owner_queue_alias_does_not_turn_a_taste_vote_into_a_personal_flag(monkeypatch):
    from app.utils import label_flagged_list as flags

    monkeypatch.setitem(flags._ANSWER_ALIASES, "dull", "drop")
    card = _make_rich_cand(1, cat="sports")
    other = _make_rich_cand(2, cat="sports")
    day = "2025-03-10"
    grader = "user:501"
    vote = {
        "grader": grader,
        "item_key": card["item_key"],
        "grade": " Dull ",
        "graded_at": f"{day}T18:00:00Z",
    }
    assert flags.normalize_triage_flag_answer(vote["grade"]) == "drop"

    result = count_helper_resolved_flags(
        {day: [vote]},
        {day: {"candidates": [card], "captured_at": f"{day}T15:00:00Z"}},
        {"candidates": [other], "captured_at": "2025-03-11T15:00:00Z"},
        latest_day="2025-03-11",
        grader=grader,
    )
    assert result["flagged_changes"] == []
    assert result["removed_count"] == result["fixed_count"] == 0


def test_flag_feedback_requires_a_real_original_and_a_newer_capture():
    day, today = "2025-03-10", "2025-03-11"
    card = _make_rich_cand(1, cat="sports")
    latest = _make_rich_cand(1, cat="sports")
    latest["card"]["headline"] = "New headline"
    grades = {
        day: [
            {
                "grader": "user:501",
                "item_key": card["item_key"],
                "grade": "fix",
                "graded_at": f"{day}T18:00:00Z",
            }
        ]
    }
    original = {"candidates": [card], "captured_at": f"{day}T15:00:00Z"}
    current = {"candidates": [latest], "captured_at": f"{today}T15:00:00Z"}
    for before, after, as_of in (
        (None, current, today),
        (original, dict(current, captured_at=original["captured_at"]), day),
        (original, None, today),
        (original, dict(current, candidates=[]), today),
    ):
        result = count_helper_resolved_flags(
            grades, {day: before}, after, latest_day=as_of, grader="user:501"
        )
        assert result["flagged_changes"] == []
        assert result["removed_count"] == result["fixed_count"] == 0


@pytest.mark.parametrize(
    "before, after, changed",
    [
        ("50% chance of rain", "51% chance of rain", False),
        ("A 50 percent chance of rain", "A 51 percent chance of rain", False),
        ("50% chance of rain", "57% chance of rain", True),
        ("Rainfall above 50%", "Rainfall above 51%", True),
        ("At least a 50% chance of rain?", "At least a 51% chance of rain?", True),
        ("50% chance of rain on May 2, 2025", "51% chance of rain on May 3, 2025", True),
        ("50% chance of 2 inches", "51% chance of 3 inches", True),
    ],
)
def test_flag_feedback_distinguishes_title_price_moves_from_edits(
    before, after, changed
):
    def slate(title, chance):
        card = _make_rich_cand(8, cat="weather")
        card["title"] = card["card"]["data"]["name"] = title
        card["card"]["headline"] = f"Rain stands at {chance}%"
        card["card"]["data"]["top_outcomes"] = [
            {"name": "Yes", "probability": chance / 100},
            {"name": "No", "probability": (100 - chance) / 100},
        ]
        return {"candidates": [card], "served_order": [card["item_key"]]}

    original = slate(before, 50)
    original["captured_at"] = "2025-03-10T15:00:00Z"
    day, grader = "2025-03-10", "user:501"
    flag = {
        "item_key": original["served_order"][0],
        "grader": grader,
        "grade": "fix",
        "graded_at": f"{day}T18:00:00Z",
    }
    result = count_helper_resolved_flags(
        {day: [flag]},
        {day: original},
        dict(slate(after, 51), captured_at="2025-03-11T15:00:00Z"),
        latest_day="2025-03-11",
        grader=grader,
    )
    assert result["resolved_count"] == int(changed)
    assert result["flagged_changes"] == (
        [{"title": before, "day": day, "action": "fix", "change": "changed"}]
        if changed
        else []
    )


@pytest.mark.parametrize("removed", [False, True])
def test_personal_change_must_follow_the_vote_on_a_fallback_set(removed):
    day, grader = "2025-03-10", "user:501"
    card = _make_rich_cand(1, cat="sports")
    original = {"candidates": [card], "captured_at": f"{day}T15:00:00Z"}
    latest = _make_rich_cand(2 if removed else 1, cat="sports")
    latest["card"]["headline"] = "A new headline"

    def feedback(graded_at, captured_at, source=original):
        flag = dict(
            grader=grader, grade="fix", item_key=card["item_key"], graded_at=graded_at
        )
        return count_helper_resolved_flags(
            {day: [flag]},
            {day: source},
            dict(candidates=[latest], captured_at=captured_at),
            latest_day="2025-03-12",
            grader=grader,
        )

    # The reader used Monday's set late Tuesday in Pacific time.
    vote = "2025-03-12T06:30:00Z"
    after = "2025-03-12T09:00:00+00:00"
    for invalid in (
        feedback(vote, "2025-03-12T06:29:59Z"),
        feedback(vote, "2025-03-11T23:30:00-07:00"),
        feedback(vote, None),
        feedback(vote, "2025-03-12"),
        feedback(None, after),
        feedback("2025-03-11", after),
        feedback("not a date", after),
        feedback("2025-03-12T06:30:00", after),
        feedback(vote, after, dict(original, captured_at=None)),
        feedback(vote, after, dict(original, captured_at=day)),
        feedback(vote, after, dict(original, captured_at=f"{day}T15:00:00")),
        feedback("2025-03-10T13:00:00Z", after),
    ):
        assert invalid["flagged_changes"] == []
        assert invalid["fixed_count"] == invalid["removed_count"] == 0
        assert invalid["banner_message"] is None
    assert feedback(vote, after)["flagged_changes"] == [
        {
            "title": card["title"],
            "day": "2025-03-11",
            "action": "fix",
            "change": "removed" if removed else "changed",
        }
    ]


@pytest.mark.parametrize(
    "before, after, changed",
    [
        ("Rain stands at 62%", "Rain stands at 64%", False),
        ("Rain at 62 percent", "Rain at 64 percent", False),
        ("Rain by May 2, 2025?", "Rain by May 3, 2025?", True),
        ("At least 2 inches", "At least 3 inches", True),
        ("Above 62% humidity?", "Above 64% humidity?", True),
        ("Above 62% humidity at 62%", "Above 62% humidity at 64%", False),
        ("Humidity ≥ 62% at 62%", "Humidity ≥ 64% at 64%", True),
        ("Rain by May 2, 2025 at 62%", "Rain by May 3, 2025 at 64%", True),
    ],
)
def test_personal_headline_keeps_dates_and_thresholds(before, after, changed):
    day, grader = "2025-03-10", "user:501"
    card = _make_rich_cand(1, cat="weather")
    card["card"]["headline"] = before
    revised = _make_rich_cand(1, cat="weather")
    revised["card"]["headline"] = after
    revised["card"]["data"]["top_outcomes"][0]["rendered_percent"] = 64
    original = dict(candidates=[card], captured_at=f"{day}T15:00:00Z")
    latest = dict(candidates=[revised], captured_at="2025-03-11T15:00:00Z")
    flag = dict(
        grader=grader, grade="fix", item_key=card["item_key"], graded_at=f"{day}T18:00:00Z"
    )
    result = count_helper_resolved_flags(
        {day: [flag]}, {day: original}, latest, latest_day="2025-03-11", grader=grader
    )
    assert bool(result["flagged_changes"]) is changed
    assert result["fixed_count"] == int(changed)
    owner = build_daily_flagged_list(
        day, [flag], original, latest, latest_day="2025-03-11"
    )
    assert owner["items"][0]["status"] == "still_live"

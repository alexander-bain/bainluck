"""Tests for 861: A — unified read-only export of all grades across every surface."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import (
    RankingGrade,
    RankingJudgment,
    RankingSlateSnapshot,
    User,
)
from app.services.database import get_db
from app.utils import cu_label_inbox as cu_inbox
from app.utils.ranking_grade_card import build_ranking_grade


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_element, _compiler, **_kw):
    return "TEXT"


@compiles(ARRAY, "sqlite")
def _compile_array_sqlite(_element, _compiler, **_kw):
    return "TEXT"


@compiles(UUID, "sqlite")
def _compile_uuid_sqlite(_element, _compiler, **_kw):
    return "VARCHAR(36)"


class _AsyncSessionShim:
    def __init__(self, session):
        self._s = session

    async def execute(self, stmt, *args, **kwargs):
        return self._s.execute(stmt, *args, **kwargs)


READONLY_TOKEN = "-".join(["readonly", "token", "for", "test", "861", "export", "surface"])
ADMIN_TOKEN = "-".join(["admin", "token", "for", "test", "861", "export"])
assert len(READONLY_TOKEN) >= 32


def _build_sqlite_db():
    engine = create_engine("sqlite:///:memory:")
    for tbl in (
        User.__table__,
        RankingSlateSnapshot.__table__,
        RankingGrade.__table__,
        RankingJudgment.__table__,
    ):
        tbl.create(engine, checkfirst=True)
    Session = sessionmaker(bind=engine)
    session = Session()

    owner = User(
        id=101,
        firebase_uid="fb-owner-861",
        email="owner.person@example.test",
        display_name="Jordan Owner",
        access_level="owner",
    )
    helper = User(
        id=202,
        firebase_uid="fb-helper-861",
        email="helper.person@example.test",
        display_name="Taylor Helper",
        access_level="labeler",
    )
    session.add_all([owner, helper])

    day1 = datetime(2024, 6, 10, 15, 0, tzinfo=timezone.utc)
    day2 = datetime(2024, 6, 11, 16, 30, tzinfo=timezone.utc)

    def _add_grade(row_id: int, **kwargs):
        row = build_ranking_grade(**kwargs)
        row.id = row_id
        session.add(row)

    # 1. Search snapshot + grade (Search surface, missing served_card_json fallback test)
    session.add(
        RankingSlateSnapshot(
            id="snap-search-200",
            surface="label_search",
            slate_id="search-first-200-v1",
            captured_at=day1,
            ranker_version="search-v1",
            served_order=["q1"],
            candidates=[
                {
                    "item_key": "q1",
                    "group": "sports",
                    "count": 4,
                    "query": "made up team championship",
                    "cards": [{"card_id": "future:77", "title": "Will Made Up Team win?"}],
                    "served_first_card_id": "future:77",
                    "holdout": False,
                }
            ],
            summary={},
        )
    )
    _add_grade(
        1,
        slate_id="search-first-200-v1",
        surface="label_search",
        grader="user:101",
        expert=True,
        position=1,
        item_key="q1",
        grade="shareable",
        note=json.dumps({"answer": "right_first", "chosen_card_id": "future:77"}),
        graded_at=day1,
        served_card=None,
        missing_reason="backfill_snapshot",
    )

    # 2. Fun or not (label_triage) + CU inbox played & search
    _add_grade(
        2,
        slate_id="label-fun-or-not-v1",
        surface="label_triage",
        grader="user:202",
        expert=False,
        position=1,
        item_key="fun:kalshi:EX-1",
        grade="great",
        note="great question",
        graded_at=day2,
        served_card={"title": "Will Comet X be spotted?", "outcomes": ["Yes", "No"]},
    )
    _add_grade(
        3,
        slate_id="label-cu-2024-06-11",
        surface=cu_inbox.PLAYED_UP,
        grader="user:202",
        expert=False,
        position=2,
        item_key="cu:played:1",
        grade=cu_inbox.CODES[0],
        note=None,
        graded_at=day2,
        served_card={
            "item_key": "cu:played:1",
            "kind": "assigned_card",
            "card": {
                "title": "Sample Daily Card",
                "what_to_check": [cu_inbox.GUIDE["played"]],
            },
        },
    )
    _add_grade(
        4,
        slate_id="label-cu-2024-06-11",
        surface=cu_inbox.SURFACE,
        grader="user:202",
        expert=False,
        position=3,
        item_key="cu:group:1",
        grade="shareable",
        note=None,
        graded_at=day2,
        served_card={
            "item_key": "cu:group:1",
            "kind": "keep_fix_drop",
            "card": {
                "title": "Sample Collection Group",
                "what_to_check": [cu_inbox.GUIDE["group"]],
            },
        },
    )

    # 3. Comparisons (label_fun_choice)
    _add_grade(
        5,
        slate_id="label-fun-choice-v1",
        surface="label_fun_choice",
        grader="user:101",
        expert=True,
        position=1,
        item_key="cmp:1",
        grade="shareable",
        note=None,
        graded_at=day2,
        served_card={
            "item_key": "cmp:1",
            "comparison": {
                "left": {"title": "Pair Left Card"},
                "right": {"title": "Pair Right Card"},
                "comparison_omit": 2,
            },
        },
    )

    # 4. Card drafts (label_private_draft)
    _add_grade(
        6,
        slate_id="label-drafts-2024-06-11",
        surface="label_private_draft",
        grader="user:101",
        expert=True,
        position=1,
        item_key="draft:1",
        grade="interesting",
        note="tighten wording",
        graded_at=day2,
        served_card={"item_key": "draft:1", "prompt_text": "Draft prompt question?"},
    )

    # 5. Groupings (RankingGrade grouping + RankingJudgment machinery_proposal)
    _add_grade(
        7,
        slate_id="grouping-candidates-2024-06",
        surface="grouping",
        grader="Legacy Grader Name",
        expert=False,
        position=1,
        item_key="grp:1",
        grade="shareable",
        note="note mentioning helper.person@example.test",
        graded_at=day1,
        served_card={"title": "Grouping Candidate Alpha", "grader_name": "ShouldStrip"},
    )
    for j_payload in (
        {
            "id": 501,
            "date": day1.date(),
            "surface": "machinery_proposal",
            "item_type": "grouping",
            "market_name": "roundup:machinery-sample-1",
            "label": "Keep",
            "notes": "clean group",
            "reviewer": "helper.person@example.test",
            "reason_tags": None,
            "fixable_interesting": False,
            "label_metadata": {
                "grouping_id": "roundup:machinery-sample-1",
                "title": "Sample Machinery Grouping",
                "member_ids": [1, 2, 3],
                "member_names": ["A", "B", "C"],
                "review_day": "2024-06-10",
                "reviewer_tier": "alex",
            },
            "created_at": day1,
        },
        {
            "id": 502,
            "date": day2.date(),
            "surface": "grade_scout_morning_deck",
            "item_type": "scout_morning_deck",
            "market_name": "s01",
            "headline_at_review": "Blind Morning Set One",
            "category_at_review": "Tech",
            "label": "Keep",
            "notes": "strong topic",
            "reviewer": "owner.person@example.test",
            "reason_tags": None,
            "fixable_interesting": False,
            "label_metadata": {
                "deck_date": "2024-06-11",
                "item_id": "s01",
                "grade": "Keep",
                "sealed_key_sha256": "deadbeef" * 8,
                "reviewer_tier": "alex",
            },
            "created_at": day2,
        },
        {
            "id": 503,
            "date": day2.date(),
            "surface": "discover",
            "item_type": "futures",
            "market_id": 999,
            "market_name": "Will Made Up Discovery Event happen?",
            "label": "love",
            "rank_seen": 2,
            "reviewer": "Taylor Sample Name",
            "reason_tags": None,
            "fixable_interesting": False,
            "label_metadata": {
                "reviewer_tier": "kid",
                "card_snapshot": {
                    "name": "Will Made Up Discovery Event happen?",
                    "category": "Culture",
                    "rendered_probability": 42,
                    "reviewer_email": "secret@example.test",
                },
            },
            "created_at": day2,
        },
    ):
        session.execute(RankingJudgment.__table__.insert().values(**j_payload))

    session.commit()
    return session


@pytest.mark.asyncio
async def test_all_grades_returns_every_surface_with_id_only_graders_and_shown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _build_sqlite_db()

    async def _fake_db():
        yield _AsyncSessionShim(session)

    monkeypatch.setenv("ADMIN_READONLY_TOKEN", READONLY_TOKEN)
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN_TOKEN)
    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get(
                "/api/admin/ranking/all-grades",
                headers={"Authorization": f"Bearer {READONLY_TOKEN}"},
            )
            assert resp.status_code == 200, resp.text
            assert resp.headers.get("cache-control") == "private, no-store"
            body = resp.json()
            assert body["total"] == 10
            assert body["count"] == 10
            assert body["has_more"] is False

            # Zero names, emails, or reviewer_tier literals anywhere in response payload.
            raw_json = json.dumps(body)
            for forbidden in (
                "owner.person@example.test",
                "helper.person@example.test",
                "secret@example.test",
                "Jordan Owner",
                "Taylor Helper",
                "Legacy Grader Name",
                "Taylor Sample Name",
                "ShouldStrip",
                "reviewer_tier",
            ):
                assert forbidden not in raw_json, f"leaked {forbidden!r}"

            by_item = {row["item_key"]: row for row in body["grades"]}
            assert set(body["surface_groups"]) == {
                "fun_or_not",
                "comparisons",
                "card_drafts",
                "groupings",
                "search",
                "scout_deck",
                "discover",
            }

            # Verify decoded grades, ID-only graders, and what was shown per surface.
            assert by_item["q1"]["surface_group"] == "search"
            assert by_item["q1"]["grade"] == "right_first"
            assert by_item["q1"]["grader_id"] == "user:101"
            assert by_item["q1"]["shown"]["query"] == "made up team championship"

            assert by_item["fun:kalshi:EX-1"]["surface_group"] == "fun_or_not"
            assert by_item["fun:kalshi:EX-1"]["grade"] == "great"
            assert by_item["fun:kalshi:EX-1"]["grader_id"] == "user:202"
            assert by_item["fun:kalshi:EX-1"]["shown"]["title"] == "Will Comet X be spotted?"

            assert by_item["cu:played:1"]["surface_group"] == "fun_or_not"
            assert by_item["cu:played:1"]["grade"] == "great"
            assert by_item["cu:group:1"]["surface_group"] == "groupings"
            assert by_item["cu:group:1"]["grade"] == "keep"

            assert by_item["cmp:1"]["surface_group"] == "comparisons"
            assert by_item["cmp:1"]["grade"] == "left"
            assert by_item["cmp:1"]["detail"] == {"comparison_omit": 2}
            assert by_item["cmp:1"]["shown"]["comparison"]["left"]["title"] == "Pair Left Card"

            assert by_item["draft:1"]["surface_group"] == "card_drafts"
            assert by_item["draft:1"]["grade"] == "fix"
            assert by_item["draft:1"]["shown"]["prompt_text"] == "Draft prompt question?"

            assert by_item["grp:1"]["surface_group"] == "groupings"
            assert by_item["grp:1"]["grade"] == "amazing"
            assert by_item["grp:1"]["grader_id"].startswith("grader:")
            assert by_item["grp:1"]["shown"]["title"] == "Grouping Candidate Alpha"

            assert by_item["roundup:machinery-sample-1"]["surface_group"] == "groupings"
            assert by_item["roundup:machinery-sample-1"]["grader_id"] == "user:202"
            assert by_item["roundup:machinery-sample-1"]["shown"]["member_ids"] == [1, 2, 3]

            assert by_item["s01"]["surface_group"] == "scout_deck"
            assert by_item["s01"]["grader_id"] == "user:101"
            assert by_item["s01"]["shown"]["title"] == "Blind Morning Set One"
            assert by_item["s01"]["shown"]["deck_date"] == "2024-06-11"

            assert by_item["market:999"]["surface_group"] == "discover"
            assert by_item["market:999"]["grader_id"].startswith("grader:")
            assert by_item["market:999"]["expert"] is False
            assert by_item["market:999"]["shown"]["name"] == "Will Made Up Discovery Event happen?"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_all_grades_filters_by_date_and_surface_and_paginates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _build_sqlite_db()

    async def _fake_db():
        yield _AsyncSessionShim(session)

    monkeypatch.setenv("ADMIN_READONLY_TOKEN", READONLY_TOKEN)
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN_TOKEN)
    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers = {"Authorization": f"Bearer {ADMIN_TOKEN}"}

            # Single day filter
            r_day = await client.get("/api/admin/ranking/all-grades?date=2024-06-10", headers=headers)
            assert r_day.status_code == 200
            assert {row["item_key"] for row in r_day.json()["grades"]} == {
                "q1",
                "grp:1",
                "roundup:machinery-sample-1",
            }

            # Logical surface filter
            r_scout = await client.get(
                "/api/admin/ranking/all-grades?surface=scout_deck", headers=headers
            )
            assert r_scout.status_code == 200
            assert [row["item_key"] for row in r_scout.json()["grades"]] == ["s01"]

            # Exact surface filter
            r_cmp = await client.get(
                "/api/admin/ranking/all-grades?surface=label_fun_choice&date_from=2024-06-11&date_to=2024-06-11",
                headers=headers,
            )
            assert r_cmp.status_code == 200
            assert [row["item_key"] for row in r_cmp.json()["grades"]] == ["cmp:1"]

            # Groupings includes RankingGrade(grouping), RankingJudgment(machinery_proposal), and CU group
            r_grp = await client.get(
                "/api/admin/ranking/all-grades?surface=groupings", headers=headers
            )
            assert r_grp.status_code == 200
            assert {row["item_key"] for row in r_grp.json()["grades"]} == {
                "grp:1",
                "roundup:machinery-sample-1",
                "cu:group:1",
            }

            # Pagination
            r_p1 = await client.get("/api/admin/ranking/all-grades?limit=4&offset=0", headers=headers)
            r_p2 = await client.get("/api/admin/ranking/all-grades?limit=4&offset=4", headers=headers)
            assert r_p1.json()["has_more"] is True
            assert len(r_p1.json()["grades"]) == 4
            assert len(r_p2.json()["grades"]) == 4
            ids_p1 = {(g["source"], g["row_id"]) for g in r_p1.json()["grades"]}
            ids_p2 = {(g["source"], g["row_id"]) for g in r_p2.json()["grades"]}
            assert ids_p1.isdisjoint(ids_p2)

            # Bad dates -> 422
            bad = await client.get("/api/admin/ranking/all-grades?date=not-a-date", headers=headers)
            assert bad.status_code == 422
            bad_combo = await client.get(
                "/api/admin/ranking/all-grades?date=2024-06-10&days=7", headers=headers
            )
            assert bad_combo.status_code == 422

            # Rejects unauthenticated and ?secret=
            assert (await client.get("/api/admin/ranking/all-grades")).status_code == 403
            assert (
                await client.get(f"/api/admin/ranking/all-grades?secret={READONLY_TOKEN}")
            ).status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_readonly_allowlist_and_reader_include_all_grades() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    allowlist = json.loads(
        (repo_root / "tools" / "admin" / "readonly_allowlist.json").read_text(encoding="utf-8")
    )
    entries = {e["name"]: e for e in allowlist["addresses"]}
    assert "ranking_all_grades" in entries
    assert entries["ranking_all_grades"]["path"] == "/api/admin/ranking/all-grades"

    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "bainluck_readonly_read_861", repo_root / "tools" / "admin" / "readonly_read.py"
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    path, query = mod.validate_request("/api/admin/ranking/all-grades?surface=scout_deck&date=2024-06-11")
    assert path == "/api/admin/ranking/all-grades"
    assert query == "surface=scout_deck&date=2024-06-11"


@pytest.mark.asyncio
async def test_all_grades_email_redaction_paths_newest_order_and_pacific_dst_861(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pin Reviewer asks: separate email redactions, exclusive end, newest-first order, Pacific DST."""
    engine = create_engine("sqlite:///:memory:")
    for tbl in (
        User.__table__,
        RankingSlateSnapshot.__table__,
        RankingGrade.__table__,
        RankingJudgment.__table__,
    ):
        tbl.create(engine, checkfirst=True)
    Session = sessionmaker(bind=engine)
    session = Session()

    # T1: 2024-06-10 17:00 PDT == 2024-06-11 00:00 UTC (must map to Pacific 2024-06-10)
    pt_5pm = datetime(2024, 6, 11, 0, 0, 0, tzinfo=timezone.utc)
    # T2: exact exclusive end of Pacific 2024-06-10 == 2024-06-11 00:00 PDT == 2024-06-11 07:00 UTC
    pt_end = datetime(2024, 6, 11, 7, 0, 0, tzinfo=timezone.utc)
    # T3/T4: tie at 2024-06-11 12:00 UTC across two RankingGrade IDs and one RankingJudgment
    tie_ts = datetime(2024, 6, 11, 12, 0, 0, tzinfo=timezone.utc)
    # DST 23h spring-forward (2024-03-10): start 08:00Z, end 2024-03-11 07:00Z
    before_spring = datetime(2024, 3, 10, 7, 30, 0, tzinfo=timezone.utc)
    inside_spring = datetime(2024, 3, 11, 6, 45, 0, tzinfo=timezone.utc)
    # DST 25h fall-back (2024-11-03): start 07:00Z, end 2024-11-04 08:00Z
    inside_fall_extra_hr = datetime(2024, 11, 4, 7, 30, 0, tzinfo=timezone.utc)

    for gid, kwargs in (
        (
            1,
            {
                "slate_id": "s-red",
                "surface": "label_triage",
                # Domain has no dot so _EMAIL_RE cannot match it; must still redact via forbidden_literals
                "grader": "reviewer_nondot@intranet",
                "expert": False,
                "position": 1,
                "item_key": "k-nondot",
                "grade": "great",
                "note": "assigned by reviewer_nondot@intranet and notify unlisted.contact@example.test",
                "graded_at": pt_5pm,
                "served_card": {
                    "title": "Contact unlisted.contact@example.test or reviewer_nondot@intranet",
                },
            },
        ),
        (
            2,
            {
                "slate_id": "s-end",
                "surface": "label_triage",
                "grader": "user:1",
                "expert": False,
                "position": 2,
                "item_key": "k-end",
                "grade": "interesting",
                "note": "at exclusive boundary",
                "graded_at": pt_end,
                "served_card": {"title": "Boundary Card"},
            },
        ),
        (
            3,
            {
                "slate_id": "s-tie",
                "surface": "label_triage",
                "grader": "user:1",
                "expert": False,
                "position": 1,
                "item_key": "k-tie-g3",
                "grade": "great",
                "note": "tie lower grade id",
                "graded_at": tie_ts,
                "served_card": {"title": "Tie Grade 3"},
            },
        ),
        (
            4,
            {
                "slate_id": "s-tie",
                "surface": "label_triage",
                "grader": "user:1",
                "expert": False,
                "position": 2,
                "item_key": "k-tie-g4",
                "grade": "great",
                "note": "tie higher grade id",
                "graded_at": tie_ts,
                "served_card": {"title": "Tie Grade 4"},
            },
        ),
        (
            5,
            {
                "slate_id": "s-dst",
                "surface": "label_triage",
                "grader": "user:1",
                "expert": False,
                "position": 1,
                "item_key": "k-before-spring",
                "grade": "interesting",
                "note": None,
                "graded_at": before_spring,
                "served_card": {"title": "Before Spring"},
            },
        ),
        (
            6,
            {
                "slate_id": "s-dst",
                "surface": "label_triage",
                "grader": "user:1",
                "expert": False,
                "position": 2,
                "item_key": "k-inside-spring",
                "grade": "interesting",
                "note": None,
                "graded_at": inside_spring,
                "served_card": {"title": "Inside Spring"},
            },
        ),
        (
            7,
            {
                "slate_id": "s-dst",
                "surface": "label_triage",
                "grader": "user:1",
                "expert": False,
                "position": 3,
                "item_key": "k-inside-fall",
                "grade": "interesting",
                "note": None,
                "graded_at": inside_fall_extra_hr,
                "served_card": {"title": "Inside Fall 25h"},
            },
        ),
    ):
        row = build_ranking_grade(**kwargs)
        row.id = gid
        session.add(row)

    session.execute(
        RankingJudgment.__table__.insert().values(
            id=801,
            date=tie_ts.date(),
            surface="discover",
            item_type="futures",
            market_id=801,
            market_name="Tie Judgment Card",
            label="love",
            reason_tags=None,
            fixable_interesting=False,
            reviewer="user:1",
            created_at=tie_ts,
        )
    )
    session.commit()

    async def _fake_db():
        yield _AsyncSessionShim(session)

    monkeypatch.setenv("ADMIN_READONLY_TOKEN", READONLY_TOKEN)
    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers = {"Authorization": f"Bearer {READONLY_TOKEN}"}

            # 1a & 1b. Non-grader email (_EMAIL_RE) and non-dot grader identity (forbidden_literals)
            r_jun10 = await client.get("/api/admin/ranking/all-grades?date=2024-06-10", headers=headers)
            assert r_jun10.status_code == 200
            b_jun10 = r_jun10.json()
            # 5 PM PT (2024-06-11T00:00Z) included; exclusive end (2024-06-11T07:00Z) excluded
            assert [g["item_key"] for g in b_jun10["grades"]] == ["k-nondot"]
            row_red = b_jun10["grades"][0]
            assert row_red["grader_id"].startswith("grader:")
            assert "reviewer_nondot@intranet" not in row_red["note"]
            assert "unlisted.contact@example.test" not in row_red["note"]
            assert "[redacted]" in row_red["note"]
            assert "[redacted-email]" in row_red["note"]
            assert "reviewer_nondot@intranet" not in row_red["shown"]["title"]
            assert "unlisted.contact@example.test" not in row_red["shown"]["title"]
            assert "[redacted]" in row_red["shown"]["title"]
            assert "[redacted-email]" in row_red["shown"]["title"]

            # 2. Exclusive window end with date_to also stays out
            r_to10 = await client.get(
                "/api/admin/ranking/all-grades?date_from=2024-06-10&date_to=2024-06-10",
                headers=headers,
            )
            assert [g["item_key"] for g in r_to10.json()["grades"]] == ["k-nondot"]

            # Boundary row appears on 2024-06-11 PT; 5 PM PT row does NOT
            r_jun11 = await client.get("/api/admin/ranking/all-grades?date=2024-06-11", headers=headers)
            b_jun11 = r_jun11.json()
            assert [g["item_key"] for g in b_jun11["grades"]] == [
                "market:801",
                "k-tie-g4",
                "k-tie-g3",
                "k-end",
            ]

            # 3. Full newest-first order + tie-break across all 8 rows
            r_all = await client.get("/api/admin/ranking/all-grades", headers=headers)
            assert [g["item_key"] for g in r_all.json()["grades"]] == [
                "k-inside-fall",
                "market:801",
                "k-tie-g4",
                "k-tie-g3",
                "k-end",
                "k-nondot",
                "k-inside-spring",
                "k-before-spring",
            ]

            # 4. Pacific 23-hour spring-forward DST day (2024-03-10)
            r_spring = await client.get("/api/admin/ranking/all-grades?date=2024-03-10", headers=headers)
            b_spring = r_spring.json()
            assert b_spring["filters"]["date_from"] == "2024-03-10T08:00:00+00:00"
            assert b_spring["filters"]["date_to"] == "2024-03-11T07:00:00+00:00"
            assert [g["item_key"] for g in b_spring["grades"]] == ["k-inside-spring"]

            # 4. Pacific 25-hour fall-back DST day (2024-11-03)
            r_fall = await client.get("/api/admin/ranking/all-grades?date=2024-11-03", headers=headers)
            b_fall = r_fall.json()
            assert b_fall["filters"]["date_from"] == "2024-11-03T07:00:00+00:00"
            assert b_fall["filters"]["date_to"] == "2024-11-04T08:00:00+00:00"
            assert [g["item_key"] for g in b_fall["grades"]] == ["k-inside-fall"]
            r_nov4 = await client.get("/api/admin/ranking/all-grades?date=2024-11-04", headers=headers)
            assert r_nov4.json()["grades"] == []
    finally:
        app.dependency_overrides.clear()

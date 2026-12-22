"""Call 465 / 459 retrospective blind inbox batch tests (invented fixtures only)."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import FuturesMarket, RankingGrade
from app.services import discover_round, guess_ideas, pair_retro_inbox
from app.utils import fun_flag, fun_label_batch
from app.utils.label_inbox_order import inbox_list
from app.utils.ranking_grade_card import build_ranking_grade
from app.utils.unified_labeling import (
    SURFACE_LABEL_TRIAGE,
    build_batch_payload,
    encode_label_grade,
)
from tests.test_daily_real_card_label_set_14562 import _install_auth_and_db, _setup_db


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


class _AsyncSessionAdapter:
    def __init__(self, session):
        self._s = session

    async def execute(self, stmt, *args, **kwargs):
        return self._s.execute(stmt, *args, **kwargs)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _current_assignment_sha(manifest_path: Path | None = None) -> str:
    raw = pair_retro_inbox.load_manifest(manifest_path)
    assert raw is not None
    parsed = []
    seen_pairs: set[str] = set()
    seen_comps: set[tuple[str, str]] = set()
    seen_mids: set[int] = set()
    for c in raw["cases"]:
        if len(parsed) >= pair_retro_inbox.MAX_PAIRS:
            break
        item = pair_retro_inbox._parse_case_identity(c)
        if item is None:
            continue
        le = (item["left"]["source"], item["left"]["external_id"])
        re_ = (item["right"]["source"], item["right"]["external_id"])
        pt = pair_retro_inbox._pair_id_token(le, re_)
        if (
            pt in seen_pairs
            or le in seen_comps
            or re_ in seen_comps
            or item["left"]["market_id"] in seen_mids
            or item["right"]["market_id"] in seen_mids
        ):
            continue
        seen_pairs.add(pt)
        seen_comps.update((le, re_))
        seen_mids.update((item["left"]["market_id"], item["right"]["market_id"]))
        parsed.append(item)
    return pair_retro_inbox._assigned_membership_sha256(parsed)


def _pick_unreserved_pairs(count: int) -> list[tuple[tuple[str, str], tuple[str, str]]]:
    """Generate `count` disjoint synthetic pairs where left, right, and pair are all unreserved."""
    unreserved_singles: list[tuple[str, str]] = []
    idx = 1
    while len(unreserved_singles) < count * 4:
        src = "kalshi" if idx % 2 else "polymarket"
        ext = f"synth-{idx}"
        if not pair_retro_inbox.is_reserved_market(src, ext):
            unreserved_singles.append((src, ext))
        idx += 1

    pairs: list[tuple[tuple[str, str], tuple[str, str]]] = []
    used: set[tuple[str, str]] = set()
    for i in range(len(unreserved_singles)):
        left = unreserved_singles[i]
        if left in used:
            continue
        for j in range(i + 1, len(unreserved_singles)):
            right = unreserved_singles[j]
            if right in used:
                continue
            if not pair_retro_inbox.is_reserved_pair(left, right):
                pairs.append((left, right))
                used.add(left)
                used.add(right)
                break
        if len(pairs) >= count:
            break
    assert len(pairs) == count
    return pairs


def _pick_reserved_single() -> tuple[str, str]:
    idx = 1
    while True:
        ext = f"res-s-{idx}"
        if pair_retro_inbox.is_reserved_market("kalshi", ext):
            return ("kalshi", ext)
        idx += 1


def _pick_reserved_pair_with_unreserved_parts() -> tuple[tuple[str, str], tuple[str, str]]:
    singles: list[tuple[str, str]] = []
    idx = 1
    while len(singles) < 40:
        ext = f"urp-{idx}"
        if not pair_retro_inbox.is_reserved_market("kalshi", ext):
            singles.append(("kalshi", ext))
        idx += 1
    for i in range(len(singles)):
        for j in range(i + 1, len(singles)):
            if pair_retro_inbox.is_reserved_pair(singles[i], singles[j]):
                return (singles[i], singles[j])
    raise AssertionError("Expected a reserved pair from unreserved parts")


def _make_db_session():
    engine = create_engine("sqlite:///:memory:")
    FuturesMarket.__table__.create(engine)
    RankingGrade.__table__.create(engine)
    return engine, sessionmaker(bind=engine)()


def _add_market(
    session,
    mid: int,
    source: str,
    external_id: str,
    title: str,
    *,
    status: str = "open",
    topic: str = "sports",
) -> None:
    session.add(
        FuturesMarket(
            id=mid,
            source=source,
            external_id=external_id,
            name=title,
            category=topic,
            market_type="binary",
            status=status,
            llm_sport_category=topic,
        )
    )


def _component_dict(mid: int, source: str, ext: str, title: str, **overrides: Any) -> dict[str, Any]:
    return {
        "source": source,
        "external_id": ext,
        "market_id": mid,
        "title": title,
        "title_sha256": _sha256(title),
        "eligible": True,
        "retired": False,
        "active_game": False,
        **overrides,
    }


def _case_dict(
    left_mid: int,
    left_ext: tuple[str, str],
    left_title: str,
    right_mid: int,
    right_ext: tuple[str, str],
    right_title: str,
    *,
    left_overrides: dict[str, Any] | None = None,
    right_overrides: dict[str, Any] | None = None,
    **pair_overrides: Any,
) -> dict[str, Any]:
    return {
        "left": _component_dict(left_mid, left_ext[0], left_ext[1], left_title, **(left_overrides or {})),
        "right": _component_dict(right_mid, right_ext[0], right_ext[1], right_title, **(right_overrides or {})),
        "pair_eligible": True,
        "pair_retired": False,
        "pair_active_game": False,
        **pair_overrides,
    }


def _write_manifest(tmp_path: Path, version: str, cases: list[dict[str, Any]]) -> Path:
    path = tmp_path / f"pair_retro_{version}.json"
    path.write_text(json.dumps({"version": version, "cases": cases}), encoding="utf-8")
    return path


@pytest.mark.asyncio
async def test_empty_missing_and_invalid_manifests_stay_hidden(tmp_path: Path, monkeypatch):
    engine, session = _make_db_session()
    try:
        db = _AsyncSessionAdapter(session)
        missing = tmp_path / "missing.json"
        empty = _write_manifest(tmp_path, "v1", [])
        bad_ver = tmp_path / "bad.json"
        bad_ver.write_text(json.dumps({"version": "bad", "cases": [{"x": 1}]}), encoding="utf-8")

        for path in (missing, empty, bad_ver):
            assert await pair_retro_inbox.specs(db, None, manifest_path=path) == []

        async def _assigned_true(_db, _req):
            return True

        monkeypatch.setattr(guess_ideas, "assigned", _assigned_true)
        with pytest.raises(HTTPException) as exc:
            await pair_retro_inbox.resolve(
                db, SimpleNamespace(), "label-pair-retro-v1", None, manifest_path=missing
            )
        assert exc.value.status_code == 404

        listed = inbox_list([], "owner")
        assert listed["batches"] == []
        assert listed["inbox_order"] == []
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_partial_visibility_44_states_hide_every_incomplete_triple(tmp_path: Path):
    """Across 11 invented triples x 4 title-availability states, only complete triples render."""
    pairs = _pick_unreserved_pairs(11)
    hidden_partial_states = 0
    hidden_empty_states = 0
    shown_complete_states = 0

    for idx, (left_ext, right_ext) in enumerate(pairs, 1):
        left_mid = idx * 10 + 1
        right_mid = idx * 10 + 2
        l_title = f"Invented left outcome {idx}"
        r_title = f"Invented right outcome {idx}"
        manifest = _write_manifest(
            tmp_path,
            "v1",
            [_case_dict(left_mid, left_ext, l_title, right_mid, right_ext, r_title)],
        )
        for has_left in (False, True):
            for has_right in (False, True):
                engine, session = _make_db_session()
                try:
                    if has_left:
                        _add_market(session, left_mid, left_ext[0], left_ext[1], l_title)
                    if has_right:
                        _add_market(session, right_mid, right_ext[0], right_ext[1], r_title)
                    session.commit()
                    result = await pair_retro_inbox.specs(
                        _AsyncSessionAdapter(session), None, manifest_path=manifest
                    )
                    if has_left and has_right:
                        assert len(result) == 1
                        assert len(result[0]["real_items"]) == 3
                        shown_complete_states += 1
                    elif not has_left and not has_right:
                        assert result == []
                        hidden_empty_states += 1
                    else:
                        assert result == []
                        hidden_partial_states += 1
                finally:
                    session.close()
                    engine.dispose()

    assert hidden_empty_states == 11
    assert hidden_partial_states == 22
    assert shown_complete_states == 11


@pytest.mark.asyncio
async def test_wording_drift_identity_eligibility_retirement_active_and_reserved(tmp_path: Path):
    pairs = _pick_unreserved_pairs(8)
    reserved_s = _pick_reserved_single()
    res_pair_l, res_pair_r = _pick_reserved_pair_with_unreserved_parts()

    engine, session = _make_db_session()
    try:
        cases: list[dict[str, Any]] = []

        # Case 0: valid control (should be the ONLY admitted triple)
        l0, r0 = pairs[0]
        _add_market(session, 1001, l0[0], l0[1], "Valid control left")
        _add_market(session, 1002, r0[0], r0[1], "Valid control right")
        cases.append(_case_dict(1001, l0, "Valid control left", 1002, r0, "Valid control right"))

        # Case 1: wording drift (DB title differs from frozen manifest)
        l1, r1 = pairs[1]
        _add_market(session, 1011, l1[0], l1[1], "Drifted title in DB")
        _add_market(session, 1012, r1[0], r1[1], "Unchanged right title")
        cases.append(_case_dict(1011, l1, "Frozen left title", 1012, r1, "Unchanged right title"))

        # Case 2: identity mismatch (external_id swapped in DB)
        l2, r2 = pairs[2]
        _add_market(session, 1021, l2[0], "wrong-ext", "Mismatch left")
        _add_market(session, 1022, r2[0], r2[1], "Mismatch right")
        cases.append(_case_dict(1021, l2, "Mismatch left", 1022, r2, "Mismatch right"))

        # Case 3: DB live / active game status
        l3, r3 = pairs[3]
        _add_market(session, 1031, l3[0], l3[1], "Live game left", status="live")
        _add_market(session, 1032, r3[0], r3[1], "Live game right", status="open")
        cases.append(_case_dict(1031, l3, "Live game left", 1032, r3, "Live game right"))

        # Case 4: manifest retired / active_game / eligible flags
        l4, r4 = pairs[4]
        _add_market(session, 1041, l4[0], l4[1], "Retired left")
        _add_market(session, 1042, r4[0], r4[1], "Retired right")
        cases.append(
            _case_dict(
                1041, l4, "Retired left", 1042, r4, "Retired right",
                left_overrides={"retired": True},
            )
        )

        # Case 5: pair active_game unknown (None)
        l5, r5 = pairs[5]
        _add_market(session, 1051, l5[0], l5[1], "Unknown active left")
        _add_market(session, 1052, r5[0], r5[1], "Unknown active right")
        cases.append(
            _case_dict(
                1051, l5, "Unknown active left", 1052, r5, "Unknown active right",
                pair_active_game=None,
            )
        )

        # Case 6: reserved single component
        l6, _ = pairs[6]
        _add_market(session, 1061, reserved_s[0], reserved_s[1], "Reserved single left")
        _add_market(session, 1062, l6[0], l6[1], "Reserved single right")
        cases.append(
            _case_dict(1061, reserved_s, "Reserved single left", 1062, l6, "Reserved single right")
        )

        # Case 7: reserved pair from two unreserved components
        _add_market(session, 1071, res_pair_l[0], res_pair_l[1], "Reserved pair left")
        _add_market(session, 1072, res_pair_r[0], res_pair_r[1], "Reserved pair right")
        cases.append(
            _case_dict(1071, res_pair_l, "Reserved pair left", 1072, res_pair_r, "Reserved pair right")
        )

        # Duplicate pair & overlapping component reusing valid control
        cases.append(_case_dict(1001, l0, "Valid control left", 1002, r0, "Valid control right"))
        l7, _ = pairs[7]
        _add_market(session, 1082, l7[0], l7[1], "Overlap right")
        cases.append(_case_dict(1001, l0, "Valid control left", 1082, l7, "Overlap right"))

        session.commit()
        manifest = _write_manifest(tmp_path, "v1", cases)
        result = await pair_retro_inbox.specs(
            _AsyncSessionAdapter(session), None, manifest_path=manifest
        )
        assert len(result) == 1
        items = result[0]["real_items"]
        assert len(items) == 3
        assert {it["kind"] for it in items[:2]} == {"keep_fix_drop"}
        assert items[2]["kind"] == "compare_pair"
        assert {items[0]["card"]["title"], items[1]["card"]["title"]} == {
            "Valid control left",
            "Valid control right",
        }
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_cap_order_blind_presentation_great_vs_keep_and_priority(tmp_path: Path):
    pairs = _pick_unreserved_pairs(13)  # > 11 cap
    engine, session = _make_db_session()
    try:
        cases = []
        for idx, (left_ext, right_ext) in enumerate(pairs, 1):
            lm, rm = idx * 100 + 1, idx * 100 + 2
            lt, rt = f"Alpha card {idx}", f"Beta card {idx}"
            _add_market(session, lm, left_ext[0], left_ext[1], lt)
            _add_market(session, rm, right_ext[0], right_ext[1], rt)
            cases.append(_case_dict(lm, left_ext, lt, rm, right_ext, rt))
        session.commit()

        manifest = _write_manifest(tmp_path, "v1", cases)
        result = await pair_retro_inbox.specs(
            _AsyncSessionAdapter(session), None, manifest_path=manifest
        )
        assert len(result) == 1
        spec = result[0]
        items = spec["real_items"]
        assert len(items) == 33  # 22 singles + 11 pairs
        singles = items[:22]
        pair_cards = items[22:]
        assert all(it["kind"] == "keep_fix_drop" for it in singles)
        assert all(it["kind"] == "compare_pair" for it in pair_cards)
        assert all(len(it["item_key"]) <= 120 for it in items)

        # Pair order must not reveal single order (check first-appearance index mismatch)
        single_titles = [it["card"]["title"] for it in singles]
        pair_a_titles = [it["card"]["card_a"]["title"] for it in pair_cards]
        pair_single_positions = [single_titles.index(t) for t in pair_a_titles]
        assert pair_single_positions != sorted(pair_single_positions)

        # No leakage of relations, methods, finders, or earlier answers
        for p in pair_cards:
            assert p["card"]["context_line"] == ""
            assert p["card"]["layout"] == "fun_pair"
            assert "source" not in json.dumps(p).lower()
            assert "earlier" not in json.dumps(p).lower()
            assert "finder" not in json.dumps(p).lower()
        for s in singles:
            assert s["card"].get("footer_note") is None

        # Great and Keep remain distinct choices
        choice_values = [c["value"] for c in spec["choices"]]
        assert "great" in choice_values and "keep" in choice_values
        assert "great" != "keep"

        # Prioritized first while old tasks stay accessible
        options = [
            {"batch_id": "label-rodeo-pair-v2", "completed_count": 0, "total_items": 5},
            {"batch_id": "label-pair-retro-v1", "completed_count": 0, "total_items": 33},
            {"batch_id": "label-game-cards-v1", "completed_count": 0, "total_items": 10},
        ]
        owner_inbox = inbox_list(options, "owner")
        assert [b["batch_id"] for b in owner_inbox["batches"]] == [
            "label-pair-retro-v1",
            "label-rodeo-pair-v2",
            "label-game-cards-v1",
        ]
        assert owner_inbox["batches"][0]["start_here"] is True
        helper_inbox = inbox_list(options, "labeler")
        assert helper_inbox["batches"][0]["batch_id"] == "label-pair-retro-v1"
        assert "label-game-cards-v1" in {b["batch_id"] for b in helper_inbox["batches"]}
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_account_version_item_isolation_resume_and_no_training_or_flag_leakage(
    tmp_path: Path, monkeypatch
):
    pairs = _pick_unreserved_pairs(2)
    l0, r0 = pairs[0]
    engine, session = _make_db_session()
    try:
        _add_market(session, 2001, l0[0], l0[1], "Isolated left")
        _add_market(session, 2002, r0[0], r0[1], "Isolated right")
        session.commit()

        m_v1 = _write_manifest(
            tmp_path, "v1", [_case_dict(2001, l0, "Isolated left", 2002, r0, "Isolated right")]
        )
        m_v2 = _write_manifest(
            tmp_path, "v2", [_case_dict(2001, l0, "Isolated left", 2002, r0, "Isolated right")]
        )
        db = _AsyncSessionAdapter(session)
        spec_v1 = (await pair_retro_inbox.specs(db, None, manifest_path=m_v1))[0]
        spec_v2 = (await pair_retro_inbox.specs(db, None, manifest_path=m_v2))[0]
        assert spec_v1["batch_id"] == "label-pair-retro-v1"
        assert spec_v2["batch_id"] == "label-pair-retro-v2"

        first_item = spec_v1["real_items"][0]
        second_item = spec_v1["real_items"][1]
        session.add(
            build_ranking_grade(
                slate_id="label-pair-retro-v1",
                surface=SURFACE_LABEL_TRIAGE,
                grader="acct-a",
                expert=True,
                item_key=first_item["item_key"],
                position=1,
                grade=encode_label_grade(SURFACE_LABEL_TRIAGE, "great"),
                served_card=first_item,
                graded_at=datetime(2025, 3, 10, 12, 0, tzinfo=timezone.utc),
            )
        )
        session.commit()

        # Resume for acct-a omits item 1; acct-b and v2 stay untouched at 0/3
        payload_a = build_batch_payload(
            "label-pair-retro-v1",
            completed_keys={first_item["item_key"]},
            spec_override=spec_v1,
        )
        payload_b = build_batch_payload(
            "label-pair-retro-v1",
            completed_keys=set(),
            spec_override=spec_v1,
        )
        payload_v2 = build_batch_payload(
            "label-pair-retro-v2",
            completed_keys=set(),
            spec_override=spec_v2,
        )
        assert payload_a["already_completed"] == 1
        assert len(payload_a["items"]) == 2
        assert payload_a["items"][0]["item_key"] == second_item["item_key"]
        assert payload_b["already_completed"] == 0
        assert len(payload_b["items"]) == 3
        assert payload_v2["already_completed"] == 0
        assert spec_v1["real_items"][0]["item_key"] != spec_v2["real_items"][0]["item_key"]

        # Zero leakage into product flags (fun_flag, fun_pairs) or training (fun_night, fun_choices)
        assert not "label-pair-retro-v1".startswith(fun_flag.FUN_OR_NOT_SLATE_PREFIX)
        assert not "label-pair-retro-v1".startswith(fun_label_batch.FUN_PAIRS.removesuffix("-v1"))
        assert "label-pair-retro-v1" not in fun_label_batch.FUN_BATCHES
        assert not "label-pair-retro-v1".startswith(fun_label_batch.IDEAS_PREFIX)
        leaked = session.execute(
            select(RankingGrade).where(
                RankingGrade.slate_id.in_(
                    (fun_label_batch.FUN_SINGLES, fun_label_batch.FUN_ROUND_TWO, fun_label_batch.FUN_BASELINE)
                )
            )
        ).scalars().all()
        assert leaked == []
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_route_isolation_for_unassigned_and_two_accounts(tmp_path: Path, monkeypatch):
    pairs = _pick_unreserved_pairs(1)
    l0, r0 = pairs[0]
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    _add_market(db, 3001, l0[0], l0[1], "Route left card")
    _add_market(db, 3002, r0[0], r0[1], "Route right card")
    db.commit()

    manifest = _write_manifest(
        tmp_path, "v1", [_case_dict(3001, l0, "Route left card", 3002, r0, "Route right card")]
    )
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))

    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # Unassigned helper gets 404 (no new privileges)
            r_helper = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer helper-tok"},
            )
            assert r_helper.status_code == 404

            # Owner sees batch prioritized first with 3 items (2 singles then 1 pair)
            r_list = await client.get(
                "/api/admin/ranking/label/batches",
                params={"cu_inbox": 1, "retro_assignment_digest": 1},
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_list.status_code == 200
            retro_rows = [b for b in r_list.json()["batches"] if b["batch_id"] == "label-pair-retro-v1"]
            assert len(retro_rows) == 1
            assert retro_rows[0]["total_items"] == 3
            assert retro_rows[0]["completed_count"] == 0
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "version,manifest_changed,db_changed,saved_mode,expected_outcome",
    [
        # v1: 4 combinations x complete vs partial where drift occurs
        ("v1", False, False, "partial", "resume_2_left"),
        ("v1", False, False, "complete", "resume_0_left"),
        ("v1", True, False, "complete", "withheld"),
        ("v1", False, True, "complete", "withheld"),
        ("v1", True, True, "complete", "withheld"),
        ("v1", True, True, "partial", "withheld"),
        # v2: fresh version starts clean regardless of wording change
        ("v2", False, False, "none", "fresh_3_left"),
        ("v2", True, True, "none", "fresh_3_left"),
        # v2: mismatched manifest vs DB still withheld
        ("v2", True, False, "none", "withheld"),
        ("v2", False, True, "none", "withheld"),
    ],
)
async def test_wording_bound_to_version_across_all_combinations(
    tmp_path: Path,
    version: str,
    manifest_changed: bool,
    db_changed: bool,
    saved_mode: str,
    expected_outcome: str,
):
    pairs = _pick_unreserved_pairs(1)
    l0, r0 = pairs[0]
    orig_left, orig_right = "Original left wording", "Original right wording"
    new_left = "Rewritten left wording"

    engine, session = _make_db_session()
    try:
        # Initially issue v1 with original wording and save either partial (changed single only) or complete (all 3)
        _add_market(session, 4001, l0[0], l0[1], orig_left)
        _add_market(session, 4002, r0[0], r0[1], orig_right)
        session.commit()
        db = _AsyncSessionAdapter(session)

        initial_manifest = _write_manifest(
            tmp_path,
            "v1",
            [_case_dict(4001, l0, orig_left, 4002, r0, orig_right)],
        )
        v1_spec = (await pair_retro_inbox.specs(db, None, manifest_path=initial_manifest))[0]
        v1_items = v1_spec["real_items"]
        if saved_mode in ("partial", "complete"):
            if saved_mode == "partial":
                to_save = [it for it in v1_items if it["kind"] == "keep_fix_drop" and it["card"]["title"] == orig_left]
            else:
                to_save = list(v1_items)
            for idx, it in enumerate(to_save, 1):
                session.add(
                    build_ranking_grade(
                        slate_id="label-pair-retro-v1",
                        surface=SURFACE_LABEL_TRIAGE,
                        grader="acct-a",
                        expert=True,
                        item_key=it["item_key"],
                        position=idx,
                        grade=encode_label_grade(SURFACE_LABEL_TRIAGE, "keep"),
                        served_card={**it, "retro_assignment_sha256": v1_spec["assigned_membership_sha256"]},
                        graded_at=datetime(2025, 3, 10, 12, idx, tzinfo=timezone.utc),
                    )
                )
            session.commit()

        # Apply manifest and/or DB change
        if db_changed:
            mkt = session.execute(select(FuturesMarket).where(FuturesMarket.id == 4001)).scalar_one()
            mkt.name = new_left
            session.commit()
        manifest_left = new_left if manifest_changed else orig_left
        reloaded_manifest = _write_manifest(
            tmp_path,
            version,
            [_case_dict(4001, l0, manifest_left, 4002, r0, orig_right)],
        )

        reloaded = await pair_retro_inbox.specs(db, None, manifest_path=reloaded_manifest)
        if expected_outcome == "withheld":
            assert reloaded == []
            return

        assert len(reloaded) == 1
        completed_keys = set(
            session.execute(
                select(RankingGrade.item_key).where(
                    RankingGrade.slate_id == f"label-pair-retro-{version}",
                    RankingGrade.grader == "acct-a",
                )
            ).scalars().all()
        )
        payload = build_batch_payload(
            f"label-pair-retro-{version}",
            completed_keys=completed_keys,
            spec_override=reloaded[0],
        )
        if expected_outcome == "resume_2_left":
            assert payload["already_completed"] == 1
            assert len(payload["items"]) == 2
        elif expected_outcome == "resume_0_left":
            assert payload["already_completed"] == 3
            assert len(payload["items"]) == 0
        elif expected_outcome == "fresh_3_left":
            assert payload["already_completed"] == 0
            assert len(payload["items"]) == 3
    finally:
        session.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_route_blocks_save_and_resume_on_drifted_triple_while_keeping_control(
    tmp_path: Path, monkeypatch
):
    pairs = _pick_unreserved_pairs(2)
    (l_a, r_a), (l_b, r_b) = pairs
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    _add_market(db, 5001, l_a[0], l_a[1], "Triple A left v1")
    _add_market(db, 5002, r_a[0], r_a[1], "Triple A right v1")
    _add_market(db, 5003, l_b[0], l_b[1], "Triple B left control")
    _add_market(db, 5004, r_b[0], r_b[1], "Triple B right control")
    db.commit()

    orig_manifest = _write_manifest(
        tmp_path,
        "v1",
        [
            _case_dict(5001, l_a, "Triple A left v1", 5002, r_a, "Triple A right v1"),
            _case_dict(5003, l_b, "Triple B left control", 5004, r_b, "Triple B right control"),
        ],
    )
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", orig_manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # First issue and save Triple A's left single under v1 via POST
            spec_init = (
                await pair_retro_inbox.specs(_AsyncSessionAdapter(db), None, manifest_path=orig_manifest)
            )[0]
            all_init_items = build_batch_payload("label-pair-retro-v1", spec_override=spec_init)["items"]
            r_init = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_init.status_code == 200
            items_init = r_init.json()["items"]
            assert len(items_init) == 4
            assert all(it["kind"] == "keep_fix_drop" for it in items_init)
            left_a_item = next(it for it in items_init if it["kind"] == "keep_fix_drop" and it["card"]["title"] == "Triple A left v1")
            pair_a_item = next(it for it in all_init_items if it["kind"] == "compare_pair" and it["card"]["card_a"]["title"] == "Triple A left v1")
            r_save_ok = await client.post(
                "/api/admin/ranking/label/answers",
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                    "item_key": left_a_item["item_key"],
                    "position": left_a_item["position"],
                    "answer": "keep",
                },
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_save_ok.status_code == 200

            # Now rewrite Triple A left in BOTH DB and v1 manifest (updating digest)
            mkt = db.execute(select(FuturesMarket).where(FuturesMarket.id == 5001)).scalar_one()
            mkt.name = "Triple A left rewritten"
            db.commit()
            drifted_manifest = _write_manifest(
                tmp_path,
                "v1",
                [
                    _case_dict(5001, l_a, "Triple A left rewritten", 5002, r_a, "Triple A right v1"),
                    _case_dict(5003, l_b, "Triple B left control", 5004, r_b, "Triple B right control"),
                ],
            )
            monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", drifted_manifest)

            # Same-version manifest wording rewrite changes assignment_sha256 -> entire v1 refused (404).
            r_resume = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_resume.status_code == 404

            # Attempting to save Triple A's pair under drifted v1 is refused (404)
            r_save_blocked = await client.post(
                "/api/admin/ranking/label/answers",
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                    "item_key": pair_a_item["item_key"],
                    "position": pair_a_item["position"],
                    "answer": "great",
                },
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_save_blocked.status_code == 404

            # Single-triple drifted batch refuses save with 404
            only_a_manifest = _write_manifest(
                tmp_path,
                "v1",
                [_case_dict(5001, l_a, "Triple A left rewritten", 5002, r_a, "Triple A right v1")],
            )
            monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", only_a_manifest)
            r_save_404 = await client.post(
                "/api/admin/ranking/label/answers",
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                    "item_key": pair_a_item["item_key"],
                    "position": pair_a_item["position"],
                    "answer": "great",
                },
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_save_404.status_code == 404
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("edited_side", ["left", "right"])
@pytest.mark.parametrize("with_control", [False, True])
async def test_zero_prior_saves_stale_first_post_refused(
    tmp_path: Path, monkeypatch, edited_side: str, with_control: bool
):
    pairs = _pick_unreserved_pairs(2 if with_control else 1)
    l_a, r_a = pairs[0]
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    _add_market(db, 6001, l_a[0], l_a[1], "First stale left v1")
    _add_market(db, 6002, r_a[0], r_a[1], "First stale right v1")
    cases = [_case_dict(6001, l_a, "First stale left v1", 6002, r_a, "First stale right v1")]
    if with_control:
        l_b, r_b = pairs[1]
        _add_market(db, 6003, l_b[0], l_b[1], "Control left unchanged")
        _add_market(db, 6004, r_b[0], r_b[1], "Control right unchanged")
        cases.append(
            _case_dict(6003, l_b, "Control left unchanged", 6004, r_b, "Control right unchanged")
        )
    db.commit()

    orig_manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", orig_manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            spec_init = (
                await pair_retro_inbox.specs(_AsyncSessionAdapter(db), None, manifest_path=orig_manifest)
            )[0]
            all_init_items = build_batch_payload("label-pair-retro-v1", spec_override=spec_init)["items"]
            r_get = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_get.status_code == 200
            items = r_get.json()["items"]
            assert all(it["kind"] == "keep_fix_drop" for it in items)
            assert all(len(it["item_key"]) <= 120 for it in all_init_items)
            left_item = next(
                it
                for it in items
                if it["kind"] == "keep_fix_drop" and it["card"]["title"] == "First stale left v1"
            )
            pair_item = next(
                it
                for it in all_init_items
                if it["kind"] == "compare_pair"
                and it["card"]["card_a"]["title"] == "First stale left v1"
            )

            # Rewrite target or partner in BOTH DB and v1 manifest before any save occurs
            edit_mid = 6001 if edited_side == "left" else 6002
            new_left = "First stale left rewritten" if edited_side == "left" else "First stale left v1"
            new_right = (
                "First stale right rewritten" if edited_side == "right" else "First stale right v1"
            )
            mkt = db.execute(select(FuturesMarket).where(FuturesMarket.id == edit_mid)).scalar_one()
            mkt.name = new_left if edited_side == "left" else new_right
            db.commit()

            drifted_cases = [_case_dict(6001, l_a, new_left, 6002, r_a, new_right)]
            if with_control:
                l_b, r_b = pairs[1]
                drifted_cases.append(
                    _case_dict(6003, l_b, "Control left unchanged", 6004, r_b, "Control right unchanged")
                )
            drifted_manifest = _write_manifest(tmp_path, "v1", drifted_cases)
            monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", drifted_manifest)

            # Zero prior saves: rewritten v1 batch has new digest-bound keys, so the stale key is always 422
            for stale_item in (left_item, pair_item):
                r_post = await client.post(
                    "/api/admin/ranking/label/answers",
                    json={
                        "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                        "item_key": stale_item["item_key"],
                        "position": stale_item["position"],
                        "answer": "keep",
                    },
                    headers={"Authorization": "Bearer owner-tok"},
                )
                assert r_post.status_code == 422

            saved_rows = db.execute(select(RankingGrade)).scalars().all()
            assert len(saved_rows) == 0
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_opposite_side_partial_save_withholds_entire_triple(tmp_path: Path, monkeypatch):
    pairs = _pick_unreserved_pairs(2)
    (l_a, r_a), (l_b, r_b) = pairs
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    _add_market(db, 7001, l_a[0], l_a[1], "Partial A left")
    _add_market(db, 7002, r_a[0], r_a[1], "Partial A right")
    _add_market(db, 7003, l_b[0], l_b[1], "Control B left")
    _add_market(db, 7004, r_b[0], r_b[1], "Control B right")
    db.commit()

    orig_manifest = _write_manifest(
        tmp_path,
        "v1",
        [
            _case_dict(7001, l_a, "Partial A left", 7002, r_a, "Partial A right"),
            _case_dict(7003, l_b, "Control B left", 7004, r_b, "Control B right"),
        ],
    )
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", orig_manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            spec_init = (
                await pair_retro_inbox.specs(_AsyncSessionAdapter(db), None, manifest_path=orig_manifest)
            )[0]
            all_init_items = build_batch_payload("label-pair-retro-v1", spec_override=spec_init)["items"]
            r_init = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_init.status_code == 200
            items = r_init.json()["items"]
            assert all(it["kind"] == "keep_fix_drop" for it in items)
            left_a = next(
                it
                for it in items
                if it["kind"] == "keep_fix_drop" and it["card"]["title"] == "Partial A left"
            )
            right_a = next(
                it
                for it in items
                if it["kind"] == "keep_fix_drop" and it["card"]["title"] == "Partial A right"
            )
            pair_a = next(
                it
                for it in all_init_items
                if it["kind"] == "compare_pair" and it["card"]["card_a"]["title"] == "Partial A left"
            )

            # Save ONLY left single of Triple A
            r_save_left = await client.post(
                "/api/admin/ranking/label/answers",
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                    "item_key": left_a["item_key"],
                    "position": left_a["position"],
                    "answer": "great",
                },
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_save_left.status_code == 200

            # Rewrite ONLY the opposite side (right single) in DB and v1 manifest
            mkt = db.execute(select(FuturesMarket).where(FuturesMarket.id == 7002)).scalar_one()
            mkt.name = "Partial A right rewritten"
            db.commit()
            drifted_v1 = _write_manifest(
                tmp_path,
                "v1",
                [
                    _case_dict(7001, l_a, "Partial A left", 7002, r_a, "Partial A right rewritten"),
                    _case_dict(7003, l_b, "Control B left", 7004, r_b, "Control B right"),
                ],
            )
            monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", drifted_v1)

            # Same-version manifest wording rewrite changes assignment_sha256 -> entire v1 refused (404).
            r_reload = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_reload.status_code == 404

            # Stale POST for right_a or pair_a is rejected with 404 and writes no new row
            for stale_it in (right_a, pair_a):
                r_block = await client.post(
                    "/api/admin/ranking/label/answers",
                    json={
                        "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                        "item_key": stale_it["item_key"],
                        "position": stale_it["position"],
                        "answer": "keep",
                    },
                    headers={"Authorization": "Bearer owner-tok"},
                )
                assert r_block.status_code == 404
            assert len(db.execute(select(RankingGrade)).scalars().all()) == 1

            # Fresh v2 with updated wording starts cleanly at 0/3 for Triple A (0/6 total)
            fresh_v2 = _write_manifest(
                tmp_path,
                "v2",
                [
                    _case_dict(7001, l_a, "Partial A left", 7002, r_a, "Partial A right rewritten"),
                    _case_dict(7003, l_b, "Control B left", 7004, r_b, "Control B right"),
                ],
            )
            monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", fresh_v2)
            r_v2 = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v2",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_v2.status_code == 200
            v2_body = r_v2.json()
            assert v2_body["total_items"] == 6
            assert v2_body["already_completed"] == 0
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_wording_drift_full_matrix_72_states_and_malformed_key(tmp_path: Path):
    """Covers v1/v2 x 6 saved subsets x 2 edited sides x 3 drift modes (72 states) + malformed key."""
    pairs = _pick_unreserved_pairs(1)
    l0, r0 = pairs[0]
    orig_left, orig_right = "Matrix left v1", "Matrix right v1"
    rewritten_left, rewritten_right = "Matrix left rewritten", "Matrix right rewritten"
    saved_subsets = ("none", "left_only", "right_only", "pair_only", "left_and_right", "all_3")
    drift_modes = ("db_only", "manifest_only", "both_simultaneous")

    checked = 0
    for version in ("v1", "v2"):
        for saved_subset in saved_subsets:
            for edited_side in ("left", "right"):
                for drift_mode in drift_modes:
                    checked += 1
                    engine, session = _make_db_session()
                    try:
                        _add_market(session, 8001, l0[0], l0[1], orig_left)
                        _add_market(session, 8002, r0[0], r0[1], orig_right)
                        session.commit()
                        db = _AsyncSessionAdapter(session)

                        init_manifest = _write_manifest(
                            tmp_path,
                            "v1",
                            [_case_dict(8001, l0, orig_left, 8002, r0, orig_right)],
                        )
                        v1_items = (
                            await pair_retro_inbox.specs(db, None, manifest_path=init_manifest)
                        )[0]["real_items"]
                        left_it = next(
                            it
                            for it in v1_items
                            if it["kind"] == "keep_fix_drop" and it["card"]["title"] == orig_left
                        )
                        right_it = next(
                            it
                            for it in v1_items
                            if it["kind"] == "keep_fix_drop" and it["card"]["title"] == orig_right
                        )
                        pair_it = next(it for it in v1_items if it["kind"] == "compare_pair")

                        subset_map = {
                            "none": (),
                            "left_only": (left_it,),
                            "right_only": (right_it,),
                            "pair_only": (pair_it,),
                            "left_and_right": (left_it, right_it),
                            "all_3": (left_it, right_it, pair_it),
                        }
                        for pos, it in enumerate(subset_map[saved_subset], 1):
                            session.add(
                                build_ranking_grade(
                                    slate_id="label-pair-retro-v1",
                                    surface=SURFACE_LABEL_TRIAGE,
                                    grader="acct-a",
                                    expert=True,
                                    item_key=it["item_key"],
                                    position=pos,
                                    grade=encode_label_grade(SURFACE_LABEL_TRIAGE, "keep"),
                                    served_card=it,
                                    graded_at=datetime(2025, 3, 10, 12, pos, tzinfo=timezone.utc),
                                )
                            )
                        session.commit()

                        db_changed = drift_mode in ("db_only", "both_simultaneous")
                        manifest_changed = drift_mode in ("manifest_only", "both_simultaneous")
                        if db_changed:
                            mid = 8001 if edited_side == "left" else 8002
                            mkt = session.execute(
                                select(FuturesMarket).where(FuturesMarket.id == mid)
                            ).scalar_one()
                            mkt.name = rewritten_left if edited_side == "left" else rewritten_right
                            session.commit()

                        m_left = rewritten_left if (manifest_changed and edited_side == "left") else orig_left
                        m_right = (
                            rewritten_right if (manifest_changed and edited_side == "right") else orig_right
                        )
                        reloaded_manifest = _write_manifest(
                            tmp_path,
                            version,
                            [_case_dict(8001, l0, m_left, 8002, r0, m_right)],
                        )
                        reloaded = await pair_retro_inbox.specs(
                            db, None, manifest_path=reloaded_manifest
                        )

                        if version == "v1":
                            if drift_mode == "both_simultaneous" and saved_subset == "none":
                                # Fresh v1 with no prior saves admits new wording with NEW keys only
                                assert len(reloaded) == 1
                                new_keys = {it["item_key"] for it in reloaded[0]["real_items"]}
                                old_keys = {it["item_key"] for it in v1_items}
                                assert new_keys.isdisjoint(old_keys)
                            else:
                                assert reloaded == [], (
                                    f"Admitted drifted v1 state: {saved_subset=} {edited_side=} {drift_mode=}"
                                )
                        else:
                            if drift_mode in ("db_only", "manifest_only"):
                                assert reloaded == []
                            else:
                                assert len(reloaded) == 1
                                assert len(reloaded[0]["real_items"]) == 3
                                assert all(len(it["item_key"]) <= 120 for it in reloaded[0]["real_items"])
                    finally:
                        session.close()
                        engine.dispose()

    assert checked == 72

    # Malformed saved item_key under label-pair-retro-v1 fails closed
    engine, session = _make_db_session()
    try:
        _add_market(session, 8001, l0[0], l0[1], orig_left)
        _add_market(session, 8002, r0[0], r0[1], orig_right)
        manifest = _write_manifest(
            tmp_path, "v1", [_case_dict(8001, l0, orig_left, 8002, r0, orig_right)]
        )
        session.add(
            build_ranking_grade(
                slate_id="label-pair-retro-v1",
                surface=SURFACE_LABEL_TRIAGE,
                grader="acct-a",
                expert=True,
                item_key="retro:v1:legacy-unhashed-key",
                position=1,
                grade=encode_label_grade(SURFACE_LABEL_TRIAGE, "keep"),
                served_card={"kind": "keep_fix_drop", "card": {"title": orig_left}},
                graded_at=datetime(2025, 3, 10, 12, 0, tzinfo=timezone.utc),
            )
        )
        session.commit()
        assert (
            await pair_retro_inbox.specs(_AsyncSessionAdapter(session), None, manifest_path=manifest)
            == []
        )
    finally:
        session.close()
        engine.dispose()


def _pick_unreserved_suffix_pairs(
    suffix_pairs: list[tuple[int, int]],
    *,
    source: str = "imaginary-venue",
    prefix: str = "object-",
) -> list[tuple[tuple[str, str], tuple[str, str]]]:
    pairs = [
        ((source, f"{prefix}{a}"), (source, f"{prefix}{b}"))
        for a, b in suffix_pairs
    ]
    for left, right in pairs:
        assert not pair_retro_inbox.is_reserved_market(*left)
        assert not pair_retro_inbox.is_reserved_market(*right)
        assert not pair_retro_inbox.is_reserved_pair(left, right)
    return pairs


def _shape(items: list[dict[str, Any]]) -> str:
    return "".join("P" if it["kind"] == "compare_pair" else "S" for it in items)


@pytest.mark.asyncio
async def test_identical_title_single_case_preserves_both_singles_and_pair_on_load_and_resume(
    tmp_path: Path, monkeypatch
):
    """Builder B 7873092140: two distinct records sharing one title keep all 3 cards (SSP -> SP -> P)."""
    (left_ext, right_ext) = _pick_unreserved_suffix_pairs([(0, 1)])[0]
    shared_title = "Will it snow at Paperport 0?"

    db, owner, helper, _ = _setup_db(add_categories_column=True)
    _add_market(db, 1, left_ext[0], left_ext[1], shared_title, status="closed", topic="weather")
    _add_market(db, 2, right_ext[0], right_ext[1], shared_title, status="closed", topic="weather")
    db.commit()

    manifest = _write_manifest(
        tmp_path,
        "v1",
        [_case_dict(1, left_ext, shared_title, 2, right_ext, shared_title)],
    )
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))

    # Direct loader + build_batch_payload check
    spec = (await pair_retro_inbox.specs(_AsyncSessionAdapter(db), None, manifest_path=manifest))[0]
    assert spec["allow_market_repeats"] is True
    payload_init = build_batch_payload("label-pair-retro-v1", spec_override=spec)
    assert "retro_triples" not in payload_init
    assert _shape(payload_init["items"]) == "SSP"
    assert payload_init["total_items"] == 3
    assert payload_init["already_completed"] == 0

    k0, k1, _k2 = [it["item_key"] for it in payload_init["items"]]
    payload_after_1 = build_batch_payload(
        "label-pair-retro-v1",
        completed_keys={k0},
        completed_order=[k0],
        spec_override=spec,
    )
    assert _shape(payload_after_1["items"]) == "SP"
    assert payload_after_1["total_items"] == 3
    assert payload_after_1["already_completed"] == 1

    payload_after_2 = build_batch_payload(
        "label-pair-retro-v1",
        completed_keys={k0, k1},
        completed_order=[k0, k1],
        spec_override=spec,
    )
    assert _shape(payload_after_2["items"]) == "P"
    assert payload_after_2["total_items"] == 3
    assert payload_after_2["already_completed"] == 2

    # HTTP route check (initial GET -> POST first single -> resume GET)
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_get = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_get.status_code == 200
            body = r_get.json()
            assert "retro_triples" not in body
            assert _shape(body["items"]) == "SS"
            assert body["total_items"] == 3

            first, second = body["items"]
            r_post = await client.post(
                "/api/admin/ranking/label/answers",
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                    "item_key": first["item_key"],
                    "position": first["position"],
                    "answer": "keep",
                },
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_post.status_code == 200

            r_resume = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_resume.status_code == 200
            resume_body = r_resume.json()
            assert _shape(resume_body["items"]) == "S"
            assert resume_body["total_items"] == 3
            assert resume_body["already_completed"] == 1

            r_post_2 = await client.post(
                "/api/admin/ranking/label/answers",
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                    "item_key": second["item_key"],
                    "position": second["position"],
                    "answer": "keep",
                },
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_post_2.status_code == 200

            r_pairs = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_pairs.status_code == 200
            pairs_body = r_pairs.json()
            assert _shape(pairs_body["items"]) == "P"
            assert pairs_body["total_items"] == 3
            assert pairs_body["already_completed"] == 2
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_cross_case_title_collision_five_cases_keeps_singles_first_on_load_and_resume(
    tmp_path: Path, monkeypatch
):
    """Builder B 7873092140: 5 cases with title[8] == title[2] keep SSSSSSSSSSPPPPP -> SSSPPPPP."""
    pairs = _pick_unreserved_suffix_pairs([(0, 1), (2, 7), (3, 8), (5, 9), (10, 13)])
    titles = [f"Will it snow at Paperport {i}?" for i in range(10)]
    titles[8] = titles[2]

    db, owner, helper, _ = _setup_db(add_categories_column=True)
    cases: list[dict[str, Any]] = []
    for idx, (left_ext, right_ext) in enumerate(pairs):
        lm = idx * 2 + 1
        rm = idx * 2 + 2
        lt = titles[idx * 2]
        rt = titles[idx * 2 + 1]
        _add_market(db, lm, left_ext[0], left_ext[1], lt, status="closed", topic="weather")
        _add_market(db, rm, right_ext[0], right_ext[1], rt, status="closed", topic="weather")
        cases.append(_case_dict(lm, left_ext, lt, rm, right_ext, rt))
    db.commit()

    manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))

    # Direct loader + build_batch_payload check
    spec = (await pair_retro_inbox.specs(_AsyncSessionAdapter(db), None, manifest_path=manifest))[0]
    payload_init = build_batch_payload("label-pair-retro-v1", spec_override=spec)
    assert _shape(payload_init["items"]) == "SSSSSSSSSSPPPPP"
    assert payload_init["total_items"] == 15

    first_seven = [it["item_key"] for it in payload_init["items"][:7]]
    payload_resume = build_batch_payload(
        "label-pair-retro-v1",
        completed_keys=set(first_seven),
        completed_order=first_seven,
        spec_override=spec,
    )
    assert _shape(payload_resume["items"]) == "SSSPPPPP"
    assert payload_resume["total_items"] == 15
    assert payload_resume["already_completed"] == 7

    # HTTP route check (GET -> POST first 7 singles -> GET)
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_get = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_get.status_code == 200
            items = r_get.json()["items"]
            assert _shape(items) == "SSSSSSSSSS"
            assert r_get.json()["total_items"] == 15

            for it in items[:7]:
                r_post = await client.post(
                    "/api/admin/ranking/label/answers",
                    json={
                        "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                        "item_key": it["item_key"],
                        "position": it["position"],
                        "answer": "keep",
                    },
                    headers={"Authorization": "Bearer owner-tok"},
                )
                assert r_post.status_code == 200

            r_resume = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_resume.status_code == 200
            resume_body = r_resume.json()
            assert _shape(resume_body["items"]) == "SSS"
            assert resume_body["total_items"] == 15
            assert resume_body["already_completed"] == 7

            for it in items[7:]:
                assert (
                    await client.post(
                        "/api/admin/ranking/label/answers",
                        json={
                            "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                            "item_key": it["item_key"],
                            "position": it["position"],
                            "answer": "keep",
                        },
                        headers={"Authorization": "Bearer owner-tok"},
                    )
                ).status_code == 200

            r_pairs = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_pairs.status_code == 200
            pairs_body = r_pairs.json()
            assert _shape(pairs_body["items"]) == "PPPPP"
            assert pairs_body["total_items"] == 15
            assert pairs_body["already_completed"] == 10
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_retro_summary_keeps_graders_roles_and_great_vs_plain_keep_distinct(
    tmp_path: Path, monkeypatch
):
    """Builder B 7873092140: separate graders, roles, Great vs plain Keep, and split partials."""
    (left_ext, right_ext) = _pick_unreserved_suffix_pairs([(0, 1)])[0]
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    _add_market(db, 1, left_ext[0], left_ext[1], "Will it snow at Paperport 0?", status="closed", topic="weather")
    _add_market(db, 2, right_ext[0], right_ext[1], "Will it snow at Paperport 1?", status="closed", topic="weather")
    db.commit()

    manifest = _write_manifest(
        tmp_path,
        "v1",
        [
            _case_dict(
                1,
                left_ext,
                "Will it snow at Paperport 0?",
                2,
                right_ext,
                "Will it snow at Paperport 1?",
            )
        ],
    )
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    monkeypatch.setattr(guess_ideas, "assigned", AsyncMock(return_value=True))

    spec = (await pair_retro_inbox.specs(_AsyncSessionAdapter(db), None, manifest_path=manifest))[0]
    payload = build_batch_payload("label-pair-retro-v1", spec_override=spec)
    assert "retro_triples" not in payload
    s1, s2, p1 = payload["items"]

    # Unit check including split-account partial grades (acct-c: 2 singles, acct-d: 1 pair)
    decoded_rows = [
        {"grader": "acct-a", "item_key": s1["item_key"], "grade": "keep", "graded_at": "2025-03-10T10:00:01+00:00"},
        {"grader": "acct-a", "item_key": s2["item_key"], "grade": "dull", "graded_at": "2025-03-10T10:00:02+00:00"},
        {"grader": "acct-a", "item_key": p1["item_key"], "grade": "great", "graded_at": "2025-03-10T10:00:03+00:00"},
        {"grader": "acct-b", "item_key": s1["item_key"], "grade": "great", "graded_at": "2025-03-10T10:01:01+00:00"},
        {"grader": "acct-b", "item_key": s2["item_key"], "grade": "dull", "graded_at": "2025-03-10T10:01:02+00:00"},
        {"grader": "acct-b", "item_key": p1["item_key"], "grade": "keep", "graded_at": "2025-03-10T10:01:03+00:00"},
        {"grader": "acct-c", "item_key": s1["item_key"], "grade": "keep", "graded_at": "2025-03-10T10:02:01+00:00"},
        {"grader": "acct-c", "item_key": s2["item_key"], "grade": "dull", "graded_at": "2025-03-10T10:02:02+00:00"},
        {"grader": "acct-d", "item_key": p1["item_key"], "grade": "great", "graded_at": "2025-03-10T10:02:03+00:00"},
    ]
    sum_a = pair_retro_inbox.summarize_retro_grades("label-pair-retro-v1", spec, decoded_rows, grader="acct-a")
    sum_b = pair_retro_inbox.summarize_retro_grades("label-pair-retro-v1", spec, decoded_rows, grader="acct-b")
    sum_c = pair_retro_inbox.summarize_retro_grades("label-pair-retro-v1", spec, decoded_rows, grader="acct-c")
    sum_d = pair_retro_inbox.summarize_retro_grades("label-pair-retro-v1", spec, decoded_rows, grader="acct-d")

    assert sum_a["counts"] == {"great": 1, "plain_keep": 1, "fix": 0, "dull": 1, "drop": 0}
    assert sum_a["by_role"] == {
        "single": {"great": 0, "plain_keep": 1, "fix": 0, "dull": 1, "drop": 0},
        "pair": {"great": 1, "plain_keep": 0, "fix": 0, "dull": 0, "drop": 0},
    }
    assert sum_a["complete_triples"] == 1
    assert sum_a["incomplete_triples"] == 0

    assert sum_b["counts"] == {"great": 1, "plain_keep": 1, "fix": 0, "dull": 1, "drop": 0}
    assert sum_b["by_role"] == {
        "single": {"great": 1, "plain_keep": 0, "fix": 0, "dull": 1, "drop": 0},
        "pair": {"great": 0, "plain_keep": 1, "fix": 0, "dull": 0, "drop": 0},
    }
    assert sum_b["complete_triples"] == 1
    assert sum_b["incomplete_triples"] == 0

    assert sum_c["complete_triples"] == 0
    assert sum_c["incomplete_triples"] == 1
    assert sum_c["by_role"]["pair"] == {"great": 0, "plain_keep": 0, "fix": 0, "dull": 0, "drop": 0}
    assert sum_d["complete_triples"] == 0
    assert sum_d["incomplete_triples"] == 1
    assert sum_d["by_role"]["single"] == {"great": 0, "plain_keep": 0, "fix": 0, "dull": 0, "drop": 0}

    # HTTP summary route isolation across two separate accounts
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            for tok, answers in (
                ("owner-tok", ("keep", "dull", "great")),
                ("helper-tok", ("great", "dull", "keep")),
            ):
                for item, ans in zip((s1, s2, p1), answers):
                    r_post = await client.post(
                        "/api/admin/ranking/label/answers",
                        json={
                            "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                            "item_key": item["item_key"],
                            "position": item["position"],
                            "answer": ans,
                        },
                        headers={"Authorization": f"Bearer {tok}"},
                    )
                    assert r_post.status_code == 200

            r_owner_sum = await client.get(
                "/api/admin/ranking/label/summary",
                params={"batch_id": "label-pair-retro-v1"},
                headers={"Authorization": "Bearer owner-tok"},
            )
            r_helper_sum = await client.get(
                "/api/admin/ranking/label/summary",
                params={"batch_id": "label-pair-retro-v1"},
                headers={"Authorization": "Bearer helper-tok"},
            )
            assert r_owner_sum.status_code == 200
            assert r_helper_sum.status_code == 200
            owner_rs = r_owner_sum.json()["retro_summary"]
            helper_rs = r_helper_sum.json()["retro_summary"]
            assert owner_rs["by_role"]["pair"] == {"great": 1, "plain_keep": 0, "fix": 0, "dull": 0, "drop": 0}
            assert owner_rs["by_role"]["single"] == {"great": 0, "plain_keep": 1, "fix": 0, "dull": 1, "drop": 0}
            assert owner_rs["complete_triples"] == 1
            assert helper_rs["by_role"]["pair"] == {"great": 0, "plain_keep": 1, "fix": 0, "dull": 0, "drop": 0}
            assert helper_rs["by_role"]["single"] == {"great": 1, "plain_keep": 0, "fix": 0, "dull": 1, "drop": 0}
            assert helper_rs["complete_triples"] == 1
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("case_count", [5, 11])
async def test_client_item_keys_hide_pair_membership_on_initial_and_resumed_http_payloads(
    tmp_path: Path, monkeypatch, case_count: int
):
    """Checker 7873676892 & Coordinator 7873868806: keys share no triple field on load or resume."""
    pairs = _pick_unreserved_pairs(case_count)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    cases: list[dict[str, Any]] = []
    for idx, (left_ext, right_ext) in enumerate(pairs, 1):
        lm, rm = idx * 100 + 1, idx * 100 + 2
        lt, rt = f"Opaque card left {idx}", f"Opaque card right {idx}"
        _add_market(db, lm, left_ext[0], left_ext[1], lt, status="closed", topic="weather")
        _add_market(db, rm, right_ext[0], right_ext[1], rt, status="closed", topic="weather")
        cases.append(_case_dict(lm, left_ext, lt, rm, right_ext, rt))
    db.commit()

    manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_init = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_init.status_code == 200
            init_body = r_init.json()
            assert "retro_triples" not in init_body
            assert init_body["total_items"] == case_count * 3
            init_items = init_body["items"]
            assert len(init_items) == case_count * 2
            assert _shape(init_items) == "S" * (case_count * 2)

            init_parts = [it["item_key"].split(":") for it in init_items]
            assert all(len(p) == 5 for p in init_parts)
            assert len({p[2] for p in init_parts}) == case_count * 2
            assert len({p[4] for p in init_parts}) == case_count * 2
            assert all(len(it["item_key"]) <= 120 for it in init_items)

            # Save the first single (belonging to some case in the shuffled set)
            first_single = init_items[0]
            r_save = await client.post(
                "/api/admin/ranking/label/answers",
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                    "item_key": first_single["item_key"],
                    "position": first_single["position"],
                    "answer": "keep",
                },
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_save.status_code == 200

            # Resume: all remaining singles stay completely unlinkable and zero pairs appear
            r_resume = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_resume.status_code == 200
            resume_body = r_resume.json()
            assert "retro_triples" not in resume_body
            resume_items = resume_body["items"]
            assert len(resume_items) == case_count * 2 - 1
            assert _shape(resume_items) == "S" * (case_count * 2 - 1)
            resume_parts = [it["item_key"].split(":") for it in resume_items]
            assert len({p[2] for p in resume_parts}) == case_count * 2 - 1
            assert len({p[4] for p in resume_parts}) == case_count * 2 - 1

            # Rewrite the partner of the saved single in DB + v1 manifest: whole triple withheld
            saved_title = first_single["card"]["title"]
            target_case = next(
                c
                for c in cases
                if c["left"]["title"] == saved_title or c["right"]["title"] == saved_title
            )
            partner_side = "right" if target_case["left"]["title"] == saved_title else "left"
            partner_mid = target_case[partner_side]["market_id"]
            partner_new_title = f"{target_case[partner_side]['title']} rewritten"
            mkt = db.execute(
                select(FuturesMarket).where(FuturesMarket.id == partner_mid)
            ).scalar_one()
            mkt.name = partner_new_title
            db.commit()

            drifted_cases: list[dict[str, Any]] = []
            for c in cases:
                if c is target_case:
                    lt = partner_new_title if partner_side == "left" else c["left"]["title"]
                    rt = partner_new_title if partner_side == "right" else c["right"]["title"]
                    drifted_cases.append(
                        _case_dict(
                            c["left"]["market_id"],
                            (c["left"]["source"], c["left"]["external_id"]),
                            lt,
                            c["right"]["market_id"],
                            (c["right"]["source"], c["right"]["external_id"]),
                            rt,
                        )
                    )
                else:
                    drifted_cases.append(c)
            drifted_manifest = _write_manifest(tmp_path, "v1", drifted_cases)
            monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", drifted_manifest)

            r_after_drift = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_after_drift.status_code == 404
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("case_count", [5, 11])
async def test_pairs_withheld_until_all_singles_completed_and_early_pair_post_refused(
    tmp_path: Path, monkeypatch, case_count: int
):
    """Builder B 7875245960 #1: zero pairs delivered or accepted before all singles complete."""
    pairs = _pick_unreserved_pairs(case_count)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    cases: list[dict[str, Any]] = []
    for idx, (left_ext, right_ext) in enumerate(pairs, 1):
        lm, rm = idx * 100 + 1, idx * 100 + 2
        lt, rt = f"Gated left {idx}", f"Gated right {idx}"
        _add_market(db, lm, left_ext[0], left_ext[1], lt, status="closed", topic="weather")
        _add_market(db, rm, right_ext[0], right_ext[1], rt, status="closed", topic="weather")
        cases.append(_case_dict(lm, left_ext, lt, rm, right_ext, rt))
    db.commit()

    manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    monkeypatch.setattr(guess_ideas, "assigned", AsyncMock(return_value=True))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    try:
        spec = (await pair_retro_inbox.specs(_AsyncSessionAdapter(db), None, manifest_path=manifest))[0]
        all_items = build_batch_payload("label-pair-retro-v1", spec_override=spec)["items"]
        first_pair = next(it for it in all_items if it["kind"] == "compare_pair")

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_init = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_init.status_code == 200
            init_body = r_init.json()
            assert init_body["total_items"] == case_count * 3
            assert all(it["kind"] != "compare_pair" for it in init_body["items"])
            singles = init_body["items"]
            assert len(singles) == case_count * 2

            # Early pair POST at 0 singles refused with 422 and 0 rows written
            r_early_0 = await client.post(
                "/api/admin/ranking/label/answers",
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                    "item_key": first_pair["item_key"],
                    "position": first_pair["position"],
                    "answer": "great",
                },
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_early_0.status_code == 422
            assert len(db.execute(select(RankingGrade)).scalars().all()) == 0

            # Save 1 single: still 0 pairs on GET, still 422 on pair POST
            assert (
                await client.post(
                    "/api/admin/ranking/label/answers",
                    json={
                        "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                        "item_key": singles[0]["item_key"],
                        "position": singles[0]["position"],
                        "answer": "keep",
                    },
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).status_code == 200
            r_after_1 = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_after_1.status_code == 200
            assert all(it["kind"] != "compare_pair" for it in r_after_1.json()["items"])
            r_early_1 = await client.post(
                "/api/admin/ranking/label/answers",
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                    "item_key": first_pair["item_key"],
                    "position": first_pair["position"],
                    "answer": "great",
                },
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_early_1.status_code == 422
            assert len(db.execute(select(RankingGrade)).scalars().all()) == 1

            # Finish all remaining singles: pairs now unlock for owner ONLY
            for it in singles[1:]:
                assert (
                    await client.post(
                        "/api/admin/ranking/label/answers",
                        json={
                            "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                            "item_key": it["item_key"],
                            "position": it["position"],
                            "answer": "keep",
                        },
                        headers={"Authorization": "Bearer owner-tok"},
                    )
                ).status_code == 200

            r_owner_pairs = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_owner_pairs.status_code == 200
            pair_items = r_owner_pairs.json()["items"]
            assert len(pair_items) == case_count
            assert _shape(pair_items) == "P" * case_count
            assert len({it["item_key"].split(":")[2] for it in pair_items}) == case_count

            assert (
                await client.post(
                    "/api/admin/ranking/label/answers",
                    json={
                        "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                        "item_key": pair_items[0]["item_key"],
                        "position": pair_items[0]["position"],
                        "answer": "great",
                    },
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).status_code == 200

            # Separate account (helper) still sees 0 pairs until helper finishes all singles
            r_helper = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer helper-tok"},
            )
            assert r_helper.status_code == 200
            assert all(it["kind"] != "compare_pair" for it in r_helper.json()["items"])
            assert len(r_helper.json()["items"]) == case_count * 2
            assert (
                await client.post(
                    "/api/admin/ranking/label/answers",
                    json={
                        "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                        "item_key": pair_items[0]["item_key"],
                        "position": pair_items[0]["position"],
                        "answer": "great",
                    },
                    headers={"Authorization": "Bearer helper-tok"},
                )
            ).status_code == 422
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("saved_count", [0, 1, 3])
async def test_same_version_market_id_replacement_invalidates_stale_save_resume_and_completion(
    tmp_path: Path, monkeypatch, saved_count: int
):
    """Builder B 7875245960 #2: replacing left market_id in DB+manifest invalidates v1."""
    (l_a, r_a) = _pick_unreserved_pairs(1)[0]
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    _add_market(db, 9101, l_a[0], l_a[1], "Stable title left", status="closed", topic="weather")
    _add_market(db, 9102, r_a[0], r_a[1], "Stable title right", status="closed", topic="weather")
    db.commit()

    orig_dir = tmp_path / "orig"
    rekeyed_dir = tmp_path / "rekeyed"
    orig_dir.mkdir()
    rekeyed_dir.mkdir()
    orig_manifest = _write_manifest(
        orig_dir,
        "v1",
        [_case_dict(9101, l_a, "Stable title left", 9102, r_a, "Stable title right")],
    )
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", orig_manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    try:
        spec_orig = (
            await pair_retro_inbox.specs(_AsyncSessionAdapter(db), None, manifest_path=orig_manifest)
        )[0]
        orig_items = build_batch_payload("label-pair-retro-v1", spec_override=spec_orig)["items"]
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            for it in orig_items[:saved_count]:
                assert (
                    await client.post(
                        "/api/admin/ranking/label/answers",
                        json={
                            "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                            "item_key": it["item_key"],
                            "position": it["position"],
                            "answer": "great" if it["kind"] == "compare_pair" else "keep",
                        },
                        headers={"Authorization": "Bearer owner-tok"},
                    )
                ).status_code == 200

            # Replace internal market_id 9101 -> 9201 in BOTH DB and v1 manifest (same source/ext/title)
            from sqlalchemy import update as sa_update

            db.execute(sa_update(FuturesMarket).where(FuturesMarket.id == 9101).values(id=9201))
            db.commit()
            rekeyed_v1 = _write_manifest(
                rekeyed_dir,
                "v1",
                [_case_dict(9201, l_a, "Stable title left", 9102, r_a, "Stable title right")],
            )
            monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", rekeyed_v1)

            if saved_count == 0:
                r_stale = await client.post(
                    "/api/admin/ranking/label/answers",
                    json={
                        "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                        "item_key": orig_items[0]["item_key"],
                        "position": orig_items[0]["position"],
                        "answer": "keep",
                    },
                    headers={"Authorization": "Bearer owner-tok"},
                )
                assert r_stale.status_code == 422
                assert len(db.execute(select(RankingGrade)).scalars().all()) == 0
            else:
                assert (
                    await pair_retro_inbox.specs(
                        _AsyncSessionAdapter(db), None, manifest_path=rekeyed_v1
                    )
                    == []
                )
                r_reload = await client.get(
                    "/api/admin/ranking/label/batch/label-pair-retro-v1",
                    headers={"Authorization": "Bearer owner-tok"},
                )
                assert r_reload.status_code == 404

            # One-sided ID mismatch also withholds
            monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", orig_manifest)
            assert (
                await pair_retro_inbox.specs(
                    _AsyncSessionAdapter(db), None, manifest_path=orig_manifest
                )
                == []
            )

            # Fresh v2 with the replacement ID starts cleanly at 0/3
            fresh_v2 = _write_manifest(
                tmp_path,
                "v2",
                [_case_dict(9201, l_a, "Stable title left", 9102, r_a, "Stable title right")],
            )
            monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", fresh_v2)
            r_v2 = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v2",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_v2.status_code == 200
            v2_body = r_v2.json()
            assert v2_body["total_items"] == 3
            assert v2_body["already_completed"] == 0
            assert len(v2_body["items"]) == 2
            assert _shape(v2_body["items"]) == "SS"
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_catalog_withdrawal_preserves_assigned_denominator_and_reports_withdrawals(
    tmp_path: Path, monkeypatch
):
    """Checker 7877617845 #4: withdrawing 1 title preserves total_triples=3 & reports withdrawn=1."""
    pairs = _pick_unreserved_pairs(3)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    cases = []
    for idx, (l_ext, r_ext) in enumerate(pairs, 1):
        l_mid = 9400 + idx * 2 - 1
        r_mid = 9400 + idx * 2
        l_title = f"Denom left {idx}"
        r_title = f"Denom right {idx}"
        _add_market(db, l_mid, l_ext[0], l_ext[1], l_title, status="closed", topic="weather")
        _add_market(db, r_mid, r_ext[0], r_ext[1], r_title, status="closed", topic="weather")
        cases.append(_case_dict(l_mid, l_ext, l_title, r_mid, r_ext, r_title))
    db.commit()

    manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    try:
        spec0 = (
            await pair_retro_inbox.specs(_AsyncSessionAdapter(db), None, manifest_path=manifest)
        )[0]
        full_items = build_batch_payload("label-pair-retro-v1", spec_override=spec0)["items"]
        singles = [it for it in full_items if it["kind"] != "compare_pair"]
        pair_items = [it for it in full_items if it["kind"] == "compare_pair"]
        assert len(singles) == 6 and len(pair_items) == 3

        # Identify which pair belongs to triple 3 so we withdraw its left title
        t3_left_mid = cases[2]["left"]["market_id"]
        t3_pair_key = spec0["retro_triples"][2][2]
        answered_pairs = [it for it in pair_items if it["item_key"] != t3_pair_key]
        withdrawn_pair = next(it for it in pair_items if it["item_key"] == t3_pair_key)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            for it in [*singles, *answered_pairs]:
                assert (
                    await client.post(
                        "/api/admin/ranking/label/answers",
                        json={
                            "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                            "item_key": it["item_key"],
                            "position": it["position"],
                            "answer": "great" if it["kind"] == "compare_pair" else "keep",
                        },
                        headers={"Authorization": "Bearer owner-tok"},
                    )
                ).status_code == 200

            s_before = (
                await client.get(
                    "/api/admin/ranking/label/summary",
                    params={"batch_id": "label-pair-retro-v1"},
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()["retro_summary"]
            assert s_before["total_triples"] == 3
            assert s_before["active_triples"] == 3
            assert s_before["withdrawn_triples"] == 0
            assert s_before["complete_triples"] == 2
            assert s_before["incomplete_triples"] == 1

            # Withdraw triple 3 by altering its left catalog title
            from sqlalchemy import update as sa_update

            db.execute(
                sa_update(FuturesMarket)
                .where(FuturesMarket.id == t3_left_mid)
                .values(name="Withdrawn wording changed")
            )
            db.commit()

            r_refused = await client.post(
                "/api/admin/ranking/label/answers",
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                    "item_key": withdrawn_pair["item_key"],
                    "position": withdrawn_pair["position"],
                    "answer": "keep",
                },
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_refused.status_code == 422

            s_after_body = (
                await client.get(
                    "/api/admin/ranking/label/summary",
                    params={"batch_id": "label-pair-retro-v1"},
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            assert s_after_body["total_items"] == 9
            s_after = s_after_body["retro_summary"]
            assert s_after["total_triples"] == 3
            assert s_after["active_triples"] == 2
            assert s_after["withdrawn_triples"] == 1
            assert s_after["complete_triples"] == 2
            assert s_after["incomplete_triples"] == 1
            b_after = next(
                b
                for b in (
                    await client.get(
                        "/api/admin/ranking/label/batches?cu_inbox=1&retro_assignment_digest=1",
                        headers={"Authorization": "Bearer owner-tok"},
                    )
                ).json()["batches"]
                if b["batch_id"] == "label-pair-retro-v1"
            )
            assert b_after["total_items"] == 9
            assert b_after["completed_count"] < 9
            assert b_after["withdrawn_triples"] == 1

            # Restoring the catalog wording restores triple 3 and the pending pair
            db.execute(
                sa_update(FuturesMarket)
                .where(FuturesMarket.id == t3_left_mid)
                .values(name=cases[2]["left"]["title"])
            )
            db.commit()
            s_restored = (
                await client.get(
                    "/api/admin/ranking/label/summary",
                    params={"batch_id": "label-pair-retro-v1"},
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()["retro_summary"]
            assert s_restored["total_triples"] == 3
            assert s_restored["active_triples"] == 3
            assert s_restored["withdrawn_triples"] == 0
            assert s_restored["complete_triples"] == 2
            assert s_restored["incomplete_triples"] == 1
            r_batch = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_batch.status_code == 200
            assert [it["item_key"] for it in r_batch.json()["items"]] == [
                withdrawn_pair["item_key"]
            ]
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_twelve_case_manifest_never_refills_from_spare_on_withdrawal(
    tmp_path: Path, monkeypatch
):
    """Builder B 7877931792 / Coordinator 7877972007: cap=11 never refills from case #12."""
    pairs = _pick_unreserved_pairs(12)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    cases = []
    for idx, (l_ext, r_ext) in enumerate(pairs, 1):
        l_mid = 9500 + idx * 2 - 1
        r_mid = 9500 + idx * 2
        l_title = f"Cap left {idx}"
        r_title = f"Cap right {idx}"
        _add_market(db, l_mid, l_ext[0], l_ext[1], l_title, status="closed", topic="weather")
        _add_market(db, r_mid, r_ext[0], r_ext[1], r_title, status="closed", topic="weather")
        cases.append(_case_dict(l_mid, l_ext, l_title, r_mid, r_ext, r_title))
    db.commit()

    manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    try:
        from sqlalchemy import update as sa_update

        # Withdraw case #1 by altering its left catalog title; case #12 must NOT fill the gap.
        db.execute(
            sa_update(FuturesMarket)
            .where(FuturesMarket.id == cases[0]["left"]["market_id"])
            .values(name="Cap left 1 withdrawn")
        )
        db.commit()

        spec = (
            await pair_retro_inbox.specs(_AsyncSessionAdapter(db), None, manifest_path=manifest)
        )[0]
        assert spec["assigned_triples"] == 11
        assert len(spec["retro_triples"]) == 10
        assert spec["withdrawn_triples"] == 1
        admitted_keys = {k for triple in spec["retro_triples"] for k in triple}
        spare_left_tok = pair_retro_inbox._single_id_token(
            cases[11]["left"]["source"], cases[11]["left"]["external_id"]
        )
        spare_right_tok = pair_retro_inbox._single_id_token(
            cases[11]["right"]["source"], cases[11]["right"]["external_id"]
        )
        assert not any(spare_left_tok in k or spare_right_tok in k for k in admitted_keys)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            b_opt = next(
                b
                for b in (
                    await client.get(
                        "/api/admin/ranking/label/batches?cu_inbox=1&retro_assignment_digest=1",
                        headers={"Authorization": "Bearer owner-tok"},
                    )
                ).json()["batches"]
                if b["batch_id"] == "label-pair-retro-v1"
            )
            assert b_opt["total_items"] == 33
            assert b_opt["withdrawn_triples"] == 1

            r_detail = (
                await client.get(
                    "/api/admin/ranking/label/batch/label-pair-retro-v1",
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            assert r_detail["total_items"] == 33
            assert r_detail["withdrawn_triples"] == 1

            r_sum = (
                await client.get(
                    "/api/admin/ranking/label/summary",
                    params={"batch_id": "label-pair-retro-v1"},
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            assert r_sum["total_items"] == 33
            assert r_sum["retro_summary"]["total_triples"] == 11
            assert r_sum["retro_summary"]["active_triples"] == 10
            assert r_sum["retro_summary"]["withdrawn_triples"] == 1
    finally:
        app.dependency_overrides.clear()
        db.close()


_SEVEN_MANIFEST_MUTATIONS = [
    ("pair_retired", lambda c: c.__setitem__("pair_retired", True)),
    ("pair_eligible", lambda c: c.__setitem__("pair_eligible", False)),
    ("pair_active_game", lambda c: c.__setitem__("pair_active_game", True)),
    ("left_retired", lambda c: c["left"].__setitem__("retired", True)),
    ("left_eligible", lambda c: c["left"].__setitem__("eligible", False)),
    ("left_active_game", lambda c: c["left"].__setitem__("active_game", True)),
    ("left_title_sha256", lambda c: c["left"].__setitem__("title_sha256", "0" * 64)),
]


@pytest.mark.asyncio
async def test_same_version_manifest_flags_preserve_five_case_assignment_and_denominator(
    tmp_path: Path, monkeypatch
):
    """Checker 7878594096 / Coordinator 7878683620: 14/15 -> 12/15 (1 withdrawn), never 12/12."""
    import copy

    pairs = _pick_unreserved_pairs(5)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    cases = []
    for idx, (l_ext, r_ext) in enumerate(pairs, 1):
        l_mid = 9700 + idx * 2 - 1
        r_mid = 9700 + idx * 2
        l_title = f"Flag five left {idx}"
        r_title = f"Flag five right {idx}"
        _add_market(db, l_mid, l_ext[0], l_ext[1], l_title, status="closed", topic="weather")
        _add_market(db, r_mid, r_ext[0], r_ext[1], r_title, status="closed", topic="weather")
        cases.append(_case_dict(l_mid, l_ext, l_title, r_mid, r_ext, r_title))
    db.commit()

    manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            detail_init = (
                await client.get(
                    "/api/admin/ranking/label/batch/label-pair-retro-v1",
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            assert detail_init["total_items"] == 15
            for item in detail_init["items"]:
                r = await client.post(
                    "/api/admin/ranking/label/answers",
                    headers={"Authorization": "Bearer owner-tok"},
                    json={
                        "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                        "item_key": item["item_key"],
                        "position": item["position"],
                        "answer": "keep",
                        "expert": True,
                    },
                )
                assert r.status_code == 200

            pairs_detail = (
                await client.get(
                    "/api/admin/ranking/label/batch/label-pair-retro-v1",
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            assert len(pairs_detail["items"]) == 5
            for item in pairs_detail["items"][:4]:
                r = await client.post(
                    "/api/admin/ranking/label/answers",
                    headers={"Authorization": "Bearer owner-tok"},
                    json={
                        "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                        "item_key": item["item_key"],
                        "position": item["position"],
                        "answer": "keep",
                        "expert": True,
                    },
                )
                assert r.status_code == 200
            remaining_pair = pairs_detail["items"][4]
            target_idx = next(
                i
                for i, c in enumerate(cases)
                if pair_retro_inbox._pair_id_token(
                    (c["left"]["source"], c["left"]["external_id"]),
                    (c["right"]["source"], c["right"]["external_id"]),
                )
                in remaining_pair["item_key"]
            )

            for mut_name, mutate in _SEVEN_MANIFEST_MUTATIONS:
                mutated = copy.deepcopy(cases)
                mutate(mutated[target_idx])
                _write_manifest(tmp_path, "v1", mutated)

                if mut_name == "left_title_sha256":
                    r_detail_404 = await client.get(
                        "/api/admin/ranking/label/batch/label-pair-retro-v1",
                        headers={"Authorization": "Bearer owner-tok"},
                    )
                    assert r_detail_404.status_code == 404, mut_name
                    r_sum_404 = await client.get(
                        "/api/admin/ranking/label/summary",
                        params={"batch_id": "label-pair-retro-v1"},
                        headers={"Authorization": "Bearer owner-tok"},
                    )
                    assert r_sum_404.status_code == 404, mut_name
                    continue

                b_opt = next(
                    b
                    for b in (
                        await client.get(
                            "/api/admin/ranking/label/batches?cu_inbox=1&retro_assignment_digest=1",
                            headers={"Authorization": "Bearer owner-tok"},
                        )
                    ).json()["batches"]
                    if b["batch_id"] == "label-pair-retro-v1"
                )
                assert b_opt["total_items"] == 15, mut_name
                assert b_opt["completed_count"] == 12, mut_name
                assert b_opt["withdrawn_triples"] == 1, mut_name

                d_mut = (
                    await client.get(
                        "/api/admin/ranking/label/batch/label-pair-retro-v1",
                        headers={"Authorization": "Bearer owner-tok"},
                    )
                ).json()
                assert d_mut["total_items"] == 15, mut_name
                assert d_mut["already_completed"] == 12, mut_name
                assert d_mut["withdrawn_triples"] == 1, mut_name

                s_mut = (
                    await client.get(
                        "/api/admin/ranking/label/summary",
                        params={"batch_id": "label-pair-retro-v1"},
                        headers={"Authorization": "Bearer owner-tok"},
                    )
                ).json()
                assert s_mut["total_items"] == 15, mut_name
                assert s_mut["done_count"] == 12, mut_name
                rs = s_mut["retro_summary"]
                assert rs["total_triples"] == 5, mut_name
                assert rs["active_triples"] == 4, mut_name
                assert rs["withdrawn_triples"] == 1, mut_name
                assert rs["complete_triples"] == 4, mut_name
                assert rs["incomplete_triples"] == 1, mut_name

                r_refused = await client.post(
                    "/api/admin/ranking/label/answers",
                    headers={"Authorization": "Bearer owner-tok"},
                    json={
                        "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                        "item_key": remaining_pair["item_key"],
                        "position": remaining_pair["position"],
                        "answer": "keep",
                        "expert": True,
                    },
                )
                assert r_refused.status_code in (404, 422), mut_name

            _write_manifest(tmp_path, "v1", cases)
            s_restored = (
                await client.get(
                    "/api/admin/ranking/label/summary",
                    params={"batch_id": "label-pair-retro-v1"},
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            assert s_restored["total_items"] == 15
            assert s_restored["done_count"] == 14
            assert s_restored["retro_summary"]["withdrawn_triples"] == 0
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_same_version_manifest_flags_never_refill_from_spare_in_twelve_case_set(
    tmp_path: Path, monkeypatch
):
    """Checker 7878594096 / Coordinator 7878683620: 1/33 -> 0/33 with no spare admitted."""
    import copy

    pairs = _pick_unreserved_pairs(12)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    cases = []
    for idx, (l_ext, r_ext) in enumerate(pairs, 1):
        l_mid = 9800 + idx * 2 - 1
        r_mid = 9800 + idx * 2
        l_title = f"Flag cap left {idx}"
        r_title = f"Flag cap right {idx}"
        _add_market(db, l_mid, l_ext[0], l_ext[1], l_title, status="closed", topic="weather")
        _add_market(db, r_mid, r_ext[0], r_ext[1], r_title, status="closed", topic="weather")
        cases.append(_case_dict(l_mid, l_ext, l_title, r_mid, r_ext, r_title))
    db.commit()

    manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    spare_left_tok = pair_retro_inbox._single_id_token(
        cases[11]["left"]["source"], cases[11]["left"]["external_id"]
    )
    spare_right_tok = pair_retro_inbox._single_id_token(
        cases[11]["right"]["source"], cases[11]["right"]["external_id"]
    )

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            d0 = (
                await client.get(
                    "/api/admin/ranking/label/batch/label-pair-retro-v1",
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            first_item = d0["items"][0]
            target_idx = next(
                i
                for i, c in enumerate(cases)
                if any(
                    pair_retro_inbox._single_id_token(
                        c[side]["source"], c[side]["external_id"]
                    )
                    in first_item["item_key"]
                    for side in ("left", "right")
                )
            )
            r_save = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer owner-tok"},
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                    "item_key": first_item["item_key"],
                    "position": first_item["position"],
                    "answer": "keep",
                    "expert": True,
                },
            )
            assert r_save.status_code == 200

            for mut_name, mutate in _SEVEN_MANIFEST_MUTATIONS:
                mutated = copy.deepcopy(cases)
                mutate(mutated[target_idx])
                _write_manifest(tmp_path, "v1", mutated)

                if mut_name == "left_title_sha256":
                    r_detail_404 = await client.get(
                        "/api/admin/ranking/label/batch/label-pair-retro-v1",
                        headers={"Authorization": "Bearer owner-tok"},
                    )
                    assert r_detail_404.status_code == 404, mut_name
                    r_sum_404 = await client.get(
                        "/api/admin/ranking/label/summary",
                        params={"batch_id": "label-pair-retro-v1"},
                        headers={"Authorization": "Bearer owner-tok"},
                    )
                    assert r_sum_404.status_code == 404, mut_name
                    continue

                d_mut = (
                    await client.get(
                        "/api/admin/ranking/label/batch/label-pair-retro-v1",
                        headers={"Authorization": "Bearer owner-tok"},
                    )
                ).json()
                assert d_mut["total_items"] == 33, mut_name
                assert d_mut["already_completed"] == 0, mut_name
                assert d_mut["withdrawn_triples"] == 1, mut_name
                keys = [it["item_key"] for it in d_mut["items"]]
                assert not any(
                    spare_left_tok in k or spare_right_tok in k for k in keys
                ), mut_name

                s_mut = (
                    await client.get(
                        "/api/admin/ranking/label/summary",
                        params={"batch_id": "label-pair-retro-v1"},
                        headers={"Authorization": "Bearer owner-tok"},
                    )
                ).json()
                assert s_mut["total_items"] == 33, mut_name
                assert s_mut["done_count"] == 0, mut_name
                assert s_mut["retro_summary"]["total_triples"] == 11, mut_name
                assert s_mut["retro_summary"]["active_triples"] == 10, mut_name
                assert s_mut["retro_summary"]["withdrawn_triples"] == 1, mut_name

            _write_manifest(tmp_path, "v1", cases)
            s_restored = (
                await client.get(
                    "/api/admin/ranking/label/summary",
                    params={"batch_id": "label-pair-retro-v1"},
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            assert s_restored["total_items"] == 33
            assert s_restored["done_count"] == 1
            assert s_restored["retro_summary"]["withdrawn_triples"] == 0
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_all_withdrawn_manifest_cases_return_404(tmp_path: Path, monkeypatch):
    pairs = _pick_unreserved_pairs(2)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    cases = []
    for idx, (l_ext, r_ext) in enumerate(pairs, 1):
        l_mid = 9900 + idx * 2 - 1
        r_mid = 9900 + idx * 2
        l_title = f"All withdrawn left {idx}"
        r_title = f"All withdrawn right {idx}"
        _add_market(db, l_mid, l_ext[0], l_ext[1], l_title, status="closed", topic="weather")
        _add_market(db, r_mid, r_ext[0], r_ext[1], r_title, status="closed", topic="weather")
        c = _case_dict(l_mid, l_ext, l_title, r_mid, r_ext, r_title)
        c["pair_retired"] = True
        cases.append(c)
    db.commit()

    manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r.status_code == 404
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_corrupted_or_reordered_issued_case_refuses_replacement_and_returns_404(
    tmp_path: Path, monkeypatch
):
    """Builder B 7878922176: missing ID, blank ext, deleted row, or moved-to-end returns 404."""
    import copy

    pairs = _pick_unreserved_pairs(12)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    cases = []
    for idx, (l_ext, r_ext) in enumerate(pairs, 1):
        l_mid = 10100 + idx * 2 - 1
        r_mid = 10100 + idx * 2
        l_title = f"Corrupt cap left {idx}"
        r_title = f"Corrupt cap right {idx}"
        _add_market(db, l_mid, l_ext[0], l_ext[1], l_title, status="closed", topic="weather")
        _add_market(db, r_mid, r_ext[0], r_ext[1], r_title, status="closed", topic="weather")
        cases.append(_case_dict(l_mid, l_ext, l_title, r_mid, r_ext, r_title))
    db.commit()

    manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            d0 = (
                await client.get(
                    "/api/admin/ranking/label/batch/label-pair-retro-v1",
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            first_item = d0["items"][0]
            target_idx = next(
                i
                for i, c in enumerate(cases)
                if any(
                    pair_retro_inbox._single_id_token(
                        c[side]["source"], c[side]["external_id"]
                    )
                    in first_item["item_key"]
                    for side in ("left", "right")
                )
            )
            r_save = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer owner-tok"},
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                    "item_key": first_item["item_key"],
                    "position": first_item["position"],
                    "answer": "keep",
                    "expert": True,
                },
            )
            assert r_save.status_code == 200

            def _drop_left_mid(lst):
                del lst[target_idx]["left"]["market_id"]

            def _blank_left_ext(lst):
                lst[target_idx]["left"]["external_id"] = "   "

            def _remove_row(lst):
                del lst[target_idx]

            def _move_to_end(lst):
                row = lst.pop(target_idx)
                lst.append(row)

            for name, mutate_list in (
                ("missing_left_market_id", _drop_left_mid),
                ("blank_left_external_id", _blank_left_ext),
                ("removed_target_row", _remove_row),
                ("moved_target_to_end", _move_to_end),
            ):
                mutated = copy.deepcopy(cases)
                mutate_list(mutated)
                _write_manifest(tmp_path, "v1", mutated)

                r_detail = await client.get(
                    "/api/admin/ranking/label/batch/label-pair-retro-v1",
                    headers={"Authorization": "Bearer owner-tok"},
                )
                assert r_detail.status_code == 404, name

                r_sum = await client.get(
                    "/api/admin/ranking/label/summary",
                    params={"batch_id": "label-pair-retro-v1"},
                    headers={"Authorization": "Bearer owner-tok"},
                )
                assert r_sum.status_code == 404, name

            _write_manifest(tmp_path, "v1", cases)
            s_restored = (
                await client.get(
                    "/api/admin/ranking/label/summary",
                    params={"batch_id": "label-pair-retro-v1"},
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            assert s_restored["total_items"] == 33
            assert s_restored["done_count"] == 1
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_unanswered_displayed_case_mutation_refuses_replacement_and_restores(
    tmp_path: Path, monkeypatch
):
    """Checker 7879032372: unanswered displayed case mutation refuses spares and restores."""
    import copy

    pairs = _pick_unreserved_pairs(12)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    cases = []
    for idx, (l_ext, r_ext) in enumerate(pairs, 1):
        l_mid = 10200 + idx * 2 - 1
        r_mid = 10200 + idx * 2
        l_title = f"Pin cap left {idx}"
        r_title = f"Pin cap right {idx}"
        _add_market(db, l_mid, l_ext[0], l_ext[1], l_title, status="closed", topic="weather")
        _add_market(db, r_mid, r_ext[0], r_ext[1], r_title, status="closed", topic="weather")
        cases.append(_case_dict(l_mid, l_ext, l_title, r_mid, r_ext, r_title))
    db.commit()

    manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    spare_left_tok = pair_retro_inbox._single_id_token(
        cases[11]["left"]["source"], cases[11]["left"]["external_id"]
    )
    spare_right_tok = pair_retro_inbox._single_id_token(
        cases[11]["right"]["source"], cases[11]["right"]["external_id"]
    )

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            d0 = (
                await client.get(
                    "/api/admin/ranking/label/batch/label-pair-retro-v1",
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            assert d0["total_items"] == 33
            first_item = d0["items"][0]
            saved_idx = next(
                i
                for i, c in enumerate(cases[:11])
                if any(
                    pair_retro_inbox._single_id_token(
                        c[side]["source"], c[side]["external_id"]
                    )
                    in first_item["item_key"]
                    for side in ("left", "right")
                )
            )
            # Pick the next assigned (unanswered) case, wrapping at 11.
            target_idx = (saved_idx + 1) % 11
            target_left_tok = pair_retro_inbox._single_id_token(
                cases[target_idx]["left"]["source"],
                cases[target_idx]["left"]["external_id"],
            )
            assert any(target_left_tok in it["item_key"] for it in d0["items"])

            r_save = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer owner-tok"},
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": _current_assignment_sha(),
                    "item_key": first_item["item_key"],
                    "position": first_item["position"],
                    "answer": "keep",
                    "expert": True,
                },
            )
            assert r_save.status_code == 200

            def _drop_left_mid(lst):
                del lst[target_idx]["left"]["market_id"]

            def _blank_left_ext(lst):
                lst[target_idx]["left"]["external_id"] = "   "

            def _remove_row(lst):
                del lst[target_idx]

            def _move_to_end(lst):
                row = lst.pop(target_idx)
                lst.append(row)

            # Corrupt/remove/move unanswered target: set is refused (404) & no spare saves.
            for name, mutate_list in (
                ("missing_left_market_id", _drop_left_mid),
                ("blank_left_external_id", _blank_left_ext),
                ("removed_target_row", _remove_row),
                ("moved_target_to_end", _move_to_end),
            ):
                mutated = copy.deepcopy(cases)
                mutate_list(mutated)
                _write_manifest(tmp_path, "v1", mutated)

                batches = (
                    await client.get(
                        "/api/admin/ranking/label/batches?cu_inbox=1&retro_assignment_digest=1",
                        headers={"Authorization": "Bearer owner-tok"},
                    )
                ).json()["batches"]
                assert not any(
                    b["batch_id"] == "label-pair-retro-v1" for b in batches
                ), name

                r_detail = await client.get(
                    "/api/admin/ranking/label/batch/label-pair-retro-v1",
                    headers={"Authorization": "Bearer owner-tok"},
                )
                assert r_detail.status_code == 404, name

                r_sum = await client.get(
                    "/api/admin/ranking/label/summary",
                    params={"batch_id": "label-pair-retro-v1"},
                    headers={"Authorization": "Bearer owner-tok"},
                )
                assert r_sum.status_code == 404, name

            # Reversing only the selected 11 keeps membership identical (200, 1/33).
            reversed_selected = list(reversed(cases[:11])) + [cases[11]]
            _write_manifest(tmp_path, "v1", reversed_selected)
            r_rev = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_rev.status_code == 200
            assert r_rev.json()["total_items"] == 33
            assert r_rev.json()["already_completed"] == 1

            # Retiring unanswered target keeps 1 withdrawal and admits zero spares.
            retired = copy.deepcopy(cases)
            retired[target_idx]["pair_retired"] = True
            _write_manifest(tmp_path, "v1", retired)
            d_ret = (
                await client.get(
                    "/api/admin/ranking/label/batch/label-pair-retro-v1",
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            assert d_ret["total_items"] == 33
            assert d_ret["already_completed"] == 1
            assert d_ret["withdrawn_triples"] == 1
            assert not any(
                spare_left_tok in it["item_key"] or spare_right_tok in it["item_key"]
                for it in d_ret["items"]
            )

            # Restoring original v1 keeps owner working at 1/33 and unassigned helper refused (404).
            _write_manifest(tmp_path, "v1", cases)
            r_ok = await client.get(
                "/api/admin/ranking/label/summary",
                params={"batch_id": "label-pair-retro-v1"},
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_ok.status_code == 200
            assert r_ok.json()["total_items"] == 33
            assert r_ok.json()["done_count"] == 1
            r_helper = await client.get(
                "/api/admin/ranking/label/summary",
                params={"batch_id": "label-pair-retro-v1"},
                headers={"Authorization": "Bearer helper-tok"},
            )
            assert r_helper.status_code == 404
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_pre_first_save_manifest_change_returns_409_and_writes_zero_rows(
    tmp_path: Path, monkeypatch
):
    """B 7879281198 / Checker 7879334637: mutating before first POST returns 409, zero writes."""
    import copy

    pairs = _pick_unreserved_pairs(12)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    cases = []
    for idx, (l_ext, r_ext) in enumerate(pairs, 1):
        l_mid = 10300 + idx * 2 - 1
        r_mid = 10300 + idx * 2
        l_title = f"Pre save left {idx}"
        r_title = f"Pre save right {idx}"
        _add_market(db, l_mid, l_ext[0], l_ext[1], l_title, status="closed", topic="weather")
        _add_market(db, r_mid, r_ext[0], r_ext[1], r_title, status="closed", topic="weather")
        cases.append(_case_dict(l_mid, l_ext, l_title, r_mid, r_ext, r_title))
    db.commit()

    manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            d0 = (
                await client.get(
                    "/api/admin/ranking/label/batch/label-pair-retro-v1",
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            offered_sha = d0["assignment_sha256"]
            assert isinstance(offered_sha, str) and len(offered_sha) == 64
            first_item = d0["items"][0]
            saved_idx = next(
                i
                for i, c in enumerate(cases[:11])
                if any(
                    pair_retro_inbox._single_id_token(
                        c[side]["source"], c[side]["external_id"]
                    )
                    in first_item["item_key"]
                    for side in ("left", "right")
                )
            )
            target_idx = (saved_idx + 1) % 11

            # Missing assignment_sha256 on first save is refused with 409.
            r_missing = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer owner-tok"},
                json={
                    "batch_id": "label-pair-retro-v1",
                    "item_key": first_item["item_key"],
                    "position": first_item["position"],
                    "answer": "keep",
                },
            )
            assert r_missing.status_code == 409

            def _drop_left_mid(lst):
                del lst[target_idx]["left"]["market_id"]

            def _blank_left_ext(lst):
                lst[target_idx]["left"]["external_id"] = "   "

            def _remove_row(lst):
                del lst[target_idx]

            def _move_to_end(lst):
                row = lst.pop(target_idx)
                lst.append(row)

            for name, mutate_list in (
                ("missing_left_market_id", _drop_left_mid),
                ("blank_left_external_id", _blank_left_ext),
                ("removed_target_row", _remove_row),
                ("moved_target_to_end", _move_to_end),
            ):
                mutated = copy.deepcopy(cases)
                mutate_list(mutated)
                _write_manifest(tmp_path, "v1", mutated)

                r_stale = await client.post(
                    "/api/admin/ranking/label/answers",
                    headers={"Authorization": "Bearer owner-tok"},
                    json={
                        "batch_id": "label-pair-retro-v1",
                        "assignment_sha256": offered_sha,
                        "item_key": first_item["item_key"],
                        "position": first_item["position"],
                        "answer": "keep",
                    },
                )
                assert r_stale.status_code == 409, name

            assert db.query(RankingGrade).filter_by(slate_id="label-pair-retro-v1").count() == 0

            # Restoring v1 lets the original POST succeed (200).
            _write_manifest(tmp_path, "v1", cases)
            r_ok = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer owner-tok"},
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": offered_sha,
                    "item_key": first_item["item_key"],
                    "position": first_item["position"],
                    "answer": "keep",
                },
            )
            assert r_ok.status_code == 200
            assert db.query(RankingGrade).filter_by(slate_id="label-pair-retro-v1").count() == 1
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_unanswered_case_wording_change_after_first_save_returns_404(
    tmp_path: Path, monkeypatch
):
    """B 7879281198 / Checker 7879334637: wording edit on unanswered case returns 404."""
    import copy
    from sqlalchemy import update as sa_update

    pairs = _pick_unreserved_pairs(5)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    cases = []
    for idx, (l_ext, r_ext) in enumerate(pairs, 1):
        l_mid = 10400 + idx * 2 - 1
        r_mid = 10400 + idx * 2
        l_title = f"Word bind left {idx}"
        r_title = f"Word bind right {idx}"
        _add_market(db, l_mid, l_ext[0], l_ext[1], l_title, status="closed", topic="weather")
        _add_market(db, r_mid, r_ext[0], r_ext[1], r_title, status="closed", topic="weather")
        cases.append(_case_dict(l_mid, l_ext, l_title, r_mid, r_ext, r_title))
    db.commit()

    manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            d0 = (
                await client.get(
                    "/api/admin/ranking/label/batch/label-pair-retro-v1",
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            first_item = d0["items"][0]
            saved_idx = next(
                i
                for i, c in enumerate(cases)
                if any(
                    pair_retro_inbox._single_id_token(
                        c[side]["source"], c[side]["external_id"]
                    )
                    in first_item["item_key"]
                    for side in ("left", "right")
                )
            )
            target_idx = (saved_idx + 1) % 5
            target_mid = cases[target_idx]["left"]["market_id"]
            orig_title = cases[target_idx]["left"]["title"]

            r_save = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer owner-tok"},
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": d0["assignment_sha256"],
                    "item_key": first_item["item_key"],
                    "position": first_item["position"],
                    "answer": "keep",
                },
            )
            assert r_save.status_code == 200

            # Change matching title, digest, and DB catalog title on the unanswered case.
            new_title = f"{orig_title} revised"
            mutated = copy.deepcopy(cases)
            mutated[target_idx]["left"]["title"] = new_title
            mutated[target_idx]["left"]["title_sha256"] = pair_retro_inbox._sha256_text(
                new_title
            )
            _write_manifest(tmp_path, "v1", mutated)
            db.execute(
                sa_update(FuturesMarket)
                .where(FuturesMarket.id == target_mid)
                .values(name=new_title)
            )
            db.commit()

            r_detail = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_detail.status_code == 404
            r_sum = await client.get(
                "/api/admin/ranking/label/summary",
                params={"batch_id": "label-pair-retro-v1"},
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_sum.status_code == 404

            # Restoring both manifest and catalog returns 200 and 1/15.
            _write_manifest(tmp_path, "v1", cases)
            db.execute(
                sa_update(FuturesMarket)
                .where(FuturesMarket.id == target_mid)
                .values(name=orig_title)
            )
            db.commit()
            s_ok = (
                await client.get(
                    "/api/admin/ranking/label/summary",
                    params={"batch_id": "label-pair-retro-v1"},
                    headers={"Authorization": "Bearer owner-tok"},
                )
            )
            assert s_ok.status_code == 200
            assert s_ok.json()["total_items"] == 15
            assert s_ok.json()["done_count"] == 1
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("case_count", [5, 12])
async def test_swapping_sides_within_unanswered_pair_is_refused_before_and_after_save(
    tmp_path: Path, monkeypatch, case_count: int
):
    """B 7879442689 / Coordinator 7879451681: within-pair side swap changes assignment digest."""
    import copy

    pairs = _pick_unreserved_pairs(case_count)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    cases = []
    for idx, (l_ext, r_ext) in enumerate(pairs, 1):
        l_mid = 10500 + case_count * 100 + idx * 2 - 1
        r_mid = 10500 + case_count * 100 + idx * 2
        l_title = f"Swap side left {case_count} {idx}"
        r_title = f"Swap side right {case_count} {idx}"
        _add_market(db, l_mid, l_ext[0], l_ext[1], l_title, status="closed", topic="weather")
        _add_market(db, r_mid, r_ext[0], r_ext[1], r_title, status="closed", topic="weather")
        cases.append(_case_dict(l_mid, l_ext, l_title, r_mid, r_ext, r_title))
    db.commit()

    manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    cap = min(case_count, pair_retro_inbox.MAX_PAIRS)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            d0 = (
                await client.get(
                    "/api/admin/ranking/label/batch/label-pair-retro-v1",
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            offered_sha = d0["assignment_sha256"]
            first_item = d0["items"][0]
            saved_idx = next(
                i
                for i, c in enumerate(cases[:cap])
                if any(
                    pair_retro_inbox._single_id_token(
                        c[side]["source"], c[side]["external_id"]
                    )
                    in first_item["item_key"]
                    for side in ("left", "right")
                )
            )
            swap_idx = (saved_idx + 1) % cap

            # 1) Swap sides BEFORE first save -> original POST returns 409, zero writes.
            swapped = copy.deepcopy(cases)
            swapped[swap_idx]["left"], swapped[swap_idx]["right"] = (
                swapped[swap_idx]["right"],
                swapped[swap_idx]["left"],
            )
            _write_manifest(tmp_path, "v1", swapped)
            r_pre = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer owner-tok"},
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": offered_sha,
                    "item_key": first_item["item_key"],
                    "position": first_item["position"],
                    "answer": "keep",
                },
            )
            assert r_pre.status_code == 409
            assert db.query(RankingGrade).filter_by(slate_id="label-pair-retro-v1").count() == 0

            # 2) Restore and reverse only the selected list order -> safe (200).
            reversed_selected = list(reversed(cases[:cap])) + cases[cap:]
            _write_manifest(tmp_path, "v1", reversed_selected)
            r_rev = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_rev.status_code == 200
            assert r_rev.json()["assignment_sha256"] == offered_sha

            # 3) Restore original, save first item (200).
            _write_manifest(tmp_path, "v1", cases)
            r_ok = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer owner-tok"},
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": offered_sha,
                    "item_key": first_item["item_key"],
                    "position": first_item["position"],
                    "answer": "keep",
                },
            )
            assert r_ok.status_code == 200

            # 4) Swap sides AFTER first save -> detail and summary return 404 (no new keys).
            _write_manifest(tmp_path, "v1", swapped)
            r_det_404 = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_det_404.status_code == 404
            r_sum_404 = await client.get(
                "/api/admin/ranking/label/summary",
                params={"batch_id": "label-pair-retro-v1"},
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_sum_404.status_code == 404

            # 5) Restore original -> 200 and exact progress preserved (1 / cap*3).
            _write_manifest(tmp_path, "v1", cases)
            r_restored = await client.get(
                "/api/admin/ranking/label/summary",
                params={"batch_id": "label-pair-retro-v1"},
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_restored.status_code == 200
            assert r_restored.json()["total_items"] == cap * 3
            assert r_restored.json()["done_count"] == 1
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("drift_kind", ["side_swap", "case_removed"])
async def test_overlapping_first_saves_across_manifest_drift_keep_single_digest(
    tmp_path: Path, monkeypatch, drift_kind: str
):
    """Checker 7879724856: two concurrent first saves across a manifest change keep one winning digest."""
    import asyncio
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from app.routes import admin_ranking_eval as routes
    from app.services.database import get_db, get_db_rw

    pairs = _pick_unreserved_pairs(5)
    db_path = tmp_path / "retro_race.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 5},
    )

    @event.listens_for(engine, "connect")
    def _wal(conn, _rec):
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()

    RankingGrade.__table__.create(engine)
    factory = sessionmaker(engine, expire_on_commit=False)

    cases: list[dict[str, Any]] = []
    for idx, (left_ext, right_ext) in enumerate(pairs, 1):
        lm, rm = idx * 100 + 1, idx * 100 + 2
        lt, rt = f"Race left {idx}", f"Race right {idx}"
        cases.append(_case_dict(lm, left_ext, lt, rm, right_ext, rt))

    if drift_kind == "side_swap":
        drifted_cases = []
        for idx, c in enumerate(cases):
            if idx == 1:
                swapped_c = dict(c)
                swapped_c["left"], swapped_c["right"] = c["right"], c["left"]
                drifted_cases.append(swapped_c)
            else:
                drifted_cases.append(c)
    else:
        drifted_cases = [c for idx, c in enumerate(cases) if idx != 1]

    manifest_a = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest_a)

    # Set up seed DB for spec building (markets exist)
    mem_db, owner, helper, _ = _setup_db(add_categories_column=True)
    for idx, (left_ext, right_ext) in enumerate(pairs, 1):
        lm, rm = idx * 100 + 1, idx * 100 + 2
        _add_market(mem_db, lm, left_ext[0], left_ext[1], f"Race left {idx}", status="closed", topic="weather")
        _add_market(mem_db, rm, right_ext[0], right_ext[1], f"Race right {idx}", status="closed", topic="weather")
    mem_db.commit()

    spec_orig = (await pair_retro_inbox.specs(_AsyncSessionAdapter(mem_db), None, manifest_path=manifest_a))[0]
    manifest_b = _write_manifest(tmp_path, "v1", drifted_cases)
    spec_drift = (await pair_retro_inbox.specs(_AsyncSessionAdapter(mem_db), None, manifest_path=manifest_b))[0]
    assert spec_orig["assigned_membership_sha256"] != spec_drift["assigned_membership_sha256"]

    item_orig = build_batch_payload("label-pair-retro-v1", spec_override=spec_orig)["items"][0]
    item_drift = build_batch_payload("label-pair-retro-v1", spec_override=spec_drift)["items"][0]
    assert item_orig["item_key"] == item_drift["item_key"]

    entered_a = asyncio.Event()
    b_read_zero = asyncio.Event()
    a_committed = asyncio.Event()
    empty_reads = 0

    class _RaceSession:
        def __init__(self, s, tag: str):
            self._s = s
            self._tag = tag

        def get_bind(self):
            return self._s.get_bind()

        async def execute(self, stmt, params=None):
            nonlocal empty_reads
            res = self._s.execute(stmt, params or {})
            sql = str(stmt)
            if "ranking_grades" in sql and "ORDER BY" in sql:
                peek = list(res.scalars().all())
                if not peek and self._tag == "A" and empty_reads == 0:
                    empty_reads += 1
                    entered_a.set()
                    await b_read_zero.wait()
                elif not peek and self._tag == "B" and empty_reads == 1:
                    empty_reads += 1
                    b_read_zero.set()
                    await a_committed.wait()
                class _Res:
                    def scalars(self_inner):
                        return self_inner
                    def all(self_inner):
                        return peek
                return _Res()
            return res

        def add(self, obj):
            self._s.add(obj)

        async def flush(self):
            self._s.flush()

        async def commit(self):
            self._s.commit()
            if self._tag == "A":
                a_committed.set()

        async def rollback(self):
            self._s.rollback()

    tags = iter(["A", "B"])

    async def _override_db():
        tag = next(tags, "other")
        s = factory()
        try:
            yield _RaceSession(s, tag)
        finally:
            s.close()

    prev_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    monkeypatch.setattr(routes, "_check_admin_secret", lambda *_a, **_kw: None)
    monkeypatch.setattr("app.routes.admin_utils.account_access_level", lambda _req: "labeler")

    monkeypatch.setattr(routes, "_resolve_label_grader", lambda req, _g=None: req.headers.get("X-Test-Grader", "user:1"))

    async def _none(*_a, **_kw):
        return None

    async def _empty_set(*_a, **_kw):
        return set()

    async def _zero(*_a, **_kw):
        return 0

    async def _empty_dict(*_a, **_kw):
        return {}

    async def _spec_for_req(_db, _bid, **kwargs):
        req = kwargs.get("request")
        tag = req.headers.get("X-Test-Grader", "user:1") if req else "user:1"
        chosen = spec_orig if tag == "user:1" else spec_drift
        return chosen, chosen

    monkeypatch.setattr(routes, "_caller_allowed_categories", _none)
    monkeypatch.setattr(routes, "_load_owner_kept_triage_cards", _empty_set)
    monkeypatch.setattr(routes, "_resolve_label_batch_spec", _spec_for_req)
    monkeypatch.setattr(routes, "_compute_helper_daily_streak", _zero)
    monkeypatch.setattr(routes.cu_inbox_service, "ordinary_credit", _empty_dict)
    monkeypatch.setattr(
        routes,
        "get_mixed_batch_items",
        lambda _bid, spec_override=None, **_kw: build_batch_payload(
            "label-pair-retro-v1", spec_override=spec_override
        )["items"],
    )

    body_a = {
        "batch_id": "label-pair-retro-v1",
        "assignment_sha256": spec_orig["assigned_membership_sha256"],
        "item_key": item_orig["item_key"],
        "position": item_orig["position"],
        "answer": "keep",
    }
    body_b = {
        "batch_id": "label-pair-retro-v1",
        "assignment_sha256": spec_drift["assigned_membership_sha256"],
        "item_key": item_drift["item_key"],
        "position": item_drift["position"],
        "answer": "keep",
    }

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            task_a = asyncio.create_task(
                client.post(
                    "/api/admin/ranking/label/answers",
                    headers={"X-Test-Grader": "user:1"},
                    json=body_a,
                )
            )
            await asyncio.wait_for(entered_a.wait(), timeout=5)
            task_b = asyncio.create_task(
                client.post(
                    "/api/admin/ranking/label/answers",
                    headers={"X-Test-Grader": "user:2"},
                    json=body_b,
                )
            )
            res_a, res_b = await asyncio.wait_for(
                asyncio.gather(task_a, task_b), timeout=5
            )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prev_overrides)
        mem_db.close()
        engine.dispose()

    assert res_a.status_code == 200, res_a.text
    assert res_b.status_code == 409, res_b.text
    assert "changed" in res_b.json()["detail"].lower()

    verify_engine = create_engine(f"sqlite:///{db_path}")
    with sessionmaker(verify_engine)() as vs:
        rows = list(vs.execute(select(RankingGrade)).scalars().all())
    verify_engine.dispose()
    assert len(rows) == 1
    assert rows[0].served_card_json["retro_assignment_sha256"] == spec_orig["assigned_membership_sha256"]


@pytest.mark.asyncio
async def test_unchanged_set_repeats_are_idempotent_same_and_409_conflict_both_roles(
    tmp_path: Path, monkeypatch
):
    """Builder B 7880076416: post-completion retries never append duplicate rows or flip results."""
    pairs = _pick_unreserved_pairs(2)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    cases: list[dict[str, Any]] = []
    for idx, (left_ext, right_ext) in enumerate(pairs, 1):
        lm, rm = idx * 100 + 1, idx * 100 + 2
        lt, rt = f"Repeat left {idx}", f"Repeat right {idx}"
        _add_market(db, lm, left_ext[0], left_ext[1], lt, status="closed", topic="weather")
        _add_market(db, rm, right_ext[0], right_ext[1], rt, status="closed", topic="weather")
        cases.append(_case_dict(lm, left_ext, lt, rm, right_ext, rt))
    db.commit()

    manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    monkeypatch.setattr(guess_ideas, "assigned", AsyncMock(return_value=True))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            det = (
                await client.get(
                    "/api/admin/ranking/label/batch/label-pair-retro-v1",
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            sha = det["assignment_sha256"]
            singles = det["items"]
            assert len(singles) == 4
            # Save singles: Keep, Keep, Great, Keep
            single_answers = ["keep", "keep", "great", "keep"]
            for it, ans in zip(singles, single_answers):
                r = await client.post(
                    "/api/admin/ranking/label/answers",
                    headers={"Authorization": "Bearer owner-tok"},
                    json={
                        "batch_id": "label-pair-retro-v1",
                        "assignment_sha256": sha,
                        "item_key": it["item_key"],
                        "position": it["position"],
                        "answer": ans,
                    },
                )
                assert r.status_code == 200, r.text

            det_pairs = (
                await client.get(
                    "/api/admin/ranking/label/batch/label-pair-retro-v1",
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            wholes = det_pairs["items"]
            assert len(wholes) == 2
            # Save wholes: AB Great, CD Keep
            for it, ans in zip(wholes, ["great", "keep"]):
                r = await client.post(
                    "/api/admin/ranking/label/answers",
                    headers={"Authorization": "Bearer owner-tok"},
                    json={
                        "batch_id": "label-pair-retro-v1",
                        "assignment_sha256": sha,
                        "item_key": it["item_key"],
                        "position": it["position"],
                        "answer": ans,
                    },
                )
                assert r.status_code == 200, r.text

            assert len(db.execute(select(RankingGrade)).scalars().all()) == 6

            # Identical retries on single and whole return 200 with zero new rows
            for it, ans in [(singles[0], "keep"), (wholes[0], "great")]:
                r_dup = await client.post(
                    "/api/admin/ranking/label/answers",
                    headers={"Authorization": "Bearer owner-tok"},
                    json={
                        "batch_id": "label-pair-retro-v1",
                        "assignment_sha256": sha,
                        "item_key": it["item_key"],
                        "position": it["position"],
                        "answer": ans,
                    },
                )
                assert r_dup.status_code == 200, r_dup.text
                assert r_dup.json()["answer"] == ans
            assert len(db.execute(select(RankingGrade)).scalars().all()) == 6

            # Conflicting repeats on A (keep -> great), C (great -> keep), AB (great -> keep), CD (keep -> great)
            for it, bad_ans, orig_ans in [
                (singles[0], "great", "keep"),
                (singles[2], "keep", "great"),
                (wholes[0], "keep", "great"),
                (wholes[1], "great", "keep"),
            ]:
                r_bad = await client.post(
                    "/api/admin/ranking/label/answers",
                    headers={"Authorization": "Bearer owner-tok"},
                    json={
                        "batch_id": "label-pair-retro-v1",
                        "assignment_sha256": sha,
                        "item_key": it["item_key"],
                        "position": it["position"],
                        "answer": bad_ans,
                    },
                )
                assert r_bad.status_code == 409, (it["item_key"], r_bad.status_code, r_bad.text)
                assert f"Already saved as {orig_ans}." in r_bad.json()["detail"]

            assert len(db.execute(select(RankingGrade)).scalars().all()) == 6
            summ = (
                await client.get(
                    "/api/admin/ranking/label/summary",
                    params={"batch_id": "label-pair-retro-v1"},
                    headers={"Authorization": "Bearer owner-tok"},
                )
            ).json()
            assert summ["done_count"] == 6
            assert summ["retro_summary"]["by_role"]["single"]["great"] == 1
            assert summ["retro_summary"]["by_role"]["pair"]["great"] == 1

            # Also verify summarize_retro_grades keeps first-valid row even with a seeded later row
            spec = (await pair_retro_inbox.specs(_AsyncSessionAdapter(db), None, manifest_path=manifest))[0]
            decoded_first = [
                {
                    "grader": f"user:{owner.id}",
                    "item_key": singles[0]["item_key"],
                    "grade": "keep",
                    "graded_at": "2025-01-15T12:00:00+00:00",
                    "id": 1,
                },
                {
                    "grader": f"user:{owner.id}",
                    "item_key": singles[0]["item_key"],
                    "grade": "great",
                    "graded_at": "2025-01-15T12:01:00+00:00",
                    "id": 2,
                },
            ]
            retro_first = pair_retro_inbox.summarize_retro_grades(
                "label-pair-retro-v1", spec, decoded_first, grader=f"user:{owner.id}"
            )
            assert retro_first["by_role"]["single"]["plain_keep"] == 1
            assert retro_first["by_role"]["single"]["great"] == 0
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_summary_route_uses_first_valid_over_seeded_conflicting_history(
    tmp_path: Path, monkeypatch
):
    """Coordinator 7880178860 #1 / Checker 7880136524: GET /summary matches first-valid counted keys."""
    from datetime import datetime, timedelta

    pairs = _pick_unreserved_pairs(2)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    cases: list[dict[str, Any]] = []
    for idx, (left_ext, right_ext) in enumerate(pairs, 1):
        lm, rm = idx * 100 + 1, idx * 100 + 2
        lt, rt = f"Hist left {idx}", f"Hist right {idx}"
        _add_market(db, lm, left_ext[0], left_ext[1], lt, status="closed", topic="weather")
        _add_market(db, rm, right_ext[0], right_ext[1], rt, status="closed", topic="weather")
        cases.append(_case_dict(lm, left_ext, lt, rm, right_ext, rt))
    db.commit()

    manifest = _write_manifest(tmp_path, "v1", cases)
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    monkeypatch.setattr(guess_ideas, "assigned", AsyncMock(return_value=True))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})

    try:
        spec = (await pair_retro_inbox.specs(_AsyncSessionAdapter(db), None, manifest_path=manifest))[0]
        items = build_batch_payload("label-pair-retro-v1", spec_override=spec)["items"]
        singles = [it for it in items if it["kind"] != "compare_pair"]
        wholes = [it for it in items if it["kind"] == "compare_pair"]
        t0 = datetime(2025, 1, 15, 12, 0, 0)

        # First-valid: A=keep, B=keep, C=great, D=keep, AB=great, CD=keep
        for idx, (it, ans) in enumerate(
            [
                (singles[0], "keep"),
                (singles[1], "keep"),
                (singles[2], "great"),
                (singles[3], "keep"),
                (wholes[0], "great"),
                (wholes[1], "keep"),
            ]
        ):
            g = RankingGrade(
                slate_id="label-pair-retro-v1",
                surface=guess_ideas.SURFACE_LABEL_TRIAGE,
                grader=f"user:{owner.id}",
                expert=True,
                position=it["position"],
                item_key=it["item_key"],
                grade=encode_label_grade(guess_ideas.SURFACE_LABEL_TRIAGE, ans),
                graded_at=t0 + timedelta(seconds=idx),
                served_card_json={**it, "retro_assignment_sha256": spec["assigned_membership_sha256"]},
            )
            db.add(g)
        # Later conflicting rows from preceding route: A->great, C->keep
        for offset, (it, ans) in enumerate([(singles[0], "great"), (singles[2], "keep")], 10):
            db.add(
                RankingGrade(
                    slate_id="label-pair-retro-v1",
                    surface=guess_ideas.SURFACE_LABEL_TRIAGE,
                    grader=f"user:{owner.id}",
                    expert=True,
                    position=it["position"],
                    item_key=it["item_key"],
                    grade=encode_label_grade(guess_ideas.SURFACE_LABEL_TRIAGE, ans),
                    graded_at=t0 + timedelta(seconds=offset),
                    served_card_json={**it, "retro_assignment_sha256": spec["assigned_membership_sha256"]},
                )
            )
        db.commit()

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_sum = await client.get(
                "/api/admin/ranking/label/summary",
                params={"batch_id": "label-pair-retro-v1"},
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_sum.status_code == 200, r_sum.text
            summ = r_sum.json()
            assert summ["done_count"] == 6
            # First-valid summary counts: 1 great single, 3 plain_keep singles, 1 great pair, 1 plain_keep pair
            assert summ["retro_summary"]["by_role"]["single"]["great"] == 1
            assert summ["retro_summary"]["by_role"]["single"]["plain_keep"] == 3
            assert summ["retro_summary"]["by_role"]["pair"]["great"] == 1
            assert summ["retro_summary"]["by_role"]["pair"]["plain_keep"] == 1
            # Top-level summary also matches first-valid (2 great, 6 keep inclusive)
            assert summ["great_count"] == 2
            assert summ["keep_count"] == 6
            # Retry still agrees on A=keep and C=great
            r_a = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer owner-tok"},
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": spec["assigned_membership_sha256"],
                    "item_key": singles[0]["item_key"],
                    "position": singles[0]["position"],
                    "answer": "keep",
                },
            )
            assert r_a.status_code == 200
            r_a_bad = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer owner-tok"},
                json={
                    "batch_id": "label-pair-retro-v1",
                    "assignment_sha256": spec["assigned_membership_sha256"],
                    "item_key": singles[0]["item_key"],
                    "position": singles[0]["position"],
                    "answer": "great",
                },
            )
            assert r_a_bad.status_code == 409
            assert "Already saved as keep." in r_a_bad.json()["detail"]
            # Export preserves all 8 rows
            assert len(db.execute(select(RankingGrade)).scalars().all()) == 8
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_listing_requires_retro_assignment_digest_opt_in_and_detail_returns_grader(
    tmp_path: Path, monkeypatch
):
    """Call 502 + Checker 7881174356: withhold pair-retro unless retro_assignment_digest=1 and expose grader."""
    pairs = _pick_unreserved_pairs(1)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    left_ext, right_ext = pairs[0]
    _add_market(db, 901, left_ext[0], left_ext[1], "Opt-in left 1", status="closed", topic="weather")
    _add_market(db, 902, right_ext[0], right_ext[1], "Opt-in right 1", status="closed", topic="weather")
    db.commit()
    manifest = _write_manifest(
        tmp_path,
        "v1",
        [_case_dict(901, left_ext, "Opt-in left 1", 902, right_ext, "Opt-in right 1")],
    )
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    monkeypatch.setattr(guess_ideas, "assigned", AsyncMock(return_value=True))
    monkeypatch.setattr(guess_ideas, "specs", AsyncMock(return_value=[]))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # 1. Old client (no flag) does not see pair-retro.
            r_old = await client.get(
                "/api/admin/ranking/label/batches?cu_inbox=1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_old.status_code == 200
            assert not any(
                b["batch_id"].startswith(pair_retro_inbox.RETRO_PREFIX)
                for b in r_old.json()["batches"]
            )
            # 2. Partial client (ideas flag only) still does not see pair-retro.
            r_partial = await client.get(
                "/api/admin/ranking/label/batches?cu_inbox=1&ideas_wording_digest=1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_partial.status_code == 200
            assert not any(
                b["batch_id"].startswith(pair_retro_inbox.RETRO_PREFIX)
                for b in r_partial.json()["batches"]
            )
            # 3. Capable client (retro_assignment_digest=1) sees pair-retro.
            r_new = await client.get(
                "/api/admin/ranking/label/batches?cu_inbox=1&retro_assignment_digest=1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_new.status_code == 200
            assert any(
                b["batch_id"].startswith(pair_retro_inbox.RETRO_PREFIX)
                for b in r_new.json()["batches"]
            )
            # 4. Detail endpoint includes grader identity alongside assignment_sha256.
            r_det = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_det.status_code == 200
            det = r_det.json()
            assert det["grader"] == f"user:{owner.id}"
            assert det["assignment_sha256"]
            # 5. Stale/direct POST without assignment_sha256 still returns 409 (0 writes).
            item0 = det["items"][0]
            r_stale = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer owner-tok"},
                json={
                    "batch_id": "label-pair-retro-v1",
                    "position": item0["position"],
                    "item_key": item0["item_key"],
                    "answer": "keep",
                },
            )
            assert r_stale.status_code == 409
            assert len(db.execute(select(RankingGrade)).scalars().all()) == 0
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_retro_existing_answer_marks_already_saved_only_on_retry(tmp_path: Path, monkeypatch):
    """Idempotent matching retry returns already_saved=True; fresh save does not."""
    pairs = _pick_unreserved_pairs(1)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    left_ext, right_ext = pairs[0]
    _add_market(db, 911, left_ext[0], left_ext[1], "Already Saved Left 1", status="closed", topic="weather")
    _add_market(db, 912, right_ext[0], right_ext[1], "Already Saved Right 1", status="closed", topic="weather")
    db.commit()
    manifest = _write_manifest(
        tmp_path,
        "v1",
        [_case_dict(911, left_ext, "Already Saved Left 1", 912, right_ext, "Already Saved Right 1")],
    )
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    monkeypatch.setattr(guess_ideas, "assigned", AsyncMock(return_value=True))
    monkeypatch.setattr(guess_ideas, "specs", AsyncMock(return_value=[]))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_list = await client.get(
                "/api/admin/ranking/label/batches?cu_inbox=1&retro_assignment_digest=1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_list.status_code == 200
            r_det = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_det.status_code == 200
            det = r_det.json()
            item0 = det["items"][0]
            payload = {
                "batch_id": "label-pair-retro-v1",
                "position": item0["position"],
                "item_key": item0["item_key"],
                "answer": "keep",
                "assignment_sha256": det["assignment_sha256"],
            }
            r_first = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer owner-tok"},
                json=payload,
            )
            assert r_first.status_code == 200
            assert r_first.json().get("already_saved") is not True

            r_retry = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer owner-tok"},
                json=payload,
            )
            assert r_retry.status_code == 200
            assert r_retry.json().get("already_saved") is True
            assert r_retry.json().get("note_not_saved") is not True
            assert len(db.execute(select(RankingGrade)).scalars().all()) == 1

            # Revised note on an already-saved card preserves the original row and flags note_not_saved.
            r_new_note = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer owner-tok"},
                json={**payload, "note": "Revised reason"},
            )
            assert r_new_note.status_code == 200
            assert r_new_note.json().get("already_saved") is True
            assert r_new_note.json().get("note_not_saved") is True
            saved_rows = db.execute(select(RankingGrade)).scalars().all()
            assert len(saved_rows) == 1
            assert (saved_rows[0].note or "") == ""
    finally:
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_retro_missing_saved_assignment_fingerprint_withholds_set(
    tmp_path: Path, monkeypatch
):
    """Checker 7887133547: an existing retro row lacking retro_assignment_sha256 fails closed."""
    pairs = _pick_unreserved_pairs(2)
    db, owner, helper, _ = _setup_db(add_categories_column=True)
    left1, right1 = pairs[0]
    left2, right2 = pairs[1]
    _add_market(db, 921, left1[0], left1[1], "Pin Left 1", status="closed", topic="weather")
    _add_market(db, 922, right1[0], right1[1], "Pin Right 1", status="closed", topic="weather")
    _add_market(db, 923, left2[0], left2[1], "Pin Left 2", status="closed", topic="weather")
    _add_market(db, 924, right2[0], right2[1], "Pin Right 2", status="closed", topic="weather")
    db.commit()
    manifest = _write_manifest(
        tmp_path,
        "v1",
        [
            _case_dict(921, left1, "Pin Left 1", 922, right1, "Pin Right 1"),
            _case_dict(923, left2, "Pin Left 2", 924, right2, "Pin Right 2"),
        ],
    )
    monkeypatch.setattr(pair_retro_inbox, "DEFAULT_MANIFEST_PATH", manifest)
    monkeypatch.setattr(discover_round, "answered_between", AsyncMock(return_value=False))
    monkeypatch.setattr(guess_ideas, "assigned", AsyncMock(return_value=True))
    monkeypatch.setattr(guess_ideas, "specs", AsyncMock(return_value=[]))
    _install_auth_and_db(monkeypatch, db, {"owner-tok": owner, "helper-tok": helper})
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_list = await client.get(
                "/api/admin/ranking/label/batches?cu_inbox=1&retro_assignment_digest=1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_list.status_code == 200
            r_det = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_det.status_code == 200
            det = r_det.json()
            item0 = det["items"][0]
            # Seed a legacy/unpinned saved row without retro_assignment_sha256.
            unpinned_card = {
                k: v
                for k, v in item0["card"].items()
                if k != "retro_assignment_sha256"
            }
            unpinned_grade = RankingGrade(
                slate_id="label-pair-retro-v1",
                surface=SURFACE_LABEL_TRIAGE,
                grader=f"user:{owner.id}",
                expert=True,
                position=item0["position"],
                item_key=item0["item_key"],
                grade=encode_label_grade(SURFACE_LABEL_TRIAGE, "keep"),
                note="",
                served_card_json=unpinned_card,
                graded_at=datetime.now(timezone.utc),
            )
            db.add(unpinned_grade)
            db.commit()

            # List must omit the set and detail must return 404.
            r_list_after = await client.get(
                "/api/admin/ranking/label/batches?cu_inbox=1&retro_assignment_digest=1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_list_after.status_code == 200
            assert not any(
                b["batch_id"].startswith(pair_retro_inbox.RETRO_PREFIX)
                for b in r_list_after.json()["batches"]
            )
            r_det_after = await client.get(
                "/api/admin/ranking/label/batch/label-pair-retro-v1",
                headers={"Authorization": "Bearer owner-tok"},
            )
            assert r_det_after.status_code == 404
            # Direct POST with the new fingerprint must also be refused.
            r_post = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer owner-tok"},
                json={
                    "batch_id": "label-pair-retro-v1",
                    "position": item0["position"],
                    "item_key": item0["item_key"],
                    "answer": "keep",
                    "assignment_sha256": det["assignment_sha256"],
                },
            )
            assert r_post.status_code in (404, 409)
    finally:
        app.dependency_overrides.clear()
        db.close()

"""Guard tests for Call 359 Item 4 blind Rodeo head-to-head labeling batch (Decisions 800/801)."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import httpx
import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker

from app.main import app
from app.models.models import Base, RankingGrade, User
from app.services import get_db, get_db_rw
from app.utils.unified_labeling import (
    SURFACE_LABEL_TRIAGE,
    UNIFIED_LABEL_BATCHES,
    build_batch_payload,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):
    return "TEXT"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type, compiler, **_kw):
    return "INTEGER"


class _AsyncSessionAdapter:
    def __init__(self, sync_session: Session):
        self._s = sync_session

    async def execute(self, statement, params=None):
        if params is not None:
            return self._s.execute(statement, params)
        return self._s.execute(statement)

    def add(self, obj):
        self._s.add(obj)

    async def commit(self):
        self._s.commit()

    async def refresh(self, obj):
        self._s.refresh(obj)

    async def rollback(self):
        self._s.rollback()

    async def close(self):
        self._s.close()


_BATCH_COPY_LEAK_TERMS = (
    "claude",
    "fable",
    "anthropic",
    "openai",
    "gpt",
    "astra",
    "challenger",
    "head-to-head",
    "current writer",
)
_CARD_MODEL_LEAK_TERMS = (
    "claude-fable",
    "gpt-6.3",
    "6.3-astra",
    "challenger",
    "head-to-head",
    "current writer",
)


def test_rodeo_pair_batch_is_blind_has_no_writer_leaks_and_meets_size() -> None:
    assert "label-rodeo-pair-v1" in UNIFIED_LABEL_BATCHES
    spec = UNIFIED_LABEL_BATCHES["label-rodeo-pair-v1"]
    assert spec["surface"] == SURFACE_LABEL_TRIAGE
    assert spec["question_kind"] == "keep_fix_drop"
    assert spec["examples"] == []

    payload = build_batch_payload("label-rodeo-pair-v1")
    assert payload["examples"] == []
    items = payload["items"]
    assert len(items) == 31

    meta_text = json.dumps(
        {
            "title": payload["title"],
            "intro": payload["intro"],
            "instructions": payload["instructions"],
            "prompts": [it["prompt"] for it in items],
        }
    ).lower()
    for term in _BATCH_COPY_LEAK_TERMS:
        assert term not in meta_text, f"writer/model hint leaked in batch copy: {term!r}"

    serialized_items = json.dumps(items).lower()
    for term in _CARD_MODEL_LEAK_TERMS:
        assert term not in serialized_items, f"writer/model hint leaked in items: {term!r}"

    seen_keys = set()
    for idx, it in enumerate(items, start=1):
        assert it["position"] == idx
        assert it["item_key"].startswith("rh2h-")
        assert it["item_key"] not in seen_keys
        seen_keys.add(it["item_key"])
        card = it["card"]
        assert card["source"] == ""
        assert card["issue_context"] == ""
        assert card["headline"]
        assert card["title"]
        assert card["preview_rows"]


@pytest.mark.asyncio
async def test_rodeo_pair_batch_grades_store_on_existing_ranking_grades(monkeypatch) -> None:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine, tables=[User.__table__, RankingGrade.__table__])
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

    with SessionLocal() as seed:
        seed.add(
            User(
                id=502,
                firebase_uid="uid-labeler",
                email="jordan@example.com",
                display_name="Jordan Demo",
                access_level="labeler",
            )
        )
        seed.commit()

    monkeypatch.setattr(
        "app.services.firebase_auth.verify_id_token",
        lambda token, *a, **kw: {"uid": "uid-labeler", "email": "jordan@example.com"}
        if token == "tok-labeler"
        else None,
    )

    class _SessionMaker:
        def __call__(self):
            return self

        async def __aenter__(self):
            self._s = SessionLocal()
            return _AsyncSessionAdapter(self._s)

        async def __aexit__(self, *args):
            self._s.close()

    monkeypatch.setattr("app.services.database.async_session_maker", _SessionMaker())

    from tests.test_daily_real_card_label_set_14562 import _install_empty_label_store

    _install_empty_label_store(monkeypatch)

    async def _override_db():
        with SessionLocal() as s:
            yield _AsyncSessionAdapter(s)

    prior = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            headers = {"Authorization": "Bearer tok-labeler"}
            r_list = await client.get("/api/admin/ranking/label/batches", headers=headers)
            assert r_list.status_code == 200
            by_id = {b["batch_id"]: b for b in r_list.json()["batches"]}
            assert by_id["label-rodeo-pair-v1"]["total_items"] == 31
            assert by_id["label-rodeo-pair-v1"]["example_count"] == 0

            r_batch = await client.get(
                "/api/admin/ranking/label/batch/label-rodeo-pair-v1", headers=headers
            )
            assert r_batch.status_code == 200
            assert r_batch.json()["examples"] == []
            first_item = r_batch.json()["items"][0]

            r_ans = await client.post(
                "/api/admin/ranking/label/answers",
                headers=headers,
                json={
                    "batch_id": "label-rodeo-pair-v1",
                    "grader": "Jordan Demo",
                    "position": first_item["position"],
                    "item_key": first_item["item_key"],
                    "answer": "keep",
                    "note": "Clear wording",
                },
            )
            assert r_ans.status_code == 200

            r_sum = await client.get(
                "/api/admin/ranking/label/summary",
                headers=headers,
                params={"batch_id": "label-rodeo-pair-v1"},
            )
            assert r_sum.status_code == 200
            assert r_sum.json()["done_count"] == 1
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)
        engine.dispose()


def test_rodeo_head_to_head_score_subcommand_counts_owner_only_and_separates_helpers(tmp_path) -> None:
    scripts_dir = Path(__file__).resolve().parents[1] / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import rodeo_head_to_head_800 as h2h  # noqa: E402

    key_map_path = tmp_path / "key_map.json"
    key_map_path.write_text(
        json.dumps(
            {
                "items": {
                    "rh2h-001": {"writer": "current"},
                    "rh2h-002": {"writer": "challenger"},
                    "rh2h-003": {"writer": "challenger"},
                }
            }
        ),
        encoding="utf-8",
    )
    grades_path = tmp_path / "grades.json"
    grades_path.write_text(
        json.dumps(
            {
                "grades": [
                    {"slate_id": "label-rodeo-pair-v1", "grader": "user:1", "item_key": "rh2h-001", "grade": "shareable"},
                    {"slate_id": "label-rodeo-pair-v1", "grader": "user:1", "item_key": "rh2h-002", "grade": "interesting"},
                    {"slate_id": "label-rodeo-pair-v1", "grader": "user:202", "item_key": "rh2h-003", "grade": "neither"},
                    {"slate_id": "label-rodeo-pair-v1", "grader": "user:202", "item_key": "rh2h-001", "grade": "neither"},
                ]
            }
        ),
        encoding="utf-8",
    )

    class _Args:
        grades = str(grades_path)
        key_map = str(key_map_path)
        owner_grader = "user:1"
        batch_id = "label-rodeo-pair-v1"

    res = h2h.cmd_score(_Args())
    assert res["owner"] == {
        "current": {"keep": 1, "fix": 0, "drop": 0, "dull": 0},
        "challenger": {"keep": 0, "fix": 1, "drop": 0, "dull": 0},
    }
    assert res["helpers"] == {
        "current": {"keep": 0, "fix": 0, "drop": 1, "dull": 0},
        "challenger": {"keep": 0, "fix": 0, "drop": 1, "dull": 0},
    }


def test_rodeo_head_to_head_schedule_series_and_random_seed_guards() -> None:
    scripts_dir = Path(__file__).resolve().parents[1] / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import rodeo_head_to_head_800 as h2h  # noqa: E402

    script_src = (scripts_dir / "rodeo_head_to_head_800.py").read_text(encoding="utf-8")
    assert ".env" not in script_src
    assert "/Users/" not in script_src

    cands = [
        {"market_id": 101, "source": "kalshi", "venue_id": "KXTEST-A"},
        {"market_id": 102, "source": "kalshi", "venue_id": "KXTEST-B"},
        {"market_id": 103, "source": "kalshi", "venue_id": "KXOTHER-A"},
    ]
    kept = h2h._filter_candidates_against_schedule(
        cands,
        exclude_market_ids={101},
        exclude_series=set(),
    )
    assert [c["market_id"] for c in kept] == [103]


def test_rodeo_card_batches_carry_no_discover_practice_examples() -> None:
    """Call 369: owner-graded Rodeo batches carry no Discover practice set."""
    from app.utils.unified_labeling import (
        _TRIAGE_EXAMPLES,
        _is_rodeo_card_batch,
        list_batches_payload,
    )

    batches_by_id = {b["batch_id"]: b for b in list_batches_payload()}
    for batch_id, spec in UNIFIED_LABEL_BATCHES.items():
        if _is_rodeo_card_batch(spec):
            assert spec.get("examples") == [], f"{batch_id} must define empty examples"
            payload = build_batch_payload(batch_id)
            assert payload["examples"] == [], f"{batch_id} leaked practice examples"
            assert batches_by_id[batch_id]["example_count"] == 0

    # Part three / synthetic Rodeo-card batch without an explicit examples list
    # must not fall back to the Discover triage practice examples by surface.
    part3_spec = {
        "batch_id": "label-rodeo-pair-v3",
        "surface": SURFACE_LABEL_TRIAGE,
        "question_kind": "keep_fix_drop",
        "title": "Rodeo card check",
        "short_label": "Rodeo cards",
        "intro": "Part three blind check",
        "instructions": ["Keep", "Fix", "Drop"],
        "choices": UNIFIED_LABEL_BATCHES["label-rodeo-pair-v1"]["choices"],
        "custom_mixer": "sequential",
        "skip_category_filter": True,
        "real_items": [
            {
                "item_key": "rh2h-part3-001",
                "prompt": "Sample Rodeo item",
                "card": {
                    "category": "Rodeo · Sports",
                    "headline": "Synthetic headline",
                    "title": "Synthetic prompt",
                    "source": "",
                    "issue_context": "",
                    "what_to_check": "Check wording.",
                    "preview_rows": [{"label": "Yes", "value": "50%"}],
                },
            }
        ],
    }
    part3_payload = build_batch_payload("label-rodeo-pair-v3", spec_override=part3_spec)
    assert part3_payload["examples"] == []
    part3_summary = list_batches_payload(extra_specs=[part3_spec])
    part3_meta = next(b for b in part3_summary if b["batch_id"] == "label-rodeo-pair-v3")
    assert part3_meta["example_count"] == 0

    # Discover batch still keeps its 5 practice examples.
    assert len(build_batch_payload("label-triage-v1")["examples"]) == len(_TRIAGE_EXAMPLES) == 5


def test_rodeo_pair_part2_batch_is_blind_non_overlapping_and_script_flags_work(tmp_path) -> None:
    """Call 364 Part 2 batch is blind, non-overlapping on item keys/schedule, spaced >=12 apart, and discloses duplicates."""
    import sys

    assert "label-rodeo-pair-v2" in UNIFIED_LABEL_BATCHES
    spec = UNIFIED_LABEL_BATCHES["label-rodeo-pair-v2"]
    assert spec["examples"] == []
    payload = build_batch_payload("label-rodeo-pair-v2")
    assert payload["examples"] == []
    assert payload["intro"].startswith(
        "Some markets appear twice with different wording, and each is graded on its own."
    )
    items = payload["items"]
    assert len(items) == 63

    serialized_items = json.dumps(items).lower()
    for term in _CARD_MODEL_LEAK_TERMS:
        assert term not in serialized_items, f"writer/model hint leaked in part 2 items: {term!r}"

    p1_keys = {it["item_key"] for it in build_batch_payload("label-rodeo-pair-v1")["items"]}
    seen_keys = set()
    pair_positions: dict[tuple[object, ...], list[int]] = {}
    for idx, it in enumerate(items, start=1):
        assert it["position"] == idx
        assert it["item_key"].startswith("rh2h2-")
        assert it["item_key"] not in seen_keys
        assert it["item_key"] not in p1_keys
        seen_keys.add(it["item_key"])
        card = it["card"]
        assert card["source"] == ""
        assert card["issue_context"] == ""
        assert card["headline"]
        assert card["title"]
        assert card["preview_rows"]
        sig = (
            card.get("footer_note"),
            card.get("date_line"),
            tuple((r.get("label"), r.get("display_value"), r.get("percent")) for r in card["preview_rows"]),
        )
        pair_positions.setdefault(sig, []).append(idx - 1)

    for idxs in pair_positions.values():
        for pos_a, pos_b in zip(idxs, idxs[1:]):
            assert pos_b - pos_a >= 12

    scripts_dir = Path(__file__).resolve().parents[1] / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import rodeo_head_to_head_800 as h2h  # noqa: E402

    sched_file = tmp_path / "sched.json"
    sched_file.write_text(
        json.dumps(
            {
                "days": {
                    "2025-02-01": {
                        "step_cards": {"easy": [{"source": {"market_id": 111}}]},
                        "spares": {"easy": [{"source": {"market_id": 222}}]},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    assert h2h._scheduled_market_ids_from(sched_file, from_day="2025-02-01") == {111, 222}

    # Repeated-market pairs built by _build_blind_batch_from_results respect min_pair_gap >= 12.
    synthetic_results = []
    for mid in range(1, 35):
        writers: dict[str, dict[str, str]] = {
            "current": {"status": "written", "prompt": f"Headline {mid} A", "sub": f"Sub {mid} A"}
        }
        if mid <= 20:
            writers["challenger"] = {"status": "written", "prompt": f"Headline {mid} B", "sub": f"Sub {mid} B"}
        synthetic_results.append(
            {
                "candidate": {
                    "market_id": 900000 + mid,
                    "rendered_percent": 40 + (mid % 20),
                    "outcome_id": 800000 + mid,
                    "name": f"Synthetic Question {mid}",
                    "outcome_name": "Yes",
                    "topic": "Sports",
                    "resolution_date": "2025-02-01",
                },
                "writers": writers,
            }
        )
    for test_seed in (1, 7, 42):
        built_items, key_map, _ = h2h._build_blind_batch_from_results(
            synthetic_results, seed=test_seed, min_pair_gap=12
        )
        pos_by_mid: dict[int, list[int]] = {}
        for idx, it in enumerate(built_items):
            mid = int(key_map[it["item_key"]]["market_id"])
            pos_by_mid.setdefault(mid, []).append(idx)
        for mid, idxs in pos_by_mid.items():
            for pos_a, pos_b in zip(idxs, idxs[1:]):
                assert pos_b - pos_a >= 12, f"market {mid} too close at {pos_a} and {pos_b} (seed={test_seed})"

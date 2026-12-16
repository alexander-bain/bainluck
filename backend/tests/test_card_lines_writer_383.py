"""Guard tests for Call 383 Part 2 (#15876): truth guard & 40-pair blind card-lines inbox set."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re

import httpx
import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker

from app.main import app
from app.models.models import FuturesMarket, RankingGrade, User
from app.services import get_db, get_db_rw
from app.utils.card_lines_writer import (
    BATCH_CARD_LINES_PAIR,
    build_blind_card_lines_batch,
    load_card_lines_pair_spec,
    normalize_today_second_line,
    parse_card_lines_response,
    validate_card_lines,
    written_title_preserves_market_facts,
)
from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE, build_batch_payload
from scripts.card_lines_h2h_383 import score_pairs_against_map

BATCH_PATH = (
    Path(__file__).resolve().parents[1] / "data" / "guess" / "discover_card_lines_eval_batch.json"
)
LEAK_WORDS = (
    "claude",
    "fable",
    "anthropic",
    "openai",
    "gpt-6",
    "astra",
    "challenger",
    "head-to-head",
    "game card",
    "rodeo",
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


def test_truth_guard_preserves_numbers_dates_bounds_and_names() -> None:
    yr = datetime.now(timezone.utc).year + 5
    ok, reasons = written_title_preserves_market_facts(
        f"Will Harbor City FC win more than 9.5 games in the {yr - 1}–{str(yr)[-2:]} season?",
        f"Does Harbor City FC finish the {yr - 1}–{str(yr)[-2:]} season with more than 9.5 wins?",
    )
    assert ok is True, reasons

    # Abbreviated month and accent folding preserve facts cleanly.
    ok_dec, reasons_dec = written_title_preserves_market_facts(
        "Will René Girard sell $13.5B in assets before December 31, 2024?",
        "Does Rene Girard offload $13.5B in assets before Dec 31, 2024?",
    )
    assert ok_dec is True, reasons_dec

    # Dropping a number, entity, month, scale, or flipping a bound fails closed.
    bad_cases = [
        (
            f"Will Harbor City FC win more than 9.5 games in {yr}?",
            f"Will Harbor City FC have a great {yr} season?",
            "missing_number:9.5",
        ),
        (
            f"Will Silver Lake Corp hit $13.5B by March {yr}?",
            f"Does Silver Lake Corp hit $13.5M by March {yr}?",
            "missing_scale:billion",
        ),
        (
            f"Will Northbridge Bridge open before {yr + 1}?",
            f"Will Northbridge Bridge open after {yr + 1}?",
            "inverted_bound:before_to_after",
        ),
        (
            f"Will Mara Quill win the {yr} Metro Award?",
            f"Who will win the {yr} Metro Award?",
            "missing_name:Mara",
        ),
        (
            "Will Northbridge finish by December 31, 2024?",
            "Will Northbridge finish before 2024?",
            "missing_month:dec",
        ),
    ]
    for src, dst, expected_fault in bad_cases:
        ok_bad, why = written_title_preserves_market_facts(src, dst)
        assert ok_bad is False
        assert any(expected_fault in r for r in why), (dst, why)


def test_normalize_today_second_line_and_response_validation() -> None:
    assert (
        normalize_today_second_line(
            market_name="Harbor City wins Championship",
            context_summary="Harbor City leads at 94%, Silver Lake down 33 points since Aug 18",
        )
        == "Silver Lake down 33 points since Aug 18"
    )
    assert (
        normalize_today_second_line(
            market_name="Harbor City wins Championship",
            context_summary="Harbor City leads at 44%",
        )
        == ""
    )
    assert (
        normalize_today_second_line(
            market_name="Harbor City wins Championship",
            context_summary="Harbor City leads at 89%; resolves within a month",
        )
        == "Resolves within a month"
    )
    assert (
        normalize_today_second_line(
            market_name="Will Silver Lake reach $5B?",
            context_summary="Up 14 points since Feb 18 — now 64% chance",
        )
        == "Yes is up 14 points since Feb 18"
    )

    yr = datetime.now(timezone.utc).year + 5
    name_line, second_line = parse_card_lines_response(
        f'{{"name_line": "Will Harbor City pass 12 points before June {yr}?", '
        '"second_line": "Trading settles after the June fixture window closes."}'
    )
    assert (
        validate_card_lines(
            source_title=f"Harbor City exceeds 12 points before June {yr}?",
            name_line=name_line,
            second_line=second_line,
        )
        == []
    )
    assert "second_line_restates_board" in validate_card_lines(
        source_title="Harbor City winner?",
        name_line="Who wins Harbor City?",
        second_line="Harbor City leads Silver Lake by 10 points",
    )


def test_synthetic_blind_batch_pair_spacing_and_ladder_scoring() -> None:
    yr = datetime.now(timezone.utc).year + 5
    paired = []
    for idx in range(1, 21):
        mid = 5000 + idx
        feed_item = {
            "type": "futures",
            "data": {
                "id": mid,
                "name": f"Will Contender {idx} win the {yr} Harbor Cup?",
                "market_type": "binary",
                "sport_name": "Sports",
                "resolution_date": f"{yr}-06-01T00:00:00Z",
                "top_outcomes": [
                    {"name": "Yes", "rendered_percent": 40},
                    {"name": "No", "rendered_percent": 60},
                ],
            },
        }
        paired.append(
            {
                "market_id": mid,
                "source_title": feed_item["data"]["name"],
                "feed_item": feed_item,
                "today": {"name_line": feed_item["data"]["name"], "second_line": ""},
                "writer": {
                    "name_line": f"Does Contender {idx} take the {yr} Harbor Cup?",
                    "second_line": "Decided when the June tournament concludes.",
                },
            }
        )
    items, key_map, _seed = build_blind_card_lines_batch(paired, seed=42, min_pair_gap=12)
    assert len(items) == 40
    positions = {}
    for pos, it in enumerate(items):
        positions.setdefault(key_map[it["item_key"]]["market_id"], []).append(pos)
    assert all(abs(p[1] - p[0]) >= 12 for p in positions.values())

    sample_grades = []
    for k, info in key_map.items():
        sample_grades.append(
            {"item_key": k, "grade": "shareable" if info["variant"] == "writer" else "dull"}
        )
    summary = score_pairs_against_map(sample_grades, key_map)
    assert summary["writer_avg"] == 3.0
    assert summary["today_avg"] == 1.0
    assert summary["wins"] == {"writer": 20, "today": 0, "tie": 0}


def test_shipped_card_lines_pair_batch_is_blind_80_items_and_discover_faced() -> None:
    assert BATCH_PATH.exists(), f"Missing generated blind batch at {BATCH_PATH}"
    raw_text = BATCH_PATH.read_text(encoding="utf-8")
    raw_low = raw_text.lower()
    for term in LEAK_WORDS:
        assert term not in raw_low, f"Leak term {term!r} found in {BATCH_PATH}"
    assert "—" not in raw_text

    spec = load_card_lines_pair_spec()
    assert spec is not None
    assert spec["batch_id"] == BATCH_CARD_LINES_PAIR
    assert spec["surface"] == SURFACE_LABEL_TRIAGE
    assert spec["question_kind"] == "keep_fix_drop"
    assert spec["examples"] == []
    assert spec["allow_market_repeats"] is True

    payload = build_batch_payload(BATCH_CARD_LINES_PAIR, spec_override=spec)
    assert payload["examples"] == []
    assert payload["total_items"] == 80
    assert "Some cards have no second line. That is on purpose." in payload["intro"]
    expected_check = (
        "Is the name clear and accurate? If there is a second line, is it true and worth reading?"
    )
    empty_second_count = 0
    restatement_patterns = (
        re.compile(r"\bleads?\s+at\s+\d+(?:\.\d+)?%", re.IGNORECASE),
        re.compile(r"\bleads?\b.*\bby\s+\d+(?:\.\d+)?\s+points?", re.IGNORECASE),
        re.compile(r"\b\d+(?:\.\d+)?%\s+chance\b", re.IGNORECASE),
        re.compile(r"^(?:up|down)\s+\d+(?:\.\d+)?\s+points?\b", re.IGNORECASE),
        re.compile(r"\bat\s+\d+(?:\.\d+)?%\s*,", re.IGNORECASE),
    )
    for it in payload["items"]:
        assert it["item_key"].startswith("cl2l-")
        assert it["card"]["source"] == ""
        assert not it["card"]["category"].lower().startswith("rodeo")
        assert it["card"]["what_to_check"] == [expected_check]
        second = str(it["card"].get("headline") or "").strip()
        if not second:
            empty_second_count += 1
        else:
            for pat in restatement_patterns:
                assert not pat.search(second), (it["item_key"], second)
    assert empty_second_count == 17


@pytest.mark.asyncio
async def test_card_lines_pair_batch_route_is_owner_only(monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_TOKEN", "-".join(["test", "tok", "383"]))
    monkeypatch.delenv("ADMIN_USER_IDS", raising=False)
    monkeypatch.delenv("ADMIN_USER_EMAILS", raising=False)
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    User.__table__.create(engine, checkfirst=True)
    RankingGrade.__table__.create(engine, checkfirst=True)
    FuturesMarket.__table__.create(engine, checkfirst=True)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

    with SessionLocal() as seed:
        seed.add_all(
            [
                User(
                    id=101,
                    firebase_uid="uid-owner",
                    email="owner@example.com",
                    display_name="Owner",
                    access_level="owner",
                ),
                User(
                    id=102,
                    firebase_uid="uid-labeler",
                    email="devon.brooks@example.com",
                    display_name="Devon Brooks",
                    access_level="labeler",
                ),
                User(
                    id=104,
                    firebase_uid="uid-admin",
                    email="jordan.cole@example.com",
                    display_name="Jordan Cole",
                    access_level="admin",
                ),
            ]
        )
        seed.commit()

    monkeypatch.setattr(
        "app.services.firebase_auth.verify_id_token",
        lambda token, *a, **kw: {
            "tok-owner": {"uid": "uid-owner", "email": "owner@example.com"},
            "tok-labeler": {"uid": "uid-labeler", "email": "devon.brooks@example.com"},
            "tok-admin": {"uid": "uid-admin", "email": "jordan.cole@example.com"},
        }.get(token),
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

    async def _override_db():
        with SessionLocal() as s:
            yield _AsyncSessionAdapter(s)

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            for tok in ("tok-labeler", "tok-admin"):
                r_list = await client.get(
                    "/api/admin/ranking/label/batches",
                    headers={"Authorization": f"Bearer {tok}"},
                )
                assert r_list.status_code == 200
                assert BATCH_CARD_LINES_PAIR not in {
                    b["batch_id"] for b in r_list.json()["batches"]
                }
                assert (
                    await client.get(
                        f"/api/admin/ranking/label/batch/{BATCH_CARD_LINES_PAIR}",
                        headers={"Authorization": f"Bearer {tok}"},
                    )
                ).status_code == 403

            r_owner_list = await client.get(
                "/api/admin/ranking/label/batches",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert r_owner_list.status_code == 200
            batches = {b["batch_id"]: b for b in r_owner_list.json()["batches"]}
            assert BATCH_CARD_LINES_PAIR in batches
            assert batches[BATCH_CARD_LINES_PAIR]["title"] == "Card lines"
            assert batches[BATCH_CARD_LINES_PAIR]["total_items"] == 80

            r_owner_batch = await client.get(
                f"/api/admin/ranking/label/batch/{BATCH_CARD_LINES_PAIR}",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert r_owner_batch.status_code == 200
            first_item = r_owner_batch.json()["items"][0]

            r_ans = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer tok-owner"},
                json={
                    "batch_id": BATCH_CARD_LINES_PAIR,
                    "position": first_item["position"],
                    "item_key": first_item["item_key"],
                    "answer": "keep",
                },
            )
            assert r_ans.status_code == 200
            ans_body = r_ans.json()
            assert ans_body["item_key"] == first_item["item_key"]
            assert ans_body["answer"] == "keep"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()

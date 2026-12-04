"""Guard tests for #14529 — newcomer /grade/label items show real reader cards with zero internal jargon."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker

from app.main import app
from app.models.models import Base, RankingGrade, User
from app.services import get_db, get_db_rw
from app.utils.unified_labeling import UNIFIED_LABEL_BATCHES


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):
    return "TEXT"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type, compiler, **_kw):
    return "INTEGER"


_FORBIDDEN_SUBSTRINGS: tuple[str, ...] = (
    "label-claim-v1",
    "label-compare-v1",
    "label-triage-v1",
    "grouping-candidates",
    "cu_dev_200",
    "ranking_slate_",
    "2026-11",
    "template family",
    "over/under threshold",
    "win-total distribution",
    "mega-container",
    "slate card",
    "real discover",
    "discover roundup",
    "discover bundle",
    "upstream market feed",
    "container",
    "house rule",
)

_VENUE_NAMES: tuple[str, ...] = ("polymarket", "kalshi")


class _AsyncSessionAdapter:
    """Minimal AsyncSession wrapper over an in-memory SQLite Session."""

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

    async def rollback(self):
        self._s.rollback()

    async def close(self):
        self._s.close()


def _iter_strings(obj: Any):
    """Yield every string nested inside JSON-like containers."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for val in obj.values():
            yield from _iter_strings(val)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            yield from _iter_strings(item)


@pytest.mark.asyncio
async def test_labeler_items_carry_no_batch_or_template_name_and_render_real_cards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every example and item returned to a `labeler` account carries zero internal/batch/template names."""
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine, tables=[User.__table__, RankingGrade.__table__])
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

    with SessionLocal() as seed:
        seed.add(
            User(
                id=502,
                firebase_uid="uid-labeler",
                email="jordan@example.com",
                display_name="Jordan",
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

    monkeypatch.setattr(
        "app.services.database.async_session_maker", _SessionMaker()
    )

    async def _override_db():
        with SessionLocal() as s:
            yield _AsyncSessionAdapter(s)

    prior = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_db_rw] = _override_db

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            headers = {"Authorization": "Bearer tok-labeler"}
            for batch_id in UNIFIED_LABEL_BATCHES:
                resp = await client.get(
                    f"/api/admin/ranking/label/batch/{batch_id}",
                    headers=headers,
                )
                assert resp.status_code == 200, resp.text
                payload = resp.json()
                assert "examples" in payload and "items" in payload

                for group_name in ("examples", "items"):
                    for entry in payload[group_name]:
                        card = entry["card"]
                        # Verify zero batch/template/internal jargon across all visible strings.
                        for text_val in _iter_strings(
                            {
                                "prompt": entry["prompt"],
                                "card": card,
                                "rule_tip": entry.get("rule_tip"),
                                "explanation": entry.get("explanation"),
                            }
                        ):
                            lowered = text_val.lower()
                            for forbidden in _FORBIDDEN_SUBSTRINGS:
                                assert forbidden not in lowered, (
                                    f"{batch_id} {group_name} {entry['item_key']} "
                                    f"leaked forbidden term {forbidden!r}: {text_val!r}"
                                )
                            for venue in _VENUE_NAMES:
                                assert venue not in lowered, (
                                    f"{batch_id} {group_name} {entry['item_key']} "
                                    f"leaked venue name {venue!r}: {text_val!r}"
                                )

                        # Single plain sentence under the card(s).
                        assert len(card["what_to_check"]) == 1

                        if entry["kind"] == "compare_pair":
                            assert card.get("context_line", "") == ""
                            for side_key in ("card_a", "card_b"):
                                side = card[side_key]
                                assert side.get("category")
                                assert side.get("title")
                                assert side.get("preview_rows"), (
                                    f"{entry['item_key']} {side_key} missing preview_rows"
                                )
                                assert side.get("subtitle", "") == ""
                                assert side.get("bullets", []) == []

                        if entry["kind"] == "keep_fix_drop":
                            assert card.get("issue_context", "") == ""
                            assert card.get("source", "") == ""
                            assert card.get("layout") in {"binary", "rows", "bare"}
                            if card.get("layout") != "bare":
                                assert card.get("preview_rows"), (
                                    f"{entry['item_key']} missing preview_rows"
                                )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)
        engine.dispose()

"""Guard tests for #14083: public GET /api/evals/groupings."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest

from app.main import app
from app.routes import evals as evals_route
from app.services.database import get_db


def _make_judgment(
    row_id: int,
    grouping_id: str,
    label: str,
    created_at: datetime,
    *,
    via_market_name: bool = False,
    extra_meta: dict | None = None,
) -> SimpleNamespace:
    meta = dict(extra_meta or {})
    if not via_market_name:
        meta["grouping_id"] = grouping_id
    return SimpleNamespace(
        id=row_id,
        surface="machinery_proposal",
        market_name=grouping_id if via_market_name else f"Proposal {row_id}",
        label=label,
        label_metadata=meta,
        created_at=created_at,
    )


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _FakeDB:
    def __init__(self, rows):
        self.rows = rows

    async def execute(self, *_args, **_kwargs):
        return _FakeResult(self.rows)


@pytest.mark.asyncio
async def test_evals_groupings_counts_latest_per_grouping_and_totals_only(monkeypatch):
    evals_route._clear_evals_groupings_cache()

    rows = [
        _make_judgment(
            1,
            "secret-slug-alpha",
            "kill",
            datetime(2024, 6, 10, 10, 0, tzinfo=timezone.utc),
            extra_meta={"why": "secret rationale alpha", "title": "Secret Alpha Title"},
        ),
        _make_judgment(
            2,
            "secret-slug-alpha",
            "keep",
            datetime(2024, 6, 11, 10, 0, tzinfo=timezone.utc),
            extra_meta={"why": "secret rationale alpha revised"},
        ),
        _make_judgment(
            3,
            "secret-slug-beta",
            "kill",
            datetime(2024, 6, 12, 12, 30, tzinfo=timezone.utc),
            via_market_name=True,
        ),
        _make_judgment(
            4,
            "secret-slug-gamma",
            "keep",
            datetime(2024, 6, 13, 15, 45, tzinfo=timezone.utc),
        ),
        _make_judgment(
            5,
            "secret-slug-delta",
            "unknown_label",
            datetime(2024, 6, 14, 9, 0, tzinfo=timezone.utc),
        ),
    ]

    async def _override_db():
        yield _FakeDB(rows)

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/evals/groupings")
        assert res.status_code == 200
        body = res.json()
        assert body == {
            "total": 3,
            "keep": 2,
            "kill": 1,
            "keep_rate": round(2 / 3, 4),
            "as_of": "2024-06-13T15:45:00+00:00",
        }

        raw = json.dumps(body)
        for forbidden in (
            "secret-slug-alpha",
            "secret-slug-beta",
            "secret-slug-gamma",
            "secret rationale",
            "Secret Alpha Title",
            "Proposal 1",
            "grouping_id",
            "why",
            "title",
            "member",
        ):
            assert forbidden not in raw
    finally:
        app.dependency_overrides.clear()
        evals_route._clear_evals_groupings_cache()


@pytest.mark.asyncio
async def test_evals_groupings_returns_503_when_no_judgments():
    evals_route._clear_evals_groupings_cache()

    async def _override_db():
        yield _FakeDB([])

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/evals/groupings")
        assert res.status_code == 503
    finally:
        app.dependency_overrides.clear()
        evals_route._clear_evals_groupings_cache()


@pytest.mark.asyncio
async def test_evals_groupings_returns_503_on_db_error():
    evals_route._clear_evals_groupings_cache()

    class _FailingDB:
        async def execute(self, *_args, **_kwargs):
            raise RuntimeError("synthetic db failure")

    async def _override_db():
        yield _FailingDB()

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/evals/groupings")
        assert res.status_code == 503
    finally:
        app.dependency_overrides.clear()
        evals_route._clear_evals_groupings_cache()


@pytest.mark.asyncio
async def test_evals_groupings_matches_compute_keep_rate_by_day_with_review_day():
    """Reviewer ask (#16023): reuse compute_keep_rate_by_day so a later verdict with an earlier review_day matches admin."""
    from app.utils.machinery_proposal_feedback import compute_keep_rate_by_day

    evals_route._clear_evals_groupings_cache()

    rows = [
        _make_judgment(
            1,
            "secret-slug-divergent",
            "keep",
            datetime(2024, 6, 11, 10, 0, tzinfo=timezone.utc),
            extra_meta={"review_day": "2024-06-11"},
        ),
        _make_judgment(
            2,
            "secret-slug-divergent",
            "kill",
            datetime(2024, 6, 12, 10, 0, tzinfo=timezone.utc),
            extra_meta={"review_day": "2024-06-10"},
        ),
    ]
    admin_overall = compute_keep_rate_by_day(
        [
            {
                "grouping_id": r.label_metadata["grouping_id"],
                "label": r.label,
                "review_day": r.label_metadata["review_day"],
                "created_at": r.created_at,
            }
            for r in rows
        ]
    )["overall"]

    async def _override_db():
        yield _FakeDB(rows)

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/evals/groupings")
        assert res.status_code == 200
        body = res.json()
        assert body["keep"] == admin_overall["keep"] == 1
        assert body["kill"] == admin_overall["kill"] == 0
        assert body["total"] == admin_overall["total"] == 1
        assert body["keep_rate"] == admin_overall["keep_rate"]
    finally:
        app.dependency_overrides.clear()
        evals_route._clear_evals_groupings_cache()

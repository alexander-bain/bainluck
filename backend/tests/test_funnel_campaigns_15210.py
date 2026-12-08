"""Guards for #15210 (Call 242 closed campaign list, zero-count omission, campaign x door x step)."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.models.models import FunnelStepCounter
from app.routes import funnel as funnel_route
from app.routes.funnel import FUNNEL_CAMPAIGNS, FUNNEL_CAMPAIGN_SLOTS
from app.services import get_db, get_db_rw
from app.services.database import Base
from tests.test_funnel_route_14566 import _SyncAsyncSession

FIXED_DAY = "2025-11-15"


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch):
    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            base = datetime(2025, 11, 15, 20, 0, 0, tzinfo=timezone.utc)
            return base.astimezone(tz) if tz is not None else base.replace(tzinfo=None)

    monkeypatch.setattr(funnel_route, "datetime", _FrozenDatetime)


@pytest.mark.asyncio
async def test_call_242_campaign_allowlist_and_closed_fallback_and_door_breakdown(monkeypatch):
    """Both directions: test/invite/m01..m40 accepted; m00/m41/unknown collapse to none; zero omitted; by_door exact."""
    monkeypatch.setenv("ADMIN_SECRET", "top-secret-admin-value-for-test-only-12345")
    monkeypatch.setenv("ADMIN_USER_EMAILS", "alex@bainluck.com")

    assert len(FUNNEL_CAMPAIGN_SLOTS) == 40
    assert FUNNEL_CAMPAIGN_SLOTS[0] == "m01"
    assert FUNNEL_CAMPAIGN_SLOTS[-1] == "m40"
    assert {"test", "invite"}.issubset(set(FUNNEL_CAMPAIGNS))

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[FunnelStepCounter.__table__])
    session_factory = sessionmaker(engine, expire_on_commit=False)

    async def _override_db():
        with session_factory() as session:
            yield _SyncAsyncSession(session)

    app.dependency_overrides[get_db_rw] = _override_db
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[funnel_route.admin_account_identity] = lambda: MagicMock(
        id=1, email="alex@bainluck.com"
    )
    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                r = await client.post(
                    "/api/funnel/count",
                    json={
                        "items": [
                            {"step": "arrived", "door": "G", "day_pt": FIXED_DAY, "app_version": "web", "campaign": "test", "count": 1},
                            {"step": "opened_next_day", "door": "G", "day_pt": FIXED_DAY, "app_version": "web", "campaign": "TEST", "count": 1},
                            {"step": "arrived", "door": "G", "day_pt": FIXED_DAY, "app_version": "web", "campaign": "invite", "count": 1},
                            {"step": "arrived", "door": "S", "day_pt": FIXED_DAY, "app_version": "web", "campaign": "m01", "count": 1},
                            {"step": "first_card_answered", "door": "E", "day_pt": FIXED_DAY, "app_version": "web", "campaign": "m40", "count": 1},
                            # Rejected / unknown names collapse to "none" (Call 242 stays closed)
                            {"step": "arrived", "door": "G", "day_pt": FIXED_DAY, "app_version": "web", "campaign": "m00", "count": 1},
                            {"step": "arrived", "door": "G", "day_pt": FIXED_DAY, "app_version": "web", "campaign": "m41", "count": 1},
                            {"step": "arrived", "door": "G", "day_pt": FIXED_DAY, "app_version": "web", "campaign": "random_stranger", "count": 1},
                        ]
                    },
                )
                assert r.status_code == 202, r.text

                summary = await client.get(
                    f"/api/admin/funnel-summary?days=7&end_day={FIXED_DAY}",
                    headers={"Authorization": "Bearer top-secret-admin-value-for-test-only-12345"},
                )
                assert summary.status_code == 200, summary.text
                campaigns = {c["campaign"]: c for c in summary.json()["campaigns"]}

                # Zero-count campaigns (m02..m39, family, friends, post1, post2) are omitted.
                assert set(campaigns.keys()) == {"test", "invite", "m01", "m40", "none"}

                assert campaigns["test"]["totals"]["arrived"] == 1
                assert campaigns["test"]["totals"]["opened_next_day"] == 1
                assert campaigns["test"]["by_door"]["G"]["arrived"] == 1
                assert campaigns["test"]["by_door"]["G"]["opened_next_day"] == 1
                assert campaigns["test"]["by_door"]["S"]["arrived"] == 0

                assert campaigns["invite"]["totals"]["arrived"] == 1
                assert campaigns["invite"]["by_door"]["G"]["arrived"] == 1

                assert campaigns["m01"]["totals"]["arrived"] == 1
                assert campaigns["m01"]["by_door"]["S"]["arrived"] == 1
                assert campaigns["m01"]["by_door"]["G"]["arrived"] == 0

                assert campaigns["m40"]["totals"]["first_card_answered"] == 1
                assert campaigns["m40"]["by_door"]["E"]["first_card_answered"] == 1

                assert campaigns["none"]["totals"]["arrived"] == 3
                assert campaigns["none"]["by_door"]["G"]["arrived"] == 3
    finally:
        app.dependency_overrides.clear()
        engine.dispose()

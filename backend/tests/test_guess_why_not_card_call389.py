"""Guard tests for Call 389 (#15676): read-only "why isn't this a card?" check."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from app.routes import admin_utils, guess_quality
from app.services.database import get_db
from app.utils.guess_why_not_card import STEP_ORDER, diagnose_market_why_not_card

FIXED_NOW = datetime(2025, 6, 10, 18, 0, tzinfo=timezone.utc)


class _AttrDefaults(SimpleNamespace):
    def __getattr__(self, _name: str):
        return None


def _make_market(
    mid: int = 9001,
    *,
    name: str = "Will Harbor Owls win the 2026 championship?",
    category: str = "sports",
    llm_sport_category: str = "basketball",
    market_type: str = "futures",
    status: str = "open",
    is_archived: bool = False,
    resolution_date: datetime | None = None,
    volume_24h: float | None = 5000.0,
    market_tier: int | None = 1,
    group_id: str | None = None,
    canonical_market_key: str | None = None,
    market_metadata: dict | None = None,
) -> SimpleNamespace:
    if market_metadata is None:
        market_metadata = {
            "discover_llm": {
                "schema_version": 1,
                "topic": "Sports",
                "audience_scope": "broad",
                "breadth": 5,
                "junk_flags": [],
            }
        }
    return _AttrDefaults(
        id=mid,
        external_id=f"mext-{mid}",
        source="kalshi",
        source_url=None,
        image_url=None,
        rules_primary=None,
        event=None,
        volume=volume_24h,
        last_updated=FIXED_NOW,
        name=name,
        title=name,
        question=name,
        description="Made-up market description.",
        category=category,
        llm_sport_category=llm_sport_category,
        sport=None,
        sport_id=None,
        market_type=market_type,
        status=status,
        is_archived=is_archived,
        resolution_date=resolution_date or (FIXED_NOW + timedelta(days=30)),
        volume_24h=volume_24h,
        market_tier=market_tier,
        event_id=None,
        group_id=group_id,
        canonical_market_key=canonical_market_key,
        market_metadata=market_metadata,
        kalshi_no_bid=False,
    )


def _make_outcome(oid: int = 1, mid: int = 9001, name: str = "Harbor Owls", prob: float = 0.42) -> SimpleNamespace:
    return _AttrDefaults(
        id=oid,
        external_id=f"oext-{oid}",
        market_id=mid,
        name=name,
        current_probability=prob,
        opening_probability=prob,
        current_american_odds=None,
        rank=1,
        rank_change_24h=None,
        previous_rank=None,
        volume=5000.0,
        implied_probability=prob,
        previous_probability=None,
        probability_change_24h=None,
        last_traded_at=None,
        outcome_metadata=None,
        last_updated=FIXED_NOW - timedelta(hours=1),
    )


class _ScriptedDB:
    """Minimal AsyncSession stub dispatching by query entity/table."""

    def __init__(
        self,
        *,
        market: SimpleNamespace | None,
        outcomes: list[SimpleNamespace] | None = None,
        daily_ahead: int = 0,
        daily_global_ahead: int = 0,
        rodeo_ahead: int = 0,
        past_editions: list[dict] | None = None,
        rodeo_cards: list[SimpleNamespace] | None = None,
        sibling_hit: bool = False,
    ) -> None:
        self.market = market
        self.outcomes = outcomes or []
        self.daily_ahead = daily_ahead
        self.daily_global_ahead = daily_global_ahead
        self.rodeo_ahead = rodeo_ahead
        self.past_editions = past_editions or []
        self.rodeo_cards = rodeo_cards or []
        self.sibling_hit = sibling_hit

    async def execute(self, stmt, *_a, **_kw):
        sql = str(stmt)
        sql_low = sql.lower()
        if "FROM futures_markets" in sql and "count(" in sql_low:
            if "over (" in sql_low:
                val = self.daily_global_ahead
            else:
                val = self.daily_ahead if "coalesce(" in sql_low else self.rodeo_ahead
            return SimpleNamespace(scalar_one=lambda v=val: v)
        if "FROM futures_markets" in sql:
            return SimpleNamespace(scalar_one_or_none=lambda: self.market)
        if "FROM futures_outcomes" in sql:
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(self.outcomes)))
        if "FROM guess_daily_editions" in sql:
            # Rule 4: query MUST filter day_pt < cur_day_pt, never returning coming/today sets.
            assert "day_pt <" in sql
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(self.past_editions)))
        if "FROM guess_rodeo_cards" in sql and "JOIN futures_markets" in sql:
            return SimpleNamespace(first=lambda: (1,) if self.sibling_hit else None)
        if "FROM guess_rodeo_cards" in sql:
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(self.rodeo_cards)))
        return SimpleNamespace(
            scalar_one=lambda: 0,
            scalar_one_or_none=lambda: None,
            scalars=lambda: SimpleNamespace(all=lambda: []),
            first=lambda: None,
            all=lambda: [],
        )


@pytest.mark.asyncio
async def test_call389_eligible_and_coming_daily_hidden(monkeypatch) -> None:
    import app.utils.guess_why_not_card as mod

    async def _no_withheld(*_a, **_kw):
        return {}

    async def _no_blocks(*_a, **_kw):
        return {}

    async def _no_retired(*_a, **_kw):
        return set()

    monkeypatch.setattr(mod, "withheld_price_outcome_ids_for_markets", _no_withheld)
    monkeypatch.setattr(mod, "_load_grade_block_entries", _no_blocks)
    monkeypatch.setattr(mod, "_load_thumbs_down_retired_card_ids", _no_retired)
    monkeypatch.setattr("app.utils.guess_rodeo_bank.set_committed_value", lambda obj, key, val: setattr(obj, key, val))

    # Eligible market (also sits in a coming Daily set, which MUST NOT be inspected or revealed).
    db = _ScriptedDB(
        market=_make_market(9001),
        outcomes=[_make_outcome(1, 9001, "Secret Outcome Label", 0.42)],
        daily_ahead=3,
        rodeo_ahead=12,
        past_editions=[],  # Only past days (< today_pt) are queried; coming day is excluded by SQL.
    )
    res = await diagnose_market_why_not_card(db, 9001, now_utc=FIXED_NOW)
    assert res["daily"]["eligible"] is True
    assert res["daily"]["first_drop"] is None
    assert list(res["daily"]["steps"].keys()) == list(STEP_ORDER)
    assert res["daily"]["steps"]["volume_rank"] == {"status": "passed", "place": 4, "cut": 40}
    assert res["daily"]["steps"]["parked_or_refused"] == {"status": "not_applicable"}

    assert res["rodeo"]["eligible"] is True
    assert res["rodeo"]["first_drop"] is None
    assert res["rodeo"]["steps"]["volume_rank"] == {"status": "passed", "place": 13, "cut": 1500}

    # Rule 4: zero card words, outcome names, or prices anywhere in the payload.
    raw = json.dumps(res)
    assert "Harbor Owls" not in raw
    assert "Secret Outcome Label" not in raw
    assert "0.42" not in raw
    assert "42" not in raw


@pytest.mark.asyncio
async def test_call389_drops_at_each_step(monkeypatch) -> None:
    import app.utils.guess_why_not_card as mod

    async def _no_withheld(*_a, **_kw):
        return {}

    async def _no_blocks(*_a, **_kw):
        return {}

    async def _no_retired(*_a, **_kw):
        return set()

    monkeypatch.setattr(mod, "withheld_price_outcome_ids_for_markets", _no_withheld)
    monkeypatch.setattr(mod, "_load_grade_block_entries", _no_blocks)
    monkeypatch.setattr(mod, "_load_thumbs_down_retired_card_ids", _no_retired)
    monkeypatch.setattr("app.utils.guess_rodeo_bank.set_committed_value", lambda obj, key, val: setattr(obj, key, val))

    # 1. open_in_catalog drop (closed market)
    res_closed = await diagnose_market_why_not_card(
        _ScriptedDB(market=_make_market(9002, status="closed")),
        9002,
        now_utc=FIXED_NOW,
    )
    assert res_closed["daily"]["first_drop"] == "open_in_catalog"
    assert res_closed["rodeo"]["first_drop"] == "open_in_catalog"
    assert res_closed["daily"]["steps"]["content_rules"]["status"] == "not_reached"

    # 2. content_rules drop (missing discover_llm on Rodeo; disallowed Daily subject on Daily)
    res_content = await diagnose_market_why_not_card(
        _ScriptedDB(
            market=_make_market(9003, name="Bitcoin price above 100k?", market_metadata={}),
            outcomes=[_make_outcome(2, 9003, "Yes", 0.55)],
        ),
        9003,
        now_utc=FIXED_NOW,
    )
    assert res_content["rodeo"]["first_drop"] == "content_rules"

    # 3. band_and_horizon drop (resolves before target day end on Daily; 98% outside 5..95 band on Rodeo)
    res_horizon = await diagnose_market_why_not_card(
        _ScriptedDB(
            market=_make_market(9004, resolution_date=FIXED_NOW + timedelta(hours=2)),
            outcomes=[_make_outcome(3, 9004, "Yes", 0.98)],
        ),
        9004,
        now_utc=FIXED_NOW,
    )
    assert res_horizon["daily"]["first_drop"] == "band_and_horizon"
    assert res_horizon["rodeo"]["first_drop"] == "band_and_horizon"

    # 3b. Rodeo 2-hour RODEO_NEXT_RUN_WINDOW drops a market settling in 1 hour even with dealable price
    res_one_hour = await diagnose_market_why_not_card(
        _ScriptedDB(
            market=_make_market(9014, resolution_date=FIXED_NOW + timedelta(hours=1)),
            outcomes=[_make_outcome(14, 9014, "Yes", 0.50)],
        ),
        9014,
        now_utc=FIXED_NOW,
    )
    assert res_one_hour["rodeo"]["first_drop"] == "band_and_horizon"
    assert res_one_hour["rodeo"]["first_reason"] == "live_or_settling_soon"

    # 4. topic drop on Rodeo (unmapped topic)
    res_topic = await diagnose_market_why_not_card(
        _ScriptedDB(
            market=_make_market(
                9005,
                market_metadata={"discover_llm": {"schema_version": 1, "topic": "UnknownTopic", "audience_scope": "broad", "breadth": 5}},
            ),
            outcomes=[_make_outcome(4, 9005, "Yes", 0.45)],
        ),
        9005,
        now_utc=FIXED_NOW,
    )
    assert res_topic["rodeo"]["first_drop"] == "topic"

    # 5. volume_rank drop (Daily place 41 > 40; Rodeo place 1501 > 1500)
    res_vol = await diagnose_market_why_not_card(
        _ScriptedDB(
            market=_make_market(9006),
            outcomes=[_make_outcome(5, 9006, "Yes", 0.45)],
            daily_ahead=40,
            rodeo_ahead=1500,
        ),
        9006,
        now_utc=FIXED_NOW,
    )
    assert res_vol["daily"]["first_drop"] == "volume_rank"
    assert res_vol["daily"]["steps"]["volume_rank"]["place"] == 41
    assert res_vol["rodeo"]["first_drop"] == "volume_rank"
    assert res_vol["rodeo"]["steps"]["volume_rank"]["place"] == 1501

    # 6. parked_or_refused drop on Rodeo
    parked_row = SimpleNamespace(
        id=55,
        market_id=9007,
        active=False,
        tags={"skip_reason": "no_words"},
    )
    res_parked = await diagnose_market_why_not_card(
        _ScriptedDB(
            market=_make_market(9007),
            outcomes=[_make_outcome(6, 9007, "Yes", 0.45)],
            rodeo_cards=[parked_row],
        ),
        9007,
        now_utc=FIXED_NOW,
    )
    assert res_parked["rodeo"]["first_drop"] == "parked_or_refused"

    # 7. already_a_card drop (past Daily edition + active Rodeo card)
    active_row = SimpleNamespace(id=56, market_id=9008, active=True, tags={})
    res_already = await diagnose_market_why_not_card(
        _ScriptedDB(
            market=_make_market(9008),
            outcomes=[_make_outcome(7, 9008, "Yes", 0.45)],
            past_editions=[{"cards": [{"source": {"market_id": 9008}}]}],
            rodeo_cards=[active_row],
        ),
        9008,
        now_utc=FIXED_NOW,
    )
    assert res_already["daily"]["first_drop"] == "already_a_card"
    assert res_already["rodeo"]["first_drop"] == "already_a_card"


def test_call389_route_requires_admin_or_readonly_token(monkeypatch) -> None:
    app = FastAPI()
    app.include_router(guess_quality.router)

    async def _fake_db():
        yield _ScriptedDB(market=None)

    app.dependency_overrides[get_db] = _fake_db
    client = TestClient(app)

    def _reject(*_a, **_kw):
        raise HTTPException(status_code=403, detail="Admin secret required")

    monkeypatch.setattr(guess_quality, "_check_admin_secret", _reject)
    assert client.get("/api/guess/admin/why-not-card?market_id=9001").status_code == 403

    seen = []

    def _allow_ro(*_a, allow_readonly=False, **_kw):
        seen.append(allow_readonly)
        return True

    monkeypatch.setattr(guess_quality, "_check_admin_secret", _allow_ro)
    res = client.get("/api/guess/admin/why-not-card?market_id=9001")
    assert res.status_code == 200
    assert seen == [True]
    assert res.json()["daily"]["first_drop"] == "open_in_catalog"


def test_call389_volume_cuts_match_writer_constants() -> None:
    """Fail if why-not-card volume cuts ever drift from the writers' own constants."""
    from app.utils.guess_daily_writer import (
        DAILY_WRITER_PER_KIND_LIMIT,
        DAILY_WRITER_POOL_LIMIT,
    )
    from app.utils.guess_rodeo_bank import RODEO_MARKET_SCAN_LIMIT
    from app.utils.guess_why_not_card import (
        DAILY_GLOBAL_VOLUME_CUT,
        DAILY_PER_KIND_VOLUME_CUT,
        RODEO_GLOBAL_VOLUME_CUT,
    )

    assert DAILY_PER_KIND_VOLUME_CUT == DAILY_WRITER_PER_KIND_LIMIT == 40
    assert DAILY_GLOBAL_VOLUME_CUT == DAILY_WRITER_POOL_LIMIT == 1500
    assert RODEO_GLOBAL_VOLUME_CUT == RODEO_MARKET_SCAN_LIMIT == 1500


@pytest.mark.asyncio
async def test_call421_daily_global_pool_cut_drops_when_per_kind_rank_passes(monkeypatch) -> None:
    """A market passing per-kind cut still drops if displaced past the global pool limit."""
    import app.utils.guess_why_not_card as mod

    async def _no_withheld(*_a, **_kw):
        return {}

    async def _no_blocks(*_a, **_kw):
        return {}

    async def _no_retired(*_a, **_kw):
        return set()

    monkeypatch.setattr(mod, "withheld_price_outcome_ids_for_markets", _no_withheld)
    monkeypatch.setattr(mod, "_load_grade_block_entries", _no_blocks)
    monkeypatch.setattr(mod, "_load_thumbs_down_retired_card_ids", _no_retired)
    monkeypatch.setattr(
        "app.utils.guess_rodeo_bank.set_committed_value",
        lambda obj, key, val: setattr(obj, key, val),
    )

    db = _ScriptedDB(
        market=_make_market(9021),
        outcomes=[_make_outcome(21, 9021, "Yes", 0.45)],
        daily_ahead=2,  # place 3 <= per-kind cut 6
        daily_global_ahead=18,  # global place 19 > global cut 18
        rodeo_ahead=0,
    )
    res = await diagnose_market_why_not_card(
        db,
        9021,
        now_utc=FIXED_NOW,
        daily_per_kind_limit=6,
        daily_pool_limit=18,
    )
    assert res["daily"]["eligible"] is False
    assert res["daily"]["first_drop"] == "volume_rank"
    assert res["daily"]["first_reason"] == "below_volume_cut"
    assert res["daily"]["steps"]["volume_rank"] == {
        "status": "dropped",
        "reason": "below_volume_cut",
        "place": 19,
        "cut": 18,
    }

    # Fun-flagged market stays eligible even when displaced past global limit.
    async def _async_val(v):
        return v

    async def _no_fun_cap(*_a, **_kw):
        return None

    monkeypatch.setattr(mod, "load_fun_flagged_market_ids", lambda _db: _async_val({9021}))
    monkeypatch.setattr(mod, "_daily_fun_cap_drop_reason", _no_fun_cap)

    res_fun = await diagnose_market_why_not_card(
        db,
        9021,
        now_utc=FIXED_NOW,
        daily_per_kind_limit=6,
        daily_pool_limit=18,
    )
    assert res_fun["daily"]["steps"]["volume_rank"] == {
        "status": "passed",
        "reason": "skipped_cut_fun_flag",
        "place": 3,
        "cut": 6,
        "global_place": 19,
        "global_cut": 18,
    }

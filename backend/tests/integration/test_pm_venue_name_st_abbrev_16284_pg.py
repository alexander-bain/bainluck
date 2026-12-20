"""#16284 (Call 508) — trailing ``St.`` / ``St`` reaches Polymarket ``State``.

All team names in this file are invented. Real PostgreSQL runs the exact
``_venue_name_extension_candidates`` SQL (``translate``, ``regexp_replace``,
``strpos``, ±3h window) and the real ``_find_matching_event`` scoring gate.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason="set SEARCH_TEST_DATABASE_URL to run the real-Postgres #16284 test",
    ),
]

_SCHEMA = "pm_venue_name_st_abbrev_16284"
UTC = timezone.utc
GAME = datetime(2026, 12, 20, 20, 0, tzinfo=UTC)
LISTED = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 20, 14, 0, tzinfo=UTC)

WNCAAB = 24
OTHER_SPORT = 25


@pytest.fixture
async def pg():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.models.models import Base, Event, Sport, Team, Venue

    engine = create_async_engine(
        DB_URL, connect_args={"server_settings": {"search_path": _SCHEMA}}
    )
    async with engine.begin() as conn:
        await conn.execute(text(f"DROP SCHEMA IF EXISTS {_SCHEMA} CASCADE"))
        await conn.execute(text(f"CREATE SCHEMA {_SCHEMA}"))
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda c: Base.metadata.create_all(
                c,
                tables=[Sport.__table__, Team.__table__, Venue.__table__, Event.__table__],
            )
        )
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        await s.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, :k, :k, true)"),
            {"i": WNCAAB, "k": "basketball_wncaab"},
        )
        await s.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, :k, :k, true)"),
            {"i": OTHER_SPORT, "k": "icehockey_nhl"},
        )
        await s.commit()
        yield s
        await s.rollback()
    async with engine.begin() as conn:
        await conn.execute(text(f"DROP SCHEMA IF EXISTS {_SCHEMA} CASCADE"))
    await engine.dispose()


async def _event(s, eid, home, away, *, sport=WNCAAB, at=GAME):
    await s.execute(
        text(
            "INSERT INTO events (id, sport_id, external_id, home_team_name, away_team_name, "
            "commence_time, status) VALUES (:id, :sp, :ext, :h, :a, :t, 'scheduled')"
        ),
        {"id": eid, "sp": sport, "ext": f"odds-{eid}", "h": home, "a": away, "t": at},
    )
    await s.commit()


def _market(name, *, venue_start=GAME, category="basketball"):
    return SimpleNamespace(
        id=900001,
        source="polymarket",
        external_id="inv-16284",
        name=name,
        commence_time=LISTED,
        llm_sport_category=category,
        market_metadata={"polymarket_event_id": "inv-16284", "venue_game_start": venue_start.isoformat()},
    )


async def _find(s, market):
    from app.tasks.prediction_market_matching import _find_matching_event
    from app.utils.prediction_market_matching import extract_matchup_with_ticker_fallback

    matchup = extract_matchup_with_ticker_fallback(market.name, external_id=market.external_id)
    assert matchup is not None and matchup.team_b
    return await _find_matching_event(s, matchup, market, NOW)


async def _extension_ids(s, market):
    from app.tasks.prediction_market_matching import MAX_PAST_GAME_DELTA, _venue_name_extension_candidates
    from app.utils.prediction_market_matching import extract_matchup_with_ticker_fallback

    matchup = extract_matchup_with_ticker_fallback(market.name, external_id=market.external_id)
    rows = await _venue_name_extension_candidates(s, matchup, market, NOW - MAX_PAST_GAME_DELTA)
    return sorted(r.id for r in rows)


class TestTrailingStAbbreviationLinks:
    async def test_trailing_st_dot_matches_state_with_mascot(self, pg):
        await _event(pg, 1, "Cedar Valley", "Alder St.")
        picked = await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)"))
        assert picked is not None
        assert picked["event_id"] == 1
        assert picked["yes_is_home"] is True

    async def test_trailing_st_without_period_matches_state(self, pg):
        await _event(pg, 2, "Cedar Valley", "Alder St")
        picked = await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)"))
        assert picked is not None
        assert picked["event_id"] == 2
        assert picked["yes_is_home"] is True

    async def test_both_sides_abbreviated_still_links(self, pg):
        await _event(pg, 3, "Cedar Valley", "Alder St.")
        picked = await _find(pg, _market("Cedar Valley Hawks vs. Alder St. Wolves (W)"))
        assert picked is not None
        assert picked["event_id"] == 3

    async def test_reversed_sides_link_with_false_yes_is_home(self, pg):
        await _event(pg, 4, "Alder St.", "Cedar Valley")
        picked = await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)"))
        assert picked is not None
        assert picked["event_id"] == 4
        assert picked["yes_is_home"] is False

    async def test_extension_pass_is_what_links_it(self, pg, monkeypatch):
        import app.tasks.prediction_market_matching as pmm

        await _event(pg, 5, "Cedar Valley", "Alder St.")

        async def _nothing(*_a, **_k):
            return []

        monkeypatch.setattr(pmm, "_venue_name_extension_candidates", _nothing)
        assert await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)")) is None


class TestNegativeAndSafetyControls:
    async def test_leading_and_internal_st_dot_never_rewrite_to_state(self, pg):
        await _event(pg, 10, "St. Jude", "Cedar Valley")
        await _event(pg, 11, "Mount St. Clair", "Cedar Valley")
        assert await _extension_ids(pg, _market("State Jude Saints vs. Cedar Valley Hawks (W)")) == []
        assert await _extension_ids(pg, _market("Mount State Clair Owls vs. Cedar Valley Hawks (W)")) == []
        assert await _find(pg, _market("State Jude Saints vs. Cedar Valley Hawks (W)")) is None
        assert await _find(pg, _market("Mount State Clair Owls vs. Cedar Valley Hawks (W)")) is None

    async def test_similar_different_teams_stay_unlinked(self, pg):
        await _event(pg, 20, "Cedar Valley", "Alder St.")
        # "Alder Wolves" (no "State") must NOT match stored "Alder St."
        assert await _extension_ids(pg, _market("Cedar Valley Hawks vs. Alder Wolves (W)")) == []
        assert await _find(pg, _market("Cedar Valley Hawks vs. Alder Wolves (W)")) is None
        # "Alder College" must NOT match stored "Alder St."
        assert await _extension_ids(pg, _market("Cedar Valley Hawks vs. Alder College Bears (W)")) == []
        assert await _find(pg, _market("Cedar Valley Hawks vs. Alder College Bears (W)")) is None

    async def test_wrong_date_outside_window_stays_unlinked(self, pg):
        await _event(pg, 30, "Cedar Valley", "Alder St.", at=GAME + timedelta(hours=3, minutes=1))
        await _event(pg, 31, "Cedar Valley", "Alder St.", at=GAME - timedelta(days=1))
        assert await _extension_ids(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)")) == []
        assert await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)")) is None

    async def test_ambiguous_multiple_matches_stay_unlinked(self, pg):
        # Two identical-timestamp equally-scoring rows in Pass 1b must refuse
        # to guess and must not fall through to Pass 2 (#16284).
        await _event(pg, 40, "Cedar Valley", "Alder St.", at=GAME)
        await _event(pg, 41, "Cedar Valley", "Alder St.", at=GAME)
        assert await _extension_ids(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)")) == [40, 41]
        picked = await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)"))
        assert picked is None

    async def test_unequal_timestamps_pick_closer_row_not_tie(self, pg):
        await _event(pg, 42, "Cedar Valley", "Alder St.", at=GAME + timedelta(hours=1))
        await _event(pg, 43, "Cedar Valley", "Alder St.", at=GAME)
        picked = await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)"))
        assert picked is not None
        assert picked["event_id"] == 43

    async def test_sportsbook_and_idless_twin_prefers_sportsbook_not_tie(self, pg):
        await _event(pg, 44, "Cedar Valley", "Alder St.", at=GAME)
        await pg.execute(
            text(
                "INSERT INTO events (id, sport_id, external_id, home_team_name, away_team_name, "
                "commence_time, status) VALUES (45, :sp, NULL, 'Cedar Valley', 'Alder St.', :t, 'scheduled')"
            ),
            {"sp": WNCAAB, "t": GAME},
        )
        await pg.commit()
        picked = await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)"))
        assert picked is not None
        assert picked["event_id"] == 44

    async def test_wrong_sport_is_refused_by_scoring(self, pg):
        await _event(pg, 50, "Cedar Valley", "Alder St.", sport=OTHER_SPORT)
        assert await _extension_ids(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)")) == [50]
        assert await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)")) is None

    async def test_non_state_extension_with_st_dot_prefix_only_one_side_stays_unlinked(self, pg):
        await _event(pg, 60, "Birch", "Alder St.")
        assert await _extension_ids(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)")) == []
        assert await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)")) is None

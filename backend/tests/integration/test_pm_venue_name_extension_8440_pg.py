"""#8440 — a Polymarket game market reaches the sportsbook row whose names its own extend.

Polymarket calls a Liiga club by its name plus its city ("Lukko Rauma vs. Tappara
Tampere"); the sportsbook row we already hold says "Lukko" v "Tappara". The
windowed ILIKE looks for ``%Lukko Rauma%`` / ``%Rauma%`` and neither is inside
"Lukko", so the market minted a second row for the game and search printed two
cards with contradictory results (production 2026-09-24: 15317756 "No result
reported", 15317914 "Lukko Rauma wins").

Everything that decides the answer here is SQL — ``strpos`` on a folded,
space-terminated string, ``translate`` for the accents, a window on the venue
stamp — and a recording session cannot run any of it. So: real PostgreSQL, the
real ``sports`` / ``teams`` / ``venues`` / ``events`` tables created in a private
schema (runs on the lane VM's Postgres 14 as well as in CI), and the real
``_find_matching_event``.
"""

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
        reason=(
            "set SEARCH_TEST_DATABASE_URL to run the real-Postgres #8440 "
            "venue-name-extension gate (CI job: search-recall)"
        ),
    ),
]

_SCHEMA = "pm_venue_name_extension_8440"
UTC = timezone.utc
GAME = datetime(2026, 9, 24, 15, 30, tzinfo=UTC)  # Lukko v Tappara, venue stamp
LISTED = datetime(2026, 9, 23, 14, 48, tzinfo=UTC)  # Gamma listing stamp
NOW = datetime(2026, 9, 23, 15, 15, tzinfo=UTC)  # the pass that minted 15317914

LIIGA, LALIGA, SEGUNDA = 22, 1310, 1318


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
        for sid, key in (
            (LIIGA, "icehockey_liiga"), (LALIGA, "soccer_spain_la_liga"),
            (SEGUNDA, "soccer_spain_segunda_division"),
        ):
            await s.execute(
                text("INSERT INTO sports (id, key, name, active) VALUES (:i, :k, :k, true)"),
                {"i": sid, "k": key},
            )
        await s.commit()
        yield s
        await s.rollback()
    async with engine.begin() as conn:
        await conn.execute(text(f"DROP SCHEMA IF EXISTS {_SCHEMA} CASCADE"))
    await engine.dispose()


async def _event(s, eid, home, away, *, sport=LIIGA, at=GAME, ext="odds", status="scheduled"):
    await s.execute(
        text(
            "INSERT INTO events (id, sport_id, external_id, home_team_name, away_team_name, "
            "commence_time, status) VALUES (:id, :sp, :ext, :h, :a, :t, :st)"
        ),
        {
            "id": eid, "sp": sport, "h": home, "a": away, "t": at, "st": status,
            "ext": None if ext is None else f"{ext}-{eid}",
        },
    )
    await s.commit()


def _market(name, *, venue_start=GAME, source="polymarket", category="hockey"):
    meta = {"polymarket_event_id": "1069485"}
    if venue_start is not None:
        meta["venue_game_start"] = venue_start.isoformat()
    return SimpleNamespace(
        id=62084794, source=source, external_id="1069485", name=name,
        commence_time=LISTED, llm_sport_category=category, market_metadata=meta,
    )


async def _find(s, market):
    from app.tasks.prediction_market_matching import _find_matching_event
    from app.utils.prediction_market_matching import extract_matchup_with_ticker_fallback

    matchup = extract_matchup_with_ticker_fallback(market.name, external_id=market.external_id)
    assert matchup is not None and matchup.team_b, "specimen must parse as a matchup"
    return await _find_matching_event(s, matchup, market, NOW)


async def _extension_ids(s, market):
    from app.tasks.prediction_market_matching import (
        MAX_PAST_GAME_DELTA, _venue_name_extension_candidates,
    )
    from app.utils.prediction_market_matching import extract_matchup_with_ticker_fallback

    matchup = extract_matchup_with_ticker_fallback(market.name, external_id=market.external_id)
    rows = await _venue_name_extension_candidates(s, matchup, market, NOW - MAX_PAST_GAME_DELTA)
    return sorted(r.id for r in rows)


class TestTheSpecimenLinks:
    async def test_lukko_rauma_market_is_offered_the_sportsbook_row(self, pg):
        await _event(pg, 15317756, "Lukko", "Tappara")
        picked = await _find(pg, _market("Lukko Rauma vs. Tappara Tampere"))
        assert picked is not None, (
            "the market found no row, so it mints a second card for the game — #8440"
        )
        assert picked["event_id"] == 15317756
        assert picked["yes_is_home"] is True

    async def test_the_new_pass_is_what_links_it(self, pg, monkeypatch):
        # Control: with the extension pass silenced the same market finds
        # nothing — so the link above is the new pass, not the old ILIKE.
        import app.tasks.prediction_market_matching as pmm

        await _event(pg, 15317756, "Lukko", "Tappara")

        async def _nothing(*a, **k):
            return []

        monkeypatch.setattr(pmm, "_venue_name_extension_candidates", _nothing)
        assert await _find(pg, _market("Lukko Rauma vs. Tappara Tampere")) is None

    async def test_accented_stored_name_and_la_liga_suffix(self, pg):
        await _event(pg, 15317988, "Ässät", "SaiPa")
        await _event(pg, 15312070, "Getafe", "Málaga", sport=LALIGA)
        got = await _find(pg, _market("Assat Pori vs. SaiPa Lappeenranta"))
        assert got is not None and got["event_id"] == 15317988
        got = await _find(pg, _market("Getafe CF vs. Málaga CF", category="soccer"))
        assert got is not None and got["event_id"] == 15312070

    async def test_swapped_orientation_is_reached_and_reported(self, pg):
        await _event(pg, 15317759, "Tappara", "Lukko")
        picked = await _find(pg, _market("Lukko Rauma vs. Tappara Tampere"))
        assert picked is not None and picked["event_id"] == 15317759
        assert picked["yes_is_home"] is False


class TestTheRetrievalStaysNarrow:
    async def test_whole_word_prefix_only(self, pg):
        await _event(pg, 1, "Lukko", "Tappara")          # prefix both sides ✅
        await _event(pg, 2, "Rauma", "Tampere")          # the CITY words, not a prefix
        await _event(pg, 3, "Luk", "Tap")                # partial words
        await _event(pg, 4, "Lukko", "Kärpät")           # one side only
        await _event(pg, 5, "Lukko Rauma", "Tappara Tampere")  # identical names ✅
        ids = await _extension_ids(pg, _market("Lukko Rauma vs. Tappara Tampere"))
        assert ids == [1, 5]

    async def test_a_two_letter_stored_name_is_an_initial_not_a_club(self, pg):
        # "HC" IS a whole-word prefix of "HC Davos" — only the length floor
        # keeps every "HC …" / "EV …" row in the league out of the list.
        await _event(pg, 6, "HC", "EV")
        await _event(pg, 8, "HC Davos", "EV Zug")
        assert await _extension_ids(pg, _market("HC Davos vs. EV Zug")) == [8]

    async def test_only_near_the_venue_instant(self, pg):
        await _event(pg, 1, "Lukko", "Tappara", at=GAME + timedelta(hours=2, minutes=59))
        await _event(pg, 2, "Lukko", "Tappara", at=GAME + timedelta(hours=3, minutes=1))
        await _event(pg, 3, "Lukko", "Tappara", at=GAME - timedelta(days=4))
        ids = await _extension_ids(pg, _market("Lukko Rauma vs. Tappara Tampere"))
        assert ids == [1]

    async def test_needs_polymarket_and_the_venue_stamp(self, pg):
        await _event(pg, 1, "Lukko", "Tappara")
        assert await _extension_ids(pg, _market("Lukko Rauma vs. Tappara Tampere", venue_start=None)) == []
        assert await _extension_ids(pg, _market("Lukko Rauma vs. Tappara Tampere", source="kalshi")) == []

    async def test_the_scoring_gate_still_refuses_the_wrong_sport(self, pg):
        # Retrieval widened, acceptance did not: a SOCCER row that happens to
        # carry the prefix names is looked at and refused by the sport check
        # (the market is hockey).
        await _event(pg, 7, "Lukko", "Tappara", sport=LALIGA)
        assert await _extension_ids(pg, _market("Lukko Rauma vs. Tappara Tampere")) == [7]
        assert await _find(pg, _market("Lukko Rauma vs. Tappara Tampere")) is None


# ─── #6720: a Kalshi market's ASCII names reach an accented sportsbook row ───
#
# Same rail, same real `_find_matching_event`, the other venue. Kalshi writes
# every club in ASCII; the windowed ILIKE was accent-sensitive, so "%Leganes%"
# never reached our "Leganés" and the market minted a second row for the game
# (production 2026-09-25 22:50Z: KXLALIGA2GAME-26SEP28LEGCAS recorded
# `windowed_candidates: 0` beside 15316746 "Leganés v CD Castellón", 18:30Z).

KALSHI_TICKER = "KXLALIGA2GAME-26SEP28LEGCAS"
KICKOFF_6720 = datetime(2026, 9, 28, 18, 30, tzinfo=UTC)
MINTED_AT_6720 = datetime(2026, 9, 25, 22, 50, tzinfo=UTC)


def _kalshi_market(name="Leganes vs Castellon", ticker=KALSHI_TICKER):
    return SimpleNamespace(
        id=62399189, source="kalshi", external_id=ticker, name=name,
        # Kalshi's close time, the stamp the minted row carried (gotcha #14).
        commence_time=KICKOFF_6720 + timedelta(hours=3),
        llm_sport_category="soccer", market_metadata={},
    )


async def _find_kalshi(s, market):
    from app.tasks.prediction_market_matching import _find_matching_event
    from app.utils.prediction_market_matching import (
        extract_game_date_from_ticker, extract_matchup_with_ticker_fallback,
    )

    matchup = extract_matchup_with_ticker_fallback(market.name, external_id=market.external_id)
    assert matchup is not None and matchup.team_b, "specimen must parse as a matchup"
    return await _find_matching_event(
        s, matchup, market, MINTED_AT_6720,
        game_date_override=extract_game_date_from_ticker(market.external_id),
    )


class TestKalshiAsciiReachesTheAccentedRow6720:
    async def test_leganes_castellon_links_instead_of_minting(self, pg):
        await _event(pg, 15316746, "Leganés", "CD Castellón", sport=SEGUNDA, at=KICKOFF_6720)
        picked = await _find_kalshi(pg, _kalshi_market())
        assert picked is not None, (
            "the Kalshi market found no row, so it mints a second copy of the "
            "game and the real page shows no Kalshi — #6720"
        )
        assert picked["event_id"] == 15316746
        assert picked["yes_is_home"] is True

    async def test_the_folded_arm_is_what_links_it(self, pg, monkeypatch):
        # Control: with the folded arms silenced the same market finds nothing,
        # so the link above is the fold and not the old ILIKE.
        import app.tasks.prediction_market_matching as pmm

        await _event(pg, 15316746, "Leganés", "CD Castellón", sport=SEGUNDA, at=KICKOFF_6720)
        monkeypatch.setattr(pmm, "_folded_name_contains_conditions", lambda term: [])
        assert await _find_kalshi(pg, _kalshi_market()) is None

    async def test_an_accented_market_name_reaches_an_ascii_row(self, pg):
        await _event(pg, 15316747, "Leganes", "Castellon", sport=SEGUNDA, at=KICKOFF_6720)
        picked = await _find_kalshi(pg, _kalshi_market(name="Leganés vs Castellón"))
        assert picked is not None and picked["event_id"] == 15316747

    async def test_the_fold_stays_inside_the_tickers_window(self, pg):
        # Retrieval widened on names only: the same accented row a week later
        # is not this ticker's game.
        await _event(
            pg, 15316748, "Leganés", "CD Castellón", sport=SEGUNDA,
            at=KICKOFF_6720 + timedelta(days=7),
        )
        assert await _find_kalshi(pg, _kalshi_market()) is None


async def test_wbb_orientation_uses_the_schedule_row(pg):
    from app.models.models import Sport
    from app.tasks.prediction_market_matching import _lookup_existing_wbb_orientation

    wbb = Sport(id=24, key="basketball_wncaab", name="Women's College Basketball")
    pg.add(wbb)
    await pg.flush()

    tip = datetime(2026, 1, 15, 1, 0, tzinfo=UTC)
    home, away = "Northern Iowa Panthers", "Drake Bulldogs"
    await _event(pg, 1, away, home, sport=wbb.id, at=tip, ext="pm_event")
    await _event(pg, 2, home, away, sport=wbb.id, at=tip)

    assert await _lookup_existing_wbb_orientation(pg, away, home, tip) == (home, away)


# ─── #16284 (Call 508): trailing St. / St reaches Polymarket State ──────────
#
# All team names below are invented. Reuses this file's real-Postgres schema,
# fixed September 2026 timestamps (GAME / LISTED / NOW), and `_find_matching_event`.

WNCAAB_16284 = 24


async def _seed_wncaab_16284(pg):
    await pg.execute(
        text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'basketball_wncaab', 'basketball_wncaab', true)"),
        {"i": WNCAAB_16284},
    )
    await pg.commit()


class TestTrailingStAbbreviationLinks16284:
    async def test_trailing_st_dot_matches_state_with_mascot(self, pg):
        await _seed_wncaab_16284(pg)
        await _event(pg, 1, "Cedar Valley", "Alder St.", sport=WNCAAB_16284)
        picked = await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)", category="basketball"))
        assert picked is not None
        assert picked["event_id"] == 1
        assert picked["yes_is_home"] is True

    async def test_trailing_st_without_period_matches_state(self, pg):
        await _seed_wncaab_16284(pg)
        await _event(pg, 2, "Cedar Valley", "Alder St", sport=WNCAAB_16284)
        picked = await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)", category="basketball"))
        assert picked is not None
        assert picked["event_id"] == 2
        assert picked["yes_is_home"] is True

    async def test_both_sides_abbreviated_still_links(self, pg):
        await _seed_wncaab_16284(pg)
        await _event(pg, 3, "Cedar Valley", "Alder St.", sport=WNCAAB_16284)
        picked = await _find(pg, _market("Cedar Valley Hawks vs. Alder St. Wolves (W)", category="basketball"))
        assert picked is not None
        assert picked["event_id"] == 3

    async def test_reversed_sides_link_with_false_yes_is_home(self, pg):
        await _seed_wncaab_16284(pg)
        await _event(pg, 4, "Alder St.", "Cedar Valley", sport=WNCAAB_16284)
        picked = await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)", category="basketball"))
        assert picked is not None
        assert picked["event_id"] == 4
        assert picked["yes_is_home"] is False

    async def test_extension_pass_is_what_links_it(self, pg, monkeypatch):
        import app.tasks.prediction_market_matching as pmm

        await _seed_wncaab_16284(pg)
        await _event(pg, 5, "Cedar Valley", "Alder St.", sport=WNCAAB_16284)

        async def _nothing(*_a, **_k):
            return []

        monkeypatch.setattr(pmm, "_venue_name_extension_candidates", _nothing)
        assert await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)", category="basketball")) is None


class TestTrailingStAbbreviationSafetyControls16284:
    async def test_leading_and_internal_st_dot_never_rewrite_to_state(self, pg):
        await _seed_wncaab_16284(pg)
        await _event(pg, 10, "St. Jude", "Cedar Valley", sport=WNCAAB_16284)
        await _event(pg, 11, "Mount St. Clair", "Cedar Valley", sport=WNCAAB_16284)
        assert await _extension_ids(pg, _market("State Jude Saints vs. Cedar Valley Hawks (W)", category="basketball")) == []
        assert await _extension_ids(pg, _market("Mount State Clair Owls vs. Cedar Valley Hawks (W)", category="basketball")) == []
        assert await _find(pg, _market("State Jude Saints vs. Cedar Valley Hawks (W)", category="basketball")) is None
        assert await _find(pg, _market("Mount State Clair Owls vs. Cedar Valley Hawks (W)", category="basketball")) is None

    async def test_similar_different_teams_stay_unlinked(self, pg):
        await _seed_wncaab_16284(pg)
        await _event(pg, 20, "Cedar Valley", "Alder St.", sport=WNCAAB_16284)
        assert await _extension_ids(pg, _market("Cedar Valley Hawks vs. Alder Wolves (W)", category="basketball")) == []
        assert await _find(pg, _market("Cedar Valley Hawks vs. Alder Wolves (W)", category="basketball")) is None
        assert await _extension_ids(pg, _market("Cedar Valley Hawks vs. Alder College Bears (W)", category="basketball")) == []
        assert await _find(pg, _market("Cedar Valley Hawks vs. Alder College Bears (W)", category="basketball")) is None

    async def test_wrong_date_outside_window_stays_unlinked(self, pg):
        await _seed_wncaab_16284(pg)
        await _event(pg, 30, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME + timedelta(hours=3, minutes=1))
        await _event(pg, 31, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME - timedelta(days=1))
        assert await _extension_ids(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)", category="basketball")) == []
        assert await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)", category="basketball")) is None

    async def test_ambiguous_multiple_matches_stay_unlinked(self, pg):
        # Two identical-timestamp equally-scoring rows in Pass 1b must refuse
        # to guess and must not fall through to Pass 2 (#16284).
        await _seed_wncaab_16284(pg)
        await _event(pg, 40, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME)
        await _event(pg, 41, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME)
        assert await _extension_ids(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)", category="basketball")) == [40, 41]
        assert await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)", category="basketball")) is None

    async def test_unequal_timestamps_pick_closer_row_not_tie(self, pg):
        await _seed_wncaab_16284(pg)
        await _event(pg, 42, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME + timedelta(hours=1))
        await _event(pg, 43, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME)
        picked = await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)", category="basketball"))
        assert picked is not None
        assert picked["event_id"] == 43

    async def test_sportsbook_and_idless_twin_prefers_sportsbook_not_tie(self, pg):
        await _seed_wncaab_16284(pg)
        await _event(pg, 44, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME)
        await _event(pg, 45, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME, ext=None)
        picked = await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)", category="basketball"))
        assert picked is not None
        assert picked["event_id"] == 44

    async def test_wrong_sport_is_refused_by_scoring(self, pg):
        await _seed_wncaab_16284(pg)
        await _event(pg, 50, "Cedar Valley", "Alder St.", sport=LIIGA)
        # Explicit (W) division filters non-wncaab rows out before scoring (#16284).
        assert await _extension_ids(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)", category="basketball")) == []
        assert await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)", category="basketball")) is None

    async def test_non_state_extension_with_st_dot_prefix_only_one_side_stays_unlinked(self, pg):
        await _seed_wncaab_16284(pg)
        await _event(pg, 60, "Birch", "Alder St.", sport=WNCAAB_16284)
        assert await _extension_ids(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)", category="basketball")) == []
        assert await _find(pg, _market("Cedar Valley Hawks vs. Alder State Wolves (W)", category="basketball")) is None


NCAAB_16284 = 23


async def _seed_both_college_hoops_16284(pg):
    await pg.execute(
        text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'basketball_ncaab', 'basketball_ncaab', true)"),
        {"i": NCAAB_16284},
    )
    await pg.execute(
        text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'basketball_wncaab', 'basketball_wncaab', true)"),
        {"i": WNCAAB_16284},
    )
    await pg.commit()


def _college_market(name, *, slug=None, venue_start=GAME):
    meta = {"polymarket_event_id": "1069485", "venue_game_start": venue_start.isoformat()}
    if slug is not None:
        meta["polymarket_event_slug"] = slug
    return SimpleNamespace(
        id=62084794, source="polymarket", external_id="1069485", name=name,
        commence_time=LISTED, llm_sport_category="basketball", market_metadata=meta,
    )


class TestDivisionAndTruncationGuards16284:
    @pytest.mark.parametrize("name,slug", [
        ("Cedar Valley Hawks vs. Alder State Wolves (W)", None),
        ("Cedar Valley Hawks vs. Alder State Wolves", "cwbb-ced-ald-2026-09-24"),
        ("Cedar Valley Hawks vs. Alder State Wolves (W)", "cwbb-ced-ald-2026-09-24"),
    ])
    async def test_womens_market_refuses_mens_row_only(self, pg, name, slug):
        await _seed_both_college_hoops_16284(pg)
        await _event(pg, 70, "Cedar Valley", "Alder St.", sport=NCAAB_16284, at=GAME)
        mkt = _college_market(name, slug=slug)
        assert await _extension_ids(pg, mkt) == []
        assert await _find(pg, mkt) is None

    @pytest.mark.parametrize("insert_order", ["wrong_first", "correct_first"])
    @pytest.mark.parametrize("name,slug", [
        ("Cedar Valley Hawks vs. Alder State Wolves (W)", None),
        ("Cedar Valley Hawks vs. Alder State Wolves (W)", "cwbb-ced-ald-2026-09-24"),
    ])
    async def test_womens_market_picks_womens_row_400s_later_in_both_orders(self, pg, insert_order, name, slug):
        await _seed_both_college_hoops_16284(pg)
        if insert_order == "wrong_first":
            await _event(pg, 71, "Cedar Valley", "Alder St.", sport=NCAAB_16284, at=GAME)
            await _event(pg, 72, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME + timedelta(seconds=400))
        else:
            await _event(pg, 72, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME + timedelta(seconds=400))
            await _event(pg, 71, "Cedar Valley", "Alder St.", sport=NCAAB_16284, at=GAME)
        picked = await _find(pg, _college_market(name, slug=slug))
        assert picked is not None
        assert picked["event_id"] == 72

    async def test_mens_cbb_slug_refuses_womens_row_only(self, pg):
        await _seed_both_college_hoops_16284(pg)
        await _event(pg, 73, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME)
        mkt = _college_market("Cedar Valley Hawks vs. Alder State Wolves", slug="cbb-ced-ald-2026-09-24")
        assert await _extension_ids(pg, mkt) == []
        assert await _find(pg, mkt) is None

    @pytest.mark.parametrize("insert_order", ["wrong_first", "correct_first"])
    async def test_mens_cbb_slug_picks_mens_row_400s_later_in_both_orders(self, pg, insert_order):
        await _seed_both_college_hoops_16284(pg)
        if insert_order == "wrong_first":
            await _event(pg, 74, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME)
            await _event(pg, 75, "Cedar Valley", "Alder St.", sport=NCAAB_16284, at=GAME + timedelta(seconds=400))
        else:
            await _event(pg, 75, "Cedar Valley", "Alder St.", sport=NCAAB_16284, at=GAME + timedelta(seconds=400))
            await _event(pg, 74, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME)
        picked = await _find(
            pg, _college_market("Cedar Valley Hawks vs. Alder State Wolves", slug="cbb-ced-ald-2026-09-24"),
        )
        assert picked is not None
        assert picked["event_id"] == 75

    @pytest.mark.parametrize("earlier_count", [18, 19])
    async def test_tie_at_game_time_refused_with_18_or_19_earlier_rows(self, pg, earlier_count):
        await _seed_wncaab_16284(pg)
        base_earlier = GAME - timedelta(hours=1)
        for i in range(earlier_count):
            await _event(
                pg, 100 + i, "Cedar Valley", "Alder St.", sport=WNCAAB_16284,
                at=base_earlier + timedelta(seconds=i),
            )
        await _event(pg, 200, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME)
        await _event(pg, 201, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME)
        mkt = _college_market("Cedar Valley Hawks vs. Alder State Wolves (W)", slug="cwbb-ced-ald-2026-09-24")
        assert await _find(pg, mkt) is None

    async def test_19_earlier_rows_plus_single_valid_winner_still_links(self, pg):
        await _seed_wncaab_16284(pg)
        base_earlier = GAME - timedelta(hours=1)
        for i in range(19):
            await _event(
                pg, 300 + i, "Cedar Valley", "Alder St.", sport=WNCAAB_16284,
                at=base_earlier + timedelta(seconds=i),
            )
        await _event(pg, 399, "Cedar Valley", "Alder St.", sport=WNCAAB_16284, at=GAME)
        mkt = _college_market("Cedar Valley Hawks vs. Alder State Wolves (W)", slug="cwbb-ced-ald-2026-09-24")
        picked = await _find(pg, mkt)
        assert picked is not None
        assert picked["event_id"] == 399

    @pytest.mark.parametrize("insert_order", ["pro_first", "college_first"])
    @pytest.mark.parametrize("swapped", [False, True])
    async def test_wnba_slug_with_w_marker_prefers_wnba_over_college_row(self, pg, insert_order, swapped):
        wnba_id, wncaab_id = 26, WNCAAB_16284
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'basketball_wnba', 'basketball_wnba', true)"),
            {"i": wnba_id},
        )
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'basketball_wncaab', 'basketball_wncaab', true)"),
            {"i": wncaab_id},
        )
        await pg.commit()
        h, a = ("Birch", "Maple") if not swapped else ("Maple", "Birch")
        if insert_order == "pro_first":
            await _event(pg, 400, h, a, sport=wnba_id, at=GAME)
            await _event(pg, 401, h, a, sport=wncaab_id, at=GAME + timedelta(seconds=400))
        else:
            await _event(pg, 401, h, a, sport=wncaab_id, at=GAME + timedelta(seconds=400))
            await _event(pg, 400, h, a, sport=wnba_id, at=GAME)
        mkt = _college_market("Maple Comets vs. Birch Sparks (W)", slug="wnba-map-bir-2026-09-24")
        picked = await _find(pg, mkt)
        assert picked is not None
        assert picked["event_id"] == 400

    @pytest.mark.parametrize("sport_key,slug,category,title", [
        ("basketball_wnba", "wnba-map-bir-2026-09-24", "basketball", "Maple Comets vs. Birch Sparks (W)"),
        ("soccer_usa_nwsl", "nwsl-map-bir-2026-09-24", "soccer", "Maple FC vs. Birch FC (W)"),
        ("soccer_usa_nwsl", None, "soccer", "Maple FC vs. Birch FC (W)"),
    ])
    async def test_pro_womens_leagues_with_w_marker_keep_own_row(self, pg, sport_key, slug, category, title):
        pro_id = 27
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, :k, :k, true)"),
            {"i": pro_id, "k": sport_key},
        )
        await pg.commit()
        await _event(pg, 410, "Maple", "Birch", sport=pro_id, at=GAME)
        meta = {"polymarket_event_id": "1069485", "venue_game_start": GAME.isoformat()}
        if slug is not None:
            meta["polymarket_event_slug"] = slug
        mkt = SimpleNamespace(
            id=62084795, source="polymarket", external_id="1069485", name=title,
            commence_time=LISTED, llm_sport_category=category, market_metadata=meta,
        )
        picked = await _find(pg, mkt)
        assert picked is not None
        assert picked["event_id"] == 410

    @pytest.mark.parametrize("abbrev", ["St.", "St"])
    async def test_uwcl_refuses_mens_champs_league_abbreviated_row_only(self, pg, abbrev):
        uwcl_id, ucl_id = 28, 29
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'soccer_uefa_champs_league_women', 'uwcl', true)"),
            {"i": uwcl_id},
        )
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'soccer_uefa_champs_league', 'ucl', true)"),
            {"i": ucl_id},
        )
        await pg.commit()
        await _event(pg, 420, f"Maple {abbrev}", "Birch", sport=ucl_id, at=GAME)
        mkt = SimpleNamespace(
            id=62084796, source="polymarket", external_id="1069486",
            name="Maple State Lions vs. Birch Wolves (W)",
            commence_time=LISTED, llm_sport_category="soccer",
            market_metadata={
                "polymarket_event_id": "1069486",
                "polymarket_event_slug": "uwcl-map-bir-2026-09-24",
                "venue_game_start": GAME.isoformat(),
            },
        )
        assert await _extension_ids(pg, mkt) == []
        assert await _find(pg, mkt) is None

    @pytest.mark.parametrize("insert_order", ["wrong_first", "correct_first"])
    @pytest.mark.parametrize("swapped", [False, True])
    @pytest.mark.parametrize("abbrev", ["St.", "St"])
    async def test_uwcl_picks_womens_state_row_over_mens_abbreviated_row(
        self, pg, insert_order, swapped, abbrev
    ):
        uwcl_id, ucl_id = 28, 29
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'soccer_uefa_champs_league_women', 'uwcl', true)"),
            {"i": uwcl_id},
        )
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'soccer_uefa_champs_league', 'ucl', true)"),
            {"i": ucl_id},
        )
        await pg.commit()
        wh, wa = ("Maple State", "Birch") if not swapped else ("Birch", "Maple State")
        mh, ma = (f"Maple {abbrev}", "Birch") if not swapped else ("Birch", f"Maple {abbrev}")
        if insert_order == "wrong_first":
            await _event(pg, 421, mh, ma, sport=ucl_id, at=GAME)
            await _event(pg, 422, wh, wa, sport=uwcl_id, at=GAME + timedelta(seconds=400))
        else:
            await _event(pg, 422, wh, wa, sport=uwcl_id, at=GAME + timedelta(seconds=400))
            await _event(pg, 421, mh, ma, sport=ucl_id, at=GAME)
        mkt = SimpleNamespace(
            id=62084797, source="polymarket", external_id="1069487",
            name="Maple State Lions vs. Birch Wolves (W)",
            commence_time=LISTED, llm_sport_category="soccer",
            market_metadata={
                "polymarket_event_id": "1069487",
                "polymarket_event_slug": "uwcl-map-bir-2026-09-24",
                "venue_game_start": GAME.isoformat(),
            },
        )
        picked = await _find(pg, mkt)
        assert picked is not None
        assert picked["event_id"] == 422

    @pytest.mark.parametrize("abbrev", ["St.", "St"])
    async def test_wnba_refuses_college_abbreviated_row_only(self, pg, abbrev):
        wnba_id, wncaab_id = 26, WNCAAB_16284
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'basketball_wnba', 'wnba', true)"),
            {"i": wnba_id},
        )
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'basketball_wncaab', 'wncaab', true)"),
            {"i": wncaab_id},
        )
        await pg.commit()
        await _event(pg, 430, f"Maple {abbrev}", "Birch", sport=wncaab_id, at=GAME)
        mkt = _college_market("Maple State Comets vs. Birch Sparks (W)", slug="wnba-map-bir-2026-09-24")
        assert await _extension_ids(pg, mkt) == []
        assert await _find(pg, mkt) is None

    @pytest.mark.parametrize("insert_order", ["wrong_first", "correct_first"])
    @pytest.mark.parametrize("swapped", [False, True])
    @pytest.mark.parametrize("abbrev", ["St.", "St"])
    async def test_wnba_picks_wnba_state_row_over_college_abbreviated_row(
        self, pg, insert_order, swapped, abbrev
    ):
        wnba_id, wncaab_id = 26, WNCAAB_16284
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'basketball_wnba', 'wnba', true)"),
            {"i": wnba_id},
        )
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'basketball_wncaab', 'wncaab', true)"),
            {"i": wncaab_id},
        )
        await pg.commit()
        wh, wa = ("Maple State", "Birch") if not swapped else ("Birch", "Maple State")
        ch, ca = (f"Maple {abbrev}", "Birch") if not swapped else ("Birch", f"Maple {abbrev}")
        if insert_order == "wrong_first":
            await _event(pg, 431, ch, ca, sport=wncaab_id, at=GAME)
            await _event(pg, 432, wh, wa, sport=wnba_id, at=GAME + timedelta(seconds=400))
        else:
            await _event(pg, 432, wh, wa, sport=wnba_id, at=GAME + timedelta(seconds=400))
            await _event(pg, 431, ch, ca, sport=wncaab_id, at=GAME)
        mkt = _college_market("Maple State Comets vs. Birch Sparks (W)", slug="wnba-map-bir-2026-09-24")
        picked = await _find(pg, mkt)
        assert picked is not None
        assert picked["event_id"] == 432

    async def test_ucl_slug_refuses_womens_champs_league_abbreviated_row_via_venue_refusal(self, pg):
        uwcl_id = 28
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'soccer_uefa_champs_league_women', 'uwcl', true)"),
            {"i": uwcl_id},
        )
        await pg.commit()
        await _event(pg, 440, "Maple St.", "Birch", sport=uwcl_id, at=GAME)
        mkt = SimpleNamespace(
            id=62084798, source="polymarket", external_id="1069488",
            name="Maple State Lions vs. Birch Wolves",
            commence_time=LISTED, llm_sport_category="soccer",
            market_metadata={
                "polymarket_event_id": "1069488",
                "polymarket_event_slug": "ucl-map-bir-2026-09-24",
                "venue_game_start": GAME.isoformat(),
            },
        )
        assert await _find(pg, mkt) is None

    @pytest.mark.parametrize("abbrev", ["St.", "St"])
    async def test_nwsl_slug_refuses_mls_only_abbreviated_row(self, pg, abbrev):
        mls_id = 29
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'soccer_usa_mls', 'mls', true)"),
            {"i": mls_id},
        )
        await pg.commit()
        await _event(pg, 450, f"Maple {abbrev}", "Birch", sport=mls_id, at=GAME)
        mkt = SimpleNamespace(
            id=62084799, source="polymarket", external_id="1069489",
            name="Maple State Lions vs. Birch Wolves (W)",
            commence_time=LISTED, llm_sport_category="soccer",
            market_metadata={
                "polymarket_event_id": "1069489",
                "polymarket_event_slug": "nwsl-map-bir-2026-09-24",
                "venue_game_start": GAME.isoformat(),
            },
        )
        assert await _find(pg, mkt) is None

    @pytest.mark.parametrize("insert_order", ["wrong_first", "correct_first"])
    @pytest.mark.parametrize("swapped", [False, True])
    @pytest.mark.parametrize("mls_abbrev", ["St.", "St"])
    @pytest.mark.parametrize("nwsl_form", ["Maple State", "Maple St.", "Maple St"])
    async def test_nwsl_slug_picks_nwsl_row_over_closer_mls_abbreviated_row(
        self, pg, insert_order, swapped, mls_abbrev, nwsl_form
    ):
        mls_id, nwsl_id = 29, 30
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'soccer_usa_mls', 'mls', true)"),
            {"i": mls_id},
        )
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'soccer_usa_nwsl', 'nwsl', true)"),
            {"i": nwsl_id},
        )
        await pg.commit()
        mh, ma = (f"Maple {mls_abbrev}", "Birch") if not swapped else ("Birch", f"Maple {mls_abbrev}")
        nh, na = (nwsl_form, "Birch") if not swapped else ("Birch", nwsl_form)
        if insert_order == "wrong_first":
            await _event(pg, 451, mh, ma, sport=mls_id, at=GAME)
            await _event(pg, 452, nh, na, sport=nwsl_id, at=GAME + timedelta(seconds=400))
        else:
            await _event(pg, 452, nh, na, sport=nwsl_id, at=GAME + timedelta(seconds=400))
            await _event(pg, 451, mh, ma, sport=mls_id, at=GAME)
        mkt = SimpleNamespace(
            id=62084800, source="polymarket", external_id="1069490",
            name="Maple State Lions vs. Birch Wolves (W)",
            commence_time=LISTED, llm_sport_category="soccer",
            market_metadata={
                "polymarket_event_id": "1069490",
                "polymarket_event_slug": "nwsl-map-bir-2026-09-24",
                "venue_game_start": GAME.isoformat(),
            },
        )
        picked = await _find(pg, mkt)
        assert picked is not None
        assert picked["event_id"] == 452

    @pytest.mark.parametrize("nwsl_form", ["Maple State", "Maple St.", "Maple St"])
    async def test_nwsl_slug_still_matches_valid_nwsl_alone(self, pg, nwsl_form):
        nwsl_id = 30
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'soccer_usa_nwsl', 'nwsl', true)"),
            {"i": nwsl_id},
        )
        await pg.commit()
        await _event(pg, 453, nwsl_form, "Birch", sport=nwsl_id, at=GAME)
        mkt = SimpleNamespace(
            id=62084801, source="polymarket", external_id="1069491",
            name="Maple State Lions vs. Birch Wolves (W)",
            commence_time=LISTED, llm_sport_category="soccer",
            market_metadata={
                "polymarket_event_id": "1069491",
                "polymarket_event_slug": "nwsl-map-bir-2026-09-24",
                "venue_game_start": GAME.isoformat(),
            },
        )
        picked = await _find(pg, mkt)
        assert picked is not None
        assert picked["event_id"] == 453

    @pytest.mark.parametrize(
        "comp_sport_key",
        ["soccer_italy_serie_a_women", "soccer_fifa_world_cup_women"],
    )
    @pytest.mark.parametrize("abbrev", ["St.", "St"])
    async def test_nwsl_slug_refuses_unlisted_conflicting_league_alone(
        self, pg, comp_sport_key, abbrev
    ):
        comp_id = 31
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, :k, :k, true)"),
            {"i": comp_id, "k": comp_sport_key},
        )
        await pg.commit()
        await _event(pg, 460, f"Maple {abbrev}", "Birch", sport=comp_id, at=GAME)
        mkt = SimpleNamespace(
            id=62084802, source="polymarket", external_id="1069492",
            name="Maple State Lions vs. Birch Wolves (W)",
            commence_time=LISTED, llm_sport_category="soccer",
            market_metadata={
                "polymarket_event_id": "1069492",
                "polymarket_event_slug": "nwsl-map-bir-2026-09-24",
                "venue_game_start": GAME.isoformat(),
            },
        )
        assert await _find(pg, mkt) is None

    @pytest.mark.parametrize(
        "comp_sport_key",
        ["soccer_italy_serie_a_women", "soccer_fifa_world_cup_women"],
    )
    @pytest.mark.parametrize("insert_order", ["wrong_first", "correct_first"])
    @pytest.mark.parametrize("swapped", [False, True])
    @pytest.mark.parametrize("comp_abbrev", ["St.", "St"])
    @pytest.mark.parametrize("nwsl_form", ["Maple State", "Maple St.", "Maple St"])
    async def test_nwsl_slug_picks_nwsl_over_closer_unlisted_conflicting_league(
        self, pg, comp_sport_key, insert_order, swapped, comp_abbrev, nwsl_form
    ):
        comp_id, nwsl_id = 31, 30
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, :k, :k, true)"),
            {"i": comp_id, "k": comp_sport_key},
        )
        await pg.execute(
            text("INSERT INTO sports (id, key, name, active) VALUES (:i, 'soccer_usa_nwsl', 'nwsl', true)"),
            {"i": nwsl_id},
        )
        await pg.commit()
        ch, ca = (f"Maple {comp_abbrev}", "Birch") if not swapped else ("Birch", f"Maple {comp_abbrev}")
        nh, na = (nwsl_form, "Birch") if not swapped else ("Birch", nwsl_form)
        if insert_order == "wrong_first":
            await _event(pg, 461, ch, ca, sport=comp_id, at=GAME)
            await _event(pg, 462, nh, na, sport=nwsl_id, at=GAME + timedelta(seconds=400))
        else:
            await _event(pg, 462, nh, na, sport=nwsl_id, at=GAME + timedelta(seconds=400))
            await _event(pg, 461, ch, ca, sport=comp_id, at=GAME)
        mkt = SimpleNamespace(
            id=62084803, source="polymarket", external_id="1069493",
            name="Maple State Lions vs. Birch Wolves (W)",
            commence_time=LISTED, llm_sport_category="soccer",
            market_metadata={
                "polymarket_event_id": "1069493",
                "polymarket_event_slug": "nwsl-map-bir-2026-09-24",
                "venue_game_start": GAME.isoformat(),
            },
        )
        picked = await _find(pg, mkt)
        assert picked is not None
        assert picked["event_id"] == 462
